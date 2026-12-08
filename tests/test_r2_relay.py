import types

import pytest

from app.render_cloud import relay


class FakeClient:
    def __init__(self):
        self.calls = []

    def generate_presigned_url(self, op, Params, ExpiresIn):
        self.calls.append((op, Params))
        return f"https://acct.r2.cloudflarestorage.com/bucket/{Params['Key']}?X-Amz-Signature=abc&part={Params.get('PartNumber', 0)}"

    def create_multipart_upload(self, **kw):
        self.calls.append(("create", kw)); return {"UploadId": "u1"}

    def complete_multipart_upload(self, **kw):
        self.calls.append(("complete", kw))

    def abort_multipart_upload(self, **kw):
        self.calls.append(("abort", kw))


def test_single_put_goes_to_the_relay_with_its_signed_headers(monkeypatch):
    sent = []
    monkeypatch.setattr(relay.httpx, "put", lambda url, content, headers, timeout: sent.append((url, headers, len(content))) or types.SimpleNamespace(status_code=200, headers={}))
    monkeypatch.setenv("R2_UPLOAD_RELAY", "relay.example.app")
    client = FakeClient()
    relay.put_bytes(client, "bucket", "k/a.json", b"x" * 100, content_type="application/json", metadata={"sha256": "d"})
    url, headers, size = sent[0]
    assert url.startswith("https://relay.example.app/bucket/k/a.json?X-Amz-Signature=abc")      # same path and signature, only the host differs
    assert headers == {"content-type": "application/json", "x-amz-meta-sha256": "d"} and size == 100
    monkeypatch.setenv("R2_UPLOAD_RELAY", "off")
    assert relay.host() == "" and relay._via_relay("https://a.b/c?d=1") == "https://a.b/c?d=1"


def test_large_file_goes_in_parts_and_a_failed_part_aborts(monkeypatch, tmp_path):
    monkeypatch.setenv("R2_UPLOAD_RELAY", "relay.example.app")
    monkeypatch.setattr(relay, "SINGLE", 10); monkeypatch.setattr(relay, "PART", 10); monkeypatch.setattr(relay.time, "sleep", lambda s: None)
    path = tmp_path / "v.mp4"; path.write_bytes(b"y" * 25)
    sent = []
    monkeypatch.setattr(relay.httpx, "put", lambda url, content, headers, timeout: sent.append(len(content)) or types.SimpleNamespace(status_code=200, headers={"etag": f'"e{len(sent)}"'}))
    client = FakeClient()
    relay.put_file(client, "bucket", "k/v.mp4", path, content_type="video/mp4")
    assert sent == [10, 10, 5]
    done = [c for c in client.calls if c[0] == "complete"][0][1]
    assert [p["PartNumber"] for p in done["MultipartUpload"]["Parts"]] == [1, 2, 3] and done["MultipartUpload"]["Parts"][0]["ETag"] == '"e1"'
    monkeypatch.setattr(relay.httpx, "put", lambda url, content, headers, timeout: types.SimpleNamespace(status_code=403, headers={}, text="denied"))
    client = FakeClient()
    with pytest.raises(RuntimeError):
        relay.put_file(client, "bucket", "k/v.mp4", path)
    assert [c[0] for c in client.calls if c[0] in ("abort", "complete")] == ["abort"]


def test_a_finished_video_is_downloaded_in_ranges_through_the_relay(monkeypatch, tmp_path):
    import hashlib
    data = bytes(range(256)) * 10                                             # 2560 bytes
    monkeypatch.setenv("R2_UPLOAD_RELAY", "relay.example.app")
    monkeypatch.setattr(relay.time, "sleep", lambda s: None)
    fails = {"n": 1}
    seen = []

    def get(url, headers, timeout):
        seen.append((url.split("/")[2], headers["Range"]))
        if fails["n"]:
            fails["n"] -= 1
            raise relay.httpx.ReadTimeout("dropped")
        first, last = [int(x) for x in headers["Range"].removeprefix("bytes=").split("-")]
        return types.SimpleNamespace(status_code=206, content=data[first:last + 1])
    monkeypatch.setattr(relay.httpx, "get", get)

    class Client(FakeClient):
        def head_object(self, Bucket, Key): return {"ContentLength": len(data)}
    out = tmp_path / "candidate.mp4"
    result = relay.get_to_file(Client(), "bucket", "k/candidate.mp4", out, max_bytes=10_000, step=1000)
    assert out.read_bytes() == data and result == {"sha256": hashlib.sha256(data).hexdigest(), "size": 2560, "object_key": "k/candidate.mp4"}
    assert {host for host, _ in seen} == {"relay.example.app"} and len(seen) == 4        # 3 ranges, the first one retried once
    with pytest.raises(ValueError):
        relay.get_to_file(Client(), "bucket", "k", tmp_path / "big.mp4", max_bytes=100)
    assert not (tmp_path / "big.mp4").exists()
