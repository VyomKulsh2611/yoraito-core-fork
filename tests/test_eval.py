import pytest

from yoraito_core.eval import Recorder, Replay, ReplayError, grade


def test_record_and_replay(tmp_path):
    recorder = Recorder(tmp_path / "calls.jsonl")
    recorder.record("llm", "step1", {"text": "hi"})
    recorder.record("tool", "add", 5)
    recorder.save()
    replay = Replay(tmp_path / "calls.jsonl")
    assert replay.next("llm", "step1") == {"text": "hi"}
    assert replay.next("tool", "add") == 5
    with pytest.raises(ReplayError):
        replay.next("tool", "missing")
    assert replay.next("tool", "missing", default=None) is None


def test_grade():
    assert grade({"a": 1, "b": 2}, {"a": 1, "b": 3}, ["a"]).ok
    result = grade({"a": 1, "b": 2}, {"a": 1, "b": 3}, ["a", "b"])
    assert not result.ok and result.mismatches
    assert grade([1, 2], [1, 2]).ok
    assert not grade([1], [2]).ok
