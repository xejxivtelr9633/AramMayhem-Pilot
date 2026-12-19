"""Version-pinned, checksum-verified public data downloads. Never used while polling."""

from __future__ import annotations

import hashlib
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

import httpx

from backend.progress import Progress, Reporter, silent

GITHUB = "https://raw.githubusercontent.com/czgreat/aramhex-data"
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


def fetch_sources(client: httpx.Client, progress: Reporter = silent) -> dict[str, Any]:
    progress(Progress("meta", 0, 2))
    latest = json.loads(download(client, f"{GITHUB}/main/latest.json"))
    path, seq = latest["path"], int(latest["seq"])
    if latest["mode"] != "normal" or not re.fullmatch(r"patches/\d+\.\d+/normal", path):
        raise ValueError("仅支持常规模式的数据")
    root = f"{GITHUB}/data-v{seq}/{path}"
    progress(Progress("meta", 1, 2))
    meta = json.loads(download(client, f"{root}/meta.json", latest["files"]["meta.json"]["sha256"]))
    if meta["patch"] != latest["patch"] or meta["mode"] != "normal" or meta["schema_version"] != 1:
        raise ValueError("统计版本不一致")
    progress(Progress("meta", 2, 2))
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
            return key, json.loads(download(client, STATIC[key]))
        checksum = latest["files"][key]["sha256"]
        if not checksum or checksum != meta["files"][key]:
            raise ValueError("统计文件清单与元数据不一致")
        return key, json.loads(download(client, f"{root}/{key}", checksum))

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
