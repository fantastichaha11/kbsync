"""Download the Help Center articles to data/raw/ and verify the raw data (Round 1 gate).

Usage:  uv run python scripts/fetch_raw.py          (MAX_ARTICLES=N limits it for quick dev runs)
Exits non-zero when any check fails.
"""

from __future__ import annotations

import json
import logging
import re
import statistics

from kbsync.config import Settings
from kbsync.scrape.zendesk import ZendeskClient

MIN_ARTICLES = 30  # the assignment's minimum
TAG_RE = re.compile(r"<[^>]+>")


def word_count(html: str | None) -> int:
    return len(TAG_RE.sub(" ", html or "").split())


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    settings = Settings()

    with ZendeskClient(settings.help_center_url) as client:
        articles = list(client.articles(limit=settings.max_articles))
        breadcrumbs = {a.section_id: client.breadcrumb(a.section_id) for a in articles}
        invalid = client.invalid_count

    # Replace the snapshot so stale files from an earlier (e.g. limited) run never linger.
    raw_dir = settings.raw_cache_dir
    raw_dir.mkdir(parents=True, exist_ok=True)
    for old in raw_dir.glob("*.json"):
        old.unlink()
    for a in articles:
        (raw_dir / f"{a.id}.json").write_text(
            a.model_dump_json(indent=2), encoding="utf-8"
        )
    # Needed to rebuild breadcrumbs offline later (section_id -> "Category › Section").
    (raw_dir.parent / "breadcrumbs.json").write_text(
        json.dumps({str(k): v for k, v in breadcrumbs.items()}, indent=2),
        encoding="utf-8",
    )

    ids = [a.id for a in articles]
    words = [word_count(a.body) for a in articles]
    problems = {
        f"fewer than {MIN_ARTICLES} articles": len(articles) < MIN_ARTICLES
        and settings.max_articles is None,
        "duplicate ids": len(ids) != len(set(ids)),
        "invalid (skipped) articles": invalid > 0,
        "articles with empty body": sum(not (a.body or "").strip() for a in articles)
        > 0,
        "sections with no breadcrumb": sum(not b for b in breadcrumbs.values()) > 0,
    }

    print(f"articles saved : {len(articles)}  (unique ids: {len(set(ids))})")
    print(f"invalid skipped: {invalid}")
    print(f"empty body     : {sum(not (a.body or '').strip() for a in articles)}")
    print(f"no breadcrumb  : {sum(not b for b in breadcrumbs.values())} section(s)")
    if words:
        print(
            f"words/article  : min={min(words)} median={int(statistics.median(words))} "
            f"max={max(words)}"
        )
    print(f"written to     : {raw_dir.resolve()}")

    failed = [name for name, bad in problems.items() if bad]
    for name in failed:
        print(f"FAIL: {name}")
    print("GATE:", "FAILED" if failed else "OK")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
