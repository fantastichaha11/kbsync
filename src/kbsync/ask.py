"""Ask OptiBot a question: Gemini Interactions API + the File Search tool.

Usage:  uv run python -m kbsync.ask "How do I add a YouTube video?"

The answer comes from `interaction.output_text`. The sources come from the
`file_citation` annotations on the answer text (each carries the chunk's
`custom_metadata`, so we know the article URL without parsing the text).
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from typing import Any

from google import genai

from kbsync.config import Settings
from kbsync.prompts import SYSTEM_PROMPT


@dataclass(frozen=True)
class Source:
    title: str
    article_url: str
    chunk: str  # e.g. "2/5"


def file_search_tool(store_name: str, top_k: int | None = None) -> dict[str, Any]:
    tool: dict[str, Any] = {
        "type": "file_search",
        "file_search_store_names": [store_name],
    }
    if top_k is not None:
        tool["top_k"] = top_k
    return tool


def extract_sources(interaction: Any) -> list[Source]:
    """Unique cited chunks, in the order they were cited."""
    seen: set[tuple[str, str]] = set()
    sources: list[Source] = []
    for step in interaction.steps or []:
        if getattr(step, "type", None) != "model_output":
            continue
        for content in step.content or []:
            for note in getattr(content, "annotations", None) or []:
                if getattr(note, "type", None) != "file_citation":
                    continue
                meta = note.custom_metadata or {}
                url = str(meta.get("article_url", ""))
                chunk = f"{meta.get('chunk_index', '?')}/{meta.get('chunk_total', '?')}"
                if (url, chunk) in seen:
                    continue
                seen.add((url, chunk))
                sources.append(Source(note.file_name or "", url, chunk))
    return sources


def ask(client: genai.Client, settings: Settings, store_name: str, question: str):
    return client.interactions.create(
        model=settings.gemini_model,
        input=question,
        system_instruction=SYSTEM_PROMPT,
        tools=[file_search_tool(store_name)],
    )


MAX_CITED_ARTICLES = 3  # the system prompt allows up to 3 "Article URL:" lines


def format_answer(interaction: Any, *, debug: bool = False) -> str:
    """The model's answer, then the cited articles as "Article URL:" lines.

    Citations come from the retrieval metadata, so they are always real URLs from
    the store. Several cited chunks of one article collapse into one line.
    """
    lines = [interaction.output_text or "(no answer)", ""]
    sources = extract_sources(interaction)
    if debug:
        lines.append("Retrieved chunks:")
        lines += [f"- {s.title} (chunk {s.chunk}) {s.article_url}" for s in sources]
        lines.append("")
    urls = list(dict.fromkeys(s.article_url for s in sources if s.article_url))
    lines += [f"Article URL: {url}" for url in urls[:MAX_CITED_ARTICLES]]
    if not urls:
        lines.append("Article URL: none cited")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("question")
    parser.add_argument(
        "--store", help="File Search store name (default: look up by display name)"
    )
    parser.add_argument(
        "--debug", action="store_true", help="also list every retrieved chunk"
    )
    args = parser.parse_args(argv)

    settings = Settings()
    if not settings.api_key:
        print(
            "Set API_KEY (or GEMINI_API_KEY) in the environment or .env",
            file=sys.stderr,
        )
        return 2
    client = genai.Client(api_key=settings.api_key)

    from kbsync.store import (
        GeminiStore,
    )  # local import: keeps `ask` importable without a key

    store_name = (
        args.store or GeminiStore(client, settings.store_display_name).store_name
    )
    interaction = ask(client, settings, store_name, args.question)
    print(format_answer(interaction, debug=args.debug))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
