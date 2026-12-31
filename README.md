# kbsync: OptiBot mini-clone

Scrapes the public Help Center, converts the articles to clean Markdown, keeps a
Gemini File Search store in sync with them (only the changes), and answers questions
from that store with cited article URLs.

**Last daily run:** [last_run.log](https://github.com/fantastichaha11/kbsync/blob/job-logs/last_run.log) ·
[last_run.json](https://github.com/fantastichaha11/kbsync/blob/job-logs/last_run.json) ·
[history of runs](https://github.com/fantastichaha11/kbsync/commits/job-logs)

![OptiBot answering "How do I add a YouTube video?"](docs/answer-youtube.png)

## Setup and run locally
```bash
uv sync
cp .env.sample .env                     # put your Gemini key in API_KEY
uv run python main.py --dry-run         # what would change; touches nothing
uv run python main.py                   # sync (first run uploads everything)
uv run python -m kbsync.upload.ask "How do I add a YouTube video?"   # one question
uv run python -m kbsync.upload.ask                                    # or ask many in a row
uv run pytest && uv run ruff check .    # tests need no key and no network
docker build -t kbsync . && docker run --rm -e API_KEY=... kbsync   # one run, exit 0
```

## How it works
1. **Scrape.** Zendesk Help Center API (`/api/v2/help_center/en-us/articles`), not HTML
   crawling: the body is already free of navigation and ads. All 404 published articles.
2. **Markdown.** BeautifulSoup clean-up, a custom `markdownify` converter, post-processing.
   Headings, code blocks, tables, links and images are kept; Zendesk noise (inline
   styles, empty paragraphs, in-page table of contents, sign-offs) is removed.
   [`reports/quality.md`](reports/quality.md) compares cleaned HTML and Markdown: 3036/3036
   headings, 7255/7255 links, 112/112 code blocks, 45/45 tables, 0 leftover HTML tags.
   The result is committed in [`articles/`](articles/).
3. **Chunking (my own, before upload).** Split at H2/H3, small sections merged up to ~350
   words, hard cap 400 words (Gemini counts whitespace and caps chunks at 512). Code blocks are
   never cut; a table split across chunks repeats its header row. Every chunk starts with
   `# Title › Section`, `Breadcrumb:` and `Article URL:`, so each retrieved chunk carries
   its own citation. One chunk = one document: 404 articles → 1404 documents (median 276
   words, max 400), so the logged chunk count is exact. I checked on the real API that a
   400-word chunk comes back whole.
4. **Delta sync without a database.** The state lives in each document's `custom_metadata`
   (`article_id`, `content_hash`, `chunk_index/total`, `pipeline_version`). Hash of the
   chunk texts + pipeline version, so changing the converter re-uploads once. New chunks are
   uploaded *before* old ones are deleted; a failed article keeps its old version and the
   next run repairs leftovers. Guards: no deletions if the scrape returned nothing or looks
   truncated (>50% of the store). `python main.py` logs `added / updated / skipped / removed`:
   two runs in a row give `added=0 updated=0 skipped=404`.
5. **Answering.** `ask.py` uses the Gemini Interactions API with the File Search tool and the
   system prompt from the task, verbatim. It prints up to 3 `Article URL:` lines taken from
   the retrieval metadata, so they are real URLs from the store.

## Code layout: three steps
```
src/kbsync/scrape/   1. get the articles and turn them into Markdown (zendesk, clean, convert, render, quality)
src/kbsync/upload/   2. chunk and sync to Gemini, and answer questions (chunk, store, sync, ask, prompts)
src/kbsync/job/      3. one daily run: safety guards and run report (job, report)
main.py  Dockerfile  deploy/   entry point, image, VM setup
```

## Daily job
`cron` on a small Azure VM (`deploy/setup-vm.sh`, `deploy/run-job.sh`) runs the Docker image
every day at 06:17 UTC. After each run the job commits `last_run.json` and `last_run.log` to the
[`job-logs`](https://github.com/fantastichaha11/kbsync/tree/job-logs) branch (one commit per
run, secrets redacted), which is the public log. Exit code 1 if any article failed.
Secrets only in `/etc/kbsync.env` on the VM (`.env` locally); nothing is committed.

## What I cut / would do next
- **AI Studio has no File Search tool**, so the "test in AI Studio" step is done with `ask.py`.
- Scheduler: I first tried a GitHub Actions schedule; it did not fire in my test window,
  so I moved to cron on a VM. One VM, no failover or alerting beyond the exit code.
- No retrieval evaluation set yet (question → expected article, hit rate); it is the next thing I would add.
- Image URLs are dropped from the uploaded chunks (kept in `articles/`): they cost words and
  add no retrieval value. Alt text is kept.
- Links are kept as absolute URLs; the source has no relative `/hc/...` links.
