"""HTML -> Markdown conversion. HTML is cleaned first (see clean.py)."""

from __future__ import annotations

import re
from typing import Any

from bs4 import BeautifulSoup, Tag
from markdownify import MarkdownConverter

from kbsync.scrape.clean import clean_html

# Defaults of markdownify that do NOT suit us: setext headings (`===`), cycling bullets,
# escaped underscores (`my\_file`), two-space line breaks (stripped by postprocess), and
# images inside links/lists being reduced to their alt text.
OPTIONS: dict[str, Any] = {
    "heading_style": "ATX",
    "bullets": "-",
    "escape_underscores": False,
    "newline_style": "BACKSLASH",
    "table_infer_header": True,
    "keep_inline_images_in": ["a", "li", "td", "th", "strong", "em", "blockquote"],
}
EMBED_LABELS = {
    "canva.com": "Canva design",
    "youtube": "YouTube video",
    "wistia": "Wistia video",
    "vimeo": "Vimeo video",
}
# An alt text that is just a file name ("image_2024_05_18T02_55_53.png") is noise.
FILENAME_ALT = re.compile(r"(\.(png|jpe?g|gif|webp|svg)$)|^image[_\d]", re.IGNORECASE)
FENCE = "```"


class Converter(MarkdownConverter):
    """markdownify has no handler for <iframe>, and its <video> output has empty link text."""

    def convert_iframe(self, el: Tag, text: str, parent_tags: set[str]) -> str:
        src = el.get("src", "")
        if not src:
            return ""
        label = next(
            (v for k, v in EMBED_LABELS.items() if k in src), "Embedded content"
        )
        title = (el.get("title") or "").strip()
        return (
            f"\n\n[{label}: {title}]({src})\n\n"
            if title
            else f"\n\n[{label}]({src})\n\n"
        )

    def convert_video(self, el: Tag, text: str, parent_tags: set[str]) -> str:
        src = el.get("src") or next(
            (s["src"] for s in el.find_all("source", src=True)), ""
        )
        if not src:
            return ""
        title = (el.get("title") or "").strip() or "Video"
        return f"\n\n[Video: {title}]({src})\n\n"

    def convert_img(self, el: Tag, text: str, parent_tags: set[str]) -> str:
        src = el.get("src", "")
        if not src:
            return ""
        alt = re.sub(r"\s+", " ", el.get("alt") or "").strip()
        if not alt or FILENAME_ALT.search(alt):
            alt = "image"
        alt = alt.replace("[", r"\[").replace(
            "]", r"\]"
        )  # brackets would end the alt early
        return f"![{alt}]({src})"


def postprocess(md: str) -> str:
    """Normalize whitespace outside code blocks; running it twice changes nothing."""
    parts = md.split(FENCE)  # even indexes are prose, odd indexes are code
    for i in range(0, len(parts), 2):
        # Only the final segment may end the document: elsewhere, trailing spaces before
        # a fence are the fence's own indentation (e.g. a code block inside a list).
        line_end = r"(?=\n|\Z)" if i == len(parts) - 1 else r"(?=\n)"
        # `<br><br>` gives two hard breaks in a row, which is just a paragraph break. This
        # must run first: it also swallows the space that sits before each backslash.
        text = re.sub(r"(?:[ \t]*\\\n){2,}", "\n\n", parts[i])
        text = re.sub(rf"[ \t]+{line_end}", "", text)  # trailing spaces
        parts[i] = re.sub(r"\n{3,}", "\n\n", text)
    return FENCE.join(parts).strip("\n") + "\n"


def soup_to_markdown(soup: BeautifulSoup) -> str:
    return postprocess(Converter(**OPTIONS).convert_soup(soup))


def html_to_markdown(html: str | None, article_url: str) -> str:
    return soup_to_markdown(clean_html(html, article_url))
