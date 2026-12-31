"""Turn articles into the documents we store, and (later) decide what to upload."""

from __future__ import annotations

import hashlib
import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from kbsync.scrape.zendesk import Article
from kbsync.upload.chunk import chunk_article
from kbsync.upload.store import DocumentSpec, KnowledgeStore, RemoteDoc

log = logging.getLogger(__name__)

# Bump when clean/convert/chunk change in a way that alters the output, so every
# article is re-uploaded once.
PIPELINE_VERSION = "1"


def content_hash(texts: list[str]) -> str:
    digest = hashlib.sha256(PIPELINE_VERSION.encode())
    for text in texts:
        digest.update(b"\0")
        digest.update(text.encode("utf-8"))
    return digest.hexdigest()


def build_specs(article: Article, breadcrumb: str) -> list[DocumentSpec]:
    chunks = chunk_article(article, breadcrumb)
    digest = content_hash([chunk.text for chunk in chunks])
    return [
        DocumentSpec(
            display_name=f"{article.title} [{chunk.index + 1}/{chunk.total}]",
            text=chunk.text,
            metadata={
                "article_id": str(article.id),
                "article_url": article.html_url,
                "content_hash": digest,
                "chunk_index": chunk.index,
                "chunk_total": chunk.total,
                "pipeline_version": PIPELINE_VERSION,
            },
        )
        for chunk in chunks
    ]


# --- planning -------------------------------------------------------------------


@dataclass(frozen=True)
class ArticlePlan:
    """What to do for one article. Upload first, delete afterwards."""

    article_id: str
    upload: list[DocumentSpec]
    delete: list[str]  # names of remote documents to remove once the upload is done


@dataclass
class Plan:
    added: list[ArticlePlan] = field(default_factory=list)
    updated: list[ArticlePlan] = field(default_factory=list)
    removed: list[ArticlePlan] = field(
        default_factory=list
    )  # gone from the Help Center
    skipped: int = 0
    cleaned: list[ArticlePlan] = field(
        default_factory=list
    )  # up to date, but leftovers

    def work(self) -> list[ArticlePlan]:
        return [*self.added, *self.updated, *self.cleaned, *self.removed]


def _int(value: object) -> int:
    """Metadata written by someone else may be malformed: treat that as "no match"."""
    try:
        return int(value)  # type: ignore[call-overload]
    except (TypeError, ValueError):
        return -1


def _is_complete(docs: list[RemoteDoc], digest: str, total: int) -> bool:
    """True when `docs` hold every chunk of one article, once, at this hash."""
    indices = sorted(_int(d.metadata.get("chunk_index")) for d in docs)
    return indices == list(range(total)) and all(
        d.metadata.get("content_hash") == digest
        and _int(d.metadata.get("chunk_total")) == total
        for d in docs
    )


def plan_sync(local: dict[str, list[DocumentSpec]], remote: list[RemoteDoc]) -> Plan:
    """Compare the documents we want with the documents in the store. Pure function.

    An article is *skipped* only if the store holds exactly its current chunks. If a
    previous run died half way, the store may hold the new chunks plus the old ones:
    then nothing is uploaded and only the leftovers are deleted (*cleaned*).
    """
    by_article: dict[str, list[RemoteDoc]] = {}
    for doc in remote:
        if not doc.article_id:
            continue  # not ours (no article_id): never touch it
        by_article.setdefault(doc.article_id, []).append(doc)

    plan = Plan()
    for article_id, specs in local.items():
        docs = by_article.get(article_id, [])
        if not docs:
            plan.added.append(ArticlePlan(article_id, specs, []))
            continue
        digest = str(specs[0].metadata["content_hash"])
        current = [d for d in docs if d.metadata.get("content_hash") == digest]
        # A hash match is not enough: a duplicated chunk has the same hash.
        if _is_complete(current, digest, len(specs)):
            kept = {d.name for d in current}
            leftovers = [d.name for d in docs if d.name not in kept]
            if leftovers:
                plan.cleaned.append(ArticlePlan(article_id, [], leftovers))
            else:
                plan.skipped += 1
        else:
            plan.updated.append(ArticlePlan(article_id, specs, [d.name for d in docs]))

    for article_id, docs in by_article.items():
        if article_id not in local:
            plan.removed.append(ArticlePlan(article_id, [], [d.name for d in docs]))
    return plan


# --- applying -------------------------------------------------------------------


@dataclass
class Result:
    added: int = 0
    updated: int = 0
    skipped: int = 0
    removed: int = 0
    cleaned: int = 0
    uploaded_docs: int = 0
    deleted_docs: int = 0
    failed: dict[str, str] = field(default_factory=dict)  # article id -> error

    def summary(self) -> str:
        return (
            f"added={self.added} updated={self.updated} skipped={self.skipped} "
            f"removed={self.removed} cleaned={self.cleaned} failed={len(self.failed)} "
            f"(documents: +{self.uploaded_docs} -{self.deleted_docs})"
        )


def _apply_one(store: KnowledgeStore, item: ArticlePlan) -> tuple[int, int]:
    """Upload the new chunks, then delete the old ones. Returns (uploaded, deleted).

    If any upload fails, the chunks uploaded so far are removed again and the old
    documents stay, so the bot never loses an article because of a bad run.
    """
    uploaded: list[str] = []
    try:
        for spec in item.upload:
            uploaded.append(store.upload(spec))
    except Exception:
        for name in uploaded:
            try:
                store.delete(name)
            except Exception:  # noqa: BLE001 - best effort, the next run cleans up
                log.warning("could not roll back %s", name)
        raise
    for name in item.delete:
        store.delete(name)
    return len(uploaded), len(item.delete)


def apply_plan(store: KnowledgeStore, plan: Plan, workers: int = 4) -> Result:
    """Run the plan. Articles are independent: one failure does not stop the others."""
    result = Result(skipped=plan.skipped)
    groups = (
        (plan.added, "added"),
        (plan.updated, "updated"),
        (plan.cleaned, "cleaned"),
        (plan.removed, "removed"),
    )
    kind_of = {item.article_id: kind for items, kind in groups for item in items}

    def run(item: ArticlePlan) -> tuple[ArticlePlan, tuple[int, int] | Exception]:
        try:
            return item, _apply_one(store, item)
        except Exception as exc:  # noqa: BLE001 - reported per article
            return item, exc

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for item, outcome in pool.map(run, plan.work()):
            if isinstance(outcome, Exception):
                log.error("article %s failed: %s", item.article_id, outcome)
                result.failed[item.article_id] = str(outcome)
                continue
            result.uploaded_docs += outcome[0]
            result.deleted_docs += outcome[1]
            kind = kind_of[item.article_id]
            setattr(result, kind, getattr(result, kind) + 1)
    return result
