"""Version-pinned, checksum-verified public data downloads. Never used while polling."""

from __future__ import annotations

import hashlib
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

import httpx

from backend.progress import Progress, Reporter, SyncError, silent

GITHUB = "https://raw.githubusercontent.com/czgreat/aramhex-data"
CONTENTS = "https://api.github.com/repos/czgreat/aramhex-data/contents"
MANIFEST_TIMEOUT = httpx.Timeout(3.0, connect=2.0)
TABLE_TIMEOUT = httpx.Timeout(30.0, connect=5.0)
MANIFEST_LIMIT = 512 * 1024
CDRAGON = "https://raw.communitydragon.org/latest"
PLUGIN = f"{CDRAGON}/plugins/rcp-be-lol-game-data/global"
TIERS = {"all": "全体", "casual": "娱乐", "mid": "中分", "high": "前 5%"}
STATIC = {
    name: f"{PLUGIN}/zh_cn/v1/{name}.json"
    for name in ("champion-summary", "items", "cherry-augments", "augment-lists")
}
STATIC.update(
    {
        "kiwi": f"{CDRAGON}/game/maps/modespecificdata/kiwi.bin.json",
        "strings": f"{CDRAGON}/game/zh_cn/data/menu/en_us/lol.stringtable.json",
    }
)


def download(client: httpx.Client, url: str, checksum: str | None = None) -> bytes:
    for attempt in range(3):
        try:
            response = client.get(url)
            response.raise_for_status()
            content = response.content
            if checksum and hashlib.sha256(content).hexdigest() != checksum:
                raise ValueError(f"数据校验失败：{url.rsplit('/', 1)[-1]}")
            return content
        except (httpx.HTTPError, ValueError):
            if attempt == 2:
                raise
            time.sleep(0.4 * (attempt + 1))
    raise AssertionError


def github_json(
    client: httpx.Client,
    ref: str,
    path: str,
    checksum: str | None,
    *,
    api_first: bool = False,
    check: int | None = None,
    progress: Reporter = silent,
) -> tuple[dict, bool]:
    """Try each official endpoint once, keeping the same tag and SHA-256 on both."""
    if checksum is not None and not re.fullmatch(r"[0-9a-f]{64}", checksum):
        raise SyncError("checksum")
    failure = "network"
    for api in (api_first, not api_first):
        if check is not None:
            progress(Progress("meta", check, 2, "api" if api else "raw"))
        url = f"{CONTENTS}/{path}" if api else f"{GITHUB}/{ref}/{path}"
        try:
            with client.stream(
                "GET",
                url,
                params={"ref": ref} if api else None,
                headers={"Accept": "application/vnd.github.raw+json"} if api else {},
                timeout=MANIFEST_TIMEOUT if check is not None else TABLE_TIMEOUT,
                follow_redirects=False,
            ) as response:
                if response.status_code == 429 or (
                    response.status_code == 403
                    and response.headers.get("x-ratelimit-remaining") == "0"
                ):
                    failure = "limit"
                    continue
                response.raise_for_status()
                if check is None:
                    body = response.read()
                else:
                    body = bytearray()
                    for chunk in response.iter_bytes():
                        if len(body) + len(chunk) > MANIFEST_LIMIT:
                            raise ValueError("版本文件太大")
                        body.extend(chunk)
            if checksum is not None and hashlib.sha256(body).hexdigest() != checksum:
                failure = "checksum"
                continue
            result = json.loads(body)
            if not isinstance(result, dict) or (
                check is not None and not isinstance(result.get("files"), dict)
            ):
                raise ValueError("非预期的数据格式")
            return result, api
        except httpx.TimeoutException:
            if failure == "network":
                failure = "timeout"
        except httpx.HTTPError:
            continue
        except ValueError:
            failure = "invalid"
    raise SyncError(failure)


def fetch_manifest(
    client: httpx.Client, progress: Reporter = silent, *, api_first: bool = False
) -> tuple[dict, dict, bool]:
    latest, api = github_json(
        client, "main", "latest.json", None, api_first=api_first, check=0, progress=progress
    )
    path, seq = latest.get("path"), latest.get("seq")
    if (
        latest.get("mode") != "normal"
        or type(seq) is not int
        or seq <= 0
        or not isinstance(path, str)
        or not re.fullmatch(r"patches/\d+\.\d+/normal", path)
    ):
        raise SyncError("invalid")
    entry = latest["files"].get("meta.json")
    if not isinstance(entry, dict) or not isinstance(entry.get("sha256"), str):
        raise SyncError("checksum")
    meta, api = github_json(
        client,
        f"data-v{seq}",
        f"{path}/meta.json",
        entry["sha256"],
        api_first=api,
        check=1,
        progress=progress,
    )
    if (
        meta.get("patch") != latest.get("patch")
        or meta.get("patch") != path.split("/")[1]
        or meta.get("mode") != "normal"
        or meta.get("schema_version") != 1
    ):
        raise SyncError("invalid")
    progress(Progress("meta", 2, 2))
    return latest, meta, api


def fetch_sources(
    client: httpx.Client,
    progress: Reporter = silent,
    *,
    manifest: tuple[dict, dict, bool] | None = None,
) -> dict[str, Any]:
    latest, meta, api = manifest or fetch_manifest(client, progress)
    tables = ["augments.json"]
    for tier in TIERS:
        prefix = "" if tier == "all" else f"bands/{tier}/"
        tables.extend(prefix + name + ".json" for name in ("heroes", "hero_augments"))
    tables += [
        name
        for name in (
            "core_builds.json",
            "hero_augment_items.json",
            "item_metadata.json",
            "hero_items.json",
            "bands/high/core_builds.json",
        )
        if name in latest["files"]
    ]

    def get(key: str) -> tuple[str, Any]:
        if key in STATIC:
            try:
                return key, json.loads(download(client, STATIC[key]))
            except (httpx.HTTPError, ValueError) as exc:
                raise SyncError("static") from exc
        checksum = latest["files"][key]["sha256"]
        if not isinstance(checksum, str) or checksum != meta["files"].get(key):
            raise SyncError("checksum")
        result, _ = github_json(
            client, f"data-v{latest['seq']}", f"{latest['path']}/{key}", checksum, api_first=api
        )
        return key, result

    keys = [*STATIC, *tables]
    progress(Progress("tables", 0, len(keys)))
    result = {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        jobs = [pool.submit(get, key) for key in keys]
        for done, job in enumerate(as_completed(jobs), 1):
            key, payload = job.result()
            result[key] = payload
            progress(Progress("tables", done, len(keys)))
    return {"meta": meta, "latest": latest, **{key: result[key] for key in keys}}
