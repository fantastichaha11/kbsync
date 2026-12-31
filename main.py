"""Daily job: scrape the Help Center, convert, chunk, and sync the changes to Gemini.

    python main.py             # real run, exit 0 on success, 1 if anything failed
    python main.py --dry-run   # show what would change, touch nothing

Every real run writes last_run.json (see REPORT_PATH) and, if PUBLISH_REPO and
PUBLISH_TOKEN are set, commits it with the run log to a branch of the repo.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time

from google import genai

from kbsync.config import Settings
from kbsync.job.job import Outcome, run_job
from kbsync.job.report import (
    LogCapture,
    RunReport,
    publish_run,
    shorten_errors,
    utc_now,
    write_report,
)
from kbsync.scrape.zendesk import ZendeskClient
from kbsync.upload.store import GeminiStore
from kbsync.upload.sync import PIPELINE_VERSION

log = logging.getLogger("kbsync")
LOG_FORMAT = "%(asctime)s %(levelname)s %(message)s"


class _DropRequestLogs(logging.Filter):
    """The HTTP clients log one INFO line per request; a sync makes hundreds."""

    def filter(self, record: logging.LogRecord) -> bool:
        return not record.getMessage().startswith("HTTP Request:")


def _counts(outcome: Outcome) -> dict[str, int]:
    plan = outcome.plan
    if outcome.result is None:  # dry run: what *would* happen
        return {
            "added": len(plan.added),
            "updated": len(plan.updated),
            "skipped": plan.skipped,
            "removed": len(plan.removed),
            "cleaned": len(plan.cleaned),
        }
    r = outcome.result
    return {
        "added": r.added,
        "updated": r.updated,
        "skipped": r.skipped,
        "removed": r.removed,
        "cleaned": r.cleaned,
        "failed": len(r.failed),
        "uploaded_documents": r.uploaded_docs,
        "deleted_documents": r.deleted_docs,
    }


def _sync(settings: Settings, args: argparse.Namespace, report: RunReport) -> bool:
    """Run the sync and fill `report`. Returns True if everything went well."""
    client = genai.Client(api_key=settings.api_key)
    store = GeminiStore(client, settings.store_display_name, create=not args.dry_run)
    with ZendeskClient(settings.help_center_url) as zendesk:
        articles = list(zendesk.articles(limit=settings.max_articles))
        report.scraped, report.invalid = len(articles), zendesk.invalid_count
        log.info("scraped %d articles (%d invalid)", len(articles), report.invalid)
        outcome = run_job(
            store,
            articles,
            zendesk.breadcrumb,
            invalid_count=zendesk.invalid_count,
            dry_run=args.dry_run,
            workers=args.workers,
        )
    report.counts = _counts(outcome)
    if outcome.result is None:
        log.info(
            "DRY RUN: would %s", " ".join(f"{k}={v}" for k, v in report.counts.items())
        )
        report.status = "dry_run"
        return True
    log.info("SUMMARY: %s", outcome.result.summary())
    report.failures = shorten_errors(outcome.result.failed)
    for article_id, error in report.failures.items():
        log.error("failed %s: %s", article_id, error)
    report.status = "ok" if outcome.ok else "failed"
    return outcome.ok


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dry-run", action="store_true", help="plan only, change nothing"
    )
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args(argv)

    capture = LogCapture()
    logging.basicConfig(level=logging.INFO, format=LOG_FORMAT, stream=sys.stdout)
    capture.setFormatter(logging.Formatter(LOG_FORMAT))
    logging.getLogger().addHandler(capture)
    for handler in logging.getLogger().handlers:
        handler.addFilter(_DropRequestLogs())

    settings = Settings()
    if not settings.api_key:
        log.error("API_KEY is not set")
        return 2
    secrets = [settings.api_key, settings.publish_token or ""]

    started_at, clock = utc_now(), time.monotonic()
    report = RunReport(
        status="failed",
        started_at=started_at,
        finished_at=started_at,
        duration_seconds=0.0,
        pipeline_version=PIPELINE_VERSION,
        git_sha=settings.git_sha,
    )
    try:
        ok = _sync(settings, args, report)
    except Exception as exc:
        log.exception("run failed before the sync could finish")
        report.failures = shorten_errors({"run": f"{type(exc).__name__}: {exc}"})
        ok = False
    report.finished_at = utc_now()
    report.duration_seconds = round(time.monotonic() - clock, 1)
    log.info("finished with status=%s in %.0fs", report.status, report.duration_seconds)

    if not args.dry_run:
        write_report(settings.report_path, report, secrets)
        if settings.publish_repo and settings.publish_token:
            try:
                url = publish_run(
                    settings.publish_repo,
                    settings.publish_token,
                    settings.publish_branch,
                    report,
                    capture.lines,
                    secrets,
                )
                log.info("published the run report to %s", url)
            except Exception as exc:  # noqa: BLE001 - reporting must never fail the job
                log.warning("could not publish the report: %s", type(exc).__name__)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
