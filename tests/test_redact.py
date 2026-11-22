from yoraito_core.redact import RedactionPolicy, redact_headers, redact_payload, redact_text


def test_token_shapes():
    assert "sk-proj-" not in redact_text("key sk-proj-abcdefghijklmnopqrstuvwx")
    assert "[REDACTED:TOKEN]" in redact_text("Authorization: Bearer abcdefghijklmnopqrstuvwxyz")
    assert "AKIA" not in redact_text("AKIAIOSFODNN7EXAMPLE")
    assert "ghp_" not in redact_text("ghp_abcdefghijklmnopqrstuvwxyz0123456789")
    assert "eyJ" not in redact_text("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijklmnopqrstuvwxyz")


def test_secret_assignment():
    out = redact_text("password=hunter2 api_key=abcd1234 token: zzzzzzzz")
    assert "hunter2" not in out and "abcd1234" not in out and "zzzzzzzz" not in out
    assert "password=" in out


def test_email_and_ssn():
    out = redact_text("email ana@example.com ssn 123-45-6789")
    assert "ana@example.com" not in out
    assert "123-45-6789" not in out


def test_card_luhn_only():
    assert "4111 1111 1111 1111" not in redact_text("card 4111 1111 1111 1111")
    assert "1234 5678 9012 3456" in redact_text("not a card 1234 5678 9012 3456")


def test_finance_numbers_survive():
    text = "Total 1234.56 on 2026-10-31, invoice 998877, account 1000"
    assert redact_text(text) == text


def test_payload_and_keys():
    payload = {"email": "ana@example.com", "api_key": "abcd1234", "rows": [{"note": "call ana@example.com"}]}
    out = redact_payload(payload)
    assert out["api_key"] == "[REDACTED]"
    assert "ana@example.com" not in out["email"]
    assert "ana@example.com" not in out["rows"][0]["note"]


def test_keeps_amounts_and_headers():
    headers = {"Authorization": "Bearer abcdefghijklmnopqrstuvwxyz", "X-Request-Id": "abc"}
    out = redact_headers(headers)
    assert out["Authorization"] == "[REDACTED]"
    assert out["X-Request-Id"] == "abc"


def test_phone_opt_in():
    text = "call +1 (415) 555-0132"
    assert "555-0132" in redact_text(text)
    assert "555-0132" not in redact_text(text, RedactionPolicy(redact_phone=True))
