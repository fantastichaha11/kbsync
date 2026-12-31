"""Upload the first N cached articles to the File Search store (a smoke test, not the sync).

Usage:  uv run python scripts/upload_sample.py --limit 5
        uv run python scripts/upload_sample.py --limit 5 --ids 15861880059283 360016375573

Calls the real Gemini API with your key. It creates the store if it does not exist
and uploads articles that are not in it yet (matched by article_id), then lists the
store and checks that every chunk arrived.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path

from google import genai

from kbsync.config import Settings
from kbsync.scrape.zendesk import Article
from kbsync.upload.store import GeminiStore
from kbsync.upload.sync import build_specs


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--ids", nargs="*", help="upload only these article ids")
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()

    settings = Settings()
    if not settings.api_key:
        print("Set API_KEY or GEMINI_API_KEY in .env")
        return 2
    raw_dir = settings.raw_cache_dir
    breadcrumbs = json.loads(
        (raw_dir.parent / "breadcrumbs.json").read_text(encoding="utf-8")
    )
    paths = sorted(raw_dir.glob("*.json"))
    if args.ids:
        paths = [p for p in paths if p.stem in set(args.ids)]
    articles = [
        Article.model_validate_json(Path(p).read_text(encoding="utf-8")) for p in paths
    ]
    articles = articles[: args.limit]

    store = GeminiStore(
        genai.Client(api_key=settings.api_key), settings.store_display_name, create=True
    )
    print("store:", store.store_name)
    existing = {doc.article_id for doc in store.list_documents()}

    specs = []
    for article in articles:
        if str(article.id) in existing:
            print(f"skip {article.id} (already in the store)")
            continue
        specs.extend(build_specs(article, breadcrumbs.get(str(article.section_id), "")))
    print(f"uploading {len(specs)} documents from {len(articles)} articles...")

    started = time.monotonic()
    results = store.upload_many(specs, workers=args.workers)
    elapsed = time.monotonic() - started
    failed = [(s, r) for s, r in results if isinstance(r, Exception)]
    print(
        f"done in {elapsed:.1f}s ({len(specs) / max(elapsed, 0.001):.2f} docs/s), failed={len(failed)}"
    )
    for spec, err in failed[:5]:
        print("  FAILED", spec.display_name, "->", err)

    remote = Counter(doc.article_id for doc in store.list_documents())
    wanted = Counter(str(s.metadata["article_id"]) for s in specs)
    missing = {
        k: (v, remote.get(k, 0)) for k, v in wanted.items() if remote.get(k, 0) < v
    }
    print(
        "store now has",
        sum(remote.values()),
        "documents;",
        "missing:",
        missing or "none",
    )
    return 1 if failed or missing else 0


if __name__ == "__main__":
    sys.exit(main())
