"""Download a pinned Windows release in the desktop helper, never on the game loop."""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import shutil
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import httpx

from backend.updates import CURRENT, EXE, RELEASES, fetch_asset, version_number

MAX_EXE = 256 * 1024 * 1024
DOWNLOAD_TIMEOUT = 600
CDNS = {b"release-assets.githubusercontent.com", b"objects.githubusercontent.com"}
Report = Callable[[str], None]


class UpgradeError(Exception):
    """Only fixed error codes may cross the desktop pipe."""


@dataclass(frozen=True)
class Package:
    version: str
    size: int
    sha256: str

    def url(self, proxy: bool) -> str:
        official = f"{RELEASES}/download/v{self.version}/{EXE}"
        return "https://gh-proxy.org/" + official if proxy else official


async def resolve(version: str, transport: httpx.AsyncBaseTransport | None = None) -> Package:
    # Never trust the UI, a cached version check, or a mirror for the expected hash.
    if version_number(version) <= version_number(CURRENT):
        raise UpgradeError("changed")
    try:
        latest, asset = await fetch_asset(transport=transport)
    except (httpx.HTTPError, OSError, ValueError) as exc:
        raise UpgradeError("metadata") from exc
    if latest != version:
        raise UpgradeError("changed")
    digest = asset.get("digest")
    if (
        not isinstance(digest, str)
        or not re.fullmatch("sha256:[a-f0-9]{64}", digest)
        or asset["size"] > MAX_EXE
    ):
        raise UpgradeError("unverified")
    return Package(version, asset["size"], digest[7:])


@asynccontextmanager
async def _stream(client: httpx.AsyncClient, url: str):
    # The project URL is constructed locally. Only GitHub's binary CDN may follow.
    for hop in range(3):
        async with client.stream("GET", url) as response:
            if response.is_redirect:
                dest = httpx.URL(response.headers.get("location", ""))
                if (
                    hop == 2
                    or dest.scheme != "https"
                    or dest.raw_host not in CDNS
                    or dest.port is not None
                    or dest.userinfo
                ):
                    raise UpgradeError("source")
                url = str(dest)
                continue
            response.raise_for_status()
            if (
                response.status_code != 200
                or response.headers.get("content-encoding", "identity") != "identity"
            ):
                raise UpgradeError("integrity")
            yield response
            return


def file_hash(path: Path) -> str:
    if path.is_symlink() or not path.is_file():
        raise UpgradeError("integrity")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify(path: Path, package: Package):
    if path.stat().st_size != package.size or file_hash(path) != package.sha256:
        raise UpgradeError("integrity")
    # Fail closed even if a non-Windows artifact was accidentally published as the EXE.
    with path.open("rb") as stream:
        header = stream.read(64)
        offset = int.from_bytes(header[60:64], "little")
        if header[:2] != b"MZ" or not 64 <= offset < package.size:
            raise UpgradeError("integrity")
        stream.seek(offset)
        if stream.read(6) != b"PE\0\0\x64\x86":
            raise UpgradeError("integrity")


async def download(
    package: Package,
    path: Path,
    proxy: bool,
    report: Report,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
):
    size = package.size
    total = 0
    last = 0.0
    report(f"progress:0:{size}")
    try:
        async with (
            asyncio.timeout(DOWNLOAD_TIMEOUT),
            httpx.AsyncClient(
                trust_env=False,
                follow_redirects=False,
                transport=transport,
                timeout=httpx.Timeout(18, connect=6),
                headers={"User-Agent": "AramMayhem-Pilot", "Accept-Encoding": "identity"},
            ) as client,
            _stream(client, package.url(proxy)) as response,
        ):
            if response.headers.get("content-length", str(size)) != str(size):
                raise UpgradeError("integrity")
            with path.open("xb") as output:
                async for chunk in response.aiter_bytes(128 * 1024):
                    total += len(chunk)
                    if total > size:
                        raise UpgradeError("integrity")
                    output.write(chunk)
                    now = time.monotonic()
                    if now - last >= 0.2 or total == size:
                        report(f"progress:{total}:{size}")
                        last = now
                output.flush()
                os.fsync(output.fileno())
    except (httpx.HTTPError, httpx.InvalidURL, TimeoutError) as exc:
        raise UpgradeError("network") from exc
    report("verifying")
    verify(path, package)


def backup(target: Path, previous: Path) -> str:
    # Copy while the old host is still open so it can report disk/permission failures.
    if target.is_symlink() or not target.is_file():
        raise UpgradeError("folder")
    with target.open("rb") as source, previous.open("xb") as output:
        shutil.copyfileobj(source, output)
        output.flush()
        os.fsync(output.fileno())
    original = file_hash(target)
    if file_hash(previous) != original:
        raise UpgradeError("folder")
    return original


def _replace(source: Path, target: Path):
    # Virus scanners and the Windows loader can briefly retain a file handle.
    for attempt in range(21):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == 20:
                raise
            time.sleep(0.2)


def install(
    target: Path,
    incoming: Path,
    previous: Path,
    package: Package,
    original: str,
    launch: Callable[[bool], bool | None],
) -> str:
    """After host exit, relaunch only the verified release or the exact saved original."""
    replaced = False
    try:
        if file_hash(target) != original or file_hash(previous) != original:
            raise UpgradeError("changed")
        verify(incoming, package)
        _replace(incoming, target)
        replaced = True
        verify(target, package)
        booted = launch(True)
        if booted is None:
            return "unconfirmed"
        if booted:
            return "updated"
    except (OSError, UpgradeError):
        pass

    try:
        if replaced:
            if file_hash(previous) != original:
                return "recovery"
            _replace(previous, target)
        if file_hash(target) == original and launch(False):
            return "restored"
    except (OSError, UpgradeError):
        pass
    return "recovery"
