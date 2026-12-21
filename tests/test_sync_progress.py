"""Progress across the data worker, the asset pool and local snapshots. No external I/O."""

import asyncio
import hashlib
import io
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from backend import assets, prepare_data, refresh, runtime, sources
from backend.models.schemas import Settings
from backend.progress import Progress


def test_real_file_counts_from_validated_downloads():
    tables = ["augments.json"]
    for tier in sources.TIERS:
        prefix = "" if tier == "all" else f"bands/{tier}/"
        tables.extend(prefix + name + ".json" for name in ("heroes", "hero_augments"))
    digest = hashlib.sha256(b"{}").hexdigest()
    meta = {
        "patch": "16.24",
        "schema_version": 1,
        "mode": "normal",
        "files": dict.fromkeys(tables, digest),
    }
    files = {name: {"sha256": digest} for name in tables}
    body = json.dumps(meta).encode()
    files["meta.json"] = {"sha256": hashlib.sha256(body).hexdigest()}
    latest = {
        "files": files,
        "patch": "16.24",
        "mode": "normal",
        "seq": 1,
        "path": "patches/16.24/normal",
    }

    def reply(request):
        if request.url.path.endswith("/latest.json"):
            return httpx.Response(200, json=latest)
        if request.url.path.endswith("/meta.json"):
            return httpx.Response(200, content=body)
        return httpx.Response(200, content=b"{}")

    steps = []
    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        result = sources.fetch_sources(client, steps.append)
    expected = len(sources.STATIC) + len(tables)
    assert len(result) == expected + 2
    assert [p.done for p in steps if p.stage == "tables"] == list(range(expected + 1))
    assert steps[0].percent == 0 and steps[-1].percent == 50
    assert [p.percent for p in steps] == sorted(p.percent for p in steps)


def test_cached_missing_and_duplicate_icons_count_once(tmp_path, monkeypatch):
    existing = "/lol-game-data/assets/here.png"
    missing = "/lol-game-data/assets/missing.png"
    db = {
        "champions": {"1": {"icon": existing}},
        "items": {"2": {"icon": missing}},
        "augments": {"3": {"icon": existing}},
    }
    (tmp_path / assets.asset_name(existing)).write_bytes(b"present")
    monkeypatch.setattr(assets, "download", lambda *_: b"bad data")
    seen = []
    assert assets.cache_assets(db, tmp_path, progress=seen.append) == (1, 2)
    assert seen[0] == Progress("icons", 0, 2) and seen[-1] == Progress("icons", 2, 2)
    assert seen[-1].percent < 100


@pytest.mark.parametrize("changed", [False, True])
async def test_worker_progress_frames_cannot_become_data(changed, monkeypatch):
    out = io.BytesIO()
    monkeypatch.setattr(
        refresh,
        "sys",
        SimpleNamespace(executable="never-start", stdout=SimpleNamespace(buffer=out)),
    )
    monkeypatch.setattr(refresh, "snapshot_hash", lambda: b"same")
    initial = {"seq": 2}
    replacement = {"seq": 3 if changed else 2, "patch": "16.24"}

    def sync(*, progress, reuse_recent, api_first):
        assert reuse_recent and not api_first
        progress(Progress("tables", 1, 3))
        progress(Progress("database", 2, 2))
        return replacement

    monkeypatch.setattr(refresh, "sync", sync)
    refresh.worker(2)
    stream = asyncio.StreamReader()
    stream.feed_data(out.getvalue())
    stream.feed_eof()
    dummy = SimpleNamespace(returncode=0, stdout=stream, wait=AsyncMock(return_value=0))
    monkeypatch.setattr(refresh.asyncio, "create_subprocess_exec", AsyncMock(return_value=dummy))
    monkeypatch.setattr(refresh, "validate", lambda value: None)
    steps = []
    data = await refresh.refresh(initial, steps.append)
    assert [s.stage for s in steps] == ["tables", "database", "load"]
    if changed:
        assert data == replacement
    else:
        assert data is initial


@pytest.mark.parametrize("failure", [None, "offline", "partial"])
async def test_sync_updates_without_polling_the_game(tmp_path, monkeypatch, failure):
    monkeypatch.setattr(runtime, "PROFILE", tmp_path)
    svc = SimpleNamespace(
        db={"seq": 1, "patch": "test", "snapshot_at": "test"},
        advisor=SimpleNamespace(cards={}),
        assets={},
    )
    pilot = runtime.Runtime(Settings(), True, svc)
    queue = asyncio.Queue()
    pilot.listeners.add(queue)
    calls = []

    async def fetch(data, report, *, api_first):
        assert not api_first
        calls.append(data)
        report(Progress("tables", 3, 7))
        await asyncio.sleep(0)
        if failure == "offline":
            raise httpx.ConnectError("no service")
        return data

    def icons(data, *, progress):
        progress(Progress("icons", 1, 2))
        progress(Progress("icons", 2, 2))
        return (1 if failure == "partial" else 2), 2

    monkeypatch.setattr(runtime, "refresh", fetch)
    monkeypatch.setattr(runtime, "cache_assets", icons)
    monkeypatch.setattr(runtime, "manifest", lambda _: {})
    pilot.request_sync()
    pilot.request_sync()
    await asyncio.gather(*list(pilot.tasks))
    assert len(calls) == 1 and pilot.svc is svc
    packets = []
    while not queue.empty():
        packets.append(queue.get_nowait())
    frames = [p["state"]["sync"] for p in packets]
    assert frames[0]["percent"] == 0 and not frames[-1]["running"]
    assert any(p.get("progress_only") for p in packets)
    assert [f["percent"] for f in frames] == sorted(f["percent"] for f in frames)
    if failure == "offline":
        assert frames[-1]["percent"] < 100 and "本地" in frames[-1]["message"]
    else:
        assert frames[-1]["percent"] == 100
        assert ("1/2" if failure == "partial" else "2/2") in frames[-1]["message"]
        assert any(f.get("stage") == "icons" and f["done"] == 1 for f in frames)
    last = pilot.revision
    pilot._sync_progress(Progress("icons", 2, 2))
    assert pilot.revision == last
    await pilot.close()


def test_first_setup_reports_real_counts(tmp_path, monkeypatch):
    def sync(file, *, progress):
        progress(Progress("tables", 4, 8))
        return {"patch": "test", "seq": 2}

    def icons(data, folder, *, progress):
        progress(Progress("icons", 20, 50))
        return 50, 50

    monkeypatch.setattr(prepare_data, "sync", sync)
    monkeypatch.setattr(prepare_data, "cache_assets", icons)
    lines = []
    assert prepare_data.prepare(tmp_path / "cache/db.json", icons=True, report=lines.append)
    assert any("4/8" in line and line.endswith("%") for line in lines)
    assert any("20/50" in line and line.endswith("%") for line in lines)
    assert lines[-1].endswith("100%")
