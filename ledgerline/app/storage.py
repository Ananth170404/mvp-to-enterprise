"""File storage behind a two-method interface: put() and get().

Local disk in development; S3 when deployed, because container disks are
thrown away on every deploy. Nothing outside this file knows the difference.
Keys are prefixed by tenant, so a bug can't easily read another tenant's
files, and per-tenant policies are possible later.
"""

from pathlib import Path
from typing import Protocol

from app.config import settings


class Storage(Protocol):
    def put(self, key: str, data: bytes, content_type: str) -> None: ...
    def get(self, key: str) -> bytes: ...
    def exists(self, key: str) -> bool: ...
    def list(self, prefix: str) -> list[str]: ...
    def delete_prefix(self, prefix: str) -> int: ...


class LocalStorage:
    def __init__(self, root: Path):
        self.root = root

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def get(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def exists(self, key: str) -> bool:
        return self._path(key).exists()

    def list(self, prefix: str) -> list[str]:
        base = self._path(prefix)
        if not base.exists():
            return []
        root = self.root.resolve()
        return sorted(str(p.relative_to(root)).replace("\\", "/") for p in base.rglob("*") if p.is_file())

    def delete_prefix(self, prefix: str) -> int:
        keys = self.list(prefix)
        for key in keys:
            self._path(key).unlink()
        base = self._path(prefix)
        if base.exists():  # and the empty folders, so nothing named after the tenant is left
            for folder in sorted((p for p in base.rglob("*") if p.is_dir()), reverse=True):
                folder.rmdir()
            base.rmdir()
        return len(keys)

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if not path.is_relative_to(self.root.resolve()):
            raise ValueError("Invalid storage key")  # no ../ escapes
        return path


class S3Storage:
    def __init__(self, bucket: str, region: str | None = None, client=None):
        if client is None:
            import boto3

            client = boto3.client("s3", region_name=region)
        self.bucket = bucket
        self.client = client

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        # Encryption at rest is also enforced by the bucket's default settings;
        # asking for it here keeps it explicit.
        self.client.put_object(
            Bucket=self.bucket, Key=key, Body=data, ContentType=content_type, ServerSideEncryption="AES256"
        )

    def get(self, key: str) -> bytes:
        return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()

    def exists(self, key: str) -> bool:
        from botocore.exceptions import ClientError

        try:
            self.client.head_object(Bucket=self.bucket, Key=key)
            return True
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
                return False
            raise

    def list(self, prefix: str) -> list[str]:
        keys = []
        for page in self.client.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=prefix):
            keys += [o["Key"] for o in page.get("Contents", [])]
        return keys

    def delete_prefix(self, prefix: str) -> int:
        """Delete every object under the prefix, and every older version of it.

        The documents bucket is versioned (Chapter 5): deleting an object only
        hides it behind a "delete marker", and the data stays in the previous
        versions. Really deleting means removing every version and marker.
        Needs s3:ListBucketVersions and s3:DeleteObjectVersion, which only the
        offboarding role should have.
        """
        deleted = 0
        for page in self.client.get_paginator("list_object_versions").paginate(Bucket=self.bucket, Prefix=prefix):
            batch = [{"Key": v["Key"], "VersionId": v["VersionId"]}
                     for v in page.get("Versions", []) + page.get("DeleteMarkers", [])]
            for i in range(0, len(batch), 1000):
                self.client.delete_objects(Bucket=self.bucket, Delete={"Objects": batch[i:i + 1000], "Quiet": True})
            deleted += len(page.get("Versions", []))
        return deleted


def tenant_prefix(tenant_id: str) -> str:
    return f"tenants/{tenant_id}/"


def document_key(tenant_id: str, sha256: str, extension: str) -> str:
    return f"tenants/{tenant_id}/documents/{sha256}{extension}"


def build_storage() -> Storage:
    if settings.storage_backend == "s3":
        return S3Storage(settings.s3_bucket or "", settings.aws_region)
    return LocalStorage(settings.storage_dir)


storage: Storage = build_storage()
