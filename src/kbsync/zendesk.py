"""Client for reading the Zendesk Help Center API: pagination, retries, and breadcrumb building."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from types import TracebackType
from typing import Self

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from tenacity import (
    Retrying,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential_jitter,
)

log = logging.getLogger(__name__)

PER_PAGE = 100
MAX_ATTEMPTS = 5
TIMEOUT_SECONDS = 30.0
HEADERS = {
    "Accept": "application/json",  # Without this header, some servers may return 415
    "User-Agent": "kbsync/0.1 (help-center sync)",
}


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Article(_Model):
    id: int
    title: str
    body: str | None = None
    html_url: str
    updated_at: str
    section_id: int
    label_names: list[str] = Field(default_factory=list)
    draft: bool = False


class Section(_Model):
    id: int
    name: str
    category_id: int | None = None


class Category(_Model):
    id: int
    name: str


def _is_retryable(exc: BaseException) -> bool:
    """Retry only transient errors: network issues, 429, and 5xx. Raise other 4xx immediately."""
    if isinstance(exc, httpx.TransportError):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        return code == 429 or code >= 500
    return False


class ZendeskClient:
    def __init__(
        self,
        base_url: str,
        *,
        client: httpx.Client | None = None,
        retry_wait: float = 1.0,
        max_attempts: int = MAX_ATTEMPTS,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._owns_client = client is None
        self._client = client or httpx.Client(
            timeout=TIMEOUT_SECONDS, follow_redirects=True
        )
        self._retry_wait = retry_wait
        self._max_attempts = max_attempts
        self._sections: dict[int, Section] | None = None
        self._categories: dict[int, Category] | None = None
        # Articles skipped because they failed validation. Callers (e.g. the fetch
        # gate) read this, otherwise malformed articles would vanish silently.
        self.invalid_count = 0

    # --- lifecycle ---
    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    # --- HTTP ---
    def _get(self, url: str, params: dict[str, int] | None = None) -> dict:
        # Set jitter = retry_wait so that retry_wait=0 (in tests) truly does not sleep.
        retrying = Retrying(
            stop=stop_after_attempt(self._max_attempts),
            wait=wait_exponential_jitter(
                initial=self._retry_wait, max=30, jitter=self._retry_wait
            ),
            retry=retry_if_exception(_is_retryable),
            reraise=True,
        )
        for attempt in retrying:
            with attempt:
                resp = self._client.get(url, params=params, headers=HEADERS)
                resp.raise_for_status()
                return resp.json()
        raise AssertionError(
            "unreachable"
        )  # reraise=True guarantees the loop returns or raises

    def _paginate(self, path: str, key: str) -> Iterator[dict]:
        """Follow `next_page` (absolute URL). Lazy: only fetches the next page when needed."""
        url: str | None = f"{self._base}/{path}"
        params: dict[str, int] | None = {"per_page": PER_PAGE}
        while url:
            page = self._get(url, params)
            yield from page[key]
            url, params = (
                page.get("next_page"),
                None,
            )  # next_page already includes query params

    # --- public API ---
    def articles(self, limit: int | None = None) -> Iterator[Article]:
        """Yield published articles. Stops as soon as `limit` is reached without fetching more pages."""
        yielded = 0
        for raw in self._paginate("articles", "articles"):
            try:
                article = Article.model_validate(raw)
            except ValidationError as exc:
                # A single malformed article must not break the entire job.
                self.invalid_count += 1
                log.warning("skip article id=%s: %s", raw.get("id"), exc.errors()[0])
                continue
            if article.draft:
                continue
            yield article
            yielded += 1
            if limit is not None and yielded >= limit:
                return

    def breadcrumb(self, section_id: int) -> str:
        """Return 'Category › Section'. Returns an empty string if not found, never raises."""
        self._load_taxonomy()
        assert self._sections is not None and self._categories is not None
        section = self._sections.get(section_id)
        if section is None:
            return ""
        category = self._categories.get(section.category_id or -1)
        # "›" and not ">": a leading ">" would turn the line into a Markdown blockquote.
        return " › ".join(
            p for p in (category.name if category else "", section.name) if p
        )

    def _load_taxonomy(self) -> None:
        if self._sections is not None:
            return
        self._categories = {
            c.id: c
            for c in (
                Category.model_validate(r)
                for r in self._paginate("categories", "categories")
            )
        }
        self._sections = {
            s.id: s
            for s in (
                Section.model_validate(r)
                for r in self._paginate("sections", "sections")
            )
        }
