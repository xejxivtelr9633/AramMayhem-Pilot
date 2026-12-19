"""One local score per champion, tier, inventory, selected augments and enemy team."""

from __future__ import annotations

from collections import Counter
from functools import lru_cache

from backend.engine.augment_advisor import tier_key
from backend.engine.playstyles import STYLES
from backend.engine.synergies import NAMES
from backend.engine.threats import active_threats

ROLE_FIT = {
    "marksman": {"crit", "on_hit", "speed", "range", "attack"},
    "fighter": {"sustain", "attack", "tank_hp", "ability_haste"},
    "mage": {"ability_haste", "ap_burst", "power", "spell"},
    "assassin_ad": {"pierce", "finisher", "attack", "ability_haste"},
    "tank": {"tank_hp", "resist", "shield", "control"},
    "enchanter": {"ability_haste", "heal_shield", "shield"},
}

# Match useful responses, not imaginary item mechanics. E.g. a finisher can
# shorten a fight against a healer but does not itself apply Grievous Wounds.
PRESSURE = {
    "ad": ("物理偏高", {"armor": 11, "resist": 5, "shield": 3}),
    "ap": ("魔法偏高", {"mr": 11, "resist": 5, "shield": 4}),
    "crit": ("敌方暴击强", {"armor": 10, "resist": 6, "control": 5, "shield": 3}),
    "heal": ("敌方回复强", {"finisher": 9, "ap_burst": 6, "control": 4}),
    "shield": ("敌方护盾多", {"burn": 8, "on_hit": 5, "ability_haste": 4}),
    "tank": ("敌方前排厚", {"shred": 12, "on_hit": 7, "burn": 6, "speed": 3}),
    "fed": ("敌方有人领先", {"shield": 5, "control": 4, "resist": 3}),
}

# Specific interactions beat matching a general shared attribute.
PAIRS = (
    ("1048 3123 1092", "1047 1077 1336 3018"),
    ("1029 1225 2010 1087", "1051 1036 1058 1129 2016 3058"),
    ("1045 1036 2102 1319", "1092 2127"),
    ("1041 1013 1152 1353", "1181 2102 1020"),
    ("1097 1390 1156 3094", "1030 1129 1180"),
    ("1037 1141 3149", "1076 1095 1118 2004 2104"),
    ("1116 1348", "1187"),
    ("1088 1349 3055 3118", "1011 1194 1211 1344 1413"),
    ("1019 2064", "1027 1063 1073 1315"),
)


def pressures(threat: dict, thresholds: dict) -> tuple[tuple[str, int], ...]:
    active = [(kind, round(level)) for kind, level in active_threats(threat, thresholds).items()]
    if threat.get("fed_alerts"):
        active.append(("fed", 100))
    return tuple(active)


def enemy_bonuses(active):
    result = {}
    for kind, level in active:
        label, effects = PRESSURE[kind]
        for tag, weight in effects.items():
            points = max(1, round(weight * (50 + level) / 150))
            previous, reason = result.get(tag, (0, ""))
            if points == previous:
                result[tag] = (points, reason + "、" + label)
            elif points > previous:
                result[tag] = (points, label)
    return result


class Board:
    """Cached by actual inputs. Never mutate these rows to flag a visible winner."""

    def __init__(self, rows, cards):
        self.rows = rows
        self.ranked = sorted(
            (row for row in rows.values() if row["games"] and not row["selected"]),
            key=lambda r: (-r["value"], r["low_sample"], -r["games"], r["id"]),
        )
        self.top = [row["id"] for row in self.ranked[:12]]
        # At most 36 detailed cards cover both the overall top 12 and all
        # rarity filters. Search still receives every numerical score.
        count = Counter()
        self.home = []
        for row in self.ranked:
            rarity = cards[row["id"]]["rarity"]
            if count[rarity] < 12:
                count[rarity] += 1
                self.home.append(row)
        self.values = {aid: row["value"] for aid, row in rows.items() if not row["selected"]}

    def offers(self, groups):
        cards = [[self.rows[key].copy() for key in group if key in self.rows] for group in groups]
        unique = [g[0] for g in cards if len(g) == 1 and not g[0]["selected"] and g[0]["games"]]
        if len(unique) >= 2:
            highest = max(r["value"] for r in unique)
            for row in unique:
                row["best"] = row["value"] == highest
        return cards


class OfferAdvisor:
    def __init__(self, engine):
        self.engine = engine
        db = self.db = engine.db
        self.cards = {k: v for k, v in db["augments"].items() if k not in db["excluded_augments"]}
        self.tags = engine.links.cards
        self.pairs = set()
        for left, right in PAIRS:
            for a in left.split():
                for b in right.split():
                    self.pairs.update(((a, b), (b, a)))
        self.stats = lru_cache(maxsize=24)(self._stats)
        self.cached = lru_cache(maxsize=8)(self._rank)

    def rank(self, champion, tier, style, selected=(), purchases=(), threat=None):
        return self.cached(
            champion["id"],
            tier_key(tier),
            style["id"],
            style["locked"],
            tuple(map(str, selected)),
            tuple(purchases),
            pressures(threat or {}, self.engine.thresholds),
        )

    def _stats(self, cid, tier):
        result = {}
        for aid in self.cards:
            for chosen in (tier, "all"):
                current = self.db["tiers"][chosen]
                stat = current["hero_augments"].get(cid, {}).get(aid)
                if stat and stat["games"]:
                    break
            games = (stat or {}).get("games", 0)
            rate = stat["win_rate"] if games else None
            base = current["heroes"].get(cid, {}).get("win_rate") or 0.5
            # Stronger shrinkage on small samples. An unusual but particularly
            # good fit can still surface, with its uncertainty displayed.
            prior_games = (
                self.db.get("low_sample_threshold", 3000) if games and stat["low_sample"] else 300
            )
            diff = (stat["wins"] - games * base) / (games + prior_games) if games else 0
            prior = 50 + round(min(28, max(-28, 330 * diff)))
            result[aid] = (
                prior,
                {
                    "id": aid,
                    "games": games,
                    "win_rate": rate,
                    "tier": chosen,
                    "low_sample": bool(not games or stat["low_sample"]),
                },
            )
        return result

    def _rank(self, cid, tier, style, manual, selected, purchases, pressure):
        engine = self.engine
        spec = STYLES.get(style)
        role = spec.role if spec else engine.role_for(self.db["champions"][cid])
        allowed = engine.compatible(cid, tier, style)
        gear = [
            (key, engine.links.items[key], key in engine.available and key not in engine.boots)
            for key in purchases
            if key in engine.links.items
        ]
        active = [(key, self.tags.get(key, frozenset())) for key in selected if key in self.cards]
        first = next((key for key, _, full in gear if full), None)
        destiny = self.db["hero_augment_items"].get(cid, {}).get("3081", {}).get("items", ())
        first_matches = first and any(
            str(row["item"]) == first and not row.get("low_sample") for row in destiny
        )
        enemy = enemy_bonuses(pressure)
        # Precalculate once per input change instead of once per card.
        by_tag = {}
        for key, tags, full in gear:
            for tag in tags:
                by_tag.setdefault(tag, []).append((full, key))
        item_support = {}
        for tag, hits in by_tag.items():
            weight = 5 if tag in {"power", "attack", "tank_hp", "ability_haste", "speed"} else 8
            amount = min(12, sum(weight if full else 2 for full, _ in hits))
            _, key = max(hits)
            item_support[tag] = (amount, key, tag, len(hits))
        rows = {}
        for aid, (base, stats) in self.stats(cid, tier).items():
            tags = self.tags.get(aid, frozenset())
            # The observed champion aggregate mixes several builds. Reduce
            # its weight when a player deliberately picks an alternative.
            if spec:
                base = 50 + round((base - 50) * (0.55 if manual else 0.8))
            parts = []
            if stats["games"] and stats["low_sample"]:
                parts.append((-4, "小样本"))
            required = engine.rules["augment_core"].get(aid, ())
            supported = next((key for key in required if key in purchases), None)
            gear_fit = max((item_support[t] for t in tags if t in item_support), default=None)
            if aid == "3081" and first_matches:
                parts.append((6, "首件样本·" + engine.items[first]["name"]))
            elif aid == "1004" and "ult" in item_support:
                parts.append((-12, "禁用大招影响已购装备"))
            elif aid == "1319" and "6664" in purchases:
                parts.append((14, "已购" + engine.items["6664"]["name"]))
            elif supported:
                parts.append((14, "已购" + engine.items[supported]["name"]))
            elif required and not allowed.intersection(required):
                parts.append((-18, "所需装备不合路线"))
            elif gear_fit:
                amount, key, tag, count = gear_fit
                source = engine.items[key]["name"] if count == 1 else f"{count}件装备"
                parts.append((amount, "已购" + source + "·" + NAMES[tag]))

            linked = max(
                (
                    (11 if (aid, key) in self.pairs else 7, key)
                    for key, known in active
                    if key != aid and ((aid, key) in self.pairs or tags & known)
                ),
                default=None,
            )
            conflict = next(
                (key for key, _ in active if key in engine.links.conflicts.get(aid, ())), None
            )
            if conflict:
                parts.append((-22, "冲突·" + self.cards[conflict]["name"]))
            elif linked:
                parts.append((linked[0], "联动·" + self.cards[linked[1]]["name"]))

            defensive = {"3264": "mr", "3265": "armor"}.get(aid)
            matchup = (
                enemy.get(defensive)
                if defensive
                else max((enemy[tag] for tag in tags if tag in enemy), default=None)
            )
            if matchup:
                parts.append(matchup)
            if spec:
                if aid in {"1361", "1319"} and not {"3068", "6664"}.intersection(allowed):
                    if not required:
                        parts.append((-18, "本流派不出献祭装"))
                elif aid == "1134" and role != "fighter":
                    parts.append((-9, "需放弃远程优势"))
                elif tags.intersection(spec.tags[:2]):
                    parts.append((15 if manual else 6, spec.name))
                elif tags.intersection(spec.tags[2:]):
                    parts.append((8 if manual else 3, spec.name))
            elif tags & ROLE_FIT[role]:
                parts.append((3, "契合英雄定位"))

            score = max(0, min(100, base + sum(n for n, _ in parts)))
            summary = "英雄样本" if stats["games"] else "无样本起分"
            detail = [f"{summary} {base}", *(f"{why} {n:+d}" for n, why in parts)]
            # Keep short labels front and centre. Hover shows the complete sum.
            reason = " · ".join(
                f"{why} {n:+d}" for n, why in sorted(parts, key=lambda p: -abs(p[0]))[:2]
            ) or (f"英雄样本基准 {base} 分" if stats["games"] else "暂无该英雄样本")
            rows[aid] = {
                **stats,
                "value": score,
                "reason": reason,
                "factors": detail,
                "selected": aid in selected,
                "best": False,
            }
        return Board(rows, self.cards)
