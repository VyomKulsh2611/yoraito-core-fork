import json

import pytest

from yoraito_core.crypto import CryptoKeyError, EnvelopeCipher, EnvKeyProvider, StaticKeyProvider


def cipher():
    return EnvelopeCipher(StaticKeyProvider({"k1": b"a" * 32, "k2": b"b" * 32}, default="k1"))


def test_round_trip():
    encrypted = cipher().encrypt_text("bank balance 100.00", key_id="k2")
    assert encrypted["kid"] == "k2"
    assert "bank balance" not in json.dumps(encrypted)
    assert cipher().decrypt_text(encrypted) == "bank balance 100.00"


def test_tamper_and_wrong_key():
    encrypted = cipher().encrypt(b"hello")
    broken = dict(encrypted)
    broken["ciphertext"] = encrypted["ciphertext"][:-4] + "AAAA"
    with pytest.raises(Exception):
        cipher().decrypt(broken)
    with pytest.raises(CryptoKeyError):
        cipher().encrypt(b"x", key_id="missing")


def test_env_provider(monkeypatch):
    import base64
    monkeypatch.setenv("YORAITO_DATA_KEY", base64.b64encode(b"c" * 32).decode())
    provider = EnvKeyProvider()
    encrypted = EnvelopeCipher(provider).encrypt_text("x")
    assert EnvelopeCipher(provider).decrypt_text(encrypted) == "x"


def test_key_length():
    with pytest.raises(CryptoKeyError):
        StaticKeyProvider({"short": b"x"}, default="short")
