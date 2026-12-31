from types import SimpleNamespace

from google.genai import types

from kbsync.ask import extract_sources, file_search_tool, format_answer
from kbsync.prompts import SYSTEM_PROMPT
from kbsync.store import (
    DocumentSpec,
    FakeStore,
    from_custom_metadata,
    to_custom_metadata,
)
from kbsync.sync import PIPELINE_VERSION, build_specs, content_hash
from kbsync.zendesk import Article


def make_article(body: str = "<p>Hello world.</p>") -> Article:
    return Article(
        id=42,
        title="How to add a video",
        body=body,
        html_url="https://example.test/hc/en-us/articles/42-how-to-add-a-video",
        updated_at="2026-01-01T00:00:00Z",
        section_id=1,
    )


def test_metadata_round_trip_keeps_numbers_and_strings():
    metadata = {"article_id": "42", "chunk_index": 2, "content_hash": "abc"}
    items = [types.CustomMetadata(**item) for item in to_custom_metadata(metadata)]
    assert from_custom_metadata(items) == metadata
    assert isinstance(from_custom_metadata(items)["chunk_index"], int)


def test_numeric_metadata_uses_numeric_value():
    assert {"key": "chunk_index", "numeric_value": 0} in to_custom_metadata(
        {"chunk_index": 0}
    )


def test_build_specs_one_document_per_chunk_with_state_in_metadata():
    specs = build_specs(make_article(), "Category › Section")
    assert len(specs) >= 1
    first = specs[0]
    assert first.display_name == f"How to add a video [1/{len(specs)}]"
    assert first.metadata["article_id"] == "42"
    assert first.metadata["article_url"].endswith("42-how-to-add-a-video")
    assert first.metadata["pipeline_version"] == PIPELINE_VERSION
    assert "Article URL: https://example.test" in first.text
    # all chunks of an article share one hash
    assert len({spec.metadata["content_hash"] for spec in specs}) == 1


def test_hash_changes_with_content_and_with_pipeline_version(monkeypatch):
    assert content_hash(["a", "b"]) == content_hash(["a", "b"])
    assert content_hash(["a", "b"]) != content_hash(["a", "c"])
    assert content_hash(["ab"]) != content_hash(["a", "b"])  # boundaries count
    before = content_hash(["a"])
    monkeypatch.setattr("kbsync.sync.PIPELINE_VERSION", "2")
    assert content_hash(["a"]) != before


def test_fake_store_upload_list_delete():
    store = FakeStore()
    spec = DocumentSpec("t [1/1]", "text", {"article_id": "7"})
    name = store.upload(spec)
    assert [d.article_id for d in store.list_documents()] == ["7"]
    store.delete(name)
    assert store.list_documents() == []


def test_system_prompt_is_verbatim():
    lines = SYSTEM_PROMPT.splitlines()
    assert lines[0] == "You are OptiBot, the customer-support bot for OptiSigns.com."
    assert lines[1:] == [
        "• Tone: helpful, factual, concise.",
        "• Only answer using the uploaded docs.",
        "• Max 5 bullet points; else link to the doc.",
        '• Cite up to 3 "Article URL:" lines per reply.',
    ]


def test_file_search_tool_shape():
    assert file_search_tool("fileSearchStores/x") == {
        "type": "file_search",
        "file_search_store_names": ["fileSearchStores/x"],
    }
    assert file_search_tool("s", top_k=3)["top_k"] == 3


def _citation(url: str, index: int, total: int = 3, name: str = "T"):
    return SimpleNamespace(
        type="file_citation",
        file_name=name,
        custom_metadata={
            "article_url": url,
            "chunk_index": index,
            "chunk_total": total,
        },
    )


def _interaction(annotations, text="answer"):
    content = SimpleNamespace(type="text", text=text, annotations=annotations)
    step = SimpleNamespace(type="model_output", content=[content])
    call = SimpleNamespace(type="file_search_call", content=None)
    return SimpleNamespace(output_text=text, steps=[call, step])


def test_extract_sources_dedupes_and_keeps_order():
    interaction = _interaction(
        [
            _citation("https://a", 0),
            _citation("https://b", 1),
            _citation("https://a", 0),
        ]
    )
    sources = extract_sources(interaction)
    assert [(s.article_url, s.chunk) for s in sources] == [
        ("https://a", "0/3"),
        ("https://b", "1/3"),
    ]


def test_extract_sources_ignores_other_annotations_and_empty_steps():
    other = SimpleNamespace(type="url_citation", custom_metadata=None, file_name=None)
    assert extract_sources(_interaction([other])) == []
    assert extract_sources(SimpleNamespace(steps=None, output_text="x")) == []


def test_format_answer_cites_each_article_once_as_article_url_lines():
    interaction = _interaction(
        [
            _citation("https://a", 0),
            _citation("https://a", 1),
            _citation("https://b", 0),
        ],
        text="Do this.",
    )
    text = format_answer(interaction)
    assert text.startswith("Do this.")
    assert text.splitlines()[-2:] == [
        "Article URL: https://a",
        "Article URL: https://b",
    ]
    assert "Retrieved chunks" not in text


def test_format_answer_caps_at_three_articles():
    interaction = _interaction([_citation(f"https://x{i}", 0) for i in range(5)])
    lines = [
        ln
        for ln in format_answer(interaction).splitlines()
        if ln.startswith("Article URL")
    ]
    assert lines == [f"Article URL: https://x{i}" for i in range(3)]


def test_format_answer_without_citations_and_debug_listing():
    assert "Article URL: none cited" in format_answer(_interaction([]))
    debug = format_answer(_interaction([_citation("https://a", 0)]), debug=True)
    assert "- T (chunk 0/3) https://a" in debug
