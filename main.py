"""Daily job: scrape the Help Center, convert, chunk, and sync the changes to Gemini.

python main.py             # real run, exit 0 on success, 1 if anything failed
python main.py --dry-run   # show what would change, touch nothing
"""

from __future__ import annotations

import argparse
import logging
import sys
import time

from google import genai

from kbsync.config import Settings
from kbsync.job import run_job
from kbsync.store import GeminiStore
from kbsync.zendesk import ZendeskClient

log = logging.getLogger("kbsync")


class _DropRequestLogs(logging.Filter):
    """The HTTP clients log one INFO line per request; a sync makes hundreds."""

    def filter(self, record: logging.LogRecord) -> bool:
        return not record.getMessage().startswith("HTTP Request:")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dry-run", action="store_true", help="plan only, change nothing"
    )
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        stream=sys.stdout,
    )
    for handler in logging.getLogger().handlers:
        handler.addFilter(_DropRequestLogs())

    settings = Settings()
    if not settings.api_key:
        log.error("API_KEY is not set")
        return 2

    started = time.monotonic()
    try:
        client = genai.Client(api_key=settings.api_key)
        store = GeminiStore(
            client, settings.store_display_name, create=not args.dry_run
        )
        with ZendeskClient(settings.help_center_url) as zendesk:
            articles = list(zendesk.articles(limit=settings.max_articles))
            log.info(
                "scraped %d articles (%d invalid)", len(articles), zendesk.invalid_count
            )
            outcome = run_job(
                store,
                articles,
                zendesk.breadcrumb,
                invalid_count=zendesk.invalid_count,
                dry_run=args.dry_run,
                workers=args.workers,
            )
    except Exception:
        log.exception("run failed before the sync could finish")
        return 1

    elapsed = time.monotonic() - started
    if outcome.result is None:
        plan = outcome.plan
        log.info(
            "DRY RUN: would add=%d update=%d skip=%d remove=%d clean=%d (%.0fs)",
            len(plan.added),
            len(plan.updated),
            plan.skipped,
            len(plan.removed),
            len(plan.cleaned),
            elapsed,
        )
        return 0
    log.info("SUMMARY: %s in %.0fs", outcome.result.summary(), elapsed)
    for article_id, error in outcome.result.failed.items():
        log.error("failed %s: %s", article_id, error)
    return 0 if outcome.ok else 1


if __name__ == "__main__":
    sys.exit(main())
