"""Turn a Help Center article into the final Markdown document stored in articles/."""

from __future__ import annotations

import json
import re
from pathlib import PurePosixPath
from urllib.parse import urlparse

from kbsync.scrape.convert import html_to_markdown
from kbsync.scrape.zendesk import Article

MAX_STEM_LENGTH = 120  # keeps full paths comfortably below the Windows limit
UNSAFE_FILENAME_CHARS = re.compile(r"[^A-Za-z0-9._-]+")


def article_filename(article: Article) -> str:
    """`<id>-<slug>.md`, taken from the article URL, which Zendesk already slugifies.

    The id prefix keeps names unique and stable even if two titles are identical.
    """
    stem = PurePosixPath(urlparse(article.html_url).path).name or str(article.id)
    stem = UNSAFE_FILENAME_CHARS.sub("-", stem).strip("-.") or str(article.id)
    if not stem.startswith(str(article.id)):
        stem = f"{article.id}-{stem}"
    return f"{stem[:MAX_STEM_LENGTH].rstrip('-.')}.md"


def _yaml_value(value: object) -> str:
    # A JSON value is also a valid YAML value, so no YAML library is needed.
    return json.dumps(value, ensure_ascii=False)


def render_article(article: Article, breadcrumb: str) -> str:
    front_matter = {
        "title": article.title,
        "article_id": article.id,
        "url": article.html_url,
        "section": breadcrumb,
        "labels": article.label_names,
        "updated_at": article.updated_at,
    }
    header = "\n".join(
        f"{key}: {_yaml_value(value)}" for key, value in front_matter.items()
    )
    title = " ".join(article.title.split())
    body = html_to_markdown(article.body, article.html_url)
    # "Article URL:" is repeated inside the text on purpose: the assistant is told to cite
    # these lines, and they must be part of the content the model actually retrieves.
    return (
        f"---\n{header}\n---\n\n# {title}\n\nArticle URL: {article.html_url}\n\n{body}"
    )
