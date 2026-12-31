"""Run report: `last_run.json`, a small machine-readable record of what a run did.

The container is thrown away after every run. The GitHub Actions workflow mounts a
folder, collects this file as a build artifact and shows it in the run summary.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

log = logging.getLogger(__name__)

MAX_ERROR_CHARS = 300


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
