"""Update checks with synthetic releases and an in-memory panel. No listener or game."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from backend import runtime, updates
from backend.main import create_app
from backend.models.schemas import Settings, UpdateOptions
from backend.preferences import Preferences
from backend.updates import API, RELEASES, UpdateChecker, fetch_release, release_version


def test_beta_receives_the_matching_stable_but_never_a_preview_or_downgrade():
    assert updates.newer_stable("0.16.0", "0.16.0b1")
    assert not updates.newer_stable("0.15.2", "0.16.0b1")
    assert not updates.newer_stable("0.16.0", "0.16.0")
    with pytest.raises(ValueError):
        updates.newer_stable("0.16.0b2", "0.16.0b1")
    with pytest.raises(ValueError):
        release_version({**release("v0.16.0-beta.1"), "prerelease": True})


def release(tag="v1.10.0"):
    name = "AramMayhem-Pilot.exe"
    return {
        "tag_name": tag,
        "draft": False,
        "prerelease": False,
        "html_url": f"{RELEASES}/tag/{tag}",
        "assets": [
            {
                "name": name,
                "state": "uploaded",
                "size": 81234,
                "browser_download_url": f"{RELEASES}/download/{tag}/{name}",
            }
        ],
    }


@pytest.mark.parametrize(
    "tag",
    ["v1.0", "v01.0.3", "v1.1.0-rc", "1.0.0", "v\uff11.0.0", "v2.3.4?x", "v1.2.3\n", "v123456.0.0"],
)
def test_reject_non_release_tags(tag):
    with pytest.raises(ValueError):
        release_version(release(tag))


@pytest.mark.parametrize(
    "change",
    [
        {"draft": True},
        {"prerelease": True},
        {"prerelease": "false"},
        {"assets": []},
        {"html_url": "https://example.invalid/releases/tag/v1.10.0"},
        {"tag_name": "v1.10.1"},
    ],
)
def test_only_complete_stable_releases(change):
    with pytest.raises(ValueError):
        release_version({**release(), **change})


@pytest.mark.parametrize(
    "change",
    [
        {"state": "new"},
        {"size": 0},
        {"size": True},
        {"name": "AramMayhem-Pilot.exe.cmd"},
        {"browser_download_url": "https://example.invalid/AramMayhem-Pilot.exe"},
    ],
)
def test_require_matching_windows_asset(change):
    data = release()
    data["assets"][0].update(change)
    with pytest.raises(ValueError):
        release_version(data)


async def test_one_public_metadata_get_only(monkeypatch):
    requests = []
    monkeypatch.setenv("GITHUB_TOKEN", "test-not-for-network")

    def handle(request):
        requests.append(request)
        return httpx.Response(200, json={**release(), "body": "<script>invalid</script>"})

    assert await fetch_release(transport=httpx.MockTransport(handle)) == "1.10.0"
    assert len(requests) == 1
    request = requests[0]
    assert str(request.url) == API
    assert request.method == "GET" and not request.content
    assert not {"authorization", "cookie", "x-pilot-token"} & set(request.headers)
    assert request.headers["user-agent"] == "AramMayhem-Pilot"


@pytest.mark.parametrize("status", [302, 403, 404, 429, 500, 503])
async def test_error_or_redirect_does_not_follow(status):
    def handle(request):
        assert str(request.url) == API
        return httpx.Response(status, headers={"location": "https://example.invalid"})

    with pytest.raises(httpx.HTTPStatusError):
        await fetch_release(transport=httpx.MockTransport(handle))


async def test_bounded_response_and_deadline(monkeypatch):
    for bad in [b"not json", b" " * updates.MAX_BYTES + json.dumps(release()).encode()]:
        transport = httpx.MockTransport(lambda request, data=bad: httpx.Response(200, content=data))
        with pytest.raises(ValueError):
            await fetch_release(transport=transport)

    async def stalled(request):
        await asyncio.Event().wait()

    monkeypatch.setattr(updates, "DEADLINE", 0.05)
    with pytest.raises(TimeoutError):
        await fetch_release(transport=httpx.MockTransport(stalled))


def test_opt_out_is_persistent_without_changing_other_settings(tmp_path):
    profile = Preferences(tmp_path)
    assert profile.read_updates()
    profile.save_updates(UpdateOptions(enabled=False))
    assert not Preferences(tmp_path).read_updates()
    assert not profile.settings.exists() and not profile.env.exists()
    profile.updates.write_bytes(b'{"enabled":"yes"}')
    assert not profile.read_updates()
    profile.save_updates(UpdateOptions(enabled=True))
    assert profile.read_updates()


async def settle(checker):
    if checker._task:
        await asyncio.wait_for(asyncio.shield(checker._task), 2)
    await asyncio.sleep(0)
    assert not checker.view()["checking"]


async def test_timer_24h_cache_restart_numeric_comparison_and_manual_check(tmp_path, monkeypatch):
    now = 1800000000
    monkeypatch.setattr(updates, "time", SimpleNamespace(time=lambda: now))
    monkeypatch.setattr(updates, "CURRENT", "1.9.0")
    download = AsyncMock(return_value="1.10.0")
    monkeypatch.setattr(updates, "fetch_release", download)
    checker = UpdateChecker(tmp_path, True, lambda: None)
    checker.start()
    assert not download.called
    assert checker._timer.when() > asyncio.get_running_loop().time()
    # Fire the scheduled callback without waiting for wall time to elapse.
    checker._timer.cancel()
    checker._due()
    for _ in range(20):
        checker.check()
    await settle(checker)
    assert download.await_count == 1 and checker.view()["available"]
    await checker.close()
    assert checker._timer is None
    now += updates.INTERVAL - 1
    second = UpdateChecker(tmp_path, True, lambda: None)
    assert second.view()["available"] and second.view()["latest"] == "1.10.0"
    second.start()
    second._timer.cancel()
    second._due()
    assert second._task is None
    now += 1
    second._timer.cancel()
    second._due()
    await settle(second)
    assert download.await_count == 2
    monkeypatch.setattr(updates, "CURRENT", "1.10.0")
    assert not second.view()["available"]
    monkeypatch.setattr(updates, "CURRENT", "2.0.0")
    assert not second.view()["available"]
    second.configure(False)
    assert second._timer is None
    second.check()
    await settle(second)
    assert download.await_count == 3 and second._timer is None
    await second.close()


async def test_opt_out_and_shutdown_cancel_background_requests(tmp_path, monkeypatch):
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def stalled():
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    monkeypatch.setattr(updates, "fetch_release", stalled)
    monkeypatch.setattr(updates, "START_DELAY", 0.001)
    checker = UpdateChecker(tmp_path, False, lambda: None)
    checker.start()
    assert checker._timer is None
    for shutdown in (False, True):
        started.clear()
        cancelled.clear()
        checker.configure(True)
        await asyncio.wait_for(started.wait(), 1)
        assert checker.view()["checking"]
        if shutdown:
            await checker.close()
        else:
            checker.configure(False)
        await asyncio.wait_for(cancelled.wait(), 1)
        await asyncio.sleep(0)
        assert not checker.view()["checking"] and not checker.view()["failed"]
        assert not checker.path.exists() and checker._timer is None


async def test_offline_keeps_last_result_and_respects_cooldown(tmp_path, monkeypatch):
    now = 1800000000
    monkeypatch.setattr(updates, "time", SimpleNamespace(time=lambda: now))
    fetch = AsyncMock(side_effect=["1.0.0", httpx.ConnectError("offline"), TimeoutError()])
    monkeypatch.setattr(updates, "fetch_release", fetch)
    checker = UpdateChecker(tmp_path, True, lambda: None)
    checker.check()
    await settle(checker)
    now += 60
    checker.check()
    await settle(checker)
    assert checker.view()["failed"]
    assert checker.view()["latest"] == "1.0.0"
    assert checker.view()["checked_at"] == now - 60
    await checker.close()
    restarted = UpdateChecker(tmp_path, True, lambda: None)
    restarted.start()
    restarted._timer.cancel()
    restarted._due()
    assert restarted.view()["failed"] and restarted._task is None
    restarted.check()
    await settle(restarted)
    assert restarted.view()["failed"] and fetch.await_count == 3
    await restarted.close()


async def test_bad_cache_and_read_only_disk_do_not_break_checks(tmp_path, monkeypatch):
    checker = UpdateChecker(tmp_path, True, lambda: None)
    checker.path.parent.mkdir()
    for data in (b"{bad", b"0" * 2000, b'{"checked_at":5,"attempted_at":5,"latest":"../../"}'):
        checker.path.write_bytes(data)
        checker = UpdateChecker(tmp_path, True, lambda: None)
        assert checker.view()["latest"] is None
    monkeypatch.setattr(updates, "fetch_release", AsyncMock(return_value="1.2.3"))

    def readonly(*args):
        raise PermissionError

    monkeypatch.setattr(updates, "_replace", readonly)
    checker.check()
    await settle(checker)
    assert checker.view()["latest"] == "1.2.3"
    await checker.close()


@pytest.mark.parametrize("demo", [False, True])
async def test_panel_authorization_async_push_and_demo_isolation(tmp_path, monkeypatch, demo):
    monkeypatch.setattr(runtime, "PROFILE", tmp_path)
    started, finish = asyncio.Event(), asyncio.Event()

    async def delay():
        started.set()
        await finish.wait()
        return "42.0.0"

    monkeypatch.setattr(updates, "fetch_release", delay)
    services = SimpleNamespace(
        db={"seq": 1, "patch": "26.1", "snapshot_at": "test"},
        advisor=SimpleNamespace(cards={}),
    )
    pilot = runtime.Runtime(Settings(), demo, services)
    panel = create_app(runtime=pilot)
    panel.state.pilot = pilot  # In-memory dispatch only. Never begin the server or collectors.
    queue = asyncio.Queue(maxsize=1)
    pilot.listeners.add(queue)
    origin = "http://127.0.0.1:8765"
    check = "/api/update/check"
    settings = "/api/update/settings"
    body = {"enabled": False}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(panel), base_url=origin, headers={"Origin": origin}
    ) as client:
        for path in (check, settings):
            assert (await client.post(path, json=body)).status_code == 403
        session = await client.get("/api/panel", headers={"X-Pilot-Panel": "1"})
        client.headers["X-Pilot-Token"] = session.json()["token"]
        assert (
            await client.post(check, json={}, headers={"Origin": "https://example.invalid"})
        ).status_code == 403
        assert (await client.post(settings, json={"enabled": "false"})).status_code == 422
        assert (
            await client.post(settings, json={**body, "url": "https://example.invalid"})
        ).status_code == 422
        result = await client.post(settings, json=body)
        if demo:
            assert result.status_code == 422
            assert (await client.post(check, json={})).status_code == 409
            assert not started.is_set() and not pilot.preferences.updates.exists()
        else:
            assert not result.json()["state"]["update"]["enabled"]
            assert not Preferences(tmp_path).read_updates()
            before = pilot.snapshot["state"]
            reply = await asyncio.wait_for(client.post(check, json={}), 1)
            assert reply.status_code == 202 and reply.json()["state"]["update"]["checking"]
            assert started.is_set()
            snapshot = (await client.get("/api/state")).json()
            assert snapshot["state"]["update"]["checking"]
            assert not snapshot["state"]["sync"]["running"]
            finish.set()
            await settle(pilot.updater)
            final = queue.get_nowait()
            assert final["revision"] > snapshot["revision"]
            assert final["state"]["update"]["available"]
            assert all(final["state"][k] == v for k, v in before.items() if k != "update")
            assert (await client.post(settings, json={"enabled": True})).status_code == 200
            assert Preferences(tmp_path).read_updates()
    await pilot.close()
