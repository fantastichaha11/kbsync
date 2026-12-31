"""One run of the daily job: scrape result in, store in sync out."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from kbsync.scrape.zendesk import Article
from kbsync.upload.store import KnowledgeStore
from kbsync.upload.sync import Plan, Result, apply_plan, build_specs, plan_sync

log = logging.getLogger(__name__)

# If more than this share of the articles in the store would be deleted, something
# is probably wrong with the scrape (outage, half a page list), not with the Help
# Center. We refuse to delete and fail the run so that someone looks.
MAX_REMOVED_SHARE = 0.5


@dataclass
class Outcome:
    plan: Plan
    result: Result | None  # None on a dry run
    dry_run: bool

    @property
    def ok(self) -> bool:
        return self.result is None or not self.result.failed


def run_job(
    store: KnowledgeStore,
    articles: Iterable[Article],
    breadcrumb: Callable[[int], str],
    *,
    invalid_count: int = 0,
    dry_run: bool = False,
    workers: int = 4,
) -> Outcome:
    local = {}
    for article in articles:
        local[str(article.id)] = build_specs(article, breadcrumb(article.section_id))
    if not local:
        raise RuntimeError("the scrape returned no articles: refusing to sync")
    log.info(
        "corpus: %d articles -> %d chunks (one chunk = one document in the store)",
        len(local),
        sum(len(specs) for specs in local.values()),
    )

    remote = store.list_documents()
    plan = plan_sync(local, remote)
    log.info(
        "plan: added=%d updated=%d skipped=%d removed=%d cleaned=%d",
        len(plan.added),
        len(plan.updated),
        plan.skipped,
        len(plan.removed),
        len(plan.cleaned),
    )

    problems: dict[str, str] = {}
    known = {doc.article_id for doc in remote if doc.article_id}
    if plan.removed and invalid_count:
        problems["guard"] = (
            f"{invalid_count} article(s) failed validation, so {len(plan.removed)} "
            "removal(s) were not applied"
        )
        plan.removed = []
    elif len(plan.removed) > MAX_REMOVED_SHARE * max(len(known), 1):
        problems["guard"] = (
            f"{len(plan.removed)} of {len(known)} articles would be removed "
            f"(> {MAX_REMOVED_SHARE:.0%}); removals were not applied"
        )
        plan.removed = []
    for message in problems.values():
        log.error(message)

    if dry_run:
        return Outcome(plan, None, dry_run=True)
    result = apply_plan(store, plan, workers=workers)
    result.failed.update(problems)
    return Outcome(plan, result, dry_run=False)
