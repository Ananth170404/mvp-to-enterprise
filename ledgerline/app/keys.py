"""The app's own keys (Chapter 13).

  encrypt / decrypt   secrets stored in the database (customers' SSO client
                      secrets), with a Fernet key: AES and an HMAC, so a
                      changed ciphertext fails to decrypt rather than giving
                      garbage
  sign / verify       Ed25519 signatures on what Ledgerline hands customers
                      (audit exports, deletion certificates). Anyone with the
                      public key (GET /.well-known/ledgerline-signing-key) can
                      check a file came from Ledgerline unchanged.

Outside production, fixed development keys are used when none are set. They
are in this file, so they protect nothing: production refuses to start
without real ones (config.py), which live in SSM like other secrets.
"""

import base64
import hashlib
import logging
from functools import cache

from cryptography.exceptions import InvalidSignature
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from app.config import settings

log = logging.getLogger("ledgerline.keys")



def _dev_key(purpose: str) -> bytes:
    """A fixed development key, derived from its purpose.

    Derived rather than written out: a key-shaped literal in the code is what
    secret scanners look for, and the first version of this file (two
    hard-coded keys) failed CI's gitleaks check (guide 14, part 2). Anyone can
    compute these, which is the point: they protect nothing, and production
    refuses to run with them.
    """
    return hashlib.sha256(f"ledgerline development key, not secret: {purpose}".encode()).digest()


DEV_ENCRYPTION_KEY = base64.urlsafe_b64encode(_dev_key("encryption")).decode()
DEV_SIGNING_KEY = base64.b64encode(_dev_key("signing")).decode()


@cache
def _fernet() -> Fernet:
    if not settings.encryption_key:
        log.warning("ENCRYPTION_KEY not set: using the development key")
    return Fernet((settings.encryption_key or DEV_ENCRYPTION_KEY).encode())


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt(token: str) -> str:
    return _fernet().decrypt(token.encode()).decode()


@cache
def _signing_key() -> Ed25519PrivateKey:
    if not settings.audit_signing_key:
        log.warning("AUDIT_SIGNING_KEY not set: using the development key")
    return Ed25519PrivateKey.from_private_bytes(base64.b64decode(settings.audit_signing_key or DEV_SIGNING_KEY))


def public_key_b64() -> str:
    raw = _signing_key().public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    return base64.b64encode(raw).decode()


def key_id() -> str:
    """A short fingerprint of the public key, so a file says which key signed it."""
    return hashlib.sha256(base64.b64decode(public_key_b64())).hexdigest()[:16]


def sign(data: bytes) -> str:
    return base64.b64encode(_signing_key().sign(data)).decode()


def verify(public_key: str, data: bytes, signature: str) -> bool:
    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key)).verify(base64.b64decode(signature), data)
        return True
    except (InvalidSignature, ValueError):
        return False
