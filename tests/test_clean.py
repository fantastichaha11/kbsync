import pytest

from kbsync.scrape.clean import clean_html

URL = "https://hc.test/hc/en-us/articles/1-example"


def clean(html: str) -> str:
    return str(clean_html(html, URL))


def text(html: str) -> str:
    return clean_html(html, URL).get_text()


def test_removes_noise():
    assert (
        clean("<p>a</p><hr><script>x</script><!-- c --><p>b</p>") == "<p>a</p><p>b</p>"
    )


def test_unknown_tag_becomes_visible_text():
    # Real case: Zendesk stores the placeholder "<your name>" as an element.
    assert text('<p>as <your name="name"></your></p>') == "as \\<your name\\>"


def test_unknown_tag_with_content_keeps_content():
    assert text("<p><foo>kept</foo></p>") == "\\<foo\\>kept\\</foo\\>"


def test_single_column_table_becomes_blockquote_in_order():
    html = (
        "<table><tr><td><p><strong>NOTE</strong></p></td></tr>"
        "<tr><td> Volume is off. </td></tr></table>"
    )
    out = clean(html)
    assert out.startswith("<blockquote>")
    assert "<table" not in out
    assert out.index("NOTE") < out.index("Volume is off.")
    assert "</p><p>" in out  # inline cell content must not run into the previous cell


def test_tag_like_text_is_escaped_but_code_is_left_alone():
    # Real case (article 4414355658899): embed code typed as plain text.
    assert text('<p>&lt;iframe src="x"&gt;</p>') == '\\<iframe src="x">'
    assert text("<p><code>&lt;b&gt;</code></p>") == "<b>"
    assert text("<pre>&lt;b&gt;</pre>") == "<b>"


def test_already_escaped_placeholder_is_not_escaped_twice():
    assert text('<p><your name="name"></your></p>') == "\\<your name\\>"


def test_multi_column_table_is_kept():
    assert "<table" in clean("<table><tr><td>a</td><td>b</td></tr></table>")


def test_demotes_h1():
    assert clean("<h1>A</h1>") == "<h2>A</h2>"


def test_unwraps_inline_wrappers_but_keeps_div():
    assert clean("<p>a <span>b</span> <font>c</font></p>") == "<p>a b c</p>"
    assert clean("<div>x</div>") == "<div>x</div>"


def test_figure_becomes_paragraph():
    soup = clean_html('<figure><img src="/a.png"></figure>', URL)
    assert soup.find("figure") is None
    assert soup.p.img["src"] == "https://hc.test/a.png"


def test_strips_presentational_attributes_but_keeps_href():
    assert clean('<p style="x" class="y" data-a="1">t</p>') == "<p>t</p>"
    assert (
        clean('<a href="https://x.com" class="c">t</a>')
        == '<a href="https://x.com">t</a>'
    )


def test_normalizes_nbsp_and_zero_width_characters():
    assert text("<p>a&nbsp;b\u200bc</p>") == "a bc"


def test_removes_empty_paragraphs_but_keeps_media_only_ones():
    assert clean("<p>&nbsp;</p><p>x</p><p><br/></p>") == "<p>x</p>"
    assert "<img" in clean('<p><img src="https://x.com/a.png"/></p>')


def test_merges_adjacent_emphasis():
    assert (
        clean("<p><strong>a</strong><strong>b</strong></p>")
        == "<p><strong>ab</strong></p>"
    )
    assert clean("<p><b>a</b> <b>b</b></p>") == "<p><strong>a b</strong></p>"


def test_does_not_merge_emphasis_separated_by_text():
    html = "<p><strong>a</strong> and <strong>b</strong></p>"
    assert clean(html) == html


def test_unwraps_nested_emphasis():
    # Real case (article 23566927217939): would otherwise become `****Thank You****`.
    html = "<p><strong><strong>Thank You</strong></strong> - ok</p>"
    assert clean(html) == "<p><strong>Thank You</strong> - ok</p>"


def test_unwraps_emphasis_that_only_wraps_an_image():
    html = '<p><strong><img src="https://x.com/a.png"/></strong></p>'
    assert clean(html) == '<p><img src="https://x.com/a.png"/></p>'


def test_removes_table_of_contents_lists_including_nested_items():
    toc = (
        '<ul><li><a href="#a">A</a></li>'
        '<li><a href="#b">B</a><ul><li><a href="#c">C</a></li></ul></li></ul>'
    )
    assert clean(f"{toc}<p>x</p>") == "<p>x</p>"


@pytest.mark.parametrize(
    "html",
    [
        '<ul><li><a href="#a">A</a> and more text</li><li><a href="#b">B</a></li></ul>',
        '<ul><li><a href="https://x.com">A</a></li><li><a href="#b">B</a></li></ul>',
        '<ul><li><a href="#a">Only one entry</a></li></ul>',
        "<ul><li>plain</li><li>items</li></ul>",
    ],
)
def test_keeps_lists_that_are_not_a_table_of_contents(html):
    assert "<li>" in clean(html)


SIGN_OFF = (
    "<p>OptiSigns is the leader in "
    '<a href="https://www.optisigns.com/">digital signage software</a>. If you have any '
    "additional questions, concerns or any feedback about OptiSigns, feel free to reach "
    'out to our support team at <a href="mailto:support@optisigns.com">'
    "support@optisigns.com</a>.</p>"
)


def test_removes_the_sign_off_that_follows_a_thats_all_heading():
    assert clean(f"<p>Real.</p><h3>That&rsquo;s all!</h3>{SIGN_OFF}") == "<p>Real.</p>"


def test_removes_the_contact_paragraph_when_there_is_no_heading():
    html = (
        "<p>Real.</p><p>If you have any additional questions or any feedback about "
        "OptiSigns, feel free to reach out to our support team at support@optisigns.com"
        "</p>"
    )
    assert clean(html) == "<p>Real.</p>"


def test_keeps_specific_closing_remarks_and_other_contact_text():
    kept = (
        "<h2>That's all! Congratulations!</h2><p>You added an app.</p>"
        "<p>If you still need help, contact support@optisigns.com.</p>"
    )
    assert clean(kept) == kept


@pytest.mark.parametrize(
    ("href", "expected"),
    [
        ("https://hc.test/a/2?ref=related", "https://hc.test/a/2"),
        ("https://hc.test/a/2?ref=related&x=1", "https://hc.test/a/2?x=1"),
        ("https://hc.test/a/2?ref=related#top", "https://hc.test/a/2#top"),
        ("https://x.com/a?utm=1&ref=other", "https://x.com/a?utm=1&ref=other"),
    ],
)
def test_strips_the_related_articles_tracking_marker(href, expected):
    assert clean_html(f'<p><a href="{href}">t</a></p>', URL).a["href"] == expected


def test_emphasis_inside_headings_is_dropped():
    assert clean("<h2><strong>1) Setup</strong></h2>") == "<h2>1) Setup</h2>"


def test_removes_links_without_text_or_media_but_keeps_image_links():
    assert clean('<p>a <a href="https://x.com"> </a>b</p>') == "<p>a b</p>"
    image_link = '<a href="https://x.com"><img src="https://x.com/a.png"/></a>'
    assert image_link in clean(f"<p>{image_link}</p>")


@pytest.mark.parametrize(
    ("href", "expected"),
    [
        ("#Steps", f"{URL}#Steps"),
        ("//cdn.test/x", "https://cdn.test/x"),
        ("support@optisigns.com", "mailto:support@optisigns.com"),
        ("bonus.ly", "https://bonus.ly"),
        ("/hc/en-us/articles/2-y", "https://hc.test/hc/en-us/articles/2-y"),
        ("https://a.com/x", "https://a.com/x"),
        ("mailto:a@b.com", "mailto:a@b.com"),
    ],
)
def test_normalizes_hrefs(href, expected):
    assert clean_html(f'<p><a href="{href}">t</a></p>', URL).a["href"] == expected


@pytest.mark.parametrize(
    "href", ["Dynamic%20DataSources%20with%20OptiSync", "javascript:alert(1)", ""]
)
def test_unwraps_links_that_are_not_urls(href):
    assert clean(f'<p><a href="{href}">t</a></p>') == "<p>t</p>"


def test_makes_protocol_relative_iframe_absolute():
    soup = clean_html('<iframe src="//www.youtube-nocookie.com/embed/x"></iframe>', URL)
    assert soup.iframe["src"] == "https://www.youtube-nocookie.com/embed/x"
