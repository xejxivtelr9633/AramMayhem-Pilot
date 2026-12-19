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
from backend.progress import Progress, Reporter, silent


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


def worker(seq: int):
    def report(step: Progress):
        # A null path distinguishes progress from normalized database records.
        line = json.dumps([None, [step.stage, step.done, step.total]])
        sys.stdout.buffer.write((line + "\n").encode())
        sys.stdout.buffer.flush()

    before = snapshot_hash()
    fresh = sync(progress=report)
    report(Progress("load", 0, 1))
    if fresh["seq"] == seq and snapshot_hash() == before:
        return
    for record in records(fresh):
        sys.stdout.buffer.write(
            (json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
        )


async def refresh(current: dict, progress: Reporter = silent) -> dict:
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "backend.refresh",
        str(current["seq"]),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        cwd=ROOT,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        limit=1024 * 1024,
    )
    fresh = {}
    try:
        async with asyncio.timeout(480):
            async for line in proc.stdout:
                path, value = json.loads(line)
                if path is None:
                    progress(Progress(*value))
                    continue
                insert(fresh, path, value)
            if await proc.wait() != 0:
                raise ValueError("后台数据更新失败")
    finally:
        if proc.returncode is None:
            with suppress(ProcessLookupError):
                proc.terminate()
            await proc.communicate()
    if not fresh:
        return current
    await asyncio.to_thread(validate, fresh)
    return fresh


if __name__ == "__main__":
    worker(int(sys.argv[1]))
