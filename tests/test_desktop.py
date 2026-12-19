"""The desktop host uses private process pipes, not a public shutdown route."""

from __future__ import annotations

import asyncio
import os
import shutil
import socket
import subprocess
import sys

import httpx
import pytest

from backend.paths import ROOT


@pytest.mark.parametrize("demo", [False, True])
async def test_desktop_handshake_and_graceful_exit(demo, tmp_path):
    # Deliberately give the process a profile with a busy preferred port.
    import json

    profile = tmp_path / "独立 配置"
    shutil.copytree(ROOT / "config", profile / "config")
    file = profile / "config" / "settings.json"
    settings = json.loads(file.read_bytes())
    settings.update(enable_ai=False, enable_icon_matcher=False, default_tier="casual")
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        port = other.getsockname()[1]
        if port == 65535:
            pytest.skip("本机分配到端口上限")
        settings["port"] = port
        file.write_text(json.dumps(settings), encoding="utf-8")
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-B",
            "-X",
            "utf8",
            "-m",
            "backend.main",
            "--desktop",
            *(["--mock"] if demo else []),
            cwd=ROOT,
            env={**os.environ, "ARAM_MAYHEM_HOME": str(profile)},
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            async with asyncio.timeout(20):
                while True:
                    line = await proc.stdout.readline()
                    assert line, "服务未就绪就退出"
                    if line.startswith(b"PILOT_READY "):
                        actual = int(line.split()[1])
                        break
                assert port < actual <= port + 19
                async with httpx.AsyncClient(
                    base_url=f"http://127.0.0.1:{actual}", trust_env=False
                ) as http:
                    state = (await http.get("/api/state")).json()["state"]
                    assert state["mock"] == demo and state["tier"] == "casual"
                    assert not state["coach"]["enabled"]
                    assert (await http.post("/api/shutdown")).status_code == 404
                    if demo:
                        assert state["phase"] == "IN_GAME"
                        assert (await http.get("/api/search?q=zghs")).json()[0][
                            "name"
                        ] == "珠光护手"
                proc.stdin.close()
                assert await proc.wait() == 0
                assert not await proc.stderr.read()
                with socket.socket() as client:
                    client.settimeout(0.3)
                    assert client.connect_ex(("127.0.0.1", actual)) != 0
        finally:
            if proc.returncode is None:
                proc.stdin.close()
                try:
                    await asyncio.wait_for(proc.wait(), timeout=6)
                except TimeoutError:
                    proc.terminate()
                    await proc.wait()
