"""Ask OptiBot a question: Gemini Interactions API + the File Search tool.

Usage:  uv run python -m kbsync.upload.ask "How do I add a YouTube video?"   # one question
        uv run python -m kbsync.upload.ask                                    # ask many, one after another

In the second form, type a question and press Enter; an empty line is ignored and
`exit`, `quit`, Ctrl+D or Ctrl+C ends the session. Each question is answered on its
own (no chat memory), like a fresh question to the support bot.

The answer comes from `interaction.output_text`. The sources come from the
`file_citation` annotations on the answer text (each carries the chunk's
`custom_metadata`, so we know the article URL without parsing the text).
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from google import genai

from kbsync.config import Settings
from kbsync.upload.prompts import SYSTEM_PROMPT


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


EXIT_WORDS = {"exit", "quit", ":q"}


def chat_loop(
    answer: Callable[[str], str],
    read: Callable[[str], str] = input,
    write: Callable[[str], None] = print,
) -> int:
    """Read questions until the user quits. One failed question does not end the session."""
    write('Ask OptiBot a question. Type "exit" (or press Ctrl+D) to quit.')
    while True:
        try:
            question = read("\n> ").strip()
        except (EOFError, KeyboardInterrupt):
            write("")
            return 0
        if not question:
            continue
        if question.lower() in EXIT_WORDS:
            return 0
        try:
            write("\n" + answer(question))
        except Exception as exc:  # noqa: BLE001 - a network or quota error must not end the session
            write(f"Could not get an answer: {type(exc).__name__}: {exc}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "question", nargs="?", help="omit it to ask several questions in a row"
    )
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

    from kbsync.upload.store import (
        GeminiStore,
    )  # local import: keeps `ask` importable without a key

    # Looked up once, so a whole session costs one store lookup, not one per question.
    store_name = (
        args.store or GeminiStore(client, settings.store_display_name).store_name
    )

    def answer(question: str) -> str:
        interaction = ask(client, settings, store_name, question)
        return format_answer(interaction, debug=args.debug)

    if args.question:
        print(answer(args.question))
        return 0
    return chat_loop(answer)


if __name__ == "__main__":
    raise SystemExit(main())
