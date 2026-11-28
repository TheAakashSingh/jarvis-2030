"""Signed job and result envelopes (Ed25519 over canonical JSON).

The core signs every job it hands to a worker; the worker signs every result. Both sides check
the signature, the intended worker, a per-lease nonce and an expiry, so a captured envelope
cannot be replayed to another worker, another job or a later time.
"""
import base64
import binascii
import json
import os
import time
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

ENVELOPE_VERSION = 1


class EnvelopeError(ValueError):
    pass


def canonical(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def public_key_b64(key: Ed25519PrivateKey | Ed25519PublicKey) -> str:
    public = key.public_key() if isinstance(key, Ed25519PrivateKey) else key
    return b64(public.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))


def load_public_key(encoded: str) -> Ed25519PublicKey:
    try:
        return Ed25519PublicKey.from_public_bytes(base64.b64decode(encoded, validate=True))
    except (ValueError, binascii.Error) as exc:
        raise EnvelopeError("Invalid Ed25519 public key") from exc


def load_or_create_private_key(path: str | Path) -> Ed25519PrivateKey:
    """Load the signing key, creating it (mode 0600) on first use."""
    target = Path(path).expanduser()
    if target.exists():
        if target.stat().st_mode & 0o077:
            raise EnvelopeError(f"{target} must not be readable by group or others (chmod 600)")
        key = serialization.load_pem_private_key(target.read_bytes(), password=None)
        if not isinstance(key, Ed25519PrivateKey):
            raise EnvelopeError(f"{target} is not an Ed25519 private key")
        return key
    target.parent.mkdir(parents=True, exist_ok=True)
    key = Ed25519PrivateKey.generate()
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption()))
    return key


def sign(payload: dict[str, Any], key: Ed25519PrivateKey, kind: str) -> dict[str, Any]:
    body = {"v": ENVELOPE_VERSION, "kind": kind, **payload}
    return {"payload": body, "signature": b64(key.sign(canonical(body)))}


def verify(
    envelope: dict[str, Any], public_key: Ed25519PublicKey, kind: str,
    now: float | None = None,
) -> dict[str, Any]:
    """Return the payload if the signature, version, kind and expiry are all valid."""
    try:
        payload = envelope["payload"]
        signature = base64.b64decode(envelope["signature"], validate=True)
        public_key.verify(signature, canonical(payload))
    except (KeyError, TypeError, ValueError, binascii.Error, InvalidSignature) as exc:
        raise EnvelopeError("Envelope signature is invalid") from exc
    if payload.get("v") != ENVELOPE_VERSION or payload.get("kind") != kind:
        raise EnvelopeError("Unexpected envelope version or kind")
    expires = payload.get("expires_at")
    if expires is not None and (not isinstance(expires, int | float)
                                or expires <= (now if now is not None else time.time())):
        raise EnvelopeError("Envelope has expired")
    return payload
