import pytest

from kbsync.job.job import run_job
from kbsync.scrape.zendesk import Article
from kbsync.upload.store import DocumentSpec, FakeStore, RemoteDoc
from kbsync.upload.sync import apply_plan, plan_sync


def make_article(article_id: int, words: int = 50, tag: str = "a") -> Article:
    # Paragraphs of 200 words each, so `words` controls how many chunks come out.
    paragraphs = "".join(
        f"<p>{tag}{article_id} " + "word " * 199 + "</p>"
        for _ in range(max(words // 200, 1))
    )
    return Article(
        id=article_id,
        title=f"Article {article_id}",
        body=paragraphs if words >= 200 else f"<p>{tag} " + "word " * words + "</p>",
        html_url=f"https://example.test/hc/en-us/articles/{article_id}",
        updated_at="2026-01-01T00:00:00Z",
        section_id=1,
    )


def sync(store, articles, **kwargs):
    return run_job(store, articles, lambda _id: "Cat › Sec", workers=2, **kwargs)


def article_ids(store) -> dict[str, int]:
    counts: dict[str, int] = {}
    for doc in store.list_documents():
        counts[doc.article_id] = counts.get(doc.article_id, 0) + 1
    return counts


def test_first_run_adds_everything_and_second_run_skips_everything():
    store = FakeStore()
    articles = [make_article(i) for i in range(1, 6)]
    first = sync(store, articles).result
    assert (first.added, first.updated, first.skipped) == (5, 0, 0)
    uploaded = len(store.docs)

    second = sync(store, articles).result
    assert (second.added, second.updated, second.skipped) == (0, 0, 5)
    assert second.uploaded_docs == 0 and second.deleted_docs == 0
    assert len(store.docs) == uploaded


def test_changed_article_is_replaced_and_the_rest_is_untouched():
    store = FakeStore()
    articles = [make_article(i) for i in range(1, 5)]
    sync(store, articles)
    before = {d.name for d in store.list_documents() if d.article_id != "2"}

    articles[1] = make_article(2, tag="edited")
    result = sync(store, articles).result
    assert (result.added, result.updated, result.skipped) == (0, 1, 3)
    after = {d.name for d in store.list_documents() if d.article_id != "2"}
    assert after == before
    assert article_ids(store)["2"] == 1
    assert "edited" in next(
        d.text for d in store.docs.values() if d.metadata["article_id"] == "2"
    )


def test_article_that_grows_from_one_chunk_to_several_is_updated_without_leftovers():
    store = FakeStore()
    sync(store, [make_article(1, words=50), make_article(2)])
    big = make_article(1, words=1000)
    result = sync(store, [big, make_article(2)]).result
    assert result.updated == 1
    docs = [d for d in store.docs.values() if d.metadata["article_id"] == "1"]
    total = docs[0].metadata["chunk_total"]
    assert total > 1 and len(docs) == total
    assert sorted(d.metadata["chunk_index"] for d in docs) == list(range(total))


def test_article_removed_from_the_help_center_is_removed_from_the_store():
    store = FakeStore()
    articles = [make_article(i) for i in range(1, 5)]
    sync(store, articles)
    result = sync(store, articles[:3]).result
    assert result.removed == 1 and result.skipped == 3
    assert "4" not in article_ids(store)


def test_dry_run_changes_nothing_and_reports_the_plan():
    store = FakeStore()
    articles = [make_article(i) for i in range(1, 4)]
    outcome = sync(store, articles, dry_run=True)
    assert outcome.result is None and len(outcome.plan.added) == 3
    assert store.docs == {}
    assert outcome.ok


def test_failed_upload_keeps_the_old_version_and_the_next_run_recovers():
    store = FakeStore()
    articles = [make_article(i) for i in range(1, 4)]
    sync(store, articles)
    old_docs = {n for n, d in store.docs.items() if d.metadata["article_id"] == "2"}

    articles[1] = make_article(2, words=1000, tag="new")  # several chunks
    new_last = f"Article 2 [{3}/{3}]"
    store.fail_on = {new_last, "Article 2 [2/2]", "Article 2 [4/4]", "Article 2 [5/5]"}
    outcome = sync(store, articles)
    assert not outcome.ok and "2" in outcome.result.failed
    # old version is intact, and the half-uploaded new chunks were rolled back
    assert {
        n for n, d in store.docs.items() if d.metadata["article_id"] == "2"
    } == old_docs

    store.fail_on = set()
    again = sync(store, articles).result
    assert again.updated == 1 and not again.failed
    assert sync(store, articles).result.skipped == 3


def test_leftover_old_chunks_next_to_a_complete_new_set_are_cleaned_not_reuploaded():
    store = FakeStore()
    article = make_article(1)
    sync(store, [article, make_article(2)])
    # simulate a run that died after uploading the new version but before deleting the old
    old = next(d for d in store.docs.values() if d.metadata["article_id"] == "1")
    stale = DocumentSpec("old", "old text", {**old.metadata, "content_hash": "stale"})
    store.upload(stale)

    outcome = sync(store, [article, make_article(2)])
    assert len(outcome.plan.cleaned) == 1 and not outcome.plan.updated
    assert outcome.result.uploaded_docs == 0 and outcome.result.deleted_docs == 1
    assert sync(store, [article, make_article(2)]).result.skipped == 2


def test_a_duplicated_chunk_is_detected_and_repaired():
    store = FakeStore()
    sync(store, [make_article(1), make_article(2)])
    original = next(d for d in store.docs.values() if d.metadata["article_id"] == "1")
    store.upload(original)  # same hash, same index, twice
    result = sync(store, [make_article(1), make_article(2)]).result
    assert result.updated == 1
    assert article_ids(store)["1"] == 1


def test_pipeline_version_bump_reuploads_everything(monkeypatch):
    store = FakeStore()
    articles = [make_article(i) for i in range(1, 4)]
    sync(store, articles)
    monkeypatch.setattr("kbsync.upload.sync.PIPELINE_VERSION", "2")
    result = sync(store, articles).result
    assert result.updated == 3 and not result.failed


def test_documents_without_article_id_are_never_touched():
    store = FakeStore()
    store.upload(DocumentSpec("manual", "hand written", {"note": "mine"}))
    # enough articles that the "too many removals" guard cannot be what saves it
    articles = [make_article(i) for i in range(1, 6)]
    first = sync(store, articles).result
    again = sync(store, articles).result
    assert first.removed == 0 and again.removed == 0 and again.skipped == 5
    assert any(d.display_name == "manual" for d in store.docs.values())


def test_removing_most_of_the_store_is_refused():
    store = FakeStore()
    articles = [make_article(i) for i in range(1, 5)]
    sync(store, articles)
    outcome = sync(store, articles[:1])  # 3 of 4 would go
    assert not outcome.ok and "guard" in outcome.result.failed
    assert len(article_ids(store)) == 4


def test_no_removals_while_some_articles_failed_validation():
    store = FakeStore()
    articles = [make_article(i) for i in range(1, 5)]
    sync(store, articles)
    outcome = sync(store, articles[:3], invalid_count=1)
    assert not outcome.ok and len(article_ids(store)) == 4


def test_an_empty_scrape_is_an_error_not_a_wipe():
    store = FakeStore()
    sync(store, [make_article(1)])
    with pytest.raises(RuntimeError):
        sync(store, [])
    assert len(article_ids(store)) == 1


def test_plan_sync_is_pure():
    spec = DocumentSpec(
        "t",
        "x",
        {"article_id": "1", "content_hash": "h", "chunk_index": 0, "chunk_total": 1},
    )
    remote = [RemoteDoc("d/1", spec.metadata)]
    first = plan_sync({"1": [spec]}, remote)
    assert first.skipped == 1 and not first.work()
    assert plan_sync({"1": [spec]}, remote).skipped == 1


def test_malformed_remote_metadata_means_update_not_crash():
    spec = DocumentSpec(
        "t",
        "x",
        {"article_id": "1", "content_hash": "h", "chunk_index": 0, "chunk_total": 1},
    )
    store = FakeStore()
    name = store.upload(
        DocumentSpec(
            "t", "x", {"article_id": "1", "content_hash": "h", "chunk_index": "oops"}
        )
    )
    plan = plan_sync({"1": [spec]}, store.list_documents())
    assert len(plan.updated) == 1
    result = apply_plan(store, plan)
    assert result.updated == 1
    assert name not in store.docs and len(store.docs) == 1


def test_the_run_logs_how_many_articles_and_chunks_it_has(caplog):
    caplog.set_level("INFO", logger="kbsync.job.job")
    store = FakeStore()
    sync(store, [make_article(1), make_article(2, words=1000)])
    line = next(
        r.getMessage() for r in caplog.records if r.getMessage().startswith("corpus:")
    )
    assert f"2 articles -> {len(store.docs)} chunks" in line
