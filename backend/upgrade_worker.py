"""One single-file Windows host, one private control pipe, one update attempt."""

from __future__ import annotations

import asyncio
import ctypes
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from contextlib import suppress
from pathlib import Path

import httpx
import psutil

from backend.paths import ROOT
from backend.upgrade import Report, UpgradeError, backup, download, install, resolve, verify

TRIAL = "ARAM_MAYHEM_UPDATE_TRIAL"
PREFIX = ".pilot-update-"


def can_restart(state: dict) -> bool:
    return (
        state.get("mock") is False
        and state.get("phase") in ("IDLE", "POST_GAME")
        and not state.get("ready")
        and state.get("live") is False
        and state.get("sync", {}).get("running") is False
    )


async def window_state(port: int, version: str) -> dict:
    # Recheck the actual local service even if a stale WebView still shows an active button.
    try:
        async with asyncio.timeout(3), httpx.AsyncClient(trust_env=False) as client:
            response = await client.get(f"http://127.0.0.1:{port}/api/state")
            response.raise_for_status()
            state = response.json()["state"]
            update = state["update"]
            if state["mock"] is not False or update["latest"] != version or not update["available"]:
                raise UpgradeError("changed")
            return state
    except (OSError, httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
        raise UpgradeError("service") from exc


async def wait_download(job, commands: asyncio.Queue):
    # EOF means the window was closed or the user cancelled. Never treat EOF as consent.
    task = asyncio.create_task(job)
    stop = asyncio.create_task(commands.get())
    try:
        await asyncio.wait({task, stop}, return_when=asyncio.FIRST_COMPLETED)
        if stop.done():
            raise UpgradeError("cancelled")
        return task.result()
    finally:
        for pending in (stop, task):
            pending.cancel()
        await asyncio.gather(stop, task, return_exceptions=True)


async def prepare(
    target: Path,
    stage: Path,
    version: str,
    port: int,
    proxy: bool,
    commands: asyncio.Queue,
    report: Report,
):
    incoming = stage / "incoming.tmp"
    previous = stage / "previous.bak"

    async def acquire():
        await window_state(port, version)
        package = await resolve(version)
        if shutil.disk_usage(stage).free < package.size + target.stat().st_size:
            raise UpgradeError("space")
        await download(package, incoming, proxy, report)
        return package

    package = await wait_download(acquire(), commands)
    report("ready")
    while await commands.get() == b"I":
        report("preparing")
        verify(incoming, package)
        original = backup(target, previous)
        if not can_restart(await window_state(port, version)):
            previous.unlink()
            report("blocked")
            continue
        # The host replies only if the explicit install request is still in flight.
        report("handoff")
        if await asyncio.wait_for(commands.get(), 10) == b"Y":
            return incoming, previous, package, original
        break
    raise UpgradeError("cancelled")


def control_pipe() -> asyncio.Queue:
    loop = asyncio.get_running_loop()
    commands = asyncio.Queue()

    def receive():
        while True:
            try:
                data = os.read(0, 1)
            except OSError:
                data = b""
            with suppress(RuntimeError):
                loop.call_soon_threadsafe(commands.put_nowait, data)
            if data not in (b"I", b"Y"):
                return

    threading.Thread(target=receive, daemon=True).start()
    return commands


def launch(target: Path, port: int, stage: Path, trial: bool) -> bool | None:
    env = os.environ.copy()
    if trial:
        env[TRIAL] = stage.name.removeprefix(PREFIX)
    args = [str(target)]
    if port:
        args.extend(["--port", str(port)])
    proc = subprocess.Popen(
        args,
        cwd=target.parent,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if not trial:
        return True
    # A failed boot exits nonzero. A slow start or a deliberate close is inconclusive.
    # Keep the backup in that case, without killing or reopening the user's program.
    deadline = time.monotonic() + 120
    loaded = stage / "loaded"
    while time.monotonic() < deadline:
        status = proc.poll()
        if loaded.is_file():
            return True
        if status is not None:
            return False if status else None
        time.sleep(0.25)
    return None


def cleanup(stage: Path, preserve: bool = False):
    # Remove only our own known files. Keep the backup if automatic recovery failed.
    if stage.is_symlink() or stage.resolve() != stage:
        return
    for name in ("incoming.tmp", "previous.bak", "loaded"):
        if name == "previous.bak" and preserve:
            continue
        with suppress(OSError):
            (stage / name).unlink()
    with suppress(OSError):
        stage.rmdir()


def report(value: str):
    print(value, flush=True)


async def run():
    version, route, local, preferred = sys.argv[1:]
    port, restart_port = int(local), int(preferred)
    if (
        sys.platform != "win32"
        or route not in {"github", "proxy"}
        or not 1024 <= port <= 65535
        or (restart_port and restart_port != port)
        or Path(sys.executable).resolve() != ROOT / "runtime" / "python.exe"
        or not (ROOT / ".ready").is_file()
    ):
        raise UpgradeError("service")
    # There is no path or executable argument. The sole target is our own live host.
    parent = psutil.Process(os.getppid())
    target = Path(parent.exe())
    if (
        target.suffix.lower() != ".exe"
        or target.resolve() != target
        or target != Path(os.environ.pop("ARAM_MAYHEM_UPDATE_HOST", ""))
    ):
        raise UpgradeError("folder")
    stage = target.parent / (PREFIX + uuid.uuid4().hex)
    stage.mkdir()
    preserve = False
    try:
        transaction = await prepare(
            target, stage, version, port, route == "proxy", control_pipe(), report
        )
        try:
            parent.wait(timeout=30)
        except psutil.TimeoutExpired:
            return
        preserve = True
        outcome = install(
            target, *transaction, lambda trial: launch(target, restart_port, stage, trial)
        )
        preserve = outcome in ("recovery", "unconfirmed")
        if outcome in ("restored", "recovery"):
            message = (
                "更新未完成，已重新打开原版本。请检查所在目录的写入权限和磁盘空间。"
                if outcome == "restored"
                else f"更新失败，请检查原文件或备份后手动恢复。\n{target}\n{stage}"
            )
            ctypes.windll.user32.MessageBoxW(None, message, "战术助手 · 程序更新", 0x30)
    finally:
        cleanup(stage, preserve)


if __name__ == "__main__":
    try:
        asyncio.run(run())
    except UpgradeError as error:
        report(f"error:{error}")
    except (OSError, psutil.Error, ValueError):
        report("error:folder")
