import hashlib

import httpx
import pytest

from app.render_cloud.contracts import RenderSpec
from app.render_cloud.coordinator import Limits, provision
from app.render_cloud.ledger import Ledger
from app.render_cloud.policy import Flags
from app.render_cloud.provider import ProviderError, RunPod

IMAGE = 'registry/worker@sha256:' + 'a' * 64


def _spec():
    return RenderSpec(job_id='render-1', project_id='project', user_id='user', engine='hyperframes_page', entrypoint='index.html',
                      assets=[{'path': 'index.html', 'sha256': hashlib.sha256(b'page').hexdigest(), 'size': 4}],
                      duration_seconds=30, fps=30, width=1080, height=1920, timeout_seconds=900, workspace_bytes=1024**2)


def _expiring_first_claim(monkeypatch):
    original = Ledger.claim
    calls = []

    def claim(self, job_id, user, owner, seconds=90):
        calls.append(owner)
        return original(self, job_id, user, owner, seconds=-1 if len(calls) == 1 else seconds)   # the first lease has already run out
    monkeypatch.setattr(Ledger, 'claim', claim)
    return calls


def _provision(ledger, provider, bootstrap):
    return provision(_spec(), ledger=ledger, provider=provider, flags=Flags(enable_cloud_render=True, enable_runpod_cpu=True), admin=True,
                     backend='runpod_cpu', estimate=.2, limits=Limits(), image=IMAGE, hardware_ids=['cpu'], deployment='test', bootstrap=bootstrap)


def test_a_slow_staging_renews_the_lease_and_the_pod_is_created(tmp_path, monkeypatch):
    ledger = Ledger(tmp_path / 'ledger.db')
    _expiring_first_claim(monkeypatch)
    posts = []
    provider = RunPod('key', transport=httpx.MockTransport(lambda request: posts.append(request) or httpx.Response(200, json={'id': 'pod1'})))
    assert _provision(ledger, provider, lambda token: 'https://storage.test/signed')['pod_id'] == 'pod1'
    assert len(posts) == 1


def test_a_job_taken_over_during_staging_creates_no_pod(tmp_path, monkeypatch):
    ledger = Ledger(tmp_path / 'ledger.db')
    _expiring_first_claim(monkeypatch)
    posts = []
    provider = RunPod('key', transport=httpx.MockTransport(lambda request: posts.append(request) or httpx.Response(200, json={'id': 'pod1'})))

    def bootstrap(token):
        Ledger.claim(ledger, 'render-1', 'user', 'another-coordinator', seconds=300)    # took the expired lease while this one was staging
        return 'https://storage.test/signed'
    with pytest.raises(ProviderError):
        _provision(ledger, provider, bootstrap)
    assert posts == [] and ledger.get('render-1', 'user')['state'] == 'failed'
