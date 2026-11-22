from yoraito_core.netguard import BlockedUrl, check_url, guard_url, is_blocked_ip, same_origin


def test_blocked_addresses():
    for value in ["127.0.0.1", "10.1.2.3", "192.168.1.1", "172.16.0.1", "169.254.169.254",
                  "0.0.0.0", "::1", "fe80::1", "fc00::1", "100.64.0.1"]:
        assert is_blocked_ip(value), value
    assert not is_blocked_ip("8.8.8.8")
    assert not is_blocked_ip("example.com")


def test_check_url_public_and_private():
    assert check_url("https://example.com/path").allowed
    assert not check_url("http://127.0.0.1:8080").allowed
    assert not check_url("http://localhost").allowed
    assert not check_url("http://169.254.169.254/latest/meta-data").allowed
    assert check_url("http://127.0.0.1:8080", allow_private=True).allowed


def test_scheme_and_credentials():
    assert not check_url("file:///etc/passwd").allowed
    assert not check_url("https://user:pass@example.com").allowed
    assert not check_url("").allowed


def test_guard_raises():
    assert guard_url("https://example.com").allowed
    try:
        guard_url("http://127.0.0.1")
    except BlockedUrl:
        pass
    else:
        raise AssertionError("expected BlockedUrl")


def test_same_origin():
    assert same_origin("https://example.com/a", "https://example.com:443/b")
    assert not same_origin("https://example.com", "http://example.com")
    assert not same_origin("https://a.example.com", "https://b.example.com")


def test_guarded_client_preflight():
    from yoraito_core.netguard import GuardedClient

    class Fake:
        def __init__(self):
            self.calls = []

        def request(self, method, url, **kwargs):
            self.calls.append((method, url))
            return {"ok": True}

    fake = Fake()
    client = GuardedClient(client=fake)
    assert client.get("https://example.com/data")["ok"] is True
    assert fake.calls == [("GET", "https://example.com/data")]
    try:
        client.get("http://127.0.0.1:8080")
    except BlockedUrl:
        pass
    else:
        raise AssertionError("expected BlockedUrl")
    assert len(fake.calls) == 1
