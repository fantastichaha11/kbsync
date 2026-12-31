import pytest

from kbsync.scrape.convert import html_to_markdown, postprocess

URL = "https://hc.test/hc/en-us/articles/1-example"


def md(html: str) -> str:
    return html_to_markdown(html, URL)


def test_headings_use_atx_and_h1_is_demoted():
    assert md("<h1>A</h1><h3>B</h3><p>text</p>") == "## A\n\n### B\n\ntext\n"


def test_bullets_use_dash_at_every_depth():
    out = md("<ul><li>a<ul><li>b</li></ul></li><li>c</li></ul>")
    assert out == "- a\n  - b\n- c\n"


def test_numbered_list():
    assert md("<ol><li>one</li><li>two</li></ol>") == "1. one\n2. two\n"


def test_underscores_are_not_escaped():
    assert md("<p>open my_file_name.txt</p>") == "open my_file_name.txt\n"


def test_line_break_survives_whitespace_cleanup():
    assert md("<p>a<br>b</p>") == "a\\\nb\n"


def test_two_line_breaks_in_a_row_become_a_paragraph_break():
    assert md("<p>a<br><br>b</p>") == "a\n\nb\n"


def test_link_and_image_inside_link_keeps_both_urls():
    out = md(
        '<p><a href="https://x.com"><img src="https://x.com/i.png" alt="shot"></a></p>'
    )
    assert out == "[![shot](https://x.com/i.png)](https://x.com)\n"


@pytest.mark.parametrize(
    "alt", ["", "   ", "image_2024_05_18T02_55_53_353Z.png", "screenshot.PNG"]
)
def test_noise_alt_text_is_replaced(alt):
    assert md(f'<p><img src="https://x.com/a.png" alt="{alt}"></p>') == (
        "![image](https://x.com/a.png)\n"
    )


def test_meaningful_alt_is_kept_and_brackets_are_escaped():
    out = md('<p><img src="https://x.com/a.png" alt="Click [Save] now"></p>')
    assert out == "![Click \\[Save\\] now](https://x.com/a.png)\n"


def test_video_has_a_title_and_a_link():
    out = md('<p><video title="Turn off AI" src="https://x.com/v"></video></p>')
    assert out == "[Video: Turn off AI](https://x.com/v)\n"


def test_video_without_a_title_gets_a_default_label():
    assert (
        md('<video src="https://x.com/v"></video>')
        == "[Video: Video](https://x.com/v)\n"
    )


@pytest.mark.parametrize(
    ("src", "label"),
    [
        ("//www.youtube-nocookie.com/embed/abc", "YouTube video"),
        ("https://www.canva.com/design/xyz/view", "Canva design"),
        ("https://fast.wistia.com/embed/iframe/0toouqif4s", "Wistia video"),
        ("https://player.example.com/x", "Embedded content"),
    ],
)
def test_iframes_become_labelled_links(src, label):
    out = md(f'<iframe src="{src}"></iframe>')
    full_src = "https:" + src if src.startswith("//") else src
    assert out == f"[{label}]({full_src})\n"


def test_iframe_without_src_is_dropped():
    assert md("<p>a</p><iframe></iframe>") == "a\n"


def test_table_without_header_uses_first_row_as_header():
    html = "<table><tr><td>a</td><td>b</td></tr><tr><td>1</td><td>2</td></tr></table>"
    assert md(html) == "| a | b |\n| --- | --- |\n| 1 | 2 |\n"


def test_table_with_header_cells():
    html = "<table><tr><th>a</th><th>b</th></tr><tr><td>1</td><td>2</td></tr></table>"
    assert md(html) == "| a | b |\n| --- | --- |\n| 1 | 2 |\n"


def test_callout_table_becomes_blockquote():
    html = (
        "<table><tr><td><p><strong>NOTE</strong></p></td></tr>"
        "<tr><td>Volume is off.</td></tr></table>"
    )
    assert md(html) == "> **NOTE**\n>\n> Volume is off.\n"


def test_code_block_is_fenced_and_keeps_its_content():
    out = md("<pre>if x:\n    run()</pre>")
    assert out == "```\nif x:\n    run()\n```\n"


def test_placeholder_tag_survives_as_visible_text():
    out = md('<p>as <your name="name"></your></p>')
    assert out == "as \\<your name\\>\n"


# --- postprocess ---


def test_postprocess_trims_trailing_spaces_and_collapses_blank_lines():
    assert postprocess("a  \n\n\n\n\nb \n") == "a\n\nb\n"


def test_postprocess_leaves_code_blocks_untouched():
    code = "```\nx  \n\n\n\ny\n```"
    assert postprocess(f"a\n\n{code}\n\nb") == f"a\n\n{code}\n\nb\n"


def test_postprocess_swallows_the_space_before_collapsed_line_breaks():
    # Real case: "profile. <br><br>If" must not leave a trailing space behind.
    assert postprocess("profile. \\\n\\\nIf\n") == "profile.\n\nIf\n"


def test_postprocess_keeps_backslash_lines_inside_code():
    code = "```\nrun \\\n\\\nmore\n```"  # e.g. shell line continuations
    assert postprocess(f"a\n\n{code}\n") == f"a\n\n{code}\n"


def test_postprocess_is_idempotent():
    once = postprocess("a  \n\n\n\n```\nx  \n```\n\n\n\nb  ")
    assert postprocess(once) == once
