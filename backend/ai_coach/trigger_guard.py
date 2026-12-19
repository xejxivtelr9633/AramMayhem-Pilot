"""Per-match, edge-triggered decisions. No polling of an AI service."""

from __future__ import annotations

import hashlib
import json
import time
from enum import StrEnum

from backend.engine.threats import player_and_teams


class Scene(StrEnum):
    GAME_START = "GAME_START"
    SHOP_UPDATE = "SHOP_UPDATE"
    AUGMENT_TIEBREAK = "AUGMENT_TIEBREAK"


def state_hash(selected, owned, enemy_completed, top_fed) -> str:
    content = [
        sorted(map(str, selected)),
        sorted(map(str, owned)),
        sorted((str(cid), sorted(map(str, items))) for cid, items in enemy_completed),
        str(top_fed or ""),
    ]
    return hashlib.sha256(json.dumps(content, separators=(",", ":")).encode()).hexdigest()


class TriggerGuard:
    def __init__(self, cooldown: float = 45):
        self.cooldown = cooldown
        self.started = False
        self.previous_dead = None
        self.last_shop = float("-inf")
        self.last_shop_augments = set()
        self.hashes: dict[Scene, str] = {}

    def poll(
        self, live: dict, selected, plan: dict, engine, now: float | None = None
    ) -> Scene | None:
        me, _, enemies = player_and_teams(live)
        if not me or not plan["champion"]:
            return None
        now = time.monotonic() if now is None else now
        dead = me.get("isDead")
        edge = self.previous_dead is False and dead is True
        if isinstance(dead, bool):
            self.previous_dead = dead
        if not self.started:
            scene = Scene.GAME_START
        elif (
            edge
            and live["activePlayer"].get("currentGold", 0) >= 1200
            and (now - self.last_shop >= self.cooldown or set(selected) - self.last_shop_augments)
        ):
            scene = Scene.SHOP_UPDATE
        else:
            return None
        fed = plan["threat"]["fed_alerts"]
        signature = state_hash(
            selected,
            engine.completed(me),
            [(engine.champions.resolve(p), engine.completed(p)) for p in enemies],
            fed[0]["id"] if fed else None,
        )
        if self.hashes.get(scene) == signature:
            return None
        self.hashes[scene] = signature
        if scene == Scene.GAME_START:
            self.started = True
        else:
            self.last_shop = now
            self.last_shop_augments = set(selected)
        return scene
