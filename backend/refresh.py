"""Isolate multi-megabyte JSON decoding from the real-time event loop.

The worker owns the network sync and validates the replacement before atomic
publication. A changed snapshot crosses the pipe in small per-champion records.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import subprocess
import sys
from contextlib import suppress

from backend.data_sync import sync, validate
from backend.paths import DATABASE, ROOT
from backend.progress import Progress, Reporter, SyncError, silent

# Socket timeouts do not bound a stuck resolver or a server sending a trickle
# of bytes. Limit the two manifests together, independently of the bulk data.
CHECK_SECONDS = 15
DOWNLOAD_SECONDS = 480


def records(db: dict):
    for name, table in db.items():
        if name == "tiers":
            for tier, entries in table.items():
                for key, rows in entries.items():
                    if key == "hero_augments":
                        for cid, value in rows.items():
                            yield ["tiers", tier, key, cid], value
                    else:
                        yield ["tiers", tier, key], rows
        elif isinstance(table, dict) and table:
            for key, value in table.items():
                yield [name, key], value
        else:
            yield [name], table


def insert(db: dict, path: list[str], value):
    cursor = db
    for key in path[:-1]:
        cursor = cursor.setdefault(key, {})
    cursor[path[-1]] = value


def snapshot_hash():
    return hashlib.sha256(DATABASE.read_bytes()).digest() if DATABASE.is_file() else None


def worker(seq: int, *, first: str = "raw"):
    def report(step: Progress):
        # A null path distinguishes progress from normalized database records.
        line = json.dumps([None, [step.stage, step.done, step.total, step.source]])
        sys.stdout.buffer.write((line + "\n").encode())
        sys.stdout.buffer.flush()

    before = snapshot_hash()
    try:
        fresh = sync(progress=report, reuse_recent=True, first=first)
    except SyncError as exc:
        sys.stdout.buffer.write((json.dumps(["error", exc.code]) + "\n").encode())
        sys.stdout.buffer.flush()
        return
    report(Progress("load", 0, 1))
    if fresh["seq"] == seq and snapshot_hash() == before:
        return
    for record in records(fresh):
        sys.stdout.buffer.write(
            (json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
        )


async def refresh(current: dict, progress: Reporter = silent, *, first: str = "raw") -> dict:
    proc = None
    started = False
    checking = True
    fresh = {}
    try:
        async with asyncio.timeout(CHECK_SECONDS) as deadline:
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "backend.refresh",
                str(current["seq"]),
                first,
                # DesktopServer blocks on stdin to detect window closure. On Windows
                # inheriting that pipe can stall Python before the worker starts.
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                cwd=ROOT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                limit=1024 * 1024,
            )
            async for line in proc.stdout:
                path, value = json.loads(line)
                if path == "error":
                    raise SyncError(value)
                if path is None:
                    step = Progress(*value)
                    started = True
                    if checking and (step.stage != "meta" or step.done == step.total):
                        checking = False
                        deadline.reschedule(asyncio.get_running_loop().time() + DOWNLOAD_SECONDS)
                    progress(step)
                    continue
                insert(fresh, path, value)
            if await proc.wait() != 0 or checking:
                raise ValueError("后台数据更新失败")
    except TimeoutError as exc:
        if not started:
            raise SyncError("startup_timeout") from exc
        raise SyncError("check_timeout" if checking else "download_timeout") from exc
    finally:
        if proc is not None and proc.returncode is None:
            with suppress(ProcessLookupError):
                proc.kill()
            with suppress(TimeoutError, OSError):
                await asyncio.wait_for(proc.communicate(), timeout=1)
    if not fresh:
        return current
    await asyncio.to_thread(validate, fresh)
    return fresh


if __name__ == "__main__":
    worker(int(sys.argv[1]), first=sys.argv[2] if len(sys.argv) > 2 else "raw")
