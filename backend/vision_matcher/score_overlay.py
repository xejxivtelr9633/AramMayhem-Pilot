"""Join measured slots to the existing board and send numeric labels to the EXE.

Only the desktop host owns this output pipe. No screen geometry, window handles
or pixels go into WebSocket snapshots, the coach, logs or persisted settings.
"""

from __future__ import annotations

import asyncio
import math
import time
from decimal import ROUND_HALF_UP, Decimal
from typing import NamedTuple


class Anchor(NamedTuple):
    key: str
    left: int
    top: int
    width: int
    height: int


class CardRow(NamedTuple):
    game: int
    captured: float
    slots: tuple[Anchor | None, ...]


def _calibrated_faces(boxes):
    """Use the spacing of three calibrated glyphs, independent of icon crop size."""
    if len(boxes) != 3:
        return []
    xs = [b["left"] + b["width"] / 2 for b in boxes]
    ys = [b["top"] + b["height"] / 2 for b in boxes]
    pitch = (xs[2] - xs[0]) / 2
    if pitch <= 0 or abs(xs[1] - xs[0] - pitch) > pitch * 0.06 or max(ys) - min(ys) > pitch * 0.06:
        return []
    height = pitch * 640 / 490
    return [(x, y - 0.195 * height, height) for x, y in zip(xs, ys, strict=True)]


def locate_scores(view, monitor, band, faces, boxes, groups, captured) -> CardRow | None:
    """Anchor to the *current* inner faces, never the previous four-card track."""
    if not view.active or not view.game or len(groups) not in (3, 4):
        return None
    if faces:
        centers = [
            None if f.hidden else (band["left"] + f.x, band["top"] + f.top, f.height) for f in faces
        ]
    else:
        centers = _calibrated_faces(boxes)
    if len(centers) != len(groups):
        return None
    slots: list[Anchor | None] = [None] * len(groups)
    for i, (face, choices) in enumerate(zip(centers, groups, strict=True)):
        if not face or len(choices) != 1:
            continue
        x, top, h = face
        if not 0.28 * monitor["height"] <= h <= 0.61 * monitor["height"]:
            continue
        # Around 86% down the outer card, above its bottom trim and reroll.
        # No part touches the icon, title, category or upper description area.
        w, height = round(0.49 * h), max(28, round(0.106 * h))
        left, y = round(x - w / 2), round(top + 0.888 * h - height / 2)
        region = {"left": left, "top": y, "width": w, "height": height}
        if cover := view.cover(region):
            # A panel can clip just a corner of an otherwise readable card.
            # Stay within the dark face and never draw on top of the panel.
            gap = max(2, round(0.006 * h))
            if cover.bottom + gap <= 0.023 * h:
                y += cover.bottom + gap
            elif cover.right + gap <= 0.20 * w:
                left += cover.right + gap
                w -= cover.right + gap
            elif w - cover.left + gap <= 0.20 * w:
                w = cover.left - gap
            else:
                continue
            region = {"left": left, "top": y, "width": w, "height": height}
        if (
            w < 3.5 * height
            or left < monitor["left"]
            or y < monitor["top"]
            or left + w > monitor["left"] + monitor["width"]
            or y + height > monitor["top"] + monitor["height"]
            or not view.inside_game(region)
            or view.cover(region)
        ):
            continue
        slots[i] = Anchor(choices[0], left, y, w, height)
    return CardRow(view.game, captured, tuple(slots)) if any(slots) else None


def score_line(row: CardRow | None, state: dict, now: float) -> str | None:
    """Slot index *and* ID must agree. A reroll can never borrow another score."""
    vision = state.get("vision", {})
    offers = state.get("offers", [])
    if (
        not row
        or not 0 <= now - row.captured <= 0.9
        or state.get("phase") != "IN_GAME"
        or state.get("mock")
        or state.get("reviewing")
        or not vision.get("enabled")
        or not vision.get("show_card_scores")
        or vision.get("status") not in ("active", "panel")
        or len(offers) != len(row.slots)
    ):
        return None
    values = []
    for i, (anchor, group) in enumerate(zip(row.slots, offers, strict=True)):
        if not anchor or len(group) != 1 or group[0]["id"] != anchor.key:
            continue
        entry = group[0]
        rate, value = entry.get("win_rate"), entry.get("value")
        if type(value) is not int or not 0 <= value <= 100:
            continue
        # Match the dashboard's (fraction * 100).toFixed(1), including ties.
        tenths = -1
        if (
            entry.get("games")
            and isinstance(rate, (int, float))
            and math.isfinite(rate)
            and 0 <= rate <= 1
        ):
            tenths = int(Decimal(rate * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP) * 10)
        flags = int(tenths >= 0 and bool(entry.get("best")))
        if tenths >= 0 and entry.get("low_sample"):
            flags |= 2
        if tenths >= 0 and entry.get("tier") == "all" and state.get("tier") != "all":
            flags |= 4
        values.append(",".join(map(str, (i, *anchor[1:], value, tenths, flags))))
    return " ".join([str(row.game), *values]) if values else None


def _write(line):
    print("PILOT_SCORES " + line, flush=True)


class ScorePipe:
    """One replaceable pending line, so pipe writes never block the main loop."""

    def __init__(self, write=_write):
        self.write = write
        self.row = None
        self.last = None
        self.pending = None
        self.task = None

    def observe(self, row, state):
        self.row = row
        self.refresh(state, heartbeat=True)

    def refresh(self, state, *, heartbeat=False):
        if self.row is None and self.last is None:
            return
        line = score_line(self.row, state, time.monotonic())
        if line is None:
            self.row = None
        if line == self.last and not (line and heartbeat):
            return
        self.last = line
        self.pending = line or "-"
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self._drain())

    async def _drain(self):
        while self.pending is not None:
            line, self.pending = self.pending, None
            try:
                await asyncio.to_thread(self.write, line)
            except (OSError, ValueError):
                # A lost parent pipe must never take down capture or scoring.
                self.last = self.row = self.pending = None

    def clear(self):
        self.observe(None, {})

    async def close(self):
        self.clear()
        if self.task is not None:
            await self.task
