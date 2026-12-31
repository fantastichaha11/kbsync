import base64
import json
import logging

import httpx
import pytest
import respx

import main
from kbsync.job.report import (
    GITHUB_API,
    LogCapture,
    RunReport,
    publish_run,
    redact,
    shorten_errors,
    write_report,
)

SECRET = "not-a-real-key-0123456789"


def make_report(**kwargs) -> RunReport:
    base = {
        "status": "ok",
        "started_at": "2026-01-01T00:00:00+00:00",
        "finished_at": "2026-01-01T00:01:00+00:00",
        "duration_seconds": 60.0,
        "counts": {"added": 1, "updated": 0, "skipped": 403},
    }
    return RunReport(**{**base, **kwargs})


def test_redact_hides_secrets_but_not_short_or_empty_values():
    assert redact(f"key={SECRET}!", [SECRET]) == "key=***!"
    assert redact("abc", ["", "abc"]) == "abc"  # too short to be a secret: leave it


def test_report_json_is_valid_and_has_the_counts():
    data = json.loads(make_report().to_json())
    assert data["status"] == "ok" and data["counts"]["skipped"] == 403


def test_write_report_redacts_and_keeps_unix_newlines(tmp_path):
    path = tmp_path / "last_run.json"
    write_report(path, make_report(failures={"run": f"bad key {SECRET}"}), [SECRET])
    raw = path.read_bytes()
    assert SECRET.encode() not in raw and b"\r\n" not in raw


def test_errors_are_shortened():
    assert len(shorten_errors({"1": "x" * 1000})["1"]) == 300


def _run_main(monkeypatch, tmp_path, *, ok: bool):
    monkeypatch.setenv("API_KEY", SECRET)
    monkeypatch.setenv("REPORT_PATH", str(tmp_path / "last_run.json"))

    def fake_sync(settings, args, report):
        report.status = "ok" if ok else "failed"
        report.counts = {"added": 0}
        return ok

    monkeypatch.setattr(main, "_sync", fake_sync)
    return main.main([])


def test_main_writes_the_report(monkeypatch, tmp_path):
    assert _run_main(monkeypatch, tmp_path, ok=True) == 0
    report = json.loads((tmp_path / "last_run.json").read_text(encoding="utf-8"))
    assert report["status"] == "ok" and report["duration_seconds"] >= 0


def test_main_exit_code_is_1_when_the_sync_failed(monkeypatch, tmp_path):
    assert _run_main(monkeypatch, tmp_path, ok=False) == 1
    report = json.loads((tmp_path / "last_run.json").read_text(encoding="utf-8"))
    assert report["status"] == "failed"


def test_an_unexpected_error_is_reported_and_fails_the_run(monkeypatch, tmp_path):
    monkeypatch.setenv("API_KEY", SECRET)
    monkeypatch.setenv("REPORT_PATH", str(tmp_path / "last_run.json"))

    def boom(settings, args, report):
        raise RuntimeError(f"cannot reach the API with {SECRET}")

    monkeypatch.setattr(main, "_sync", boom)
    assert main.main([]) == 1
    raw = (tmp_path / "last_run.json").read_text(encoding="utf-8")
    assert "RuntimeError" in raw and SECRET not in raw


def test_dry_run_writes_no_report(monkeypatch, tmp_path):
    monkeypatch.setenv("API_KEY", SECRET)
    monkeypatch.setenv("REPORT_PATH", str(tmp_path / "last_run.json"))
    monkeypatch.setattr(main, "_sync", lambda *a: True)
    assert main.main(["--dry-run"]) == 0
    assert not (tmp_path / "last_run.json").exists()


REPO = "someone/kbsync"
FILE_URL = f"{GITHUB_API}/repos/{REPO}/contents"


def test_log_capture_keeps_the_last_lines_only():
    capture = LogCapture()
    capture.setFormatter(logging.Formatter("%(message)s"))
    for i in range(500):
        record = logging.LogRecord("x", logging.INFO, "f", 1, f"line {i}", None, None)
        capture.emit(record)
    assert len(capture.lines) == 400 and capture.lines[-1] == "line 499"


def _decoded(request: httpx.Request) -> dict:
    body = json.loads(request.content)
    body["text"] = base64.b64decode(body["content"]).decode("utf-8")
    return body


@respx.mock
def test_publish_creates_new_files_on_the_branch():
    for name in ("last_run.log", "last_run.json"):
        respx.get(f"{FILE_URL}/{name}").mock(return_value=httpx.Response(404))
    put_log = respx.put(f"{FILE_URL}/last_run.log").mock(
        return_value=httpx.Response(
            201, json={"content": {"html_url": "https://x/log"}}
        )
    )
    put_json = respx.put(f"{FILE_URL}/last_run.json").mock(
        return_value=httpx.Response(
            201, json={"content": {"html_url": "https://x/json"}}
        )
    )
    url = publish_run(REPO, "tok_123456", "job-logs", make_report(), ["a line"], [])
    assert url == "https://x/json"
    body = _decoded(put_json.calls.last.request)
    assert body["branch"] == "job-logs" and "sha" not in body
    assert body["message"].startswith("run 2026-01-01T00:01:00+00:00: ok added=1")
    assert json.loads(body["text"])["status"] == "ok"
    assert _decoded(put_log.calls.last.request)["text"] == "a line\n"
    assert put_json.calls.last.request.headers["authorization"] == "Bearer tok_123456"


@respx.mock
def test_publish_updates_existing_files_using_their_sha():
    for name in ("last_run.log", "last_run.json"):
        respx.get(f"{FILE_URL}/{name}").mock(
            return_value=httpx.Response(200, json={"sha": f"sha-of-{name}"})
        )
        respx.put(f"{FILE_URL}/{name}").mock(
            return_value=httpx.Response(200, json={"content": {"html_url": "u"}})
        )
    publish_run(REPO, "tok_123456", "job-logs", make_report(), [], [])
    sent = {
        c.request.url.path.rsplit("/", 1)[1]: _decoded(c.request)
        for c in respx.calls
        if c.request.method == "PUT"
    }
    assert sent["last_run.json"]["sha"] == "sha-of-last_run.json"
    assert sent["last_run.log"]["sha"] == "sha-of-last_run.log"


@respx.mock
def test_publish_hides_secrets_in_the_log_it_uploads():
    respx.get(url__regex=rf"{FILE_URL}/.*").mock(return_value=httpx.Response(404))
    put = respx.put(url__regex=rf"{FILE_URL}/.*").mock(
        return_value=httpx.Response(201, json={"content": {"html_url": "u"}})
    )
    publish_run(
        REPO, "tok_123456", "job-logs", make_report(), [f"key {SECRET}"], [SECRET]
    )
    assert all(SECRET not in _decoded(c.request)["text"] for c in put.calls)


@respx.mock
def test_publish_raises_on_permission_errors():
    respx.get(f"{FILE_URL}/last_run.log").mock(return_value=httpx.Response(403))
    with pytest.raises(httpx.HTTPStatusError):
        publish_run(REPO, "tok_123456", "job-logs", make_report(), [], [])


@respx.mock
def test_main_publishes_and_a_publish_failure_does_not_fail_the_job(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("PUBLISH_REPO", REPO)
    monkeypatch.setenv("PUBLISH_TOKEN", "tok_123456")
    route = respx.get(url__regex=rf"{FILE_URL}/.*").mock(
        return_value=httpx.Response(500)
    )
    assert _run_main(monkeypatch, tmp_path, ok=True) == 0
    assert route.called
