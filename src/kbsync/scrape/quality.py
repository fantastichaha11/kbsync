"""Measure how faithfully an article survives HTML -> Markdown.

The cleaning step removes things on purpose (tables of contents, sign-offs, ...), so the
comparison is done in two layers instead of raw HTML against Markdown:

* fidelity: the *cleaned* HTML against the Markdown. These counts must match exactly, so any
  difference is a converter bug.
* removal: the raw HTML against the cleaned HTML. Reported as a share of words, for review.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from bs4 import BeautifulSoup, Tag

from kbsync.scrape.clean import clean_html
from kbsync.scrape.convert import FENCE, soup_to_markdown
from kbsync.scrape.zendesk import Article

HEADING_TAGS = ["h1", "h2", "h3", "h4", "h5", "h6"]
# The converter reproduces these exactly, so any difference is a bug. `list_items` is fuzzier
# and is reported as a warning (see `compare`).
STRICT_METRICS = ("headings", "images", "code_blocks", "links", "tables")
WARN_METRICS = ("list_items",)

# Headings, tables and list items can sit inside a callout (`> `) or a list item (indented).
LINE_START = r"^[ \t]*(?:>[ \t]*)*"
HEADING_LINE = re.compile(LINE_START + r"#{1,6} ", re.MULTILINE)
LIST_ITEM_LINE = re.compile(LINE_START + r"(?:[-+*]|\d+[.)])[ \t]+\S", re.MULTILINE)
TABLE_SEPARATOR = re.compile(LINE_START + r"\|(?: *:?-{3,}:? *\|)+ *$", re.MULTILINE)
CODE_MARKER = "\u00a7"
AUTOLINK = re.compile(r"<https?://[^>\s]+>")
INLINE_CODE = re.compile(r"`[^`\n]*`")
LINK_DESTINATION = re.compile(r"\]\(([^)\n]*)\)")
INTERNAL_ARTICLE = re.compile(
    r"https://support\.optisigns\.com/hc/[A-Za-z-]+/articles/(\d+)"
)
HTML_TAG = re.compile(
    r"(?<!\\)</?(?:p|div|span|strong|em|b|i|ul|ol|li|table|thead|tbody|tr|td|th|br|img|a|"
    r"h[1-6]|iframe|video|figure|font|u|hr)\b[^>]*>"
)


@dataclass(frozen=True)
class Counts:
    headings: int = 0
    images: int = 0
    code_blocks: int = 0
    links: int = 0  # every `](`: links, images, and the link form of iframes and videos
    tables: int = 0
    list_items: int = 0


@dataclass
class ArticleQuality:
    article_id: int
    title: str
    html: Counts
    markdown: Counts
    hygiene: dict[str, int]
    words_raw: int
    words_clean: int
    words_markdown: int
    internal_links: set[int] = field(default_factory=set)

    @property
    def mismatches(self) -> dict[str, tuple[int, int]]:
        return compare(self.html, self.markdown)

    @property
    def failed(self) -> bool:
        return bool(set(self.mismatches) & set(STRICT_METRICS)) or any(
            self.hygiene.values()
        )

    @property
    def removed_share(self) -> float:
        return 1 - self.words_clean / self.words_raw if self.words_raw else 0.0


def _inside_code(tag: Tag) -> bool:
    return tag.find_parent(["pre", "code"]) is not None


def _is_visible_list_item(li: Tag) -> bool:
    """Whether the Markdown can show this `<li>` as a list line of its own.

    Not the case for items inside a table (a GFM cell cannot hold a list, so the text is
    kept inline) or for empty items that only wrap a nested list.
    """
    if li.find_parent("table") is not None:
        return False
    own_text = "".join(
        s for s in li.find_all(string=True) if s.find_parent(["ul", "ol"]) is li.parent
    )
    own_media = any(
        el.find_parent(["ul", "ol"]) is li.parent
        for el in li.find_all(["img", "iframe", "video", "pre"])
    )
    return bool(own_text.strip()) or own_media


def count_html(soup: BeautifulSoup) -> Counts:
    """What the Markdown is expected to contain, counted on the cleaned HTML."""
    headings = sum(
        1
        for h in soup.find_all(HEADING_TAGS)
        if h.get_text(strip=True) or h.find("img") is not None
    )
    images = sum(1 for img in soup.find_all("img") if img.get("src"))
    code_blocks = sum(1 for pre in soup.find_all("pre") if pre.get_text().strip())
    embeds = sum(1 for el in soup.find_all(["iframe", "img"]) if el.get("src"))
    embeds += sum(
        1 for v in soup.find_all("video") if v.get("src") or v.find("source", src=True)
    )
    anchors = sum(1 for a in soup.find_all("a", href=True) if not _inside_code(a))
    return Counts(
        headings=headings,
        images=images,
        code_blocks=code_blocks,
        links=anchors + embeds,
        tables=len(soup.find_all("table")),
        list_items=sum(1 for li in soup.find_all("li") if _is_visible_list_item(li)),
    )


def split_code(markdown: str) -> tuple[str, int]:
    """Return the text outside fenced code blocks and the number of code blocks."""
    parts = markdown.split(FENCE)
    # A marker, not "": joining with nothing would glue the text before and after a code
    # block together and invent blank-line runs, trailing spaces and `****` that are not there.
    return CODE_MARKER.join(parts[::2]), len(parts) // 2


def count_markdown(markdown: str) -> Counts:
    prose, code_blocks = split_code(markdown)
    return Counts(
        headings=len(HEADING_LINE.findall(prose)),
        images=prose.count("!["),
        code_blocks=code_blocks,
        links=prose.count("](") + len(AUTOLINK.findall(prose)),
        tables=len(TABLE_SEPARATOR.findall(prose)),
        list_items=len(LIST_ITEM_LINE.findall(prose)),
    )


def compare(html: Counts, markdown: Counts) -> dict[str, tuple[int, int]]:
    """Metrics whose counts differ, as {name: (html, markdown)}."""
    differences = {
        name: (getattr(html, name), getattr(markdown, name))
        for name in STRICT_METRICS
        if getattr(html, name) != getattr(markdown, name)
    }
    # Authors often type "1) Step" by hand, which only ever adds list-looking lines, so more
    # list items in the Markdown is expected. Fewer would mean something was lost.
    if markdown.list_items < html.list_items:
        differences["list_items"] = (html.list_items, markdown.list_items)
    return differences


def hygiene_issues(markdown: str) -> dict[str, int]:
    """Things that must never appear in the output. Every value should be 0."""
    prose, _ = split_code(markdown)
    # Code may legitimately contain tags. Replace it with a marker rather than deleting it,
    # or `**`x`**` would turn into a bogus `****`.
    prose = INLINE_CODE.sub(CODE_MARKER, prose)
    broken_destinations = 0
    for match in LINK_DESTINATION.finditer(prose):
        destination = re.sub(
            r'\s+"[^"]*"$', "", match.group(1)
        )  # an optional title is fine
        broken_destinations += " " in destination or "(" in destination
    return {
        "html_tags": len(HTML_TAG.findall(prose)),
        "empty_links": len(re.findall(r"(?<!!)\[\]\(", prose)),
        "emphasis_runs": len(re.findall(r"\*{4,}", prose)),
        "odd_characters": len(re.findall("[\xa0\u200b\u200c\u200d\ufeff]", markdown)),
        "blank_line_runs": len(re.findall(r"\n{3,}", prose)),
        "trailing_spaces": len(re.findall(r"[ \t]+\n", prose)),
        "unbalanced_fences": markdown.count(FENCE) % 2,
        "setext_or_rule_lines": len(
            re.findall(r"^(?:={3,}|-{3,})[ \t]*$", prose, re.MULTILINE)
        ),
        "broken_link_destinations": broken_destinations,
    }


def evaluate(article: Article) -> ArticleQuality:
    raw = BeautifulSoup(article.body or "", "html.parser")
    soup = clean_html(article.body, article.html_url)
    html_counts = count_html(soup)
    words_clean = len(soup.get_text(" ").split())
    markdown = soup_to_markdown(soup)
    prose, _ = split_code(markdown)
    return ArticleQuality(
        article_id=article.id,
        title=article.title,
        html=html_counts,
        markdown=count_markdown(markdown),
        hygiene=hygiene_issues(markdown),
        words_raw=len(raw.get_text(" ").split()),
        words_clean=words_clean,
        words_markdown=len(markdown.split()),
        internal_links={int(i) for i in INTERNAL_ARTICLE.findall(prose)},
    )
