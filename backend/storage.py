"""Supabase Storage client -- a thin wrapper over its REST API via httpx (already a
dependency through google-genai), not the full supabase-py SDK, since only a handful of
operations are actually needed: upload, download, delete, list. The bucket
(papercraft-files) is PRIVATE -- every call here uses the service-role secret key from
our own backend process, never handed to the browser. The app's existing ownership-check
pattern (e.g. a 404 if this paper isn't yours) still gates every download; this module
has no concept of who's asking, same as local file reads never did either.
"""

import os

import httpx

BUCKET = "papercraft-files"


def _base_url():
    return os.environ["SUPABASE_URL"].rstrip("/") + "/storage/v1"


def _headers(extra=None):
    key = os.environ["SUPABASE_SERVICE_KEY"]
    headers = {"Authorization": f"Bearer {key}", "apikey": key}
    if extra:
        headers.update(extra)
    return headers


def upload(path: str, data: bytes, content_type: str = "application/octet-stream"):
    """Uploads (or overwrites) `data` at `path` within the bucket, e.g.
    upload("generated/abc123.docx", docx_bytes, content_type="application/...")."""
    url = f"{_base_url()}/object/{BUCKET}/{path}"
    headers = _headers({"Content-Type": content_type, "x-upsert": "true"})
    resp = httpx.post(url, headers=headers, content=data, timeout=30)
    resp.raise_for_status()


def download(path: str) -> bytes | None:
    """Returns the object's raw bytes, or None if it doesn't exist. Confirmed live: a
    missing object comes back as HTTP 400 with the real "not found" signal only inside
    the JSON body (`{"statusCode":"404","code":"NoSuchKey",...}`), not as an HTTP 404 --
    check the body's code rather than trust the HTTP status alone, so a genuinely broken
    request (bad auth, etc.) still raises instead of silently looking like "not found"."""
    url = f"{_base_url()}/object/{BUCKET}/{path}"
    resp = httpx.get(url, headers=_headers(), timeout=30)
    if resp.status_code == 400:
        try:
            if resp.json().get("code") == "NoSuchKey":
                return None
        except ValueError:
            pass
    resp.raise_for_status()
    return resp.content


def delete(path: str):
    url = f"{_base_url()}/object/{BUCKET}/{path}"
    resp = httpx.delete(url, headers=_headers(), timeout=15)
    resp.raise_for_status()


def list_prefix(prefix: str) -> list[str]:
    """Returns the object names (full paths from the bucket root, not just basenames)
    under `prefix`. Confirmed live: list-v2's "name" is already the full path, not
    relative to `prefix` -- don't re-prepend it."""
    url = f"{_base_url()}/object/list-v2/{BUCKET}"
    resp = httpx.post(
        url, headers=_headers({"Content-Type": "application/json"}),
        json={"prefix": prefix, "limit": 1000}, timeout=30,
    )
    resp.raise_for_status()
    return [obj["name"] for obj in resp.json().get("objects", [])]
