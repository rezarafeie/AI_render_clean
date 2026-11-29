import hashlib, json, os, time
from types import SimpleNamespace

from app import media_archive, media_sweeper


class FakeClient:
    def __init__(self): self.objects = {}
    def head_object(self, Bucket, Key):
        if Key not in self.objects:
            from botocore.exceptions import ClientError
            raise ClientError({"Error": {"Code": "404"}}, "HeadObject")
        return {"ContentLength": len(self.objects[Key])}
    def upload_file(self, path, bucket, key, ExtraArgs=None, Config=None):
        self.objects[key] = open(path, "rb").read()
    def get_object(self, Bucket, Key, Range=None):
        data = self.objects[Key]
        return {"ContentLength": len(data), "Body": SimpleNamespace(iter_chunks=lambda **k: iter([data]), close=lambda: None)}


def setup(tmp_path, monkeypatch):
    client = FakeClient()
    monkeypatch.setattr(media_archive.settings, "JOBS_DIR", str(tmp_path))
    monkeypatch.setattr(media_sweeper.settings, "JOBS_DIR", str(tmp_path))
    monkeypatch.setattr(media_archive, "_store", lambda: SimpleNamespace(bucket="b", client=client))
    return client


def old(path, age=3600):
    t = time.time() - age
    os.utime(path, (t, t))


def test_archive_verifies_writes_receipt_then_removes_and_restores(tmp_path, monkeypatch):
    client = setup(tmp_path, monkeypatch)
    video = tmp_path / "studio" / "7" / "c1" / "attachments" / "clip.mp4"
    video.parent.mkdir(parents=True)
    video.write_bytes(b"x" * 5000)
    old(video)
    totals = media_sweeper.archive_all(apply=True)
    assert totals["archived"] == 1 and not video.exists()
    assert media_archive.receipt(video, "7") and not media_archive.receipt(video, "8")
    assert media_archive.materialize(video, "7").read_bytes() == b"x" * 5000
    key = next(iter(client.objects))
    assert key.startswith("media-archive/v1/" + hashlib.sha256(b"7").hexdigest())


def test_young_and_dry_run_files_are_never_touched(tmp_path, monkeypatch):
    setup(tmp_path, monkeypatch)
    young = tmp_path / "studio" / "7" / "c1" / "attachments" / "new.mp4"
    young.parent.mkdir(parents=True)
    young.write_bytes(b"y" * 100)
    assert media_sweeper.archive_all(apply=True)["archived"] == 0 and young.exists()
    old(young)
    assert media_sweeper.archive_all(apply=False)["archived"] == 1 and young.exists()
    assert not young.with_name("new.mp4.r2.json").exists()


def test_a_bad_upload_keeps_the_local_file(tmp_path, monkeypatch):
    client = setup(tmp_path, monkeypatch)
    client.upload_file = lambda path, bucket, key, **k: client.objects.__setitem__(key, b"short")
    video = tmp_path / "studio" / "7" / "c1" / "attachments" / "clip.mp4"
    video.parent.mkdir(parents=True)
    video.write_bytes(b"z" * 5000)
    old(video)
    media_sweeper.archive_all(apply=True)
    assert video.exists() and not video.with_name("clip.mp4.r2.json").exists()


def test_scratch_goes_only_for_idle_films(tmp_path, monkeypatch):
    setup(tmp_path, monkeypatch)
    for name, status in (("done", "completed"), ("busy", "rendering")):
        film = tmp_path / "studio" / "7" / "c1" / "motion" / name
        (film / "v1" / ".cache" / "webpack").mkdir(parents=True)
        (film / "v1" / ".cache" / "webpack" / "a.pack").write_bytes(b"p" * 1000)
        (film / "v1" / "out").mkdir()
        (film / "v1" / "out" / "video.mp4").write_bytes(b"o")
        (film / "v1" / "motion.mp4").write_bytes(b"final")
        (film / "motion.json").write_text(json.dumps({"status": status}))
        old(film / "motion.json", 5 * 3600)
    out = media_sweeper.scratch_all(apply=True)
    base = tmp_path / "studio" / "7" / "c1" / "motion"
    assert not (base / "done" / "v1" / ".cache").exists() and not (base / "done" / "v1" / "out").exists()
    assert (base / "done" / "v1" / "motion.mp4").exists()
    assert (base / "busy" / "v1" / ".cache").exists() and (base / "busy" / "v1" / "out").exists()


def test_a_leftover_lock_file_does_not_block_archiving(tmp_path, monkeypatch):
    setup(tmp_path, monkeypatch)
    video = tmp_path / "studio" / "7" / "c1" / "attachments" / "clip.mp4"
    video.parent.mkdir(parents=True)
    video.write_bytes(b"k" * 3000)
    video.with_name("clip.mp4.r2.lock").write_text("")
    old(video)
    assert media_sweeper.archive_all(apply=True)["archived"] == 1 and not video.exists()


def test_a_jobs_raw_video_stays_while_the_job_is_recent(tmp_path, monkeypatch):
    from app import jobs
    setup(tmp_path, monkeypatch)
    monkeypatch.setattr(jobs, "get_job", lambda name: SimpleNamespace(user_id="3"))
    raw = tmp_path / "abc123abc123" / "raw" / "source.mp4"
    export = tmp_path / "abc123abc123" / "exports" / "out.mp4"
    for path in (raw, export):
        path.parent.mkdir(parents=True)
        path.write_bytes(b"v" * 2000)
        old(path)                                          # quiet for an hour, but the folder is not idle for a week
    media_sweeper.archive_all(apply=True)
    assert raw.exists() and not export.exists()            # the finished export goes, the source a running job may still read stays
    for current, dirs, files in os.walk(raw.parent.parent):   # the whole folder, the export's new receipt included, idle for more than a week
        for name in [*dirs, *files, "."]:
            old(os.path.join(current, name), 8 * 86400)
    media_sweeper.archive_all(apply=True)
    assert not raw.exists()
