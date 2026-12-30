"""HTML cleaning applied before Markdown conversion.

Each rule is a small function that mutates the soup in place, so it can be tested in
isolation. The order in `clean_html` matters: see the comments there.
"""

from __future__ import annotations

import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

# Tags we know how to handle. Anything else (e.g. the literal "<your name>" placeholder
# that Zendesk saves as a real element) would silently lose its content in markdownify,
# so it is turned into visible text instead.
KNOWN_TAGS = frozenset(
    """a abbr address article aside b blockquote body br caption center cite code col
    colgroup dd del details div dl dt em figcaption figure font footer h1 h2 h3 h4 h5 h6
    header hr html i iframe img kbd li main mark nav ol p picture pre q s section small
    source span strike strong sub summary sup table tbody td tfoot th thead time tr u ul
    video""".split()  # noqa: SIM905 (a space-separated string is far easier to read)
)
BLOCK_TAGS = frozenset(
    "p ul ol pre blockquote table div figure h1 h2 h3 h4 h5 h6".split()  # noqa: SIM905
)
KEEP_ATTRS = frozenset({"href", "src", "alt", "title", "colspan"})
ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\ufeff"))

# A "<" that starts something tag-like and is not already escaped.
LITERAL_TAG_RE = re.compile(r"(?<!\\)<(?=[A-Za-z/!])")
SCHEME_RE = re.compile(r"^([a-zA-Z][a-zA-Z0-9+.-]*):")
DOMAIN_RE = re.compile(r"^(?:[\w-]+\.)+[a-zA-Z]{2,}(?:[/?#].*)?$")
UNSAFE_SCHEMES = frozenset({"javascript", "data", "vbscript"})


def clean_html(html: str | None, article_url: str) -> BeautifulSoup:
    soup = BeautifulSoup(html or "", "html.parser")
    _remove_noise(soup)
    _escape_unknown_tags(soup)  # before anything that drops or unwraps tags
    _flatten_single_column_tables(
        soup
    )  # needs tr/td, so before attributes are stripped
    _demote_h1(soup)
    _normalize_layout_tags(soup)
    _strip_attributes(soup)
    _normalize_links(soup, article_url)  # after stripping: only href/src remain
    _normalize_text(soup)
    _merge_adjacent_emphasis(
        soup
    )  # after spans are unwrapped, so they cannot separate tags
    _simplify_emphasis(soup)  # after b/i were renamed to strong/em
    _remove_empty_elements(soup)  # last: earlier steps may leave empty shells behind
    return soup


def _remove_noise(soup: BeautifulSoup) -> None:
    for tag in soup(["script", "style", "colgroup", "col", "hr"]):
        tag.decompose()
    for comment in soup.find_all(string=lambda s: isinstance(s, Comment)):
        comment.extract()


def _escape_unknown_tags(soup: BeautifulSoup) -> None:
    for tag in soup.find_all(True):
        if tag.name in KNOWN_TAGS:
            continue
        # Backslashes stop Markdown renderers from treating the text as a real HTML tag.
        opening = "\\<" + " ".join([tag.name, *tag.attrs]) + "\\>"
        if tag.contents:
            tag.insert_before(NavigableString(opening))
            tag.insert_after(NavigableString(f"\\</{tag.name}\\>"))
            tag.unwrap()
        else:
            tag.replace_with(NavigableString(opening))


def _own_rows(table: Tag) -> list[Tag]:
    """Rows that belong to this table, excluding rows of nested tables."""
    return [r for r in table.find_all("tr") if r.find_parent("table") is table]


def _own_cells(row: Tag) -> list[Tag]:
    return row.find_all(["td", "th"], recursive=False)


def _flatten_single_column_tables(soup: BeautifulSoup) -> None:
    """Tables with one column are callout boxes (e.g. a NOTE), not data: make them quotes."""
    # Reversed document order handles nested tables innermost-first.
    for table in reversed(soup.find_all("table")):
        rows = _own_rows(table)
        if not rows or any(len(_own_cells(r)) != 1 for r in rows):
            continue
        quote = soup.new_tag("blockquote")
        for row in rows:
            cell = _own_cells(row)[0]
            if any(isinstance(c, Tag) and c.name in BLOCK_TAGS for c in cell.children):
                target = quote
            else:
                # Loose inline content: wrap it, or consecutive cells would run together.
                target = soup.new_tag("p")
                quote.append(target)
            for child in list(cell.contents):
                target.append(child.extract())
        table.replace_with(quote)


def _demote_h1(soup: BeautifulSoup) -> None:
    # The article title is rendered as the single H1 later.
    for heading in soup.find_all("h1"):
        heading.name = "h2"


def _normalize_layout_tags(soup: BeautifulSoup) -> None:
    for tag in soup.find_all("figure"):
        tag.name = "p"
    for tag in soup.find_all(["article", "section"]):
        tag.name = "div"
    # `div` is kept on purpose: markdownify separates divs with blank lines.
    for tag in soup.find_all(["span", "font", "u"]):
        tag.unwrap()


def _strip_attributes(soup: BeautifulSoup) -> None:
    for tag in soup.find_all(True):
        tag.attrs = {k: v for k, v in tag.attrs.items() if k in KEEP_ATTRS}


def _fix_url(href: str, base: str) -> str | None:
    """Return an absolute URL, or None when `href` is not a usable link."""
    href = href.strip()
    if not href:
        return None
    scheme = SCHEME_RE.match(href)
    if scheme:
        return None if scheme.group(1).lower() in UNSAFE_SCHEMES else href
    if "@" in href and "/" not in href and " " not in href:
        return "mailto:" + href  # an email typed without its scheme
    if href.startswith(("#", "/", "./", "../")):
        return urljoin(base, href)  # in-page anchor, scheme-relative or relative path
    if DOMAIN_RE.match(href):
        return "https://" + href  # a bare domain such as "bonus.ly"
    return None  # e.g. a page title typed into the link field


def _normalize_links(soup: BeautifulSoup, article_url: str) -> None:
    for link in soup.find_all("a"):
        fixed = _fix_url(link.get("href") or "", article_url)
        if fixed is None:
            link.unwrap()  # keep the text, drop the broken link
        else:
            link["href"] = fixed
    for media in soup.find_all(["img", "iframe", "video"]):
        src = (media.get("src") or "").strip()
        if src:
            media["src"] = urljoin(article_url, src)


def _normalize_text(soup: BeautifulSoup) -> None:
    for node in soup.find_all(string=True):
        if isinstance(node, Comment):
            continue
        fixed = node.replace("\xa0", " ").translate(ZERO_WIDTH)
        if node.find_parent(["pre", "code"]) is None:
            # Text that merely *looks* like a tag (e.g. an embed-code example typed as
            # plain text) would be hidden or executed by a Markdown renderer.
            fixed = LITERAL_TAG_RE.sub(r"\\<", fixed)
        if fixed != node:
            node.replace_with(fixed)


def _merge_adjacent_emphasis(soup: BeautifulSoup) -> None:
    """`<b>a</b><b>b</b>` would become `**a****b**`, which breaks Markdown."""
    for tag in soup.find_all(["b", "i"]):
        tag.name = "strong" if tag.name == "b" else "em"
    for tag in soup.find_all(["strong", "em"]):
        if tag.decomposed:
            continue  # already absorbed by a previous tag
        while True:
            sibling = tag.next_sibling
            gap = []  # whitespace-only text between the two tags
            while isinstance(sibling, NavigableString) and not sibling.strip():
                gap.append(sibling)
                sibling = sibling.next_sibling
            if not (isinstance(sibling, Tag) and sibling.name == tag.name):
                break
            for text in gap:
                tag.append(text.extract())
            for child in list(sibling.contents):
                tag.append(child.extract())
            sibling.decompose()


def _simplify_emphasis(soup: BeautifulSoup) -> None:
    """Drop emphasis that would render as broken or pointless Markdown."""
    for tag in soup.find_all(["strong", "em"]):
        # `<strong><strong>x</strong></strong>` would become `****x****`.
        nested = tag.find_parent(tag.name) is not None
        # `<strong><img></strong>` would become `**![image](...)**`.
        only_image = not tag.get_text(strip=True) and tag.find("img") is not None
        if nested or only_image:
            tag.unwrap()


def _has_content(tag: Tag) -> bool:
    return (
        bool(tag.get_text(strip=True))
        or tag.find(["img", "iframe", "video"]) is not None
    )


def _remove_empty_elements(soup: BeautifulSoup) -> None:
    # Reversed so that a wrapper emptied by removing its children is removed too.
    # Includes `a`: a link with no text and no media renders as nothing useful.
    for tag in reversed(soup.find_all(["p", "strong", "em", "a", "blockquote", "div"])):
        if not _has_content(tag):
            tag.decompose()
