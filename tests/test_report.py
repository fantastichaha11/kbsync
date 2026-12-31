import json
import logging

import httpx
import pytest
import respx

import main
from kbsync.report import (
    GIST_API,
    LogCapture,
    RunReport,
    publish_gist,
    redact,
    shorten_errors,
    write_report,
)

SECRET = "AIzaSyFAKEKEY1234567890"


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


def test_log_capture_keeps_the_last_lines_only():
    capture = LogCapture()
    capture.setFormatter(logging.Formatter("%(message)s"))
    for i in range(500):
        capture.emit(
            logging.LogRecord("x", logging.INFO, "f", 1, f"line {i}", None, None)
        )
    assert len(capture.lines) == 400 and capture.lines[-1] == "line 499"


@respx.mock
def test_publish_gist_patches_both_files_with_auth_and_redaction():
    route = respx.patch(f"{GIST_API}/abc123").mock(
        return_value=httpx.Response(
            200, json={"html_url": "https://gist.github.com/u/abc123"}
        )
    )
    url = publish_gist(
        "abc123", "ghp_token", make_report(), [f"log {SECRET}"], [SECRET]
    )
    assert url == "https://gist.github.com/u/abc123"
    request = route.calls.last.request
    assert request.headers["authorization"] == "Bearer ghp_token"
    files = json.loads(request.content)["files"]
    assert set(files) == {"last_run.json", "last_run.log"}
    assert SECRET not in files["last_run.log"]["content"]


@respx.mock
def test_publish_gist_raises_on_http_error():
    respx.patch(f"{GIST_API}/abc123").mock(return_value=httpx.Response(404))
    with pytest.raises(httpx.HTTPStatusError):
        publish_gist("abc123", "t", make_report(), [], [])


def _run_main(monkeypatch, tmp_path, *, ok: bool, gist: bool):
    monkeypatch.setenv("API_KEY", SECRET)
    monkeypatch.setenv("REPORT_PATH", str(tmp_path / "last_run.json"))
    monkeypatch.setenv("GIST_ID", "abc123" if gist else "")
    monkeypatch.setenv("GIST_TOKEN", "ghp_token_value" if gist else "")

    def fake_sync(settings, args, report):
        report.status = "ok" if ok else "failed"
        report.counts = {"added": 0}
        return ok

    monkeypatch.setattr(main, "_sync", fake_sync)
    return main.main([])


@respx.mock
def test_main_writes_report_and_publishes_gist(monkeypatch, tmp_path):
    route = respx.patch(f"{GIST_API}/abc123").mock(
        return_value=httpx.Response(200, json={"html_url": "u"})
    )
    assert _run_main(monkeypatch, tmp_path, ok=True, gist=True) == 0
    assert route.called
    assert (
        json.loads((tmp_path / "last_run.json").read_text(encoding="utf-8"))["status"]
        == "ok"
    )


@respx.mock
def test_main_exit_code_is_1_when_the_sync_failed(monkeypatch, tmp_path):
    assert _run_main(monkeypatch, tmp_path, ok=False, gist=False) == 1
    assert (tmp_path / "last_run.json").exists()


@respx.mock
def test_gist_failure_does_not_fail_the_job(monkeypatch, tmp_path):
    respx.patch(f"{GIST_API}/abc123").mock(return_value=httpx.Response(500))
    assert _run_main(monkeypatch, tmp_path, ok=True, gist=True) == 0


def test_dry_run_writes_no_report(monkeypatch, tmp_path):
    monkeypatch.setenv("API_KEY", SECRET)
    monkeypatch.setenv("REPORT_PATH", str(tmp_path / "last_run.json"))
    monkeypatch.setattr(main, "_sync", lambda *a: True)
    assert main.main(["--dry-run"]) == 0
    assert not (tmp_path / "last_run.json").exists()
