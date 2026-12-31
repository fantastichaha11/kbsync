import json

import pytest

from kbsync.scrape.render import article_filename, render_article
from kbsync.scrape.zendesk import Article

URL = "https://hc.test/hc/en-us/articles/123-how-to-add-a-video"


def make(**overrides) -> Article:
    fields = {
        "id": 123,
        "title": "How to add a video",
        "body": "<h2>Steps</h2><p>Click <strong>Save</strong>.</p>",
        "html_url": URL,
        "updated_at": "2026-01-01T00:00:00Z",
        "section_id": 1,
        "label_names": ["video", "apps"],
    }
    return Article(**{**fields, **overrides})


def split_front_matter(doc: str) -> tuple[dict, str]:
    assert doc.startswith("---\n")
    header, _, rest = doc[4:].partition("\n---\n")
    return {
        k: json.loads(v)
        for k, v in (line.split(": ", 1) for line in header.splitlines())
    }, rest


# --- file name ---


def test_filename_comes_from_the_url_slug():
    assert article_filename(make()) == "123-how-to-add-a-video.md"


def test_filename_gets_an_id_prefix_when_the_slug_has_none():
    assert article_filename(
        make(html_url="https://hc.test/hc/en-us/articles/intro")
    ) == ("123-intro.md")


def test_filename_falls_back_to_the_id():
    assert article_filename(make(html_url="https://hc.test/")) == "123.md"


def test_filename_replaces_unsafe_characters():
    name = article_filename(make(html_url="https://hc.test/a/123-what%3F-a b:c"))
    assert name == "123-what-3F-a-b-c.md"


def test_filename_is_length_limited_but_keeps_the_id():
    name = article_filename(make(html_url=f"https://hc.test/a/123-{'x' * 300}"))
    assert name.startswith("123-") and len(name) <= 123


# --- document ---


def test_front_matter_round_trips_awkward_values():
    title = 'Wi-Fi: "fast" & easy \u2014 100% (new)'
    meta, _ = split_front_matter(render_article(make(title=title), "Apps › Video"))
    assert meta == {
        "title": title,
        "article_id": 123,
        "url": URL,
        "section": "Apps › Video",
        "labels": ["video", "apps"],
        "updated_at": "2026-01-01T00:00:00Z",
    }


def test_body_starts_with_title_and_article_url_line():
    _, body = split_front_matter(render_article(make(), "Apps"))
    assert body.startswith(
        f"\n# How to add a video\n\nArticle URL: {URL}\n\n## Steps\n"
    )


def test_multiline_title_is_collapsed_in_the_heading():
    _, body = split_front_matter(render_article(make(title="A\n  B"), ""))
    assert "\n# A B\n" in body


def test_document_ends_with_a_single_newline_and_has_no_carriage_returns():
    doc = render_article(make(), "Apps")
    assert doc.endswith("\n") and not doc.endswith("\n\n")
    assert "\r" not in doc


@pytest.mark.parametrize("body", [None, "", "<p>&nbsp;</p>"])
def test_article_without_content_still_renders(body):
    doc = render_article(make(body=body), "Apps")
    assert f"Article URL: {URL}" in doc
    assert doc.endswith("\n")


def test_rendering_is_deterministic():
    assert render_article(make(), "Apps") == render_article(make(), "Apps")
