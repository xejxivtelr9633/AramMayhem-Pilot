"""Read-only background checks. Only the separate desktop worker can install an update."""

from __future__ import annotations

import asyncio
import json
import re
import time
import tomllib
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

import httpx
from pydantic import BaseModel, ConfigDict, Field

from backend.paths import ROOT
from backend.preferences import _replace

REPOSITORY = "xejxivtelr9633/AramMayhem-Pilot"
API = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
RELEASES = f"https://github.com/{REPOSITORY}/releases"
EXE = "AramMayhem-Pilot.exe"
CURRENT = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
VERSION = r"(?:0|[1-9][0-9]{0,4})(?:\.(?:0|[1-9][0-9]{0,4})){2}"
INTERVAL = 24 * 60 * 60
START_DELAY = 10
DEADLINE = 8
MAX_BYTES = 256 * 1024


def version_number(value: str) -> tuple[int, ...]:
    if not re.fullmatch(VERSION, value):
        raise ValueError("版本号无效")
    return tuple(map(int, value.split(".")))


def newer_stable(latest: str, installed: str) -> bool:
    """Only the local build can be a preview. Download targets stay numeric and stable."""
    if latest == installed:
        return False
    base, _, beta = installed.partition("b")
    target, current = version_number(latest), version_number(base)
    return target > current or (target == current and beta.isdecimal())


def release_asset(data: object) -> tuple[str, dict]:
    if (
        not isinstance(data, dict)
        or data.get("draft") is not False
        or data.get("prerelease") is not False
    ):
        raise ValueError("非正式版本")
    tag = data.get("tag_name")
    if not isinstance(tag, str) or not tag.startswith("v"):
        raise ValueError("版本标签无效")
    version_number(tag[1:])
    assets = data.get("assets")
    if data.get("html_url") != f"{RELEASES}/tag/{tag}" or not isinstance(assets, list):
        raise ValueError("发布来源无效")
    files = [a for a in assets if isinstance(a, dict) and a.get("name") == EXE]
    if len(files) != 1:
        raise ValueError("正式版尚未提供唯一的程序文件")
    asset = files[0]
    if (
        asset.get("state") != "uploaded"
        or type(asset.get("size")) is not int
        or asset["size"] <= 0
        or asset.get("browser_download_url") != f"{RELEASES}/download/{tag}/{EXE}"
    ):
        raise ValueError("正式版尚未提供可用程序")
    return tag[1:], asset


def release_version(data: object) -> str:
    return release_asset(data)[0]


async def fetch_asset(*, transport: httpx.AsyncBaseTransport | None = None) -> tuple[str, dict]:
    # TLS setup can touch the disk. Keep that off the collector event loop too.
    async with asyncio.timeout(DEADLINE):
        client = await asyncio.to_thread(
            httpx.AsyncClient,
            trust_env=False,
            follow_redirects=False,
            timeout=httpx.Timeout(5, connect=3),
            transport=transport,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": "AramMayhem-Pilot",
                "Accept-Encoding": "identity",
            },
        )
        async with client, client.stream("GET", API) as response:
            response.raise_for_status()
            if (
                response.status_code != 200
                or response.headers.get("content-encoding", "identity") != "identity"
            ):
                raise ValueError("版本响应异常")
            raw = bytearray()
            async for chunk in response.aiter_bytes():
                if len(raw) + len(chunk) > MAX_BYTES:
                    raise ValueError("版本信息过长")
                raw.extend(chunk)
            return release_asset(json.loads(raw))


async def fetch_release(*, transport: httpx.AsyncBaseTransport | None = None) -> str:
    return (await fetch_asset(transport=transport))[0]


class _Cache(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    attempted_at: int = Field(ge=0)
    checked_at: int = Field(ge=0)
    latest: str | None = Field(pattern=rf"^{VERSION}$")
    failed: bool = False


def _read_cache(path: Path) -> _Cache:
    try:
        with path.open("rb") as file:
            data = file.read(1025)
        if len(data) <= 1024:
            saved = _Cache.model_validate_json(data)
            valid_time = saved.checked_at <= saved.attempted_at <= time.time()
            if valid_time and bool(saved.latest) == bool(saved.checked_at):
                return saved
    except (ValueError, OSError):
        pass
    return _Cache(attempted_at=0, checked_at=0, latest=None)


class UpdateChecker:
    """One timer and one request at most. Never tie a check to match polling."""

    def __init__(self, profile: Path, enabled: bool, notify: Callable[[], None]):
        self.enabled = enabled
        self.notify = notify
        self.path = profile / "records" / "update.json"
        self.cache = _read_cache(self.path)
        self._started = False
        self._timer: asyncio.TimerHandle | None = None
        self._task: asyncio.Task | None = None
        self._automatic = False

    def view(self) -> dict:
        latest = self.cache.latest
        return {
            "enabled": self.enabled,
            "current": CURRENT,
            "latest": latest,
            "checked_at": self.cache.checked_at,
            "checking": self._task is not None,
            "failed": self.cache.failed,
            "available": bool(latest and not self.cache.failed and newer_stable(latest, CURRENT)),
        }

    def start(self):
        self._started = True
        self._schedule(START_DELAY)

    def _schedule(self, delay: float):
        if self._timer:
            self._timer.cancel()
            self._timer = None
        if self._started and self.enabled and not self._task:
            self._timer = asyncio.get_running_loop().call_later(delay, self._due)

    def _due(self):
        self._timer = None
        if not self.enabled or not self._started or self._task:
            return
        elapsed = time.time() - self.cache.attempted_at
        if 0 <= elapsed < INTERVAL:
            # Periodically re-evaluate wall time after sleep or a clock change.
            self._schedule(min(3600, INTERVAL - elapsed))
        else:
            self.check(automatic=True)

    def configure(self, enabled: bool):
        self.enabled = enabled
        if not enabled and self._task and self._automatic:
            self._task.cancel()
        self._schedule(START_DELAY)
        self.notify()

    def check(self, *, automatic: bool = False):
        if self._task or (automatic and not self.enabled):
            return
        self._automatic = automatic
        self._task = asyncio.create_task(self._check())
        self._task.add_done_callback(self._finished)
        self.notify()

    async def _check(self):
        try:
            version = await fetch_release()
        except (OSError, ValueError, httpx.HTTPError, RuntimeError):
            self.cache.failed = True
            self.cache.attempted_at = int(time.time())
        else:
            now = int(time.time())
            self.cache = _Cache(attempted_at=now, checked_at=now, latest=version)
        with suppress(OSError, ValueError):
            await asyncio.to_thread(_replace, self.path, self.cache.model_dump_json().encode())

    def _finished(self, task: asyncio.Task):
        self._task = None
        if not task.cancelled() and task.exception() is not None:
            self.cache.failed = True
            self.cache.attempted_at = int(time.time())
        self._schedule(START_DELAY)
        self.notify()

    async def close(self):
        self._started = False
        self._schedule(0)
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
