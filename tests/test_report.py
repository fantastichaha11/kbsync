import json

import main
from kbsync.report import (
    RunReport,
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
