"""Build one offline snapshot from the CN statistics and zh_cn game files."""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any

import httpx

from backend.paths import DATABASE
from backend.progress import Progress, Reporter, silent
from backend.sources import TIERS, fetch_manifest, fetch_sources
from backend.tooltip import TooltipValues

SCHEMA = 1
# CommunityDragon can update independently of the published statistics tag.
REUSE_SECONDS = 6 * 60 * 60
RARITIES = ("Silver", "Gold", "Prismatic")


def plain(value: str) -> str:
    value = html.unescape(re.sub(r"<br\s*/?>", " ", value, flags=re.IGNORECASE))
    value = re.sub(r"<[^>]+>|%i:[^%]+%", "", value)
    return " ".join(value.split())


def description(definition: dict, spells: dict, entries: dict) -> str:
    """Follow the *mode's* translation reference. Do not borrow Arena values."""
    text = entries[definition["DescriptionTra"].lower()]
    spell = spells.get(definition.get("RootSpell"), {}).get("mSpell", {})

    def term(match: re.Match) -> str:
        key = match[1].strip().lower()
        return "指定技能" if key == "spellname" else entries.get(key, "（动态）")

    for _ in range(2):
        text = re.sub(r"\{\{([^{}]+)}}", term, text)
    text = re.sub(r"%i:goldCoins%\s*(@Gold@)(?!金币)", r"\1金币", text)
    return TooltipValues(spell).expand(plain(text)).strip()


def mayhem_pool(lists: list[dict]) -> set[str]:
    pool = next(row["augmentList"] for row in lists if row["modeName"] == "KIWI")
    return {path.rsplit("/", 1)[-1] for path in pool}


def normalize_augments(src: dict, excluded: dict) -> dict:
    # The offline index already holds syllables and initials. Loading the full
    # phrase dictionary for an ordinary match adds a large cyclic-GC scan.
    from pypinyin import lazy_pinyin

    names = mayhem_pool(src["augment-lists"])
    definitions = {
        row["AugmentNameId"]: row
        for row in src["kiwi"].values()
        if isinstance(row, dict) and row.get("__type") == "AugmentData"
    }
    cards = {}
    for row in src["cherry-augments"]:
        aid, internal = str(row["id"]), row["augmentNameId"]
        if internal not in names or aid in excluded:
            continue
        rarity = row["rarity"].removeprefix("k")
        name = row["nameTRA"].strip()
        if not name or rarity not in RARITIES:
            continue
        config = definitions[internal]
        if config["AugmentPlatformId"] != row["id"]:
            raise ValueError(f"强化符文编号不一致：{aid}")
        cn = src["augments.json"].get(aid)
        if cn and cn["rarity"].lower() != rarity.lower():
            raise ValueError(f"强化符文稀有度不一致：{aid}")
        syllables = lazy_pinyin(name, errors="ignore")
        cards[aid] = {
            "id": aid,
            "name": name,
            "internal": internal,
            "rarity": rarity,
            "pinyin": "".join(syllables),
            "initials": "".join(s[0] for s in syllables),
            "description": plain(row["summaryDescription"])
            or description(config, src["kiwi"], src["strings"]["entries"]),
            "icon": row["augmentLargeIconPath"],
            "small_icon": row.get("augmentSmallIconPath", ""),
            "tags": row["augmentDisplayTags"],
            "in_stats": cn is not None,
        }
    missing = set(src["augments.json"]) - cards.keys() - excluded.keys()
    if missing:
        raise ValueError(f"常规模式缺少强化符文：{sorted(missing)}")
    return cards


def normalize_items(rows: list[dict], metadata: dict) -> dict:
    items = {}
    for row in rows:
        key = str(row["id"])
        equipment = metadata.get(key, {}).get("category") == "complete_equipment"
        boots = "Boots" in row["categories"] and key in metadata and key != "1001"
        stats = re.search(r"<stats>(.*?)</stats>", row["description"], re.DOTALL)
        items[key] = {
            "id": key,
            "name": row["name"],
            "price": row["priceTotal"],
            "categories": row["categories"],
            "stats": plain(stats[1]) if stats else "",
            "icon": row["iconPath"],
            "from": [str(v) for v in row["from"]],
            "in_store": row["inStore"],
            "complete": equipment,
            "boots": boots,
            "available": bool(
                row["inStore"]
                and not row["requiredChampion"]
                and not row.get("requiredAlly")
                and not row.get("requiredBuffCurrencyName")
                and not row.get("specialRecipe")
                and row["name"]
                and (equipment or boots)
            ),
        }
    return items


def normalize(src: dict[str, Any]) -> dict:
    meta = src["meta"]
    if meta["bands"]["bands"]["top"]["alias_of"] != "high":
        raise ValueError("分段定义发生改变")
    excluded = meta["excluded_augments"]
    augments = normalize_augments(src, excluded)
    items = normalize_items(src["items"], src.get("item_metadata.json", {}))
    champions = {}
    for row in src["champion-summary"]:
        cid = str(row["id"])
        if cid not in src["heroes.json"]:
            continue
        hero = src["heroes.json"][cid]
        champions[cid] = {
            "id": cid,
            "name": hero["name"],
            "alias": row["alias"],
            "title": hero["title"],
            "roles": row["roles"],
            "icon": row["squarePortraitPath"],
            "aliases": list(dict.fromkeys([row["name"], row["description"]])),
        }
    if set(champions) != set(src["heroes.json"]) or len(champions) != meta["heroes"]:
        raise ValueError("英雄资料不完整")
    tiers = {}
    for tier, label in TIERS.items():
        prefix = "" if tier == "all" else f"bands/{tier}/"
        heroes = src[prefix + "heroes.json"]
        stats = src[prefix + "hero_augments.json"]
        tiers[tier] = {
            "label": label,
            "heroes": heroes,
            "hero_augments": {
                cid: {aid: sample for aid, sample in rows.items() if aid in augments}
                for cid, rows in stats.items()
                if cid in champions
            },
        }
    database = {
        "schema": SCHEMA,
        "patch": meta["patch"],
        "seq": src["latest"]["seq"],
        "meta_sha256": src["latest"]["files"]["meta.json"]["sha256"],
        "snapshot_at": meta["snapshot_at"],
        "mode": meta["mode"],
        "pool": "KIWI",
        "credit": (
            "https://github.com/czgreat/aramhex-data · CC BY-NC 4.0 · "
            "https://creativecommons.org/licenses/by-nc/4.0/ · 已筛选、归一、合并并建立索引 · "
            "https://www.communitydragon.org/ · 游戏内容归 Riot Games 等权利人所有"
        ),
        "excluded_augments": excluded,
        "low_sample_threshold": meta["low_sample_threshold"],
        "champions": champions,
        "items": items,
        "augments": augments,
        "tiers": tiers,
        "core_builds": src.get("core_builds.json", {}),
        "high_core_builds": src.get("bands/high/core_builds.json", {}),
        "hero_augment_items": src.get("hero_augment_items.json", {}),
        "hero_items": src.get("hero_items.json", {}),
    }
    validate(database)
    return database


def validate(db: dict) -> None:
    if db["schema"] != SCHEMA or db["mode"] != "normal" or db["pool"] != "KIWI":
        raise ValueError("不兼容的离线数据")
    if (
        not db["champions"]
        or not db["augments"]
        or not any(i["available"] for i in db["items"].values())
    ):
        raise ValueError("静态数据为空")
    if db["augments"].keys() & db["excluded_augments"].keys():
        raise ValueError("发现被排除的强化符文")
    for key, card in db["augments"].items():
        if key != card["id"] or not card["description"] or card["rarity"] not in RARITIES:
            raise ValueError("强化符文资料不完整")
    for table in (db["core_builds"], db["high_core_builds"]):
        for cid, routes in table.items():
            if cid not in db["champions"]:
                raise ValueError("出装路线的英雄编号无效")
            for route in routes:
                keys = route["items"]
                if len(keys) != 3 or any(not db["items"].get(k, {}).get("available") for k in keys):
                    raise ValueError("核心出装与商店字典不一致")
    for tier in TIERS:
        stats = db["tiers"][tier]
        if stats["heroes"].keys() != db["champions"].keys() or (
            stats["hero_augments"].keys() != db["champions"].keys()
        ):
            raise ValueError("分段数据的英雄清单不完整")
        for cid, rows in stats["hero_augments"].items():
            if not rows.keys() <= db["augments"].keys():
                raise ValueError("强化符文编号无效")
            for sample in (stats["heroes"][cid], *rows.values()):
                if not (
                    isinstance(sample.get("low_sample"), bool)
                    and 0 <= sample["wins"] <= sample["games"]
                    and 0 <= sample["win_rate"] <= 1
                ):
                    raise ValueError("胜率或样本信息无效")


def load_db(path: Path = DATABASE) -> dict:
    db = json.loads(path.read_bytes())
    validate(db)
    return db


def save_db(db: dict, path: Path = DATABASE) -> None:
    validate(db)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as file:
        tmp = Path(file.name)
    try:
        tmp.write_text(
            json.dumps(db, ensure_ascii=False, separators=(",", ":"), allow_nan=False),
            encoding="utf-8",
        )
        load_db(tmp)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def recent_snapshot(path: Path, latest: dict, meta: dict) -> dict | None:
    """Only reuse a recent, locally valid snapshot of the same verified batch."""
    try:
        if not 0 <= time.time() - path.stat().st_mtime < REUSE_SECONDS:
            return None
        cached = load_db(path)
        if (
            cached.get("meta_sha256") == latest["files"]["meta.json"]["sha256"]
            and cached["seq"] == latest["seq"]
            and cached["patch"] == meta["patch"]
            and cached["snapshot_at"] == meta["snapshot_at"]
        ):
            return cached
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass  # Missing, damaged or legacy snapshots require a full refresh.
    return None


def sync(
    path: Path = DATABASE,
    *,
    progress: Reporter = silent,
    reuse_recent: bool = False,
    api_first: bool = False,
) -> dict:
    with httpx.Client(timeout=httpx.Timeout(90, connect=10)) as client:
        manifest = fetch_manifest(client, progress, api_first=api_first)
        if reuse_recent:
            cached = recent_snapshot(path, manifest[0], manifest[1])
            if cached is not None:
                return cached
        sources = fetch_sources(client, progress, manifest=manifest)
    progress(Progress("database", 0, 2))
    db = normalize(sources)
    del sources
    progress(Progress("database", 1, 2))
    save_db(db, path)
    progress(Progress("database", 2, 2))
    return db


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="更新海克斯大乱斗离线数据库")
    parser.add_argument("--check", action="store_true", help="仅检查本地缓存")
    data = load_db() if parser.parse_args().check else sync()
    print(
        f"版本 {data['patch']} · 数据批次 {data['seq']} · "
        f"{len(data['champions'])} 位英雄 · {len(data['augments'])} 个强化符文"
    )
