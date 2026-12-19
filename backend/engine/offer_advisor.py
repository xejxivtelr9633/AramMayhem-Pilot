"""One local score per champion, tier, inventory, selected augments and enemy team."""

from __future__ import annotations

from collections import Counter
from functools import lru_cache

from backend.engine import decisions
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


class Board:
    """Cached by actual inputs. Never mutate these rows to flag a visible winner."""

    def __init__(self, rows, cards, ranked):
        self.rows = rows
        self.ranked = ranked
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
        pairs = {}
        for left, right in PAIRS:
            for a in left.split():
                for b in right.split():
                    pairs.setdefault(a, set()).add(b)
                    pairs.setdefault(b, set()).add(a)
        self.catalog = engine.execution.prepare(
            "catalog",
            {
                "names": NAMES,
                "cards": {
                    aid: {
                        "name": row["name"],
                        "tags": sorted(self.tags.get(aid, ())),
                        "required": engine.rules["augment_core"].get(aid, []),
                        "pairs": sorted(pairs.get(aid, ())),
                        "conflicts": sorted(engine.links.conflicts.get(aid, ())),
                    }
                    for aid, row in self.cards.items()
                },
            },
        )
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
        samples = []
        metadata = []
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
            small = bool(not games or stat["low_sample"])
            samples.append(
                {
                    "id": aid,
                    "games": games,
                    "wins": stat["wins"] if games else 0,
                    "baseline": base,
                    "prior_games": prior_games,
                    "low_sample": small,
                }
            )
            metadata.append(
                {
                    "id": aid,
                    "games": games,
                    "win_rate": rate,
                    "tier": chosen,
                    "low_sample": small,
                }
            )
        return self.engine.execution.prepare("samples", samples), metadata

    def _rank(self, cid, tier, style, manual, selected, purchases, pressure):
        engine = self.engine
        spec = STYLES.get(style)
        role = spec.role if spec else engine.role_for(self.db["champions"][cid])
        samples, metadata = self.stats(cid, tier)
        state = {
            "gear": [
                {
                    "id": key,
                    "name": engine.items[key]["name"],
                    "tags": sorted(engine.links.items[key]),
                    "full": key in engine.available and key not in engine.boots,
                }
                for key in purchases
                if key in engine.links.items
            ],
            "selected": list(selected),
            "allowed": sorted(engine.compatible(cid, tier, style)),
            "destiny": engine.destiny_items(cid, "3081", reliable_only=True),
            "pressure": [[PRESSURE[k][0], level, PRESSURE[k][1]] for k, level in pressure],
            "locked": manual,
            "style": spec.name if spec else "",
            "style_tags": list(spec.tags) if spec else [],
            "role": role,
            "role_fit": sorted(ROLE_FIT[role]),
        }
        scored = engine.execution.call(decisions.rank, self.catalog, samples, state)
        rows = {}
        for sample, (value, reason, factors) in zip(metadata, scored["rows"], strict=True):
            aid = sample["id"]
            rows[aid] = {
                **sample,
                "value": value,
                "reason": reason,
                "factors": factors,
                "selected": aid in selected,
                "best": False,
            }
        return Board(rows, self.cards, [rows[metadata[i]["id"]] for i in scored["order"]])
