"""Cache small UI assets locally only during explicit data preparation."""

from __future__ import annotations

import hashlib
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import NamedTemporaryFile

import httpx

from backend.data_sync import load_db
from backend.paths import DATA
from backend.sources import PLUGIN, download

ASSETS = DATA / "assets"


def asset_url(path: str) -> str:
    prefix = "/lol-game-data/assets/"
    path = path.lower()
    if not path.startswith(prefix) or ".." in path or not path.endswith(".png"):
        raise ValueError("图标路径无效")
    return f"{PLUGIN}/default/{path.removeprefix(prefix)}"


def asset_name(path: str) -> str:
    return hashlib.sha256(asset_url(path).encode()).hexdigest()[:24] + ".png"


def cache_assets(db: dict, folder: Path = ASSETS, refresh: bool = False) -> tuple[int, int]:
    folder.mkdir(parents=True, exist_ok=True)
    paths = {
        r["icon"]
        for table in ("champions", "items", "augments")
        for r in db[table].values()
        if r.get("available", True) and r["icon"]
    }
    paths.update(r["small_icon"] for r in db["augments"].values() if r.get("small_icon"))
    with httpx.Client(timeout=httpx.Timeout(25, connect=8)) as client:

        def store(path: str) -> bool:
            try:
                dest = folder / asset_name(path)
                if not refresh and dest.is_file():
                    return True
                content = download(client, asset_url(path))
                if not content.startswith(b"\x89PNG\r\n\x1a\n") or len(content) > 2_000_000:
                    return False
                with NamedTemporaryFile(dir=folder, delete=False, suffix=".tmp") as f:
                    f.write(content)
                try:
                    os.replace(f.name, dest)
                finally:
                    Path(f.name).unlink(missing_ok=True)
                return True
            except (OSError, httpx.HTTPError, ValueError):
                return False

        with ThreadPoolExecutor(max_workers=6) as worker:
            return sum(worker.map(store, sorted(paths))), len(paths)


def manifest(db: dict, folder: Path = ASSETS) -> dict:
    present = {path.name for path in folder.glob("*.png")}
    return {
        table: {
            key: "/assets/" + name
            for key, row in db[table].items()
            if row.get("available", True)
            and row["icon"]
            and (name := asset_name(row["icon"])) in present
        }
        for table in ("champions", "items", "augments")
    }


if __name__ == "__main__":
    success, total = cache_assets(load_db())
    print(f"本地图标 {success}/{total}")
