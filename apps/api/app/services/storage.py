"""Photo storage behind one small interface.

``STORAGE_PROVIDER=local`` keeps files in a folder on this machine and hands
out signed ``/api/v1/dev-storage/...`` links that behave like R2 presigned
URLs, so the phone code does not change when R2 is connected.
``STORAGE_PROVIDER=r2`` uses a private Cloudflare R2 bucket (S3 API): nothing
in it is public; uploads and views go through presigned links that expire.
The production guard refuses ``local``.

Rules every provider keeps:
- one key per photo, never overwritten (the original is never modified);
- an upload must have the registered size, type and SHA-256;
- links expire.
"""

import base64
import hashlib
import hmac
import json
import os
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Protocol
from urllib.parse import quote

from app.core.config import settings

JPEG_MAGIC = b"\xff\xd8\xff"


@dataclass(frozen=True)
class UploadTarget:
    url: str
    method: str
    headers: dict[str, str] = field(hash=False)
    expires_at: datetime


@dataclass(frozen=True)
class ViewLink:
    url: str
    expires_at: datetime


@dataclass(frozen=True)
class StoredObject:
    size: int


class StorageAdapter(Protocol):
    def presign_put(
        self, key: str, *, sha256: str, size: int, content_type: str
    ) -> UploadTarget: ...

    def head(self, key: str) -> StoredObject | None: ...

    def read(self, key: str) -> bytes: ...

    def put(self, key: str, data: bytes, *, content_type: str) -> None:
        """Store bytes the server holds itself (our copy of an IReV image).
        Never overwrites: the same bytes again are fine, different bytes fail."""
        ...

    def presign_get(self, key: str) -> ViewLink: ...

    def remove(self, key: str) -> None:
        """Remove a stored file. Only the election purge does this, after the
        database has committed the deletion (app/services/election_admin.py).
        A file that is already gone is fine."""
        ...


class StorageError(Exception):
    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class LocalStorage:
    """Development stand-in for R2: files on disk, HMAC-signed links."""

    URL_PREFIX = "/api/v1/dev-storage"

    def __init__(self, root: Path, secret: str) -> None:
        self.root = Path(root)
        self._key = hmac.new(secret.encode(), b"dev-storage-links", hashlib.sha256).digest()

    # --- Signed tokens ------------------------------------------------------

    def _sign(self, claims: dict) -> str:
        body = _b64(json.dumps(claims, separators=(",", ":"), sort_keys=True).encode())
        signature = _b64(hmac.new(self._key, body.encode(), hashlib.sha256).digest())
        return f"{body}.{signature}"

    def verify(self, token: str, action: str) -> dict:
        try:
            body, signature = token.split(".", 1)
            expected = _b64(hmac.new(self._key, body.encode(), hashlib.sha256).digest())
            if not hmac.compare_digest(signature, expected):
                raise ValueError("bad signature")
            claims = json.loads(_unb64(body))
        except (ValueError, json.JSONDecodeError):
            raise StorageError("This link is not valid.", 403) from None
        if claims.get("a") != action:
            raise StorageError("This link is not valid.", 403)
        if claims.get("e", 0) < int(_now().timestamp()):
            raise StorageError("This link has expired. Ask for a new one.", 403)
        return claims

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if self.root.resolve() not in path.parents:
            raise StorageError("Bad storage key.", 400)
        return path

    # --- StorageAdapter -----------------------------------------------------

    def presign_put(self, key: str, *, sha256: str, size: int, content_type: str) -> UploadTarget:
        expires = _now() + timedelta(minutes=settings.upload_link_minutes)
        token = self._sign(
            {"a": "put", "k": key, "h": sha256, "n": size, "t": content_type,
             "e": int(expires.timestamp())}
        )
        return UploadTarget(
            url=f"{self.URL_PREFIX}/upload?token={quote(token)}",
            method="PUT",
            headers={"Content-Type": content_type},
            expires_at=expires,
        )

    def presign_get(self, key: str) -> ViewLink:
        expires = _now() + timedelta(seconds=settings.view_link_seconds)
        token = self._sign({"a": "get", "k": key, "e": int(expires.timestamp())})
        return ViewLink(url=f"{self.URL_PREFIX}/object?token={quote(token)}", expires_at=expires)

    def head(self, key: str) -> StoredObject | None:
        path = self._path(key)
        return StoredObject(size=path.stat().st_size) if path.is_file() else None

    def read(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def put(self, key: str, data: bytes, *, content_type: str) -> None:
        self._write_once(key, data, hashlib.sha256(data).hexdigest())

    def remove(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    # --- What the signed links do (dev-storage endpoints) --------------------

    def accept_upload(self, claims: dict, content_type: str | None, data: bytes) -> None:
        """Store the bytes if they are exactly what was registered.

        Sending the same bytes again is harmless (a retry after a lost
        response); different bytes for a stored key are refused.
        """
        if (content_type or "").split(";")[0].strip().lower() != claims["t"]:
            raise StorageError(f"The upload must be sent as {claims['t']}.", 415)
        if len(data) != claims["n"]:
            raise StorageError(
                f"The upload is {len(data)} bytes; {claims['n']} were registered.", 400
            )
        if hashlib.sha256(data).hexdigest() != claims["h"]:
            raise StorageError("The upload does not match the photo's SHA-256.", 400)
        if claims["t"] == "image/jpeg" and not data.startswith(JPEG_MAGIC):
            raise StorageError("The upload is not a JPEG photo.", 415)

        self._write_once(claims["k"], data, claims["h"])

    def _write_once(self, key: str, data: bytes, sha256: str) -> None:
        path = self._path(key)
        if path.exists():
            if hashlib.sha256(path.read_bytes()).hexdigest() == sha256:
                return
            raise StorageError("A different file is already stored for this photo.", 409)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".upload-")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            try:
                # Fails if the file appeared meanwhile: never overwrite.
                os.link(temp, path)
            except FileExistsError:
                if hashlib.sha256(path.read_bytes()).hexdigest() != sha256:
                    raise StorageError(
                        "A different file is already stored for this photo.", 409
                    ) from None
        finally:
            os.unlink(temp)


class R2Storage:
    """Cloudflare R2 through its S3 API: a private bucket.

    - Nothing is public. Phones upload with a presigned PUT; staff view with a
      presigned GET (settings.view_link_seconds).
    - A presigned upload names the registered type and SHA-256, so R2 refuses
      other bytes; the photo.verify job hashes the stored file again anyway.
    - ``put`` never overwrites: it writes only if the key is empty
      (If-None-Match: *); the same bytes again are fine, different bytes fail.
    - The bucket needs CORS for the web app's address (PUT from phones, GET
      for staff views) before phones upload to it.
    """

    def __init__(self, *, bucket: str, endpoint: str, access_key_id: str, secret_access_key: str,
                 client=None) -> None:
        self.bucket = bucket
        if client is None:
            import boto3
            from botocore.config import Config

            client = boto3.client(
                "s3", endpoint_url=endpoint, aws_access_key_id=access_key_id,
                aws_secret_access_key=secret_access_key, region_name="auto",
                config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                              retries={"max_attempts": 3, "mode": "standard"}),
            )
        self.client = client

    @staticmethod
    def _checksum(sha256: str) -> str:
        return base64.b64encode(bytes.fromhex(sha256)).decode()

    def presign_put(self, key: str, *, sha256: str, size: int, content_type: str) -> UploadTarget:
        seconds = settings.upload_link_minutes * 60
        checksum = self._checksum(sha256)
        url = self.client.generate_presigned_url(
            "put_object",
            Params={"Bucket": self.bucket, "Key": key, "ContentType": content_type, "ChecksumSHA256": checksum},
            ExpiresIn=seconds, HttpMethod="PUT",
        )
        return UploadTarget(url=url, method="PUT",
                            headers={"Content-Type": content_type, "x-amz-checksum-sha256": checksum},
                            expires_at=_now() + timedelta(seconds=seconds))

    def presign_get(self, key: str) -> ViewLink:
        seconds = settings.view_link_seconds
        url = self.client.generate_presigned_url(
            "get_object", Params={"Bucket": self.bucket, "Key": key}, ExpiresIn=seconds)
        return ViewLink(url=url, expires_at=_now() + timedelta(seconds=seconds))

    def head(self, key: str) -> StoredObject | None:
        from botocore.exceptions import ClientError

        try:
            got = self.client.head_object(Bucket=self.bucket, Key=key)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
                return None
            raise
        return StoredObject(size=int(got["ContentLength"]))

    def read(self, key: str) -> bytes:
        return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()

    def remove(self, key: str) -> None:
        # S3/R2 answer 204 whether or not the key existed.
        self.client.delete_object(Bucket=self.bucket, Key=key)

    def put(self, key: str, data: bytes, *, content_type: str) -> None:
        from botocore.exceptions import ClientError

        sha256 = hashlib.sha256(data).hexdigest()
        try:
            self.client.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=content_type,
                                   ChecksumSHA256=self._checksum(sha256), IfNoneMatch="*",
                                   Metadata={"sha256": sha256})
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if code not in ("PreconditionFailed", "412", "ConditionalRequestConflict"):
                raise
            # Something is there already: fine if it is these very bytes.
            if hashlib.sha256(self.read(key)).hexdigest() != sha256:
                raise StorageError("A different file is already stored for this photo.", 409) from None


def get_storage() -> StorageAdapter:
    if settings.storage_provider == "local":
        return LocalStorage(settings.storage_local_dir, settings.secret_key)
    if settings.storage_provider == "r2":
        endpoint = settings.r2_endpoint or f"https://{settings.r2_account_id}.r2.cloudflarestorage.com"
        return R2Storage(bucket=settings.r2_bucket, endpoint=endpoint,
                         access_key_id=settings.r2_access_key_id,
                         secret_access_key=settings.r2_secret_access_key)
    raise RuntimeError(f"STORAGE_PROVIDER={settings.storage_provider!r} is not known (local or r2).")
