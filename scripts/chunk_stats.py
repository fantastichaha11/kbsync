"""Chunk every cached article and report how the chunks look (Round 3 gate).

Usage:  uv run python scripts/chunk_stats.py
Exits non-zero if a chunk breaks a rule: over the word limit, no Article URL line, an
unbalanced code fence, or words missing compared with the article body.
"""

from __future__ import annotations

import json
import statistics
import sys

from kbsync.config import Settings
from kbsync.scrape.convert import html_to_markdown
from kbsync.scrape.zendesk import Article
from kbsync.upload.chunk import FENCE, MAX_WORDS, MIN_WORDS, chunk_article, lost_words


def percentile(values: list[int], q: float) -> int:
    return sorted(values)[min(int(len(values) * q), len(values) - 1)]


def main() -> int:
    settings = Settings()
    paths = sorted(settings.raw_cache_dir.glob("*.json"))
    if not paths:
        print("No raw articles: run scripts/fetch_raw.py first.")
        return 1
    breadcrumbs = json.loads(
        (settings.raw_cache_dir.parent / "breadcrumbs.json").read_text(encoding="utf-8")
    )

    sizes: list[int] = []
    per_article: list[int] = []
    problems: list[str] = []
    for path in paths:
        article = Article.model_validate_json(path.read_text(encoding="utf-8"))
        chunks = chunk_article(article, breadcrumbs.get(str(article.section_id), ""))
        per_article.append(len(chunks))
        sizes += [c.words for c in chunks]
        body = html_to_markdown(article.body, article.html_url)
        for c in chunks:
            if c.words > MAX_WORDS:
                problems.append(
                    f"{article.id}#{c.index}: {c.words} words (limit {MAX_WORDS})"
                )
            if f"Article URL: {article.html_url}" not in c.text:
                problems.append(f"{article.id}#{c.index}: no Article URL line")
            if c.text.count(FENCE) % 2:
                problems.append(f"{article.id}#{c.index}: unbalanced code fence")
        if lost := lost_words(body, chunks):
            problems.append(f"{article.id}: words lost {dict(list(lost.items())[:5])}")

    print(f"articles : {len(per_article)}")
    print(f"chunks   : {len(sizes)}  (total words {sum(sizes):,})")
    print(
        f"per article  min={min(per_article)} median={int(statistics.median(per_article))} "
        f"p90={percentile(per_article, 0.9)} max={max(per_article)} "
        f"| single-chunk articles: {sum(n == 1 for n in per_article)}"
    )
    print(
        f"words/chunk  min={min(sizes)} median={int(statistics.median(sizes))} "
        f"p90={percentile(sizes, 0.9)} max={max(sizes)} "
        f"| under {MIN_WORDS}: {sum(s < MIN_WORDS for s in sizes)}"
    )
    for line in problems[:20]:
        print("PROBLEM:", line)
    print("CHUNKS:", "FAILED" if problems else "OK")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
