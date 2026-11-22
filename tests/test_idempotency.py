import pytest

from yoraito_core.idempotency import IdempotencyStore


def test_run_once_and_replay(tmp_path):
    now = [100.0]
    store = IdempotencyStore(str(tmp_path / "i.db"), clock=lambda: now[0])
    calls = []
    value = store.run("post-1", lambda: calls.append(1) or {"entry": 42})
    assert value == {"entry": 42}
    assert store.run("post-1", lambda: calls.append(1) or {"entry": 99}) == {"entry": 42}
    assert calls == [1]
    assert store.has("post-1")
    assert store.get("post-1") == {"entry": 42}


def test_ttl_and_failure(tmp_path):
    now = [100.0]
    store = IdempotencyStore(str(tmp_path / "i.db"), clock=lambda: now[0])
    store.put("k", 1)
    assert store.run("k", lambda: 2, ttl=5) == 1
    now[0] += 6
    assert store.run("k", lambda: 2, ttl=5) == 2
    with pytest.raises(ValueError):
        store.run("bad", lambda: (_ for _ in ()).throw(ValueError("boom")))
    assert not store.has("bad")
    with pytest.raises(KeyError):
        store.get("missing")
