"""Show which chunks File Search retrieves for a question, and how long they are.

Usage:  uv run python scripts/probe_retrieval.py "How do I add a YouTube video?"

Purpose: check that Gemini keeps our chunks whole. Each retrieved chunk should
start with "# <title>" and carry an "Article URL:" line; its word count should be
close to what scripts/chunk_stats.py reports (<= 400), never a small fragment.
Uses generate_content, because that response includes the retrieved chunk text.
"""

from __future__ import annotations

import sys

from google import genai
from google.genai import types

from kbsync.config import Settings
from kbsync.upload.store import GeminiStore


def main() -> int:
    question = sys.argv[1] if len(sys.argv) > 1 else "How do I add a YouTube video?"
    settings = Settings()
    client = genai.Client(api_key=settings.api_key)
    store = GeminiStore(client, settings.store_display_name)
    response = client.models.generate_content(
        model=settings.gemini_model,
        contents=question,
        config=types.GenerateContentConfig(
            tools=[
                types.Tool(
                    file_search=types.FileSearch(
                        file_search_store_names=[store.store_name]
                    )
                )
            ]
        ),
    )
    metadata = response.candidates[0].grounding_metadata
    chunks = (metadata.grounding_chunks if metadata else None) or []
    if not chunks:
        print("no retrieved chunks")
        return 1
    for i, chunk in enumerate(chunks, 1):
        ctx = chunk.retrieved_context
        text = ctx.text or ""
        words = len(text.split())
        starts_whole = text.lstrip().startswith("# ")
        has_url = "Article URL:" in text
        print(f"[{i}] {ctx.title}: {words} words, header={starts_whole}, url={has_url}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
