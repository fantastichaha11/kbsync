"""Run report: `last_run.json` plus the run's log, optionally published to a public Gist.

The job container is thrown away after every run, and DigitalOcean's job logs are
private. So the job writes a small report of what it did and, when GIST_ID and
GIST_TOKEN are set, updates a public Gist with it. That Gist is the "last run
artefact" linked from the README.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import httpx

log = logging.getLogger(__name__)

GIST_API = "https://api.github.com/gists"
MAX_LOG_LINES = 400
MAX_ERROR_CHARS = 300


class LogCapture(logging.Handler):
    """Keeps the formatted log lines of this run in memory, for the report."""

    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self.format(record))
        del self.lines[:-MAX_LOG_LINES]


@dataclass
class RunReport:
    status: str  # "ok" | "failed" | "dry_run"
    started_at: str
    finished_at: str
    duration_seconds: float
    scraped: int = 0
    invalid: int = 0
    counts: dict[str, int] = field(default_factory=dict)
    failures: dict[str, str] = field(default_factory=dict)
    pipeline_version: str = ""
    git_sha: str = ""

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2, ensure_ascii=False) + "\n"


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def redact(text: str, secrets: list[str]) -> str:
    """Never publish a secret, even if some library echoed it into an error."""
    for secret in secrets:
        if secret and len(secret) >= 8:
            text = text.replace(secret, "***")
    return text


def shorten_errors(errors: dict[str, str]) -> dict[str, str]:
    return {key: value[:MAX_ERROR_CHARS] for key, value in errors.items()}


def write_report(path: Path, report: RunReport, secrets: list[str]) -> None:
    # write_bytes: on Windows write_text would turn "\n" into "\r\n".
    path.write_bytes(redact(report.to_json(), secrets).encode("utf-8"))


def publish_gist(
    gist_id: str,
    token: str,
    report: RunReport,
    log_lines: list[str],
    secrets: list[str],
    *,
    client: httpx.Client | None = None,
) -> str:
    """Overwrite last_run.json and last_run.log in an existing Gist. Returns its URL."""
    body = {
        "files": {
            "last_run.json": {"content": redact(report.to_json(), secrets)},
            "last_run.log": {"content": redact("\n".join(log_lines) + "\n", secrets)},
        }
    }
    owns = client is None
    client = client or httpx.Client(timeout=30)
    try:
        response = client.patch(
            f"{GIST_API}/{gist_id}",
            json=body,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        response.raise_for_status()
        return str(response.json().get("html_url", ""))
    finally:
        if owns:
            client.close()
