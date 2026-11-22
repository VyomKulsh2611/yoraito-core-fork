"""Envelope encryption with a pluggable key provider.

The data key never lives in the repository. An envelope names the key id, a random nonce and the
ciphertext. A key provider supplies the bytes: a local keyring, an environment variable, or a cloud
KMS adapter later.

AES-256-GCM. The ciphertext includes the authentication tag. The envelope is JSON, so it can be
stored next to a record or in a report.
"""

from __future__ import annotations

import base64
import json
import os
from dataclasses import dataclass
from typing import Protocol

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ALG = "AES-256-GCM"
VERSION = 1


class CryptoKeyError(ValueError):
    pass


class KeyProvider(Protocol):
    def key(self, key_id: str | None = None) -> tuple[str, bytes]:
        """Return ``(key_id, 32-byte key)``."""


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"))


@dataclass
class StaticKeyProvider:
    keys: dict[str, bytes]
    default: str

    def __post_init__(self) -> None:
        if not self.keys:
            raise CryptoKeyError("at least one key is required")
        for key_id, key in self.keys.items():
            if len(key) != 32:
                raise CryptoKeyError(f"key {key_id!r} must be 32 bytes")
        if self.default not in self.keys:
            raise CryptoKeyError(f"default key {self.default!r} is missing")

    def key(self, key_id: str | None = None) -> tuple[str, bytes]:
        selected = key_id or self.default
        if selected not in self.keys:
            raise CryptoKeyError(f"unknown key: {selected}")
        return selected, self.keys[selected]


@dataclass
class EnvKeyProvider:
    variable: str = "YORAITO_DATA_KEY"
    key_id: str = "env"

    def key(self, key_id: str | None = None) -> tuple[str, bytes]:
        raw = os.getenv(self.variable)
        if not raw:
            raise CryptoKeyError(f"{self.variable} is not set")
        try:
            data = base64.b64decode(raw)
        except Exception as error:
            raise CryptoKeyError(f"{self.variable} is not base64") from error
        if len(data) != 32:
            raise CryptoKeyError(f"{self.variable} must decode to 32 bytes")
        return key_id or self.key_id, data


class EnvelopeCipher:
    def __init__(self, provider: KeyProvider) -> None:
        self.provider = provider

    def encrypt(self, data: bytes, key_id: str | None = None, aad: bytes | None = None) -> dict:
        selected, key = self.provider.key(key_id)
        nonce = os.urandom(12)
        ciphertext = AESGCM(key).encrypt(nonce, data, aad)
        return {"v": VERSION, "alg": ALG, "kid": selected, "nonce": _b64(nonce),
                "ciphertext": _b64(ciphertext)}

    def decrypt(self, envelope: dict, aad: bytes | None = None) -> bytes:
        if envelope.get("v") != VERSION or envelope.get("alg") != ALG:
            raise CryptoKeyError("unsupported envelope")
        _, key = self.provider.key(envelope.get("kid"))
        return AESGCM(key).decrypt(_unb64(envelope["nonce"]), _unb64(envelope["ciphertext"]), aad)

    def encrypt_text(self, text: str, key_id: str | None = None) -> dict:
        return self.encrypt(text.encode("utf-8"), key_id=key_id)

    def decrypt_text(self, envelope: dict) -> str:
        return self.decrypt(envelope).decode("utf-8")

    @staticmethod
    def dumps(envelope: dict) -> str:
        return json.dumps(envelope, sort_keys=True)

    @staticmethod
    def loads(text: str) -> dict:
        return json.loads(text)
