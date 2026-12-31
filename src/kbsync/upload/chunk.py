"""Split an article into chunks that are uploaded as separate documents.

Why we chunk ourselves instead of letting Gemini do it:
* every chunk carries the title, breadcrumb and `Article URL:` line, so a retrieved chunk can
  always be cited, wherever in the article it came from;
* one chunk is one document, so "how many chunks" is an exact number we can log.

Gemini accepts at most 512 tokens per chunk and counts them as whitespace-separated words
(measured, see the spike). Our hard limit is 400 words *including the header*, so Gemini never
splits a chunk again.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from kbsync.scrape.convert import html_to_markdown
from kbsync.scrape.zendesk import Article

MAX_WORDS = 400  # hard cap per chunk, header included
TARGET_WORDS = 350  # sections are merged up to this size, long ones are split to it
MIN_WORDS = 80  # a smaller trailing chunk is merged into the previous one if it fits
LABEL_WORDS = 10  # a section label is cut to this many words, so headers stay small
MAX_HEADING_WORDS = 20  # a longer heading is a sentence, not a label
FENCE = "```"

HEADING = re.compile(r"^(#{1,6}) +(.+?)\s*$")
_IMAGE = r"!\[((?:\\.|[^\]\\])*)\]\([^)\s]+(?: \"[^\"]*\")?\)"
PLAIN_IMAGE = re.compile(_IMAGE)
IMAGE_IN_LINK = re.compile(rf"\[({_IMAGE})\]\([^)\s]+(?: \"[^\"]*\")?\)")
LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
QUOTE_PREFIX = re.compile(r"^(?:>[ \t]?)+")
SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


@dataclass(frozen=True)
class Chunk:
    index: int  # 0-based
    total: int
    section: str  # label of the section the chunk starts in, may be empty
    text: str  # what is uploaded: header + body

    @property
    def words(self) -> int:
        return count_words(self.text)


def count_words(text: str) -> int:
    return len(text.split())  # the same rule Gemini uses


# --- blocks ---


def split_blocks(markdown: str) -> list[str]:
    """Paragraphs, lists, tables, quotes and whole code fences, in order."""
    blocks: list[str] = []
    current: list[str] = []
    in_fence = False
    for line in markdown.splitlines():
        if line.strip().startswith(FENCE):
            in_fence = not in_fence
        if not in_fence and not line.strip():
            if current:
                blocks.append("\n".join(current))
                current = []
        else:
            current.append(line)  # blank lines inside a code fence belong to the code
    if current:
        blocks.append("\n".join(current))
    return blocks


def describe_images(block: str) -> str:
    """Images carry no text the assistant can use. Keep a description, drop the URL.

    `![image](url)` (the generic alt the converter puts on images without one) disappears; a
    real alt text becomes `[Image: alt]`. An image wrapped in a link is treated the same way.
    """

    def replace(match: re.Match[str]) -> str:
        alt = match.group(1).strip()
        return "" if not alt or alt.lower() == "image" else f"[Image: {alt}]"

    def replace_linked(match: re.Match[str]) -> str:
        inner = PLAIN_IMAGE.match(match.group(1))
        return replace(inner) if inner else match.group(0)

    block = IMAGE_IN_LINK.sub(replace_linked, block)
    block = PLAIN_IMAGE.sub(replace, block)
    return re.sub(r"[ \t]+\n", "\n", block).strip()


def section_label(heading: str) -> str:
    """A short, plain label for a heading, or "" when the heading is really a sentence."""
    text = LINK.sub(r"\1", heading)
    words = re.sub(r"[*_`\\]", "", text).split()
    if len(words) > MAX_HEADING_WORDS or " ".join(words).endswith((".", ":")):
        return ""  # e.g. "In this article, we'll show you how to ..."
    label = " ".join(words[:LABEL_WORDS])
    return label + "\u2026" if len(words) > LABEL_WORDS else label


# --- splitting blocks that are too big for one chunk ---


def _group_lines(lines: list[str], limit: int) -> list[list[str]]:
    groups: list[list[str]] = []
    group: list[str] = []
    words = 0
    for line in lines:
        n = count_words(line)
        if group and words + n > limit:
            groups.append(group)
            group, words = [], 0
        group.append(line)
        words += n
    if group:
        groups.append(group)
    return groups


def _split_long_text(text: str, limit: int) -> list[str]:
    """Text with no usable line breaks: split on sentences, then on words as a last resort."""
    prefix = QUOTE_PREFIX.match(text)
    quote = prefix.group(0) if prefix else ""
    pieces: list[str] = []
    for sentence in SENTENCE_END.split(text[len(quote) :]):
        words = sentence.split()
        pieces += [" ".join(words[i : i + limit]) for i in range(0, len(words), limit)]
    glued: list[str] = []  # put short sentences back together up to the limit
    for piece in pieces:
        if glued and count_words(glued[-1]) + count_words(piece) <= limit:
            glued[-1] += " " + piece
        else:
            glued.append(piece)
    return [quote + g for g in glued]


def split_oversize(block: str, limit: int) -> list[str]:
    """Split one block into pieces of at most `limit` words, each still valid Markdown."""
    if count_words(block) <= limit:
        return [block]
    lines = block.splitlines()

    if lines[0].strip().startswith(FENCE):  # code: each piece is its own fenced block
        closed = len(lines) > 1 and lines[-1].strip() == FENCE
        code = lines[1:-1] if closed else lines[1:]
        budget = max(limit - 2, 1)  # the two fence lines count as words too
        return ["\n".join([lines[0], *g, FENCE]) for g in _group_lines(code, budget)]

    if len(lines) > 2 and all(line.lstrip().startswith("|") for line in lines):
        header, rows = (
            lines[:2],
            lines[2:],
        )  # every piece repeats the header and separator
        budget = max(limit - count_words("\n".join(header)), 1)
        return ["\n".join([*header, *g]) for g in _group_lines(rows, budget)]

    pieces: list[str] = []
    for group in _group_lines(lines, limit):
        text = "\n".join(group)
        pieces += _split_long_text(text, limit) if count_words(text) > limit else [text]
    return pieces


# --- sections and packing ---


@dataclass
class _Section:
    label: str
    blocks: list[str]

    @property
    def words(self) -> int:
        return sum(count_words(b) for b in self.blocks)


def group_sections(blocks: list[str]) -> list[_Section]:
    """Start a new section at every h2 or h3. Deeper headings stay inside their section."""
    sections = [_Section("", [])]
    parent = ""  # the current h2, used to label the h3s below it
    for block in blocks:
        match = HEADING.match(block) if "\n" not in block else None
        level = len(match.group(1)) if match else 0
        if match and level in (2, 3):
            text = section_label(match.group(2))
            if level == 2:
                parent = text
                label = text
            else:
                label = " › ".join(part for part in (parent, text) if part)
            sections.append(_Section(label, [block]))
        else:
            sections[-1].blocks.append(block)
    return [s for s in sections if s.blocks]


def make_header(title: str, section: str, breadcrumb: str, url: str) -> str:
    heading = f"# {title} › {section}" if section and section != title else f"# {title}"
    lines = [heading]
    if breadcrumb:
        lines.append(f"Breadcrumb: {breadcrumb}")
    lines.append(f"Article URL: {url}")
    return "\n".join(lines)


@dataclass
class _Unit:
    label: str
    text: str

    @property
    def words(self) -> int:
        return count_words(self.text)


def _split_section(section: _Section, budget: int) -> list[_Unit]:
    units: list[_Unit] = []
    current: list[str] = []
    words = 0
    for piece in (p for b in section.blocks for p in split_oversize(b, budget)):
        n = count_words(piece)
        if current and words + n > budget:
            units.append(_Unit(section.label, "\n\n".join(current)))
            current, words = [], 0
        current.append(piece)
        words += n
    if current:
        units.append(_Unit(section.label, "\n\n".join(current)))
    return units


def chunk_markdown(body: str, *, title: str, breadcrumb: str, url: str) -> list[Chunk]:
    blocks = [b for b in map(describe_images, split_blocks(body)) if b]
    sections = group_sections(blocks)

    def header_words(label: str) -> int:
        return count_words(make_header(title, label, breadcrumb, url))

    # Room for the body is what is left after the longest header any section can get.
    reserved = max((header_words(s.label) for s in sections), default=header_words(""))

    units: list[_Unit] = []
    for section in sections:
        if section.words <= MAX_WORDS - reserved:
            units.append(
                _Unit(section.label, "\n\n".join(section.blocks))
            )  # kept whole
        else:
            units += _split_section(section, TARGET_WORDS - reserved)

    def total_words(label: str, texts: list[str]) -> int:
        return header_words(label) + sum(count_words(t) for t in texts)

    packed: list[tuple[str, list[str]]] = []  # (label of the first unit, unit texts)
    for unit in units:
        if packed and total_words(*packed[-1]) + unit.words <= TARGET_WORDS:
            packed[-1][1].append(unit.text)
        else:
            packed.append((unit.label, [unit.text]))

    # Fold a tiny trailing chunk into the one before it, if that stays under the cap.
    if len(packed) > 1:
        texts = packed[-1][1]
        prev_label, prev_texts = packed[-2]
        small = sum(count_words(t) for t in texts) < MIN_WORDS
        if small and total_words(prev_label, prev_texts + texts) <= MAX_WORDS:
            packed[-2] = (prev_label, prev_texts + texts)
            packed.pop()

    if not packed:  # an article with no text still gets one findable chunk
        packed = [("", [])]
    return [
        Chunk(
            index=i,
            total=len(packed),
            section=label,
            text="\n\n".join([make_header(title, label, breadcrumb, url), *texts])
            + "\n",
        )
        for i, (label, texts) in enumerate(packed)
    ]


def lost_words(body: str, chunks: list[Chunk]) -> Counter[str]:
    """Words of the (image-described) body that no chunk contains. Empty means nothing lost.

    Chunks may contain *more* words than the body (repeated table headers, extra code fences),
    which is fine; they must never contain fewer.
    """
    expected = Counter(
        w for b in split_blocks(body) for w in describe_images(b).split()
    )
    found = Counter(w for c in chunks for w in c.text.split("\n\n", 1)[-1].split())
    return expected - found


def chunk_article(article: Article, breadcrumb: str) -> list[Chunk]:
    body = html_to_markdown(article.body, article.html_url)
    title = " ".join(article.title.split())
    return chunk_markdown(
        body, title=title, breadcrumb=breadcrumb, url=article.html_url
    )
