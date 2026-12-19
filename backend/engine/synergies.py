"""Versioned local rules shared by the equipment planner and augment ranker."""

from __future__ import annotations

import json
from collections import defaultdict

from backend.paths import ROOT

# Keep IDs, not translated display names, in the rules. The release ships no
# third-party catalog. Unknown entries in a newer patch simply lack a bonus.
NAMES = {
    "crit": "暴击",
    "on_hit": "攻击特效",
    "speed": "攻速",
    "range": "射程",
    "attack": "攻击力",
    "pierce": "穿甲",
    "power": "法强",
    "ap_burst": "法术爆发",
    "burn": "灼烧",
    "spell": "技能输出",
    "ability_haste": "技能急速",
    "ult": "大招",
    "tank_hp": "生命值",
    "armor": "护甲",
    "mr": "魔抗",
    "resist": "双抗",
    "sustain": "续航",
    "heal_shield": "治疗与护盾",
    "shield": "护盾",
    "control": "控制",
    "mana": "法力值",
    "spellblade": "咒刃",
    "item": "装备伤害",
    "shred": "穿透",
    "finisher": "收割",
    "mobility": "移速",
    "dash": "位移",
    "auto": "自动施放",
    "snowball": "雪球",
    "flash": "闪现",
    "dragon": "龙魂",
}

# Keep user edits when upgrading an existing v0.8 profile. These six lists
# make up the old shipped defaults. Never overwrite files in the user profile.
LEGACY = {
    "crit": "1047 1048 1077 1080 1092 1118 1328 1336 2055 3018 3086 3123 1320",
    "on_hit": "1022 1029 1051 1058 1074 1079 1081 1087 1129 1136 1225 2010 2054 2009",
    "ap_burst": "1045 1097 1133 1156 1205 1390 2018 2104 3150",
    "tank_hp": "1007 1013 1018 1041 1057 1063 1080 1152 1181 1319 1353 1401 1413 3049",
    "ability_haste": "1030 1068 1088 1103 1150 1151 1388 2087 2100 3055 3118",
    "heal_shield": "1015 1037 1067 1076 1095 1118 1141 1314 1324 2004 2043 2144 1379",
}


def tag_groups(rules):
    values = rules["synergy_tags"]
    if rules.get("synergy_version", 1) < 2:
        base = json.loads((ROOT / "config" / "rules_tags.json").read_bytes())["synergy_tags"]
        for tag, ids in values.items():
            old = set(LEGACY.get(tag, "").split())
            edits = set(ids)
            base[tag] = (set(base.get(tag, ())) - (old - edits)) | (edits - old)
        values = base
    return {tag: " ".join(ids) for tag, ids in values.items() if tag in NAMES}


# Statistics cover components too. Effects that do not appear in the flat
# CDragon stat line (burn, Spellblade, etc.) have explicit item affinities.
CATEGORIES = {
    "CriticalStrike": "crit",
    "AttackSpeed": "speed",
    "OnHit": "on_hit",
    "Damage": "attack",
    "SpellDamage": "power",
    "Health": "tank_hp",
    "Armor": "armor",
    "SpellBlock": "mr",
    "MagicResist": "mr",
    "Mana": "mana",
    "AbilityHaste": "ability_haste",
    "CooldownReduction": "ability_haste",
    "LifeSteal": "sustain",
    "SpellVamp": "sustain",
    "NonbootsMovement": "mobility",
}
ITEMS = {
    "on_hit": "3153 3124 3091 3115 3302 6672 2510 124011",
    "pierce": "126697 3142 4004 3814 6695 6696 6698 6699 3179 6676 6694 3134",
    "ap_burst": "6655 3089 4645 4646 3100 4628 3152 2523",
    "burn": "2503 6653 3068 6664 3118",
    "ult": "3118 6696",
    "spell": "3004 6655 2503 6653 4628 3118 2523 6694 3161",
    "control": "3116 6662 6631 6694 4005",
    "range": "3094",
    "spellblade": "3057 3078 3100 6662 2510",
    "sustain": "3065 2502 3083 6610 2517 3072 4633 3146",
    "shield": "3053 6673 3156 3003 3119 3190 2504 6692 123430",
    "heal_shield": "6617 6620 6621 3504 6616 2526 3107 124011 3222 3190",
    "item": "3153 3115 3091 3087 6672 2503 6653 6655 3068 6664 3078 3100 2510 4646",
    "shred": "3036 3033 3071 6694 3135 3137 3302 8010",
    "finisher": "6676 4645 4646 6696",
    "dash": "3152",
}

# Only real mechanical conflicts get a deduction. A defensive choice on a
# damage dealer is never penalised solely because it is defensive.
INCOMPATIBLE = (
    ("2018", "1022 1079 1081 1225 1328 1379 2009 3016 3058 3085 3131"),
    ("3018", "1079 1225 3016 3058"),
    ("1205", "1206"),
    ("1013 1041 1152 1181 1353 2102", "1325"),
    ("3059", "1056 1311 3051"),
)


def invert(groups: dict[str, str]) -> dict[str, frozenset[str]]:
    result = defaultdict(set)
    for tag, keys in groups.items():
        for key in keys.split():
            result[key].add(tag)
    return {key: frozenset(tags) for key, tags in result.items()}


class Synergies:
    def __init__(self, db, rules):
        groups = tag_groups(rules)
        self.cards = invert(groups)
        self.conflicts = defaultdict(set)
        for left, right in (*INCOMPATIBLE, ("1004", groups.get("ult", ""))):
            for a in left.split():
                for b in right.split():
                    self.conflicts[a].add(b)
                    self.conflicts[b].add(a)
        extras = invert(ITEMS)
        self.items = {}
        for key, item in db["items"].items():
            tags = {CATEGORIES[c] for c in item["categories"] if c in CATEGORIES}
            tags.update(extras.get(key, ()))
            if tags & {"armor", "mr"}:
                tags.add("resist")
            if "穿甲" in item["stats"]:
                tags.add("pierce")
            if "治疗和护盾强度" in item["stats"]:
                tags.add("heal_shield")
            self.items[key] = frozenset(tags)
        self.aliases = rules["item_aliases"]
        self.catalog = db["items"]

    def purchases(self, keys) -> tuple[str, ...]:
        # Exclude consumables, trinkets and unused event variants. A transformed
        # legendary and its base item refer to the same purchase.
        normalized = dict.fromkeys(self.aliases.get(key, key) for key in keys)
        return tuple(
            key
            for key in normalized
            if (item := self.catalog.get(key))
            and self.items[key]
            and (
                item["available"]
                or (
                    item["in_store"]
                    and not item["complete"]
                    and not {"Consumable", "Trinket"}.intersection(item["categories"])
                )
            )
        )
