"""Convert the cached raw articles (data/raw) into Markdown files in articles/. Works offline.

Usage:  uv run python scripts/fetch_raw.py   # once, to fill data/raw
        uv run python scripts/build_articles.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from kbsync.config import Settings
from kbsync.scrape.render import article_filename, render_article
from kbsync.scrape.zendesk import Article

OUT_DIR = Path("articles")


def main() -> int:
    settings = Settings()
    raw_files = sorted(settings.raw_cache_dir.glob("*.json"))
    if not raw_files:
        print(
            f"No raw articles in {settings.raw_cache_dir}: run scripts/fetch_raw.py first."
        )
        return 1
    breadcrumbs = json.loads(
        (settings.raw_cache_dir.parent / "breadcrumbs.json").read_text(encoding="utf-8")
    )

    documents: dict[str, str] = {}
    for path in raw_files:
        article = Article.model_validate_json(path.read_text(encoding="utf-8"))
        name = article_filename(article)
        if name in documents:
            print(f"FAIL: two articles produce the file name {name}")
            return 1
        documents[name] = render_article(
            article, breadcrumbs.get(str(article.section_id), "")
        )

    # Replace the snapshot so deleted or renamed articles do not linger.
    OUT_DIR.mkdir(exist_ok=True)
    for old in OUT_DIR.glob("*.md"):
        old.unlink()
    for name, text in documents.items():
        # write_bytes, not write_text: on Windows write_text would turn "\n" into "\r\n".
        (OUT_DIR / name).write_bytes(text.encode("utf-8"))

    print(f"wrote {len(documents)} files to {OUT_DIR.resolve()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
