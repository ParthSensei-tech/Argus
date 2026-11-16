import hashlib
import hmac
import os
import time
import uuid
from urllib.parse import quote, urlencode

import httpx

from app.core.config import get_settings

settings = get_settings()

MAGIC_SIGNATURES = {
    "image/png": [b"\x89PNG\r\n\x1a\n"],
    "image/jpeg": [b"\xff\xd8\xff"],
    "image/webp": [b"RIFF"],
    "application/pdf": [b"%PDF"],
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": [b"PK\x03\x04"],
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": [b"PK\x03\x04"],
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": [b"PK\x03\x04"],
}
ZIP_DOC_MIMES = {
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
ZIP_DOC_MEMBERS = {
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "word/",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": "ppt/",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xl/",
}


class StorageError(Exception):
    pass


def validate_file(data: bytes, mime: str, filename: str) -> None:
    max_bytes = settings.MAX_UPLOAD_MB * 1024 * 1024
    if len(data) > max_bytes:
        raise StorageError(f"File exceeds {settings.MAX_UPLOAD_MB} MB limit")
    if not data:
        raise StorageError("Empty file")
    sigs = MAGIC_SIGNATURES.get(mime)
    if sigs and not any(data.startswith(s) for s in sigs):
        raise StorageError(f"File content does not match declared type {mime}")
    if mime == "image/webp" and data[8:12] != b"WEBP":
        raise StorageError("Invalid WEBP file")
    if mime in ZIP_DOC_MIMES:
        import io
        import zipfile

        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                names = zf.namelist()
                prefix = ZIP_DOC_MEMBERS[mime]
                if not any(n.startswith(prefix) for n in names):
                    raise StorageError(f"Invalid {prefix.rstrip('/').upper()} file")
        except zipfile.BadZipFile:
            raise StorageError("Invalid office document (bad zip)")
    if mime in ("text/plain", "text/markdown", "text/csv", "text/tab-separated-values"):
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            raise StorageError("Text file is not valid UTF-8")
    # Not applied to message/rfc822 (.eml): an email export declares a charset per MIME part, so the
    # whole file is legitimately not UTF-8 while every part of it is readable. _extract_email decodes
    # each part itself.
    if mime in ("video/mp4", "audio/mp4") and data[4:8] != b"ftyp":
        raise StorageError("Invalid MP4/M4A container (missing ftyp box)")
    if mime == "video/webm" and data[0:4] != b"\x1a\x45\xdf\xa3":
        raise StorageError("Invalid WebM file (missing EBML header)")
    if mime in ("audio/wav", "audio/x-wav") and not (data[0:4] == b"RIFF" and data[8:12] == b"WAVE"):
        raise StorageError("Invalid WAV file")
    if mime == "audio/mpeg" and not (
        data[0:3] == b"ID3" or (len(data) > 1 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0)
    ):
        raise StorageError("Invalid MP3 file (no ID3 tag or frame sync)")


class LocalStorage:
    def __init__(self, root: str):
        self.root = os.path.abspath(root)
        os.makedirs(self.root, exist_ok=True)

    def _resolve(self, key: str) -> str:
        path = os.path.abspath(os.path.join(self.root, key))
        if not path.startswith(self.root + os.sep) and path != self.root:
            raise StorageError("Invalid storage key")
        return path

    def put(self, org_id: str, data: bytes, filename: str) -> str:
        safe_name = os.path.basename(filename).replace("\\", "_")[:180]
        key = f"{org_id}/{uuid.uuid4().hex}/{safe_name}"
        path = self._resolve(key)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        return key

    def get_bytes(self, key: str) -> bytes:
        path = self._resolve(key)
        if not os.path.isfile(path):
            raise StorageError("File not found")
        with open(path, "rb") as f:
            return f.read()

    def signed_url(self, key: str, ttl: int | None = None) -> str:
        expires = int(time.time()) + (ttl or settings.SIGNED_URL_TTL_SECONDS)
        sig = hmac.new(settings.SECRET_KEY.encode(), f"{key}:{expires}".encode(), hashlib.sha256).hexdigest()
        params = urlencode({"key": key, "expires": expires, "sig": sig})
        return f"/api/v1/files/download?{params}"

    def verify(self, key: str, expires: int, sig: str) -> bool:
        if expires < int(time.time()):
            return False
        expected = hmac.new(settings.SECRET_KEY.encode(), f"{key}:{expires}".encode(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, sig)


class SupabaseStorage:
    """Private Supabase Storage bucket; signed URLs via the storage API."""

    def __init__(self):
        self.base = settings.SUPABASE_URL.rstrip("/")
        self.bucket = settings.SUPABASE_STORAGE_BUCKET
        self.headers = {
            "Authorization": f"Bearer {settings.SUPABASE_SERVICE_KEY}",
            "apikey": settings.SUPABASE_SERVICE_KEY,
        }

    def put(self, org_id: str, data: bytes, filename: str) -> str:
        key = f"{org_id}/{uuid.uuid4().hex}/{os.path.basename(filename)[:180]}"
        r = httpx.post(
            f"{self.base}/storage/v1/object/{self.bucket}/{quote(key)}",
            headers={**self.headers, "Content-Type": "application/octet-stream"},
            content=data,
            timeout=60,
        )
        r.raise_for_status()
        return key

    def get_bytes(self, key: str) -> bytes:
        r = httpx.get(
            f"{self.base}/storage/v1/object/{self.bucket}/{quote(key)}",
            headers=self.headers,
            timeout=60,
        )
        r.raise_for_status()
        return r.content

    def signed_url(self, key: str, ttl: int | None = None) -> str:
        r = httpx.post(
            f"{self.base}/storage/v1/object/sign/{self.bucket}/{quote(key)}",
            headers=self.headers,
            json={"expiresIn": ttl or settings.SIGNED_URL_TTL_SECONDS},
            timeout=30,
        )
        r.raise_for_status()
        url = r.json()["signedURL"]
        return url if url.startswith("http") else f"{self.base}{url}"

    def verify(self, key: str, expires: int, sig: str) -> bool:
        return False  # Supabase URLs are verified by Supabase, not the local download route


def get_storage() -> LocalStorage | SupabaseStorage:
    if settings.STORAGE_BACKEND == "supabase":
        return SupabaseStorage()
    return LocalStorage(settings.STORAGE_LOCAL_DIR)