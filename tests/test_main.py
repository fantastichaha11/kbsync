import logging

import main


def _record(message: str) -> logging.LogRecord:
    return logging.LogRecord("x", logging.INFO, __file__, 1, message, None, None)


def test_request_log_lines_are_dropped_and_job_lines_are_kept():
    drop = main._DropRequestLogs()
    assert not drop.filter(_record('HTTP Request: GET https://a "HTTP/1.1 200 OK"'))
    assert drop.filter(_record("plan: added=0 updated=0 skipped=404"))


def test_missing_api_key_exits_with_code_2(monkeypatch):
    monkeypatch.setenv("API_KEY", "")
    assert main.main(["--dry-run"]) == 2
