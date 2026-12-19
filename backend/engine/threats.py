"""Read-only Live Client payload interpretation and threat scoring."""

from __future__ import annotations

from collections.abc import Iterable


def player_and_teams(live: dict) -> tuple[dict, list[dict], list[dict]]:
    active = live.get("activePlayer") or {}
    players = live.get("allPlayers") or []
    player = None
    for key in ("riotId", "summonerName", "riotIdGameName"):
        name = active.get(key)
        if name:
            matches = [p for p in players if p.get(key) == name]
            if len(matches) == 1:
                player = matches[0]
                break
    if not player or not player.get("team"):
        return {}, [], []
    allies = [p for p in players if p is not player and p.get("team") == player["team"]]
    enemies = [p for p in players if p.get("team") and p["team"] != player["team"]]
    return player, allies, enemies


def item_ids(player: dict) -> list[str]:
    return [str(row["itemID"]) for row in player.get("items", []) if row.get("itemID")]


def active_threats(threat: dict, thresholds: dict) -> dict[str, float]:
    """Only round for presentation, so gear and card cutoffs agree."""
    if not threat.get("enemies"):
        return {}
    weights = {
        **threat["scores"],
        "ad": threat["ratio_ad"] * 100,
        "ap": (1 - threat["ratio_ad"]) * 100,
    }
    return {
        kind: score
        for kind, score in weights.items()
        if score > 0 and score + 1e-8 >= thresholds[kind] * (100 if kind in {"ad", "ap"} else 1)
    }


def fed_weight(enemy: dict, avg_level: float) -> float:
    scores = enemy.get("scores") or {}
    k, d, a = (scores.get(key, 0) for key in ("kills", "deaths", "assists"))
    # Add hundredths before dividing so the alert boundary is exactly inclusive.
    points = 100 + 8 * (k - d) + 3 * a + 5 * (enemy.get("level", 1) - avg_level)
    return min(180, max(60, points)) / 100


def classify(item: dict, overrides: dict) -> frozenset[str]:
    categories = set(item["categories"])
    stats = item["stats"]
    tags = set()
    if "Damage" in categories or "攻击力" in stats:
        tags.add("ad")
    if "SpellDamage" in categories or "法术强度" in stats:
        tags.add("ap")
    if "CriticalStrike" in categories or "暴击几率" in stats:
        tags.add("crit")
    if categories & {"LifeSteal", "SpellVamp"} or "吸血" in stats:
        tags.add("heal")
    if "治疗和护盾强度" in stats:
        tags.update(("heal", "shield"))
    if ("Health" in categories and categories & {"Armor", "SpellBlock", "MagicResist"}) or (
        "Armor" in categories and "SpellBlock" in categories
    ):
        tags.add("tank")
    tags.update(tag for tag, ids in overrides.items() if item["id"] in ids)
    return frozenset(tags)


class ThreatModel:
    def __init__(self, db, rules, champions, roles):
        self.items = db["items"]
        self.rules = rules
        self.champions = champions
        self.roles = roles
        self.tags = {
            key: classify(item, rules["item_overrides"]) for key, item in self.items.items()
        }

    def evaluate(self, enemies: Iterable[dict]) -> dict:
        enemies = list(enemies)
        avg = sum(p.get("level", 1) for p in enemies) / max(1, len(enemies))
        ad, ap = 0.0, 0.0
        exposure = {key: [] for key in ("crit", "heal", "shield", "tank")}
        details = []
        for other in enemies:
            champ = self.champions.get(other) or {}
            alias = champ.get("alias", "")
            role = self.roles.get(alias)
            prior = self.rules["ad_overrides"].get(alias, self.rules["ad_priors"].get(role, 0.5))
            weight = fed_weight(other, avg)
            # Enemy wallets aren't exposed. Count inventory value plus an innate
            # level budget, then split mixed or defensive purchases using the prior.
            innate = 600 + other.get("level", 1) * 110
            physical = innate * prior
            spent = 0
            counts = dict.fromkeys(exposure, 0)
            for row in other.get("items", []):
                key = str(row.get("itemID") or "")
                item = self.items.get(key, {})
                price = max(0, item.get("price") or row.get("price") or 0)
                spent += price
                tags = self.tags.get(key, ())
                pure_ad, pure_ap = "ad" in tags, "ap" in tags
                share = (0.86 * int(pure_ad) + 0.14 * prior) if pure_ad != pure_ap else prior
                physical += price * share
                for key in counts:
                    if key in tags:
                        counts[key] += 1
            power = (innate + spent) * weight
            ad += physical * weight
            ap += power - physical * weight
            strengths = {
                "crit": min(1, 0.77 * counts["crit"]),
                "heal": min(1, int(alias in self.rules["high_heal"]) + 0.48 * counts["heal"]),
                "shield": min(1, int(alias in self.rules["high_shield"]) + 0.5 * counts["shield"]),
                "tank": min(1, int(role == "tank") + 0.46 * counts["tank"]),
            }
            for key, value in strengths.items():
                exposure[key].append((power, value))
            details.append(
                {
                    "id": champ.get("id"),
                    "name": champ.get("name", "未知英雄"),
                    "kda": [
                        other.get("scores", {}).get(k, 0) for k in ("kills", "deaths", "assists")
                    ],
                    "fed_weight": round(weight, 4),
                    "fed": weight >= 1.35,
                    "level": other.get("level", 1),
                    "inventory_gold": spent,
                    "power": round(power, 2),
                }
            )
        total = ad + ap
        scores = {}
        for key, pairs in exposure.items():
            # A broad composition matters even if the supports own cheap items.
            raw = sum((18 + 90 * power / total) * value for power, value in pairs) if total else 0
            scores[key] = min(100, round(raw))
        alerts = sorted((r for r in details if r["fed"]), key=lambda x: -x["power"])
        return {
            "threat_ad": round(ad, 2),
            "threat_ap": round(ap, 2),
            "ratio_ad": round(ad / total, 5) if total else 0.5,
            "scores": scores,
            "fed_alerts": alerts,
            "enemies": details,
        }
