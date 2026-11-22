from yoraito_core.staleness import compare_sets, fingerprint, set_fingerprint


def items():
    return [
        {"id": "e1", "entry": {"debit": "100", "credit": "100"}, "signed": "2026-10-01"},
        {"id": "e2", "entry": {"debit": "50", "credit": "50"}, "signed": "2026-10-02"},
    ]


def test_no_change():
    current = items()
    hashes = {item["id"]: fingerprint(item) for item in current}
    result = compare_sets(["e1", "e2"], hashes, current)
    assert not result.stale and result.reason is None


def test_added_removed_changed():
    current = items()
    current[0]["signed"] = "2026-11-01"
    current.append({"id": "e3", "entry": {}, "signed": "2026-11-02"})
    hashes = {"e1": fingerprint(items()[0]), "e2": fingerprint(items()[1])}
    result = compare_sets(["e1", "e2"], hashes, current)
    assert result.stale
    assert result.changed == ["e1"]
    assert result.added == ["e3"]
    assert result.removed == []

    result = compare_sets(["e1", "e2", "e4"], {"e1": fingerprint(current[0])}, current)
    assert "e4" in result.removed


def test_unknown_content_is_not_stale():
    current = items()
    result = compare_sets(["e1", "e2"], None, current)
    assert not result.stale and result.content == "unknown"


def test_no_applied_set():
    result = compare_sets(None, None, items())
    assert not result.stale and result.content == "unknown"


def test_fingerprint_is_order_independent():
    a = set_fingerprint(items())
    b = set_fingerprint(list(reversed(items())))
    assert a[0] == b[0]
