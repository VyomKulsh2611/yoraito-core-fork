from yoraito_core.runlog import RunLog
from yoraito_core.trace import use_trace_id


def test_emit_redacts_and_digests(tmp_path):
    log = RunLog(tmp_path / "run.jsonl")
    with use_trace_id("a" * 32):
        log.emit("step", note="email ana@example.com", api_key="abcd1234")
        log.emit("error", message="failed")
    rows = log.entries()
    assert rows[0]["trace_id"] == "a" * 32
    assert "ana@example.com" not in rows[0]["note"]
    assert rows[0]["api_key"] == "[REDACTED]"
    assert log.digest()["events"] == 2
    assert log.digest()["errors"] == 1


def test_rotation(tmp_path):
    log = RunLog(tmp_path / "run.jsonl", max_bytes=1)
    log.emit("one")
    log.emit("two")
    assert (tmp_path / "run.jsonl.1").exists()
    assert log.entries()[-1]["kind"] == "two"


def test_no_redaction_option(tmp_path):
    log = RunLog(tmp_path / "run.jsonl", redact=False)
    log.emit("note", email="ana@example.com")
    assert log.entries()[0]["email"] == "ana@example.com"
