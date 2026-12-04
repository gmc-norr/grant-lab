"""Envelope encryption for users' API keys (spec 2026-12-03, Part 1).

Each key is encrypted with its own random 256-bit data key (AES-GCM). The data
key is wrapped by a master key. In production the master key lives in Azure Key
Vault and never leaves it: `wrap`/`unwrap` become vault calls. Until then,
`LocalMasterKey` stands in, holding a 32-byte secret from API_KEY_KEK. Both sit
behind the same two-method `MasterKey` interface, so the swap touches nothing
else.

The `aad` (associated data) binds a ciphertext to its row's owner: a key copied
onto another user's row does not decrypt.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import os
from dataclasses import dataclass
from typing import Protocol

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_WRAP_AAD = b"grant-lab wrap v1"


class MasterKey(Protocol):
    kek_id: str

    def wrap(self, data_key: bytes) -> bytes: ...

    def unwrap(self, blob: bytes) -> bytes: ...


class WrongMasterKey(Exception):
    """The stored key was wrapped by a different master key than the one loaded."""


class LocalMasterKey:
    """Stand-in for the vault's master key. Never prints its secret."""

    def __init__(self, secret: bytes) -> None:
        if len(secret) != 32:
            raise ValueError("a master key must be exactly 32 bytes")
        self._aead = AESGCM(secret)
        # An id, not the key: a one-way hash under a fixed label, cut to 16 hex.
        digest = hashlib.sha256(b"grant-lab kek-id v1\x00" + secret).hexdigest()
        self.kek_id = "local:" + digest[:16]

    def __repr__(self) -> str:
        return f"LocalMasterKey(kek_id={self.kek_id!r})"

    def wrap(self, data_key: bytes) -> bytes:
        nonce = os.urandom(12)
        return nonce + self._aead.encrypt(nonce, data_key, _WRAP_AAD)

    def unwrap(self, blob: bytes) -> bytes:
        return self._aead.decrypt(blob[:12], blob[12:], _WRAP_AAD)


def build_master_key(value: str | None) -> LocalMasterKey | None:
    """API_KEY_KEK -> master key. Unset or empty means key storage is off.

    Raises ValueError for a malformed value WITHOUT echoing it: the value is a
    secret, and this message reaches the startup log.
    """
    if not value:
        return None
    try:
        raw = base64.urlsafe_b64decode(value.encode("ascii"))
    except (binascii.Error, ValueError, UnicodeEncodeError):
        raise ValueError("API_KEY_KEK is set but is not urlsafe base64") from None
    if len(raw) != 32:
        raise ValueError("API_KEY_KEK must decode to exactly 32 bytes")
    return LocalMasterKey(raw)


@dataclass(frozen=True)
class Sealed:
    ciphertext: bytes
    nonce: bytes
    wrapped_data_key: bytes
    kek_id: str


def seal(plaintext: str, *, aad: bytes, master: MasterKey) -> Sealed:
    data_key = AESGCM.generate_key(bit_length=256)
    nonce = os.urandom(12)
    ciphertext = AESGCM(data_key).encrypt(nonce, plaintext.encode("utf-8"), aad)
    return Sealed(ciphertext, nonce, master.wrap(data_key), master.kek_id)


def open_sealed(sealed: Sealed, *, aad: bytes, master: MasterKey) -> str:
    if sealed.kek_id != master.kek_id:
        raise WrongMasterKey(f"stored under {sealed.kek_id}, loaded {master.kek_id}")
    data_key = master.unwrap(sealed.wrapped_data_key)
    return AESGCM(data_key).decrypt(sealed.nonce, sealed.ciphertext, aad).decode("utf-8")
