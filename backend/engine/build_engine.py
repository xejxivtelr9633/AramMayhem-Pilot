"""Deterministic build planner: real purchases > two core slots > counters > flex."""

from __future__ import annotations

import json

from backend.engine.augment_advisor import ChampionIndex, tier_key
from backend.engine.threats import ThreatModel, fed_weight, item_ids, player_and_teams
from backend.paths import CONFIG

__all__ = ["BuildEngine", "fed_weight"]

ROLE_NAMES = {
    "marksman": "射手",
    "mage": "法师",
    "assassin_ad": "物理刺客",
    "fighter": "战士",
    "tank": "坦克",
    "enchanter": "辅助",
}
BIAS_NAMES = {
    "crit": "暴击",
    "on_hit": "攻击特效",
    "ap_burst": "法术爆发",
    "tank_hp": "生命值",
    "ability_haste": "技能急速",
    "heal_shield": "治疗与护盾",
}
REASONS = {
    "ad": "物理伤害占优，补足物理生存能力",
    "ap": "魔法伤害占优，增加魔抗或护盾",
    "crit": "暴击威胁高，降低物理爆发风险",
    "heal": "敌方回复强，施加重伤",
    "shield": "敌方护盾多，削弱护盾",
    "tank": "前排较厚，增加穿透或持续伤害",
}


def counter_reason(kind: str, key: str) -> str:
    if kind == "shield" and key == "4645":
        return "敌方护盾多，等盾消失后补低血量爆发（不削盾）"
    if kind == "crit" and key == "3143":
        return "敌方暴击威胁高，兰顿可直接减免暴击伤害"
    if kind == "crit" and key == "3110":
        return "敌方暴击威胁高，降低附近敌人的攻速"
    if kind == "heal" and key == "3075":
        return "敌方回复强，受普攻时对攻击者施加重伤"
    return REASONS[kind]


class BuildEngine:
    def __init__(self, db: dict, rules: dict | None = None, thresholds: dict | None = None):
        self.db, self.items = db, db["items"]
        self.champions = ChampionIndex(db)
        self.rules = rules or json.loads((CONFIG / "rules_tags.json").read_bytes())
        self.thresholds = {
            **json.loads((CONFIG / "settings.json").read_bytes())["thresholds"],
            **(thresholds or {}),
        }
        self.roles = {
            alias: role
            for role, aliases in self.rules["champion_roles"].items()
            for alias in aliases
        }
        self.threats = ThreatModel(db, self.rules, self.champions, self.roles)
        self.conflicts: dict[str, set] = {}
        for group in self.rules["exclusive_groups"]:
            for key in group:
                self.conflicts.setdefault(key, set()).update(set(group) - {key})
        self.available = {key for key, item in self.items.items() if item["available"]}
        self.boots = {key for key in self.available if self.items[key]["boots"]}
        self.popular = {
            cid: sorted(
                (key for key, stat in rows.items() if not stat["low_sample"]),
                key=lambda key: -rows[key]["games"],
            )
            for cid, rows in db.get("hero_items", {}).items()
        }

    def role_for(self, champion: dict) -> str:
        role = self.rules["route_roles"].get(champion["alias"]) or self.roles.get(champion["alias"])
        if role:
            return role
        return next((r for r in champion["roles"] if r in ROLE_NAMES), "fighter")

    def completed(self, player: dict) -> list[str]:
        aliases = self.rules["item_aliases"]
        keys = (aliases.get(key, key) for key in item_ids(player))
        return list(dict.fromkeys(key for key in keys if key in self.available))[:6]

    def baseline(self, cid: str, tier: str) -> list[str]:
        builds = self.db["high_core_builds"].get(cid) if tier_key(tier) == "high" else None
        builds = builds or self.db["core_builds"].get(cid)
        return [str(key) for key in builds[0]["items"]] if builds else []

    def compatible(self, cid: str, tier: str = "high") -> set[str]:
        champion = self.db["champions"][cid]
        items = set(self.rules["role_items"][self.role_for(champion)])
        items.update(self.rules["champion_items"].get(champion["alias"], []))
        # A published champion-specific route permits a hybrid core, never a
        # cross-class counter chosen just because another champion can buy it.
        items.update(self.baseline(cid, tier))
        if champion["alias"] not in self.rules["no_boots"]:
            items.update(self.boots)
        return items & self.available

    def _bias(self, selected: list[str]) -> list[str]:
        return [
            tag
            for tag, aids in self.rules["synergy_tags"].items()
            if tag != "destiny" and any(key in aids for key in selected)
        ]

    def _counters(self, threat: dict, role: str):
        weights = {
            **threat["scores"],
            "ad": threat["ratio_ad"] * 100,
            "ap": (1 - threat["ratio_ad"]) * 100,
        }
        for kind, score in sorted(weights.items(), key=lambda kv: -kv[1]):
            cutoff = self.thresholds[kind] * (100 if kind in ("ad", "ap") else 1)
            if score + 1e-8 >= cutoff:
                yield kind, self.rules["counter_pools"][kind].get(role, [])

    def evaluate(self, live: dict, selected=(), tier: str = "high") -> dict:
        player, _, enemies = player_and_teams(live)
        champion = self.champions.get(player)
        threat = self.threats.evaluate(enemies)
        result = {
            "threat": threat,
            "slots": [],
            "next_item": None,
            "champion": champion,
            "role": None,
            "role_name": "",
            "synergies": [],
        }
        if not champion:
            return result
        role, cid = self.role_for(champion), champion["id"]
        allowed = self.compatible(cid, tier)
        selected = [str(aid) for aid in selected if str(aid) in self.db["augments"]][:4]
        tags = self._bias(selected)
        result.update(
            role=role, role_name=ROLE_NAMES[role], synergies=[BIAS_NAMES[tag] for tag in tags]
        )
        planned: dict[str, dict] = {}
        owned = self.completed(player)
        core = self.baseline(cid, tier)
        slots = result["slots"]

        def add(key: str, kind: str, why: str, counter: str = "") -> bool:
            if key in planned or len(planned) >= 6:
                return False
            have = key in owned
            if not have:
                if key not in allowed or len(set(planned).union(owned)) >= 6:
                    return False
                if self.conflicts.get(key, set()).intersection([*planned, *owned]):
                    return False
            item = self.items[key]
            entry = {
                "id": key,
                "name": item["name"],
                "price": item["price"],
                "owned": have,
                "locked": kind in ("core", "destiny", "override"),
                "kind": kind,
                "counter": counter,
                "reason": why,
                "slot": len(planned) + 1,
            }
            planned[key] = entry
            slots.append(entry)
            return True

        # Destiny alternatives are competing first items, not a three-item sequence.
        destiny = self.rules["synergy_tags"]["destiny"]
        if any(aid in selected for aid in destiny):
            first_owned = next((key for key in owned if key not in self.boots), None)
            if first_owned:
                add(first_owned, "destiny", "命运之武器：沿用已购传说装备，首件以局内标记为准")
            else:
                choices = (
                    self.db["hero_augment_items"].get(cid, {}).get(destiny[0], {}).get("items", [])
                )
                for choice in choices:
                    if add(str(choice["item"]), "destiny", "命运之武器：按本英雄首件样本优先选择"):
                        break

        for aid in selected:
            for key in self.rules["augment_core"].get(aid, []):
                if len(planned) < 2:
                    add(key, "override", f"优先完成「{self.db['augments'][aid]['name']}」装备要求")
        bias_items = [
            (key, tag) for tag in tags for key in self.rules["synergy_items"][tag] if key in allowed
        ]
        for key, tag in bias_items:
            if (
                len(planned) < 2
                and tag in self.rules["strong_tags"]
                and add(key, "override", f"已锁定{BIAS_NAMES[tag]}强化，提前成型")
            ):
                break
        for key in core + self.rules["role_items"][role]:
            if len(planned) >= 2:
                break
            add(key, "core", "该英雄常用核心路线" if key in core else "按定位补足核心装备")
        for key in owned:
            add(key, "owned", "已持有，保留现有装备")

        for kind, candidates in self._counters(threat, role):
            if any(key in planned for key in candidates):
                continue
            for key in candidates:
                if add(key, "counter", counter_reason(kind, key), kind):
                    break

        if not self.boots.intersection(planned):
            key = self.rules["boots"][role]
            add(key, "boots", "补足移速，便于走位和拉扯")
        for key, tag in bias_items:
            if add(key, "synergy", f"配合{BIAS_NAMES[tag]}强化"):
                break
        for key in core:
            add(key, "baseline", "延续该英雄的三件套路线")
        for key in self.popular.get(cid, []):
            if len(planned) == 6:
                break
            add(key, "flex", "按本英雄成装持有样本补位")
        for key in self.rules["role_items"][role]:
            if len(planned) == 6:
                break
            add(key, "flex", "按英雄定位补足装备")
        result["next_item"] = next((r for r in slots if not r["owned"]), None)
        return result
