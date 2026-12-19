"""Deterministic build planner: real purchases > two core slots > counters > flex."""

from __future__ import annotations

import json

from backend.engine.augment_advisor import ChampionIndex, tier_key
from backend.engine.playstyles import STYLES, Playstyles
from backend.engine.synergies import NAMES, Synergies
from backend.engine.threats import (
    ThreatModel,
    active_threats,
    fed_weight,
    item_ids,
    player_and_teams,
)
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
EXTRA_BIAS = {
    "burn": ["6653", "2503", "3068"],
    "power": ["3089", "3115", "4645"],
    "pierce": ["126697", "6696", "6694", "6676"],
    "speed": ["3124", "3046", "3085", "3115", "6672"],
    "sustain": ["2517", "3072", "4633", "3065", "3153"],
    "armor": ["3143", "3110", "3157", "6333"],
    "mr": ["2504", "4401", "3065", "3102", "3091", "3156"],
    "ult": ["3118", "6696"],
    "mana": ["3003", "3004", "3119", "6657"],
    "spellblade": ["3078", "3100", "2510", "6662"],
    "shred": ["3036", "3135", "3071", "6694", "3302"],
    "shield": ["3190", "3119", "6673", "3003"],
    "resist": ["6665", "2502", "3190"],
    "attack": ["3072", "2517", "3031", "126697"],
    "range": ["3094", "3085"],
    "control": ["3116", "6662", "6631", "4005"],
    "finisher": ["6676", "4645", "6696"],
    "spell": ["4628", "6655", "3161", "3004"],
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
        self.styles = Playstyles(db, self.rules, self.roles)
        self.links = Synergies(db, self.rules)
        self.bias_items = dict(self.rules["synergy_items"])
        for tag, items in EXTRA_BIAS.items():
            self.bias_items.setdefault(tag, items)
        self.conflicts: dict[str, set] = {}
        for group in [*self.rules["exclusive_groups"], ["3078", "3100", "6662", "2510"]]:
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

    def compatible(self, cid: str, tier: str = "high", style: str = "auto") -> set[str]:
        champion = self.db["champions"][cid]
        if style in self.styles.choices[cid]:
            role = STYLES[style].role
            items = set(self.styles.gear(cid, tier_key(tier), style))
            for pool in self.rules["counter_pools"].values():
                items.update(pool.get(role, ()))
        else:
            items = set(self.rules["role_items"][self.role_for(champion)])
            items.update(self.rules["champion_items"].get(champion["alias"], []))
            items.update(self.baseline(cid, tier))
        if champion["alias"] not in self.rules["no_boots"]:
            items.update(self.boots)
        return items & self.available

    def _bias(self, selected: list[str]) -> list[str]:
        tags = set().union(*(self.links.cards.get(aid, ()) for aid in selected))
        return [tag for tag in self.bias_items if tag in tags]

    def _counters(self, threat: dict, role: str):
        weights = active_threats(threat, self.thresholds)
        for kind in sorted(weights, key=weights.get, reverse=True):
            yield kind, self.rules["counter_pools"][kind].get(role, [])

    def evaluate(self, live: dict, selected=(), tier: str = "high", style: str = "auto") -> dict:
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
        cid = champion["id"]
        selected = [
            str(aid)
            for aid in selected
            if str(aid) in self.db["augments"] and str(aid) not in self.db["excluded_augments"]
        ][:4]
        owned = self.completed(player)
        current = self.styles.resolve(cid, owned, selected, style)
        path = STYLES.get(current["id"])
        role = path.role if path else self.role_for(champion)
        allowed = self.compatible(cid, tier, current["id"])
        tags = self._bias(selected)
        result.update(
            role=role,
            role_name=ROLE_NAMES[role],
            synergies=[NAMES[tag] for tag in tags],
            style=current,
            purchases=self.links.purchases(item_ids(player)),
        )
        planned: dict[str, dict] = {}
        core = (
            list(self.styles.gear(cid, tier_key(tier), current["id"]))
            if path
            else self.baseline(cid, tier)
        )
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
                    key = str(choice["item"])
                    if path and key not in core[:3]:
                        continue
                    if add(key, "destiny", "命运之武器：按本英雄首件样本优先选择"):
                        break
                if path and not planned:
                    add(core[0], "destiny", f"命运之武器 · 沿用{path.name}首件")

        for aid in selected:
            for key in self.rules["augment_core"].get(aid, []):
                if len(planned) < 2 and (not path or key in core):
                    add(key, "override", f"优先完成「{self.db['augments'][aid]['name']}」装备要求")
        bias_items = [
            (key, tag)
            for tag in tags
            for key in self.bias_items[tag]
            if key in allowed and (not path or key in core)
        ]
        for key, tag in bias_items:
            if (
                len(planned) < 2
                and tag in self.rules["strong_tags"]
                and (not path or (tag == path.tags[0] and key in core[:3]))
                and add(key, "override", f"已选{NAMES[tag]}强化，提前成型")
            ):
                break
        if path:
            for key in owned:
                if len(planned) < 2 and (
                    key in core[:2] or (key in path.anchors and key in core[:3])
                ):
                    add(key, "core", f"已有{path.name}核心装备")
        for key in core + self.rules["role_items"][role]:
            if len(planned) >= 2:
                break
            why = "该英雄常用核心路线" if key in core else "按定位补足核心装备"
            if path:
                why = f"{champion['name']} · {path.name}核心装备"
            add(key, "core", why)
        for key in owned:
            add(key, "owned", "已持有，保留现有装备")

        for kind, candidates in self._counters(threat, role):
            if any(key in planned for key in candidates):
                continue
            for key in candidates:
                if add(key, "counter", counter_reason(kind, key), kind):
                    break

        if not self.boots.intersection(planned):
            key = (path and path.boots) or self.rules["boots"][role]
            add(key, "boots", "补足移速，便于走位和拉扯")
        for key, tag in bias_items:
            if key in planned:
                continue
            source = next(aid for aid in selected if tag in self.links.cards.get(aid, ()))
            name = self.db["augments"][source]["name"]
            if add(key, "synergy", f"配合「{name}」的{NAMES[tag]}效果"):
                break
        for key in core:
            add(key, "baseline", f"延续{path.name}出装" if path else "延续该英雄的三件套路线")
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
