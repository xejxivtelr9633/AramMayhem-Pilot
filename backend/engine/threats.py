"""Read-only Live Client payload interpretation and threat scoring."""

from __future__ import annotations

from collections.abc import Iterable

from . import decisions
from .execution import Execution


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
    return decisions._weight(enemy.get("level", 1), k, d, a, avg_level)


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
    def __init__(self, db, rules, champions, roles, execution=None):
        self.execution = execution or Execution()
        self.items = db["items"]
        self.rules = rules
        self.champions = champions
        self.roles = roles
        self.tags = {
            key: classify(item, rules["item_overrides"]) for key, item in self.items.items()
        }

        self._tags = {key: sorted(tags) for key, tags in self.tags.items()}

    def _enemy(self, enemy: dict) -> dict:
        champ = self.champions.get(enemy) or {}
        alias = champ.get("alias", "")
        role = self.roles.get(alias)
        # Wallets aren't exposed. Resolve the static price first, falling back
        # to the live inventory for unknown or mode-specific variants.
        items = []
        for row in enemy.get("items", []):
            key = str(row.get("itemID") or "")
            price = max(0, self.items.get(key, {}).get("price") or row.get("price") or 0)
            items.append((price, self._tags.get(key, [])))
        scores = enemy.get("scores") or {}
        return {
            "id": champ.get("id"),
            "name": champ.get("name", "未知英雄"),
            "level": enemy.get("level", 1),
            "kda": [scores.get(k, 0) for k in ("kills", "deaths", "assists")],
            "prior": self.rules["ad_overrides"].get(alias, self.rules["ad_priors"].get(role, 0.5)),
            "heal": alias in self.rules["high_heal"],
            "shield": alias in self.rules["high_shield"],
            "tank": role == "tank",
            "items": items,
        }

    def evaluate(self, enemies: Iterable[dict]) -> dict:
        return self.execution.call(decisions.assess, [self._enemy(row) for row in enemies])
