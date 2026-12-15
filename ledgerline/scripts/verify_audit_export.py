"""Check a Ledgerline audit export (.jsonl) or deletion certificate (.json) (guide Chapter 13).

    python scripts/verify_audit_export.py audit.jsonl --url http://localhost:8000
    python scripts/verify_audit_export.py audit.jsonl --public-key <base64>
    python scripts/verify_audit_export.py deletion-certificate.json --url http://localhost:8000

Standalone on purpose: it needs only Python and `cryptography`, not Ledgerline,
so a customer (or their auditor) can run it. It checks:
  * every line's hash, and that each line points at the one before it
  * the manifest's event count and final hash match the lines
  * the manifest's signature, with Ledgerline's public key
Exit code 0 when everything holds, 1 otherwise, with the first problem found.
"""

import argparse
import base64
import hashlib
import json
import sys
import urllib.request

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

GENESIS = "0" * 64


def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode()


def signature_ok(public_key: str, data: bytes, signature: str) -> bool:
    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key)).verify(base64.b64decode(signature), data)
        return True
    except (InvalidSignature, ValueError):
        return False


def verify_jsonl(text: str, public_key: str) -> tuple[bool, str]:
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        return False, "the file is empty"
    try:
        last = json.loads(lines[-1])
        manifest, signature = last["manifest"], last["signature"]
    except (ValueError, KeyError):
        return False, "the last line isn't a signed manifest"
    prev = GENESIS
    for n, line in enumerate(lines[:-1], 1):
        record = json.loads(line)
        claimed = record.pop("hash", None)
        if record.get("prev") != prev:
            return False, f"line {n}: doesn't follow line {n - 1} (a line was removed, added or reordered)"
        if hashlib.sha256(canonical(record)).hexdigest() != claimed:
            return False, f"line {n}: its content doesn't match its hash (the line was changed)"
        prev = claimed
    if manifest.get("events") != len(lines) - 1:
        return False, f"the manifest says {manifest.get('events')} events, the file has {len(lines) - 1}"
    if manifest.get("last_hash") != prev:
        return False, "the manifest's final hash doesn't match the last line"
    if not signature_ok(public_key, canonical(manifest), signature):
        return False, "the manifest's signature is not valid for this public key"
    return True, (f"OK: {manifest['events']} events for {manifest['tenant']}, {manifest['from']} to {manifest['to']}, "
                  f"signed by key {manifest['key_id']}")


def verify_certificate(text: str, public_key: str) -> tuple[bool, str]:
    doc = json.loads(text)
    certificate, signature = doc["certificate"], doc["signature"]
    if not signature_ok(public_key, canonical(certificate), signature):
        return False, "the certificate's signature is not valid for this public key"
    return True, (f"OK: deletion of tenant {certificate['tenant_id']} on {certificate['purged_at']}, "
                  f"{certificate['rows_deleted_total']} rows and {certificate['files_deleted']} files, "
                  f"signed by key {certificate['key_id']}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("file")
    key = parser.add_mutually_exclusive_group(required=True)
    key.add_argument("--public-key", help="Ledgerline's public key, base64")
    key.add_argument("--url", help="Ledgerline's address; the key is read from /.well-known/ledgerline-signing-key")
    args = parser.parse_args()
    public_key = args.public_key
    if args.url:
        if not args.url.startswith(("http://", "https://")):
            raise SystemExit("--url must start with http:// or https://")
        with urllib.request.urlopen(  # noqa: S310 (scheme checked above)
                args.url.rstrip("/") + "/.well-known/ledgerline-signing-key", timeout=10) as r:
            public_key = json.load(r)["public_key"]
    with open(args.file, encoding="utf-8-sig") as f:  # tolerate a BOM (PowerShell 5 adds one)
        text = f.read()
    try:
        whole = json.loads(text)  # a certificate is one JSON document; an export is one per line
    except ValueError:
        whole = None
    is_certificate = isinstance(whole, dict) and "certificate" in whole
    ok, message = (verify_certificate if is_certificate else verify_jsonl)(text, public_key)
    print(message)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
