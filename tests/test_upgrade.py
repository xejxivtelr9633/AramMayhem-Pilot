"""Temporary files, mock HTTP and inert launch callbacks. Never start the assistant."""

import asyncio
import hashlib
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from backend import upgrade as up
from backend import upgrade_worker as worker
from backend.paths import ROOT
from backend.updates import API, release_asset
from tests.test_updates import release

EXAMPLE = b"MZ" + bytes(58) + (64).to_bytes(4, "little") + b"PE\0\0\x64\x86" + bytes(405010)
VERSION = "42.5.0"
PACKAGE = up.Package(VERSION, len(EXAMPLE), hashlib.sha256(EXAMPLE).hexdigest())
CALM = {"mock": False, "ready": "", "phase": "IDLE", "live": False, "sync": {"running": False}}


def metadata(**changes):
    data = release("v" + VERSION)
    data["assets"][0].update(
        {"size": len(EXAMPLE), "digest": "sha256:" + PACKAGE.sha256, **changes}
    )
    return data


async def test_only_github_api_can_provide_hash_and_strictly_newer_version():
    requests = []

    def reply(request):
        requests.append(request)
        return httpx.Response(200, json=metadata())

    transport = httpx.MockTransport(reply)
    assert await up.resolve(VERSION, transport) == PACKAGE
    assert len(requests) == 1 and str(requests[0].url) == API
    with pytest.raises(up.UpgradeError, match="changed"):
        await up.resolve(up.CURRENT, transport)
    with pytest.raises(up.UpgradeError, match="changed"):
        await up.resolve("0.0.1", transport)
    assert len(requests) == 1
    with pytest.raises(up.UpgradeError, match="changed"):
        await up.resolve("42.5.1", transport)
    with pytest.raises(ValueError):
        await up.resolve("../installer.exe", transport)
    bad = metadata()
    bad["assets"] *= 2
    with pytest.raises(ValueError):
        release_asset(bad)


@pytest.mark.parametrize(
    "changes",
    [{"digest": d} for d in (None, "", "sha256:", "md5:" + "0" * 64, "sha256:" + "g" * 64)]
    + [{"size": up.MAX_EXE + 1}],
)
async def test_no_install_without_authoritative_digest_and_size(changes):
    fake = httpx.MockTransport(lambda req: httpx.Response(200, json=metadata(**changes)))
    with pytest.raises(up.UpgradeError, match="unverified"):
        await up.resolve(VERSION, fake)


@pytest.mark.parametrize("proxy", [False, True])
async def test_stream_official_and_explicit_proxy_without_credentials(tmp_path, proxy, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "unused")
    monkeypatch.setenv("OPENAI_API_KEY", "unused")
    events, seen = [], []
    cdn = "https://release-assets.githubusercontent.com/example?token=temporary"

    def handler(req):
        assert req.method == "GET"
        assert not {"cookie", "authorization", "x-pilot-token"} & req.headers.keys()
        seen.append(str(req.url))
        if len(seen) == 1 and not proxy:
            return httpx.Response(302, headers={"Location": cdn})
        return httpx.Response(200, content=EXAMPLE)

    path = tmp_path / "download.tmp"
    await up.download(PACKAGE, path, proxy, events.append, transport=httpx.MockTransport(handler))
    assert seen == ([PACKAGE.url(True)] if proxy else [PACKAGE.url(False), cdn])
    assert path.read_bytes() == EXAMPLE
    assert events[0] == f"progress:0:{len(EXAMPLE)}"
    assert events[-2:] == [f"progress:{len(EXAMPLE)}:{len(EXAMPLE)}", "verifying"]
    assert not any("token" in event for event in events)


@pytest.mark.parametrize(
    "location",
    [
        "http://release-assets.githubusercontent.com/asset",
        "https://release-assets.githubusercontent.com.invalid/asset",
        "https://127.0.0.1/asset",
        "https://user@objects.githubusercontent.com/path",
        "https://objects.githubusercontent.com:444/path",
        "file:///C:/ignored",
        "/bad",
    ],
)
async def test_foreign_redirect_never_followed(tmp_path, location):
    calls = []

    def redirect(req):
        calls.append(req)
        return httpx.Response(302, headers={"location": location})

    with pytest.raises(up.UpgradeError, match="source"):
        await up.download(
            PACKAGE, tmp_path / "a", False, print, transport=httpx.MockTransport(redirect)
        )
    assert len(calls) == 1
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("mode", ["short", "long", "corrupt", "partial", "size", "loop", "timeout"])
async def test_corrupt_download_and_deadline(tmp_path, monkeypatch, mode):
    async def handler(request):
        if mode == "timeout":
            await asyncio.Event().wait()
        if mode == "loop":
            return httpx.Response(
                302, headers={"location": "https://objects.githubusercontent.com/"}
            )
        body = {"short": EXAMPLE[:-1], "long": EXAMPLE + b"!", "corrupt": b"_" + EXAMPLE[1:]}
        return httpx.Response(
            206 if mode == "partial" else 200,
            headers={"content-length": "0" if mode == "size" else str(len(EXAMPLE))},
            content=body.get(mode, EXAMPLE),
        )

    if mode == "timeout":
        monkeypatch.setattr(up, "DOWNLOAD_TIMEOUT", 0.05)
    events = []
    with pytest.raises(up.UpgradeError):
        await up.download(
            PACKAGE, tmp_path / "x", True, events.append, transport=httpx.MockTransport(handler)
        )
    assert "ready" not in events


def test_non_windows_exe_and_wrong_bitness_rejected_even_if_hash_matches(tmp_path):
    path = tmp_path / "incoming.tmp"
    for body in (b"<html/>", EXAMPLE[:68] + b"\x4c\x01" + EXAMPLE[70:]):
        path.write_bytes(body)
        package = up.Package(VERSION, len(body), hashlib.sha256(body).hexdigest())
        with pytest.raises(up.UpgradeError, match="integrity"):
            up.verify(path, package)


@pytest.fixture
def files(tmp_path):
    target = tmp_path / "测试 (1) & 空 格.exe"
    target.write_bytes(b"original")
    stage = tmp_path / ".pilot-update-test"
    stage.mkdir()
    return target, stage


@pytest.mark.parametrize("case", ["ok", "locked", "modified", "failed", "crash", "changed", "lost"])
def test_replace_after_exit_and_rollback(files, case, monkeypatch):
    target, stage = files
    incoming, previous = stage / "incoming.tmp", stage / "previous.bak"
    original = up.backup(target, previous)
    incoming.write_bytes(EXAMPLE)
    if case == "modified":
        incoming.write_bytes(b"tampered")
    if case == "changed":
        target.write_bytes(b"unrelated")
    if case == "lost":
        previous.write_bytes(b"unrelated")
    if case == "locked":
        monkeypatch.setattr(up, "_replace", Mock(side_effect=PermissionError))
    launches = []

    def fake(trial):
        launches.append((trial, target.read_bytes()))
        if trial and case == "failed":
            raise PermissionError
        return not trial or case != "crash"

    outcome = up.install(target, incoming, previous, PACKAGE, original, fake)
    if case == "ok":
        assert launches == [(True, EXAMPLE)] and outcome == "updated"
    elif case == "changed":
        assert not launches and target.read_bytes() == b"unrelated" and outcome == "recovery"
    else:
        assert outcome == "restored" and launches[-1] == (False, b"original")
        assert launches[:-1] == ([(True, EXAMPLE)] if case in ("failed", "crash") else [])
    worker.cleanup(stage, outcome == "recovery")
    assert previous.exists() == (outcome == "recovery")


def test_readonly_and_non_restarted_match_states():
    for change in [
        {"mock": True},
        {"ready": "pending"},
        {"phase": "CHAMP_SELECT"},
        {"phase": "IN_GAME"},
        {"live": True},
        {"sync": {"running": True}},
        {"phase": "unknown"},
        {"sync": {}},
    ]:
        assert not worker.can_restart({**CALM, **change})
    assert worker.can_restart(CALM) and worker.can_restart({**CALM, "phase": "POST_GAME"})
    assert not worker.can_restart({})


async def test_recheck_uses_local_service_only_and_rejects_stale_status(monkeypatch):
    data = {**CALM, "update": {"latest": VERSION, "available": True}}
    real_client = httpx.AsyncClient

    def handle(request):
        assert str(request.url) == "http://127.0.0.1:8766/api/state"
        return httpx.Response(200, json={"state": data})

    def local(**options):
        assert options == {"trust_env": False}
        return real_client(**options, transport=httpx.MockTransport(handle))

    monkeypatch.setattr(worker.httpx, "AsyncClient", local)
    assert await worker.window_state(8766, VERSION) == data
    for change in (
        {"mock": True},
        {"mock": False, "update": {"latest": "42.5.1", "available": True}},
        {"update": {"latest": VERSION, "available": False}},
        {"update": {}},
    ):
        data.update(change)
        with pytest.raises(up.UpgradeError, match=r"changed|service"):
            await worker.window_state(8766, VERSION)


@pytest.mark.parametrize("early_exit", [True, False])
def test_unconfirmed_boot_keeps_previous_without_restarting_a_second_time(
    files, monkeypatch, early_exit
):
    target, stage = files
    incoming, previous = stage / "incoming.tmp", stage / "previous.bak"
    incoming.write_bytes(EXAMPLE)
    original = up.backup(target, previous)
    peer = Mock()
    peer.poll.return_value = 0 if early_exit else None
    spawn = Mock(return_value=peer)
    monkeypatch.setattr(worker.subprocess, "Popen", spawn)
    clock = iter([0, 0, 121])
    monkeypatch.setattr(
        worker, "time", SimpleNamespace(monotonic=lambda: next(clock), sleep=Mock())
    )
    result = up.install(
        target,
        incoming,
        previous,
        PACKAGE,
        original,
        lambda trial: worker.launch(target, 0, stage, trial),
    )
    assert result == "unconfirmed" and spawn.call_count == 1
    worker.cleanup(stage, preserve=True)
    assert previous.read_bytes() == b"original" and target.read_bytes() == EXAMPLE


@pytest.mark.parametrize("action", ["approve", "cancel", "disconnect", "unconfirmed", "tamper"])
async def test_explicit_handoff_after_rechecking_state(files, monkeypatch, action):
    target, stage = files
    states = AsyncMock(side_effect=[CALM, {**CALM, "phase": "IN_GAME"}, CALM])
    monkeypatch.setattr(worker, "window_state", states)
    monkeypatch.setattr(worker, "resolve", AsyncMock(return_value=PACKAGE))
    monkeypatch.setattr(
        worker, "download", AsyncMock(side_effect=lambda *a: a[1].write_bytes(EXAMPLE))
    )
    queue, events = asyncio.Queue(), []

    def receive(frame):
        events.append(frame)
        if frame == "ready":
            if action == "tamper":
                (stage / "incoming.tmp").write_bytes(b"invalid")
            queue.put_nowait({"cancel": b"X", "disconnect": b""}.get(action, b"I"))
        if frame == "blocked":
            assert not (stage / "previous.bak").exists()
            queue.put_nowait(b"I")
        if frame == "handoff":
            queue.put_nowait(b"Y" if action == "approve" else b"")

    task = worker.prepare(target, stage, VERSION, 8765, False, queue, receive)
    if action == "approve":
        incoming, previous, package, original = await asyncio.wait_for(task, 3)
        assert previous.read_bytes() == b"original" and incoming.read_bytes() == EXAMPLE
        assert original == up.file_hash(target) and package == PACKAGE
        assert events == ["ready", "preparing", "blocked", "preparing", "handoff"]
    else:
        with pytest.raises(
            up.UpgradeError, match="integrity" if action == "tamper" else "cancelled"
        ):
            await asyncio.wait_for(task, 3)
    assert target.read_bytes() == b"original"
    worker.cleanup(stage)
    assert not stage.exists()


async def test_eof_cancels_slow_download_and_removes_partial_files(files):
    target, stage = files
    commands, started = asyncio.Queue(), asyncio.Event()

    async def slow():
        (stage / "incoming.tmp").write_bytes(b"partial")
        started.set()
        await asyncio.Event().wait()

    task = asyncio.create_task(worker.wait_download(slow(), commands))
    await asyncio.wait_for(started.wait(), 1)
    commands.put_nowait(b"")
    with pytest.raises(up.UpgradeError, match="cancelled"):
        await asyncio.wait_for(task, 1)
    worker.cleanup(stage)
    assert not stage.exists() and target.read_bytes() == b"original"


def test_launch_keeps_custom_port_never_uses_shell(files, monkeypatch):
    target, stage = files
    popen = Mock(return_value=SimpleNamespace(poll=lambda: 1, returncode=1))
    monkeypatch.setattr(worker.subprocess, "Popen", popen)
    assert not worker.launch(target, 8765, stage, True)
    args, kwargs = popen.call_args
    assert args == ([str(target), "--port", "8765"],)
    assert not kwargs.get("shell") and kwargs["env"][worker.TRIAL] == "test"
    (stage / "loaded").touch()
    assert worker.launch(target, 0, stage, True)
    assert worker.launch(target, 0, stage, False)
    assert popen.call_args.args == ([str(target)],)
    assert worker.TRIAL not in popen.call_args.kwargs["env"]


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 自带的 .NET 编译器")
def test_desktop_control_pipe_with_inert_echo_peer(tmp_path):
    # This small console test runs both ends of the private pipe. It has no window,
    # Python runtime, service, network client, game process, or installer.
    code = r"""
using System;
using System.Collections.Concurrent;
using System.IO;
using System.Threading;
namespace AramMayhem {
    static class RuntimeFiles {
        internal static string Root = Environment.CurrentDirectory;
    }
    static class Program {
        public const int Port = 8765;
        static BlockingCollection<string> replies = new BlockingCollection<string>();
        static void Expect(string value) {
            string actual;
            if (!replies.TryTake(out actual, 6000) || actual != value)
                throw new Exception("Expected " + value + " got " + actual);
        }
        static int Main(string[] args) {
            if (args.Length > 0) {
                if (String.Join(" ", args) !=
                    "-B -X utf8 -m backend.upgrade_worker 42.5.0 github 8765 8765") return 1;
                var input = Console.OpenStandardInput();
                Console.WriteLine("progress:5:10");
                Console.WriteLine("ready");
                if (input.ReadByte() != 'I') return 2;
                Console.WriteLine("blocked");
                if (input.ReadByte() != 'I') return 3;
                Console.WriteLine("handoff");
                if (input.ReadByte() != 'Y') return 4;
                File.WriteAllText("ack", "ok");
                return 0;
            }
            var host = new DesktopUpdate(8765, replies.Add, () => replies.Add("close"),
                CancellationToken.None);
            host.Handle("\"upgrade-status\"");
            Expect("upgrade:idle");
            host.Handle("\"upgrade-install\"");
            host.Handle("\"upgrade-github:42.5.0 --unsafe\"");
            host.Handle("\"upgrade-proxy:https://example.invalid\"");
            string prefix = "upgrade:42.5.0:github:";
            for (int n=0; n<2; n++) {
                host.Handle("\"upgrade-github:42.5.0\"");
                host.Handle("\"upgrade-github:42.5.0\"");
                Expect(prefix+"checking");
                Expect(prefix+"progress:5:10");
                Expect(prefix+"ready");
                if (n==0) {
                    host.Handle("\"upgrade-cancel\"");
                    Expect(prefix+"cancelling");
                    Expect(prefix+"cancelled");
                }
            }
            host.Handle("\"upgrade-install\"");
            Expect(prefix+"preparing");
            Expect(prefix+"blocked");
            host.Handle("\"upgrade-install\"");
            Expect(prefix+"preparing");
            Expect("close");
            for (int i=0;i<80 && !File.Exists("ack");i++) Thread.Sleep(25);
            return File.Exists("ack") ? 0 : 5;
        }
    }
}
"""
    source = tmp_path / "PipeTest.cs"
    source.write_text(code, encoding="utf-8")
    (tmp_path / "runtime").mkdir()
    peer = tmp_path / "runtime/python.exe"
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    subprocess.run(
        [
            compiler,
            "/nologo",
            "/r:System.Windows.Forms.dll",
            f"/out:{peer}",
            str(ROOT / "tools/windows/DesktopUpdate.cs"),
            str(source),
        ],
        check=True,
        cwd=tmp_path,
        timeout=30,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    result = subprocess.run(
        [peer], cwd=tmp_path, timeout=25, creationflags=subprocess.CREATE_NO_WINDOW
    )
    assert result.returncode == 0 and (tmp_path / "ack").read_text() == "ok"
