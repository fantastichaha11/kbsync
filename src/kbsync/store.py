"""The knowledge base behind the bot: a small interface and two implementations.

`GeminiStore` talks to a Gemini File Search store. `FakeStore` keeps everything in
memory, so the sync logic can be tested without a network or an API key.

One chunk = one document. All state lives in the document's `custom_metadata`
(article_id, content_hash, ...), so the store itself is the only source of truth.
"""

from __future__ import annotations

import io
import logging
import threading
import time
from collections.abc import Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Protocol

from google import genai
from google.genai import errors, types
from tenacity import (
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

log = logging.getLogger(__name__)

# Gemini accepts 0-512 and counts whitespace-separated words. Our chunks are at most
# 400 words (see chunk.py), so this value makes sure Gemini never splits them again.
MAX_TOKENS_PER_CHUNK = 512
POLL_SECONDS = 2.0

Metadata = Mapping[str, str | int]


@dataclass(frozen=True)
class DocumentSpec:
    """One chunk, ready to upload."""

    display_name: str
    text: str
    metadata: Metadata


@dataclass(frozen=True)
class RemoteDoc:
    """One document that is already in the store."""

    name: str
    metadata: Metadata

    @property
    def article_id(self) -> str:
        return str(self.metadata.get("article_id", ""))


class KnowledgeStore(Protocol):
    def list_documents(self) -> list[RemoteDoc]: ...

    def upload(self, spec: DocumentSpec) -> str:
        """Add a document and return its name."""
        ...

    def delete(self, name: str) -> None: ...


class FakeStore:
    """In-memory store with the same behaviour as GeminiStore, for tests."""

    def __init__(self) -> None:
        self.docs: dict[str, DocumentSpec] = {}
        self._counter = 0
        self._lock = threading.Lock()  # apply_plan uploads from several threads
        self.fail_on: set[str] = set()  # display names whose upload raises

    def list_documents(self) -> list[RemoteDoc]:
        return [RemoteDoc(name, spec.metadata) for name, spec in self.docs.items()]

    def upload(self, spec: DocumentSpec) -> str:
        if spec.display_name in self.fail_on:
            raise RuntimeError(f"upload failed: {spec.display_name}")
        with self._lock:
            self._counter += 1
            name = f"fake/documents/{self._counter}"
            self.docs[name] = spec
        return name

    def delete(self, name: str) -> None:
        del self.docs[name]


def to_custom_metadata(metadata: Metadata) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for key, value in metadata.items():
        if isinstance(value, int) and not isinstance(value, bool):
            items.append({"key": key, "numeric_value": value})
        else:
            items.append({"key": key, "string_value": str(value)})
    return items


def from_custom_metadata(
    items: Iterable[types.CustomMetadata] | None,
) -> dict[str, str | int]:
    result: dict[str, str | int] = {}
    for item in items or []:
        if item.numeric_value is not None:
            number = item.numeric_value
            result[item.key] = int(number) if float(number).is_integer() else number
        elif item.string_value is not None:
            result[item.key] = item.string_value
    return result


def _is_retryable(exc: BaseException) -> bool:
    return isinstance(exc, errors.APIError) and (exc.code == 429 or exc.code >= 500)


_retry = retry(
    retry=retry_if_exception(_is_retryable),
    wait=wait_exponential(multiplier=2, max=60),
    stop=stop_after_attempt(6),
    reraise=True,
)


class GeminiStore:
    def __init__(
        self, client: genai.Client, display_name: str, *, create: bool = False
    ) -> None:
        self.client = client
        self.display_name = display_name
        self.store_name = self._find() or (
            self._create() if create else self._missing()
        )

    def _missing(self) -> str:
        raise LookupError(
            f"No File Search store called {self.display_name!r}. "
            "Run the upload first (it creates the store)."
        )

    def _find(self) -> str | None:
        for store in self.client.file_search_stores.list():
            if store.display_name == self.display_name and store.name:
                return store.name
        return None

    def _create(self) -> str:
        store = self.client.file_search_stores.create(
            config={"display_name": self.display_name}
        )
        assert store.name
        log.info("created store %s", store.name)
        return store.name

    @_retry
    def list_documents(self) -> list[RemoteDoc]:
        pager = self.client.file_search_stores.documents.list(parent=self.store_name)
        return [
            RemoteDoc(doc.name or "", from_custom_metadata(doc.custom_metadata))
            for doc in pager
        ]

    @_retry
    def upload(self, spec: DocumentSpec) -> str:
        op = self.client.file_search_stores.upload_to_file_search_store(
            file_search_store_name=self.store_name,
            file=io.BytesIO(spec.text.encode("utf-8")),
            config={
                "mime_type": "text/markdown",
                "display_name": spec.display_name,
                "custom_metadata": to_custom_metadata(spec.metadata),
                "chunking_config": {
                    "white_space_config": {
                        "max_tokens_per_chunk": MAX_TOKENS_PER_CHUNK,
                        "max_overlap_tokens": 0,
                    }
                },
            },
        )
        while not op.done:
            time.sleep(POLL_SECONDS)
            op = self.client.operations.get(op)
        if op.error:
            raise RuntimeError(f"upload of {spec.display_name!r} failed: {op.error}")
        response = op.response
        return getattr(response, "document_name", None) or spec.display_name

    @_retry
    def delete(self, name: str) -> None:
        self.client.file_search_stores.documents.delete(
            name=name, config={"force": True}
        )

    def upload_many(
        self, specs: list[DocumentSpec], workers: int = 4
    ) -> list[tuple[DocumentSpec, str | Exception]]:
        """Upload in parallel; one failure does not stop the others."""

        def one(spec: DocumentSpec) -> tuple[DocumentSpec, str | Exception]:
            try:
                return spec, self.upload(spec)
            except Exception as exc:  # noqa: BLE001 - reported per document, not fatal
                return spec, exc

        with ThreadPoolExecutor(max_workers=workers) as pool:
            return list(pool.map(one, specs))
