"""Uploads to R2 through the Vercel relay.

From the server's network, an upload to Cloudflare (R2 included) stalls after ~24 KB (measured 2026-12-07: 20 KB passes, 28 KB and up never
finish), while uploads to Vercel run at ~1 MB/s. `editorgpt-r2-relay` on Vercel is a single rewrite to the account's R2 endpoint with no keys:
the server signs the request for R2 as before (a presigned URL) and only sends it to the relay's host, which forwards path and query unchanged.

R2_UPLOAD_RELAY: the relay host (default editorgpt-r2-relay.vercel.app); "off" sends traffic straight to R2 again. Uploads and the download of a finished
video (ranged GETs, `get_to_file`) go through it; small control calls (HEAD, create/complete a multipart upload) still go to R2 directly.
"""
from __future__ import annotations

import hashlib
import math
import os
import time
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import httpx

SINGLE = 16 * 1024**2           # up to this, one PUT
PART = 16 * 1024**2             # larger files: parts of at least this size (R2 needs >= 5 MiB except the last)
MAX_PARTS = 150                 # keeps the completion request small (it goes straight to R2, which takes small bodies only)
URL_TTL = 3600


def host() -> str:
    value = os.environ.get("R2_UPLOAD_RELAY", "editorgpt-r2-relay.vercel.app").strip()
    return "" if value.lower() in {"", "0", "off", "none", "false"} else value


def _via_relay(url: str) -> str:
    relay = host()
    if not relay:
        return url
    parts = urlsplit(url)
    return urlunsplit(("https", relay, parts.path, parts.query, ""))


def _put(url: str, body: bytes, headers: dict, tries: int = 4) -> httpx.Response:
    last: Exception | None = None
    for attempt in range(tries):
        try:
            response = httpx.put(_via_relay(url), content=body, headers=headers, timeout=httpx.Timeout(600, connect=20))
            if response.status_code == 200:
                return response
            last = RuntimeError(f"relay upload refused: HTTP {response.status_code} {response.text[:200]}")
            if response.status_code < 500 and response.status_code not in (408, 429):
                break                                   # a signature or permission refusal does not get better by repeating it
        except httpx.HTTPError as error:
            last = error
        time.sleep(2 * (attempt + 1))
    raise last if last else RuntimeError("relay upload failed")


def _signed_put(client, bucket: str, key: str, content_type: str | None, metadata: dict | None) -> tuple[str, dict]:
    params: dict = {"Bucket": bucket, "Key": key}
    headers: dict = {}
    if content_type:
        params["ContentType"] = content_type
        headers["content-type"] = content_type
    if metadata:
        params["Metadata"] = dict(metadata)
        headers.update({f"x-amz-meta-{name}": str(value) for name, value in metadata.items()})
    return client.generate_presigned_url("put_object", Params=params, ExpiresIn=URL_TTL), headers


def put_bytes(client, bucket: str, key: str, data: bytes, *, content_type: str | None = None, metadata: dict | None = None) -> None:
    url, headers = _signed_put(client, bucket, key, content_type, metadata)
    _put(url, data, headers)


def put_file(client, bucket: str, key: str, path, *, content_type: str | None = None, metadata: dict | None = None) -> None:
    path = Path(path)
    size = path.stat().st_size
    if size <= SINGLE:
        put_bytes(client, bucket, key, path.read_bytes(), content_type=content_type, metadata=metadata)
        return
    part_size = max(PART, math.ceil(size / MAX_PARTS))
    extra = {**({"ContentType": content_type} if content_type else {}), **({"Metadata": dict(metadata)} if metadata else {})}
    upload = client.create_multipart_upload(Bucket=bucket, Key=key, **extra)["UploadId"]
    parts = []
    try:
        with path.open("rb") as stream:
            number = 1
            while chunk := stream.read(part_size):
                url = client.generate_presigned_url("upload_part", Params={"Bucket": bucket, "Key": key, "UploadId": upload, "PartNumber": number},
                                                    ExpiresIn=URL_TTL)
                response = _put(url, chunk, {})
                parts.append({"PartNumber": number, "ETag": response.headers["etag"]})
                number += 1
        client.complete_multipart_upload(Bucket=bucket, Key=key, UploadId=upload, MultipartUpload={"Parts": parts})
    except BaseException:
        try:
            client.abort_multipart_upload(Bucket=bucket, Key=key, UploadId=upload)
        except Exception:
            pass
        raise


def get_to_file(client, bucket: str, key: str, path, *, max_bytes: int, should_cancel=None, step: int = 8 * 1024**2) -> dict:
    """Download one object in ranges (each retried) through the relay, verifying its size; returns {'sha256', 'size', 'object_key'}.
    The server's direct downloads from R2 drop mid-transfer (measured 2026-12-08: a 26 MB file reads in 2 s through the relay and often never finishes directly)."""
    path = Path(path)
    total = int(client.head_object(Bucket=bucket, Key=key)["ContentLength"])
    if not 0 < total <= max_bytes:
        raise ValueError("Output exceeds allowance")
    url = _via_relay(client.generate_presigned_url("get_object", Params={"Bucket": bucket, "Key": key}, ExpiresIn=URL_TTL))
    digest, got = hashlib.sha256(), 0
    try:
        with path.open("xb") as output:
            while got < total:
                if should_cancel and should_cancel():
                    raise InterruptedError("Output delivery cancelled")
                end = min(got + step, total) - 1
                last: Exception | None = None
                for attempt in range(5):
                    try:
                        response = httpx.get(url, headers={"Range": f"bytes={got}-{end}"}, timeout=httpx.Timeout(180, connect=20))
                        if response.status_code == 206 and len(response.content) == end - got + 1:
                            break
                        last = RuntimeError(f"relay download refused: HTTP {response.status_code}")
                    except httpx.HTTPError as error:
                        last = error
                    time.sleep(2 * (attempt + 1))
                else:
                    raise last if last else RuntimeError("relay download failed")
                digest.update(response.content)
                output.write(response.content)
                got += len(response.content)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    if got != total:
        path.unlink(missing_ok=True)
        raise ValueError("Incomplete output download")
    return {"sha256": digest.hexdigest(), "size": got, "object_key": key}
