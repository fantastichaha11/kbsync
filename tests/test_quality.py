import pytest
from bs4 import BeautifulSoup

from kbsync.scrape.quality import (
    Counts,
    compare,
    count_html,
    count_markdown,
    evaluate,
    hygiene_issues,
)
from kbsync.scrape.zendesk import Article


def html_counts(html: str) -> Counts:
    return count_html(BeautifulSoup(html, "html.parser"))


# --- counting the Markdown ---


def test_markdown_counts_headings_tables_and_lists_inside_callouts_and_list_items():
    md = (
        "> ### Title\n\n- item\n\n"
        "   | a | b |\n   | --- | --- |\n   | 1 | 2 |\n\n"  # a table inside a list item
        "```\ncode\n```\n"
    )
    counts = count_markdown(md)
    assert (counts.headings, counts.tables, counts.code_blocks, counts.list_items) == (
        1,
        1,
        1,
        1,
    )


def test_markdown_counts_links_images_and_autolinks_together():
    counts = count_markdown(
        "[a](https://x.com) ![i](https://x.com/i.png) <https://y.com>"
    )
    assert counts.links == 3
    assert counts.images == 1


def test_markdown_ignores_headings_inside_code_blocks():
    assert count_markdown("```\n# not a heading\n```\n").headings == 0


# --- counting the HTML ---


def test_html_ignores_list_items_inside_tables_and_empty_wrappers():
    html = (
        "<ul><li>a</li><li><ul><li>b</li></ul></li></ul>"
        "<table><tr><td><ul><li>c</li></ul></td></tr></table>"
    )
    assert html_counts(html).list_items == 2  # "a" and "b"


def test_html_item_that_only_wraps_a_nested_list_with_an_image_is_not_counted():
    # The image belongs to the inner item, so the outer item has no line of its own.
    html = "<ul><li><ul><li><img src='https://x.com/i.png'/></li></ul></li></ul>"
    assert html_counts(html).list_items == 1


def test_html_item_with_its_own_image_is_counted():
    assert (
        html_counts("<ul><li><img src='https://x.com/i.png'/></li></ul>").list_items
        == 1
    )


def test_html_ignores_links_inside_code_and_counts_embeds_as_links():
    html = (
        '<p><a href="https://x.com">x</a> <code><a href="https://y.com">y</a></code></p>'
        '<iframe src="https://z.com"></iframe><img src="https://z.com/i.png"/>'
        '<video src="https://z.com/v"></video>'
    )
    assert html_counts(html).links == 4  # a, iframe, img, video


def test_html_does_not_count_empty_headings_or_code():
    assert html_counts("<h2> </h2><pre> </pre>") == Counts()


# --- comparing ---


def test_compare_flags_strict_metrics_on_any_difference():
    assert compare(Counts(headings=2), Counts(headings=1)) == {"headings": (2, 1)}
    assert compare(Counts(images=1), Counts(images=2)) == {"images": (1, 2)}


def test_compare_only_flags_list_items_when_some_are_missing():
    assert compare(Counts(list_items=2), Counts(list_items=3)) == {}  # hand-typed "1)"
    assert compare(Counts(list_items=3), Counts(list_items=2)) == {"list_items": (3, 2)}


# --- hygiene ---


def test_clean_markdown_has_no_hygiene_issues():
    md = '# T\n\nText with `code` and a [link](https://x.com "title").\n\n- a\n- b\n'
    assert not any(hygiene_issues(md).values())


@pytest.mark.parametrize(
    ("md", "issue"),
    [
        ("<div>x</div>", "html_tags"),
        ("a\n\n\n\nb", "blank_line_runs"),
        ("a **** b", "emphasis_runs"),
        ("x \ny", "trailing_spaces"),
        ("a\u00a0b", "odd_characters"),
        ("```\nx", "unbalanced_fences"),
        ("[](https://x.com)", "empty_links"),
        ("text\n---\n", "setext_or_rule_lines"),
        ("[a](https://x.com/a b)", "broken_link_destinations"),
    ],
)
def test_hygiene_detects_each_problem(md, issue):
    assert hygiene_issues(md)[issue] >= 1


def test_hygiene_ignores_tags_inside_code_and_escaped_placeholders():
    md = "```\n<div>x  \n\n\n\n</div>\n```\n\nUse `<b>` and \\<your name\\>.\n"
    assert not any(hygiene_issues(md).values())


def test_hygiene_does_not_invent_problems_around_code():
    # Code removed from the text must not glue its neighbours into blank-line runs,
    # trailing spaces or `****`.
    md = "**bold**\n\n```\nx\n```\n\n**more**\n\n**`x`** and `y`\n"
    assert not any(hygiene_issues(md).values())


# --- a whole article ---


def make_article(body: str) -> Article:
    return Article(
        id=1,
        title="T",
        body=body,
        html_url="https://hc.test/hc/en-us/articles/1-t",
        updated_at="2026-01-01T00:00:00Z",
        section_id=1,
    )


def test_a_well_formed_article_passes_every_check():
    body = (
        "<h2>Steps</h2><p>See <a href='https://x.com'>docs</a>.</p>"
        "<img src='https://x.com/i.png' alt='shot'/><pre>run()</pre>"
        "<table><tr><td>a</td><td>b</td></tr><tr><td>1</td><td>2</td></tr></table>"
        "<ul><li>one</li><li>two</li></ul>"
    )
    quality = evaluate(make_article(body))
    assert quality.mismatches == {}
    assert not quality.failed


def test_removed_share_reflects_cleaned_words_only():
    toc = '<ul><li><a href="#a">A</a></li><li><a href="#b">B</a></li></ul>'
    quality = evaluate(make_article(f"{toc}<p>one two three four</p>"))
    assert 0 < quality.removed_share < 1
    assert quality.words_clean == 4
