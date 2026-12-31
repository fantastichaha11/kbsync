"""Run report: `last_run.json` and the run log, published to a branch of the repo.

The container is thrown away after every run and the VM's own log is private. So
after each run the job writes a small report and, if PUBLISH_REPO / PUBLISH_TOKEN
are set, commits `last_run.json` and `last_run.log` to a branch of the repo (the
GitHub Contents API, no git needed). Each run is one commit, so the branch history
is also the history of the runs. That branch is the "last run artefact".
"""

from __future__ import annotations

import base64
import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import httpx

log = logging.getLogger(__name__)

GITHUB_API = "https://api.github.com"
MAX_ERROR_CHARS = 300
MAX_LOG_LINES = 400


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


def _put_file(
    client: httpx.Client,
    headers: dict[str, str],
    repo: str,
    branch: str,
    path: str,
    text: str,
    message: str,
) -> str:
    """Create or update one file on `branch`. Returns the file's web URL."""
    url = f"{GITHUB_API}/repos/{repo}/contents/{path}"
    current = client.get(url, params={"ref": branch}, headers=headers)
    body: dict[str, str] = {
        "message": message,
        "branch": branch,
        "content": base64.b64encode(text.encode("utf-8")).decode("ascii"),
    }
    if current.status_code == 200:
        body["sha"] = current.json()["sha"]  # required to update an existing file
    elif current.status_code != 404:
        current.raise_for_status()
    response = client.put(url, json=body, headers=headers)
    response.raise_for_status()
    return str(response.json()["content"]["html_url"])


def publish_run(
    repo: str,
    token: str,
    branch: str,
    report: RunReport,
    log_lines: list[str],
    secrets: list[str],
    *,
    client: httpx.Client | None = None,
) -> str:
    """Commit last_run.json and last_run.log to `branch` of `repo` (owner/name)."""
    counts = " ".join(f"{k}={v}" for k, v in report.counts.items())
    message = f"run {report.finished_at}: {report.status} {counts}".strip()
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    owns = client is None
    client = client or httpx.Client(timeout=30)
    try:
        log_text = redact("\n".join(log_lines) + "\n", secrets)
        _put_file(client, headers, repo, branch, "last_run.log", log_text, message)
        return _put_file(
            client,
            headers,
            repo,
            branch,
            "last_run.json",
            redact(report.to_json(), secrets),
            message,
        )
    finally:
        if owns:
            client.close()
