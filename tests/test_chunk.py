from pathlib import Path

import pytest

from kbsync.scrape.zendesk import Article
from kbsync.upload.chunk import (
    FENCE,
    MAX_WORDS,
    chunk_article,
    chunk_markdown,
    count_words,
    describe_images,
    group_sections,
    lost_words,
    section_label,
    split_blocks,
    split_oversize,
)

URL = "https://hc.test/hc/en-us/articles/1-t"


def para(n: int, tag: str = "w") -> str:
    return " ".join(f"{tag}{i}" for i in range(n))


def chunks_of(body: str, title: str = "T", breadcrumb: str = ""):
    return chunk_markdown(body, title=title, breadcrumb=breadcrumb, url=URL)


def assert_valid(chunks, body: str | None = None):
    assert [c.index for c in chunks] == list(range(len(chunks)))
    assert {c.total for c in chunks} == {len(chunks)}
    for c in chunks:
        assert c.words <= MAX_WORDS
        assert f"Article URL: {URL}" in c.text
        assert c.text.count(FENCE) % 2 == 0
    if body is not None:
        assert not lost_words(body, chunks)


# --- blocks and images ---


def test_split_blocks_keeps_a_code_fence_with_its_blank_lines_together():
    md = "one\n\n```\ncode\n\nmore\n```\n\ntwo\n"
    assert split_blocks(md) == ["one", "```\ncode\n\nmore\n```", "two"]


@pytest.mark.parametrize(
    ("block", "expected"),
    [
        ("![image](https://x.com/a.png)", ""),
        (
            "Click ![Save button](https://x.com/a.png) now",
            "Click [Image: Save button] now",
        ),
        ("[![shot](https://x.com/a.png)](https://x.com/big)", "[Image: shot]"),
        ("[![image](https://x.com/a.png)](https://x.com/big)", ""),
        ("See [docs](https://x.com)", "See [docs](https://x.com)"),
        ("![a \\[b\\]](https://x.com/a.png)", "[Image: a \\[b\\]]"),
    ],
)
def test_describe_images_keeps_the_alt_and_drops_the_url(block, expected):
    assert describe_images(block) == expected


# --- sections ---


@pytest.mark.parametrize(
    ("heading", "label"),
    [
        ("Troubleshooting", "Troubleshooting"),
        ("**1) Create** [slides](https://x.com)", "1) Create slides"),
        ("In this article, we'll show you how to mute a screen.", ""),
        (
            "one two three four five six seven eight nine ten eleven twelve",
            "one two three four five six seven eight nine ten\u2026",
        ),
        (" ".join(["word"] * 25), ""),
    ],
)
def test_section_label(heading, label):
    assert section_label(heading) == label


def test_h2_and_h3_start_sections_but_h4_does_not():
    blocks = ["## A", "text", "### B", "text", "#### C", "text", "## D", "text"]
    sections = group_sections(blocks)
    assert [s.label for s in sections] == ["A", "A \u203a B", "D"]
    assert sections[1].blocks == ["### B", "text", "#### C", "text"]


def test_an_intro_sentence_heading_does_not_become_a_label():
    sections = group_sections(
        ["### In this article, we show how.", "text", "## Setup", "x"]
    )
    assert [s.label for s in sections] == ["", "Setup"]


# --- splitting blocks that are too big ---


def test_a_code_block_is_split_into_balanced_fenced_pieces():
    lines = [f"line{i}" for i in range(200)]  # one word per line, so the fences matter
    block = "\n".join([FENCE, *lines, FENCE])
    pieces = split_oversize(block, 50)
    assert [count_words(p) for p in pieces] == [
        50,
        50,
        50,
        50,
        10,
    ]  # 4 x 48 lines + 8 lines, plus two fence lines each
    for piece in pieces:
        assert count_words(piece) <= 50
        assert piece.startswith(FENCE) and piece.endswith(FENCE)
    assert [ln for p in pieces for ln in p.splitlines()[1:-1]] == lines


def test_a_table_is_split_with_its_header_repeated():
    header = ["| a | b |", "| --- | --- |"]
    rows = [f"| r{i} | v{i} |" for i in range(30)]
    pieces = split_oversize("\n".join([*header, *rows]), 40)
    assert len(pieces) > 1
    for piece in pieces:
        assert piece.splitlines()[:2] == header
        assert count_words(piece) <= 40
    assert [ln for p in pieces for ln in p.splitlines()[2:]] == rows


def test_a_long_paragraph_is_split_on_sentences():
    sentences = [f"{para(30, f's{i}_')}." for i in range(6)]
    pieces = split_oversize(" ".join(sentences), 70)
    assert all(count_words(p) <= 70 for p in pieces)
    assert " ".join(pieces).split() == " ".join(sentences).split()
    assert all(p.rstrip().endswith(".") for p in pieces)  # no sentence was cut in half
    assert len(pieces) == 3  # short sentences are glued back together: two per piece


def test_a_line_with_no_punctuation_is_split_on_words():
    pieces = split_oversize(para(300), 100)
    assert [count_words(p) for p in pieces] == [100, 100, 100]


def test_a_long_quote_keeps_its_prefix_on_every_piece():
    pieces = split_oversize("> " + para(150), 60)
    assert len(pieces) > 1
    assert all(p.startswith("> ") for p in pieces)


# --- chunking a whole article ---


def test_a_short_article_is_one_chunk_with_a_full_header():
    chunks = chunks_of("Hello world.", title="How to", breadcrumb="Apps \u203a Video")
    assert len(chunks) == 1
    assert chunks[0].text == (
        f"# How to\nBreadcrumb: Apps \u203a Video\nArticle URL: {URL}\n\nHello world.\n"
    )


def test_the_section_label_goes_into_the_header():
    body = f"## Alpha\n\n{para(300, 'a')}\n\n## Beta\n\n{para(300, 'b')}"
    chunks = chunks_of(body)
    assert len(chunks) == 2
    assert chunks[0].text.startswith("# T \u203a Alpha\n")
    assert chunks[1].text.startswith("# T \u203a Beta\n")
    assert_valid(chunks, body)


def test_small_sections_are_merged_but_never_past_the_target():
    body = "\n\n".join(f"## S{i}\n\n{para(120, f's{i}_')}" for i in range(10))
    chunks = chunks_of(body)
    assert 4 <= len(chunks) <= 6  # two or three sections each
    assert_valid(chunks, body)


def test_a_section_that_fits_is_never_split():
    body = f"## Big\n\n{para(380)}"  # over the target, still under the hard limit
    chunks = chunks_of(body)
    assert len(chunks) == 1
    assert_valid(chunks, body)


def test_a_tiny_trailing_chunk_is_folded_into_the_previous_one():
    body = f"## A\n\n{para(338, 'a')}\n\n## B\n\n{para(25, 'b')}"
    chunks = chunks_of(body)
    assert len(chunks) == 1
    assert_valid(chunks, body)


def test_a_huge_code_block_becomes_several_valid_chunks():
    code = "\n".join(f"step{i} --flag value{i}" for i in range(500))
    body = f"## Script\n\nRun this:\n\n{FENCE}\n{code}\n{FENCE}\n\nDone."
    chunks = chunks_of(body)
    assert len(chunks) > 3
    assert_valid(chunks, body)


def test_a_huge_table_keeps_a_header_in_every_chunk():
    rows = "\n".join(f"| city{i} | country{i} |" for i in range(400))
    body = f"| City | Country |\n| --- | --- |\n{rows}"
    chunks = chunks_of(body)
    assert len(chunks) > 3
    assert all("| City | Country |" in c.text for c in chunks)
    assert_valid(chunks, body)


def test_an_article_without_text_still_yields_one_chunk():
    chunks = chunks_of("")
    assert len(chunks) == 1 and chunks[0].text.endswith(f"Article URL: {URL}\n")


def test_a_very_long_title_and_breadcrumb_still_fit():
    title = " ".join(["Title"] * 40)
    chunks = chunk_markdown(
        f"## Section\n\n{para(900)}",
        title=title,
        breadcrumb=" \u203a ".join(["Part"] * 10),
        url=URL,
    )
    assert_valid(chunks)


def test_images_cost_nothing_and_alt_text_is_kept():
    body = "Step one.\n\n![image](https://x.com/a.png)\n\n![Save button](https://x.com/b.png)"
    text = chunks_of(body)[0].text
    assert "https://x.com/a.png" not in text and "https://x.com/b.png" not in text
    assert "[Image: Save button]" in text


def test_chunking_is_deterministic():
    body = "\n\n".join(f"## S{i}\n\n{para(200, f's{i}_')}" for i in range(6))
    assert chunks_of(body) == chunks_of(body)


# --- real articles ---

FIXTURES = sorted((Path(__file__).parent / "fixtures").glob("*.json"))


@pytest.mark.parametrize("fixture", FIXTURES, ids=lambda p: p.stem)
def test_every_real_fixture_chunks_cleanly(fixture: Path):
    article = Article.model_validate_json(fixture.read_text(encoding="utf-8"))
    chunks = chunk_article(article, "Category \u203a Section")
    from kbsync.scrape.convert import html_to_markdown

    body = html_to_markdown(article.body, article.html_url)
    for c in chunks:
        assert c.words <= MAX_WORDS
        assert f"Article URL: {article.html_url}" in c.text
        assert c.text.count(FENCE) % 2 == 0
    assert not lost_words(body, chunks)
