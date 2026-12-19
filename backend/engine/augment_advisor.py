"""Indexed lookups. No network, disk reads or pinyin conversion on the hot path."""

from __future__ import annotations

import re
from functools import lru_cache

from backend.data_sync import RARITIES


def folded(value: object) -> str:
    return re.sub(r"[\W_]+", "", str(value).casefold())


def tier_key(tier: str) -> str:
    return "high" if tier == "top" else tier


class ChampionIndex:
    def __init__(self, db: dict):
        self.champions = db["champions"]
        self.index = {}
        for cid, row in self.champions.items():
            for name in (cid, row["alias"], row["name"], row["title"], *row["aliases"]):
                if name:
                    self.index[folded(name)] = cid
        for other, internal in {
            "Wukong": "MonkeyKing",
            "NunuWillump": "Nunu",
            "RenataGlasc": "Renata",
            "DrMundo": "DrMundo",
        }.items():
            if folded(internal) in self.index:
                self.index[folded(other)] = self.index[folded(internal)]

    def resolve(self, value: str | int | dict) -> str | None:
        if isinstance(value, dict):
            # A CN display name may be a title, the champion, or a translated skin.
            raw = str(value.get("rawChampionName") or "").rsplit("_", 1)[-1]
            for key in (value.get("championId"), raw, value.get("championName")):
                if key and (cid := self.index.get(folded(key))):
                    return cid
            return None
        return self.index.get(folded(str(value).rsplit("_", 1)[-1]))

    def get(self, value: str | int | dict) -> dict | None:
        return self.champions.get(self.resolve(value))


class Selection:
    """Stable slot positions; locking the same card twice is idempotent."""

    def __init__(self, cards: dict, previous=()):
        self.cards = cards
        self.slots: list[str | None] = [None] * 4
        for index, key in enumerate(previous):
            if index < 4 and key in cards and key not in self.slots:
                self.slots[index] = key

    @property
    def ids(self) -> list[str]:
        return [aid for aid in self.slots if aid is not None]

    def lock(self, aid: str | int) -> int:
        aid = str(aid)
        if aid not in self.cards:
            raise ValueError("该强化符文不在当前模式中")
        if aid in self.slots:
            return self.slots.index(aid)
        if None not in self.slots:
            raise ValueError("已锁定四个强化符文，请先移除一个")
        position = self.slots.index(None)
        self.slots[position] = aid
        return position

    def remove(self, aid: str | int) -> None:
        key = str(aid)
        if key in self.slots:
            self.slots[self.slots.index(key)] = None


class AugmentAdvisor:
    def __init__(self, db: dict):
        self.db = db
        self.champions = ChampionIndex(db)
        self.cards = {
            aid: card for aid, card in db["augments"].items() if aid not in db["excluded_augments"]
        }
        self._index = {
            key: (folded(row["name"]), row["initials"], row["pinyin"], key)
            for key, row in self.cards.items()
        }
        self._ranking = lru_cache(maxsize=256)(self._rank)

    def _rank(self, cid: str | None, tier: str) -> tuple[dict, ...]:
        table = self.db["tiers"][tier]
        prior = table["heroes"].get(cid, {}).get("win_rate", 0.5)
        rows = table["hero_augments"].get(cid, {})
        result = []
        for aid, card in self.cards.items():
            stats = rows.get(aid)
            # Retain the observed rate separately. Rank reliable samples first,
            # then shrink sparse observations towards this champion's own rate.
            score = (stats["wins"] + 300 * prior) / (stats["games"] + 300) if stats else 0.0
            result.append(
                {
                    **card,
                    "games": stats["games"] if stats else 0,
                    "win_rate": stats["win_rate"] if stats else None,
                    "low_sample": stats["low_sample"] if stats else True,
                    "score": score,
                }
            )
        result.sort(key=lambda r: (r["low_sample"], -r["score"], -r["games"], r["id"]))
        return tuple(result)

    def catalog(self, champion: str | int | dict, tier: str = "high") -> tuple[dict, ...]:
        return self._ranking(self.champions.resolve(champion), tier_key(tier))

    def search(
        self,
        query: str = "",
        champion: str | int | dict = "",
        tier: str = "high",
        rarity: str | None = None,
        limit: int = 12,
        selected=(),
    ) -> list[dict]:
        tier = tier_key(tier)
        if tier not in self.db["tiers"] or (rarity and rarity not in RARITIES):
            raise ValueError("未知分段或稀有度")
        cid = self.champions.resolve(champion)
        ranked = self._ranking(cid, tier)
        needle = folded(query)
        omit = set(map(str, selected))
        matches = []
        for row in ranked:
            aid = row["id"]
            if aid in omit or (rarity and row["rarity"] != rarity):
                continue
            if not needle:
                if cid and not row["games"]:
                    continue
                matches.append(row)
                if len(matches) >= limit:
                    break
            else:
                keys = self._index[aid]
                if any(needle in field for field in keys):
                    matches.append(row)
        if needle:

            def relevance(row: dict) -> int:
                keys = self._index[row["id"]]
                if needle in keys:
                    return 0
                return 1 if any(k.startswith(needle) for k in keys) else 2

            matches.sort(key=relevance)
        return matches[: max(0, limit)]

    def top(self, champion: str | int | dict, tier: str = "high", **options) -> list[dict]:
        if not self.champions.resolve(champion):
            return []
        return self.search(champion=champion, tier=tier, **options)
