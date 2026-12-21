"""No game, real endpoints, user data, subprocesses or listening sockets."""

import asyncio
import hashlib
import io
import json
import os
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from backend import data_sync, refresh, runtime, sources
from backend.main import create_app
from backend.models.schemas import Settings
from backend.progress import Progress, SyncError


def digest(body):
    return hashlib.sha256(body).hexdigest()


def files():
    names = ["augments.json", "heroes.json", "hero_augments.json"]
    for tier in ("casual", "mid", "high"):
        names.extend(f"bands/{tier}/{name}.json" for name in ("heroes", "hero_augments"))
    meta = {
        "patch": "16.24",
        "mode": "normal",
        "schema_version": 1,
        "files": dict.fromkeys(names, digest(b"{}")),
    }
    body = json.dumps(meta).encode()
    latest = {
        "path": "patches/16.24/normal",
        "patch": "16.24",
        "seq": 28,
        "mode": "normal",
        "files": {k: {"sha256": v} for k, v in meta["files"].items()},
    }
    latest["files"]["meta.json"] = {"sha256": digest(body)}
    return latest, body


@pytest.mark.parametrize("failure", ["connect", "read", "html", "redirect", "large"])
def test_alternate_uses_same_verified_tag_for_all_stats(failure):
    latest, meta = files()
    seen = []
    reports = []

    def reply(request):
        url = request.url
        seen.append(url.host)
        assert not request.headers.get("Authorization")
        if url.host == "raw.githubusercontent.com":
            assert url.path.endswith("/main/latest.json")
            assert request.extensions["timeout"]["connect"] <= 2
            assert request.extensions["timeout"]["read"] <= 3
            if failure == "connect":
                raise httpx.ConnectTimeout("private-proxy")
            if failure == "read":
                raise httpx.ReadTimeout("private-proxy")
            if failure == "html":
                return httpx.Response(200, text="<html>login</html>")
            if failure == "large":
                return httpx.Response(200, content=b" " * sources.MANIFEST_LIMIT + b"{}")
            return httpx.Response(302, headers={"Location": "https://example.invalid/next"})
        if url.host == "raw.communitydragon.org":
            return httpx.Response(200, json={})
        assert url.host == "gh-proxy.org"
        assert url.path.startswith("/https://raw.githubusercontent.com/czgreat/aramhex-data/")
        assert not url.query
        if url.path.endswith("/latest.json"):
            assert url.path.endswith("/main/latest.json")
            return httpx.Response(200, json=latest)
        assert "/data-v28/patches/16.24/normal/" in url.path
        return httpx.Response(200, content=meta if url.path.endswith("/meta.json") else b"{}")

    with httpx.Client(transport=httpx.MockTransport(reply), follow_redirects=True) as client:
        result = sources.fetch_sources(client, reports.append)
    assert result["latest"] == latest
    assert seen.count("raw.githubusercontent.com") == 1
    assert seen.count("gh-proxy.org") == 2 + len(result["meta"]["files"])
    assert seen.count("raw.communitydragon.org") == len(sources.STATIC)
    assert [(step.done, step.source) for step in reports if step.stage == "meta"] == [
        (0, "raw"),
        (0, "proxy"),
        (1, "proxy"),
        (2, ""),
    ]
    assert "GH-Proxy" in reports[1].message
    assert [step.percent for step in reports] == sorted(step.percent for step in reports)


@pytest.mark.parametrize("corrupt", ["meta.json", "hero_augments.json"])
def test_fallback_cannot_bypass_checksum(corrupt):
    latest, meta = files()
    attempted = []

    def reply(request):
        if request.url.path.endswith("/latest.json"):
            return httpx.Response(200, json=latest)
        if request.url.path.endswith("/normal/" + corrupt):
            attempted.append(request.url.host)
            if request.url.host == "raw.githubusercontent.com":
                raise httpx.ConnectError("offline")
            return httpx.Response(200, json={"other": "untrusted"})
        return httpx.Response(
            200, content=meta if request.url.path.endswith("meta.json") else b"{}"
        )

    with (
        httpx.Client(transport=httpx.MockTransport(reply)) as client,
        pytest.raises(SyncError, match="校验失败"),
    ):
        sources.fetch_sources(client)
    assert attempted == ["raw.githubusercontent.com", "gh-proxy.org", "api.github.com"]


@pytest.mark.parametrize("limited", [True, False])
def test_all_endpoints_fail_once_each(limited):
    attempts = []

    def reply(request):
        attempts.append(request.url.host)
        if limited and request.url.host == "api.github.com":
            return httpx.Response(403, headers={"x-ratelimit-remaining": "0"})
        raise httpx.ReadTimeout("private-proxy")

    with (
        httpx.Client(transport=httpx.MockTransport(reply)) as client,
        pytest.raises(SyncError) as err,
    ):
        sources.fetch_sources(client)
    assert err.value.code == ("limit" if limited else "timeout")
    assert attempts == ["raw.githubusercontent.com", "gh-proxy.org", "api.github.com"]
    assert "private-proxy" not in str(err.value)


@pytest.mark.parametrize("first", ["proxy", "api"])
def test_retry_can_skip_blocked_raw_dns_entirely(first):
    latest, meta = files()

    def reply(request):
        assert request.url.host == {"proxy": "gh-proxy.org", "api": "api.github.com"}[first]
        if request.url.path.endswith("/latest.json"):
            return httpx.Response(200, json=latest)
        return httpx.Response(200, content=meta)

    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        assert sources.fetch_manifest(client, first=first) == (latest, json.loads(meta), first)


@pytest.mark.parametrize("failure", ["redirect", "path", "checksum", "mode", "patch"])
def test_proxy_is_public_only_and_api_recovers_from_bad_responses(failure):
    latest, meta = files()
    seen = []

    def reply(request):
        url = request.url
        seen.append(url.host)
        assert "authorization" not in request.headers and "cookie" not in request.headers
        assert "secret" not in str(url) and "x-private" not in request.headers
        if url.host == "raw.githubusercontent.com":
            raise httpx.ConnectError("offline")
        if url.host == "gh-proxy.org":
            assert str(url) == f"https://gh-proxy.org/{sources.GITHUB}/main/latest.json"
            if failure == "redirect":
                return httpx.Response(302, headers={"Location": "https://example.invalid/next"})
            change = {
                "path": {"path": "patches/16.24/normal/../../other"},
                "checksum": {"files": {"meta.json": {"sha256": "bad"}}},
                "mode": {"mode": "other"},
                "patch": {"patch": "16.23"},
            }[failure]
            return httpx.Response(200, json={**latest, **change})
        assert url.host == "api.github.com"
        assert request.headers["accept"] == "application/vnd.github.raw+json"
        assert url.path.startswith("/repos/czgreat/aramhex-data/contents/")
        if url.path.endswith("/latest.json"):
            assert url.params["ref"] == "main"
            return httpx.Response(200, json=latest)
        assert url.params["ref"] == "data-v28"
        assert url.path.endswith("/patches/16.24/normal/meta.json")
        return httpx.Response(200, content=meta)

    with httpx.Client(
        transport=httpx.MockTransport(reply),
        auth=("mock", "mock"),
        cookies={"session": "mock"},
        params={"secret": "mock"},
        headers={"X-Private": "mock"},
        follow_redirects=True,
    ) as client:
        assert sources.fetch_manifest(client) == (latest, json.loads(meta), "api")
    assert seen == ["raw.githubusercontent.com", "gh-proxy.org", "api.github.com", "api.github.com"]


def test_table_can_fall_back_without_changing_the_verified_batch():
    latest, meta = files()
    seen = []

    def reply(request):
        url = request.url
        if url.path.endswith("/latest.json"):
            return httpx.Response(200, json=latest)
        if url.path.endswith("/meta.json"):
            return httpx.Response(200, content=meta)
        if url.path.endswith("/normal/augments.json"):
            seen.append(url.host)
            if url.host == "raw.githubusercontent.com":
                return httpx.Response(503)
            assert str(url) == f"{sources.GH_PROXY}/data-v28/patches/16.24/normal/augments.json"
        else:
            assert url.host != "gh-proxy.org"
        return httpx.Response(200, content=b"{}")

    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        assert sources.fetch_sources(client)["augments.json"] == {}
    assert seen == ["raw.githubusercontent.com", "gh-proxy.org"]


def test_oversized_proxy_table_is_rejected_before_json_decode(monkeypatch):
    monkeypatch.setattr(sources, "TABLE_LIMIT", 8)
    body = b" " * 8 + b"{}"

    def reply(request):
        if request.url.host == "gh-proxy.org":
            return httpx.Response(200, content=body)
        raise httpx.ConnectError("offline")

    with (
        httpx.Client(transport=httpx.MockTransport(reply)) as client,
        pytest.raises(SyncError) as err,
    ):
        sources.github_json(
            client, "data-v28", "patches/16.24/normal/heroes.json", digest(body), first="proxy"
        )
    assert err.value.code == "invalid"


def test_recent_recheck_skips_only_the_verified_unchanged_batch(tmp_path, monkeypatch):
    latest, body = files()
    meta = {**json.loads(body), "snapshot_at": "test"}
    path = tmp_path / "cache.json"
    cached = {
        "schema": data_sync.SCHEMA,
        "mode": "normal",
        "pool": "KIWI",
        "seq": latest["seq"],
        "patch": meta["patch"],
        "snapshot_at": "test",
        "meta_sha256": digest(body),
        "champions": {"1": {}},
        "items": {"1": {"available": True}},
        "augments": {"1": {"id": "1", "description": "测试", "rarity": "Silver"}},
        "excluded_augments": {},
        "core_builds": {},
        "high_core_builds": {},
        "tiers": {
            tier: {
                "heroes": {"1": {"games": 1, "wins": 0, "win_rate": 0, "low_sample": True}},
                "hero_augments": {"1": {}},
            }
            for tier in sources.TIERS
        },
    }
    data_sync.save_db(cached, path)
    modified = path.stat().st_mtime_ns
    check = Mock(return_value=(latest, meta, "raw"))
    full = Mock(side_effect=SyncError("network"))
    monkeypatch.setattr(data_sync, "fetch_manifest", check)
    monkeypatch.setattr(data_sync, "fetch_sources", full)
    assert data_sync.sync(path, reuse_recent=True) == cached
    check.assert_called_once()
    full.assert_not_called()
    assert path.stat().st_mtime_ns == modified
    with pytest.raises(SyncError):
        data_sync.sync(path)  # explicit command line refresh is always available
    full.assert_called_once()
    for key in ("seq", "patch", "snapshot_at", "meta_sha256", "schema"):
        path.write_text(json.dumps({**cached, key: "changed"}))
        assert data_sync.recent_snapshot(path, latest, meta) is None
    path.write_bytes(b"{")
    assert data_sync.recent_snapshot(path, latest, meta) is None
    data_sync.save_db(cached, path)
    expired = time.time() - data_sync.REUSE_SECONDS - 1
    os.utime(path, (expired, expired))
    assert data_sync.recent_snapshot(path, latest, meta) is None


def worker_pipe(monkeypatch, *, live=True):
    stream = asyncio.StreamReader()
    proc = SimpleNamespace(
        returncode=None if live else 0,
        stdout=stream,
        wait=AsyncMock(return_value=0),
        kill=Mock(),
        communicate=AsyncMock(),
    )
    monkeypatch.setattr(refresh.asyncio, "create_subprocess_exec", AsyncMock(return_value=proc))
    return proc


@pytest.mark.parametrize("first", ["raw", "proxy", "api"])
async def test_sync_worker_does_not_inherit_desktop_shutdown_pipe(monkeypatch, first):
    proc = worker_pipe(monkeypatch, live=False)
    proc.stdout.feed_data(b'[null,["meta",2,2,""]]\n')
    proc.stdout.feed_eof()
    current = {"seq": 1}
    assert await refresh.refresh(current, first=first) is current
    start = refresh.asyncio.create_subprocess_exec
    start.assert_awaited_once()
    assert start.await_args.kwargs.get("stdin") == asyncio.subprocess.DEVNULL


async def test_worker_only_sends_safe_diagnostic(monkeypatch):
    proc = worker_pipe(monkeypatch, live=False)
    out = io.BytesIO()
    monkeypatch.setattr(
        refresh,
        "sys",
        SimpleNamespace(executable="never-start", stdout=SimpleNamespace(buffer=out)),
    )
    monkeypatch.setattr(refresh, "snapshot_hash", lambda: None)

    def fail(*, progress, reuse_recent, first):
        assert reuse_recent and first == "api"
        progress(Progress("meta", 0, 2, "api"))
        raise SyncError("network") from httpx.ConnectError("private-proxy")

    monkeypatch.setattr(refresh, "sync", fail)
    refresh.worker(1, first="api")
    assert b"private-proxy" not in out.getvalue()
    proc.stdout.feed_data(out.getvalue())
    proc.stdout.feed_eof()
    steps = []
    with pytest.raises(SyncError, match="GitHub"):
        await refresh.refresh({"seq": 1}, steps.append)
    assert steps == [Progress("meta", 0, 2, "api")]


@pytest.fixture
def pilot(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "PROFILE", tmp_path)
    services = SimpleNamespace(
        db={"seq": 1, "patch": "test", "snapshot_at": "test"},
        advisor=SimpleNamespace(cards={}),
        assets={},
    )
    return runtime.Runtime(Settings(), True, services)


async def test_no_worker_progress_reports_startup_instead_of_network_error(pilot, monkeypatch):
    proc = worker_pipe(monkeypatch)
    monkeypatch.setattr(refresh, "CHECK_SECONDS", 0.03)
    pilot.request_sync()
    assert "启动同步进程" in pilot.sync_status["message"]
    await asyncio.wait_for(pilot._sync_task, 1)
    proc.kill.assert_called_once()
    assert "启动超时" in pilot.sync_status["message"]
    assert "网络" not in pilot.sync_status["message"]
    assert pilot.sync_status["failed"] and not pilot.sync_status["running"]
    await pilot.close()


@pytest.mark.parametrize("done", [0, 1])
@pytest.mark.parametrize(("last", "retry"), [("raw", "proxy"), ("proxy", "api"), ("api", "raw")])
async def test_check_has_one_deadline_and_releases_button(pilot, monkeypatch, done, last, retry):
    proc = worker_pipe(monkeypatch)
    old = pilot.svc
    assert refresh.CHECK_SECONDS == 15
    monkeypatch.setattr(refresh, "CHECK_SECONDS", 0.06)
    pilot.request_sync()
    task = pilot._sync_task
    for _ in range(3):
        proc.stdout.feed_data(json.dumps([None, ["meta", done, 2, last]]).encode() + b"\n")
        await asyncio.sleep(0.005)
    await asyncio.wait_for(task, 0.5)
    proc.kill.assert_called_once()
    proc.communicate.assert_awaited_once()
    assert not pilot.sync_status["running"] and pilot.sync_status["failed"]
    assert "版本检查超时" in pilot.sync_status["message"]
    assert pilot.svc is old
    assert refresh.asyncio.create_subprocess_exec.call_args.args[-1] == "raw"
    pilot.request_sync()
    assert pilot.sync_status["running"]
    await asyncio.sleep(0)
    assert refresh.asyncio.create_subprocess_exec.call_args.args[-1] == retry
    await pilot.cancel_check()
    assert not pilot.sync_status["running"] and not pilot.sync_status["failed"]
    await pilot.close()


async def test_cancel_before_worker_starts_is_safe(pilot, monkeypatch):
    proc = worker_pipe(monkeypatch)
    pilot.request_sync()
    await pilot.cancel_check()
    assert not pilot.sync_status["running"] and not pilot.sync_status["failed"]
    proc.kill.assert_not_called()
    await pilot.close()


async def test_worker_ending_before_metadata_check_is_not_success(pilot, monkeypatch):
    proc = worker_pipe(monkeypatch, live=False)
    proc.stdout.feed_eof()
    pilot.request_sync()
    await pilot._sync_task
    assert pilot.sync_status["failed"] and not pilot.sync_status["running"]
    assert "本地" in pilot.sync_status["message"]
    await pilot.close()


async def test_bulk_download_has_separate_deadline_and_no_late_cancel(pilot, monkeypatch):
    proc = worker_pipe(monkeypatch, live=False)
    monkeypatch.setattr(refresh, "CHECK_SECONDS", 0.02)
    monkeypatch.setattr(runtime, "cache_assets", lambda data, progress: (1, 1))
    monkeypatch.setattr(runtime, "manifest", lambda _: {})
    proc.stdout.feed_data(b'[null,["meta",2,2]]\n[null,["tables",1,20]]\n')
    pilot.request_sync()
    task = pilot._sync_task
    await asyncio.sleep(0.06)
    await pilot.cancel_check()
    assert pilot.sync_status["stage"] == "tables"
    proc.stdout.feed_data(b'[null,["load",0,1]]\n')
    proc.stdout.feed_eof()
    await asyncio.wait_for(task, 1)
    assert pilot.sync_status["percent"] == 100
    proc.kill.assert_not_called()
    await pilot.close()


async def test_cancel_via_local_panel_cleans_worker_and_can_retry(pilot, monkeypatch):
    proc = worker_pipe(monkeypatch)
    app = create_app(runtime=pilot)
    app.state.pilot = pilot
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://127.0.0.1:8765"
    ) as client:
        assert (await client.post("/api/sync")).status_code == 202
        foreign = {"Origin": "https://example.invalid"}
        assert (await client.post("/api/sync/cancel", headers=foreign)).status_code == 403
        result = (await client.post("/api/sync/cancel")).json()["state"]["sync"]
        assert not result["running"] and "已取消" in result["message"]
        proc.kill.assert_called_once()
        proc.communicate.assert_awaited_once()
        assert (await client.post("/api/sync")).json()["state"]["sync"]["running"]
        await client.post("/api/sync/cancel")
    await pilot.close()


async def test_unexpected_error_never_locks_panel(pilot, monkeypatch):
    monkeypatch.setattr(runtime, "refresh", AsyncMock(side_effect=AttributeError("private path")))
    pilot.request_sync()
    await asyncio.gather(pilot._sync_task, return_exceptions=True)
    assert not pilot.sync_status["running"] and pilot.sync_status["failed"]
    assert "private" not in pilot.sync_status["message"]
    await pilot.close()
