"""Join measured slots to the existing board and send numeric labels to the EXE.

Only the desktop host owns this output pipe. No screen geometry, window handles
or pixels go into WebSocket snapshots, the coach, logs or persisted settings.
"""

from __future__ import annotations

import asyncio
import math
import time
from decimal import ROUND_HALF_UP, Decimal
from statistics import median
from typing import NamedTuple

MAX_ROW_AGE = 0.9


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

    def footprints(self, band):
        return tuple(
            (a.left - band["left"], a.top - band["top"], a.width, a.height) for a in self.slots if a
        )


class ScoreLayout:
    """Hold only geometry while the same card row is still being measured."""

    def __init__(self):
        self.context = None
        self.spans = {}
        self.captured = self.height = self.bottom = 0

    def align(self, context, captured, height, bottom, spans):
        # Glow can move both inner edges inward while the card centres stay put.
        # Compare to the original measurements, never to a drifting moving average.
        # One outer centre can be reconstructed from a shortened contour if
        # the panel hides part of the row. Judge the row by the other centres.
        shifts = [
            abs(sum(spans[i]) - sum(self.spans[i])) / 2 for i in self.spans.keys() & spans.keys()
        ]
        same_row = (
            self.context == context
            and 0 <= captured - self.captured <= MAX_ROW_AGE
            and abs(height - self.height) <= 0.10 * self.height
            and abs(bottom - self.bottom) <= 0.07 * self.height
            and bool(shifts)
            and median(shifts) <= 0.025 * self.height
            and max(shifts) <= 0.09 * self.height
        )
        if not same_row:
            self.context = context
            self.height = height
            self.bottom = bottom
            self.spans.clear()
        self.captured = captured
        # Retain a gap during a reroll, but only return currently visible slots.
        aligned = {i: self.spans.setdefault(i, edges) for i, edges in spans.items()}
        return self.height, self.bottom, aligned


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


def locate_scores(
    view, monitor, band, faces, boxes, groups, captured, *, layout=None
) -> CardRow | None:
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
    valid = [
        face
        for face in centers
        if face and 0.28 * monitor["height"] <= face[2] <= 0.61 * monitor["height"]
    ]
    if not valid:
        return None
    h = median(face[2] for face in valid)
    # A brilliant bottom trim can shorten every dark contour in the row.
    # Cross-check against the native centre-to-centre pitch, skipping covered
    # slots but preserving their indices. Never use modelled centres as proof.
    rails = {i: f.rails for i, f in enumerate(faces) if f.rails and not f.hidden}
    if len(rails) > 1:
        first, last = min(rails), max(rails)
        pitch = (sum(rails[last]) - sum(rails[first])) / (2 * (last - first))
        projected = pitch * 640 / 490
        if 1.035 * h < projected < 1.10 * h:
            h = projected
    # End where the two straight rails turn into bevels. A single baseline
    # avoids stair steps from differing highlights or a reconstructed slot.
    bottom = round(median(top for _, top, _ in valid) + 0.924 * h)
    measured = [right - left for left, right in rails.values()]
    fallback = median(measured) if measured else h * 345 / 640
    spans = {}
    for i, face in enumerate(centers):
        if face not in valid:
            continue
        if i in rails:
            left, right = (band["left"] + edge for edge in rails[i])
        else:
            left, right = round(face[0] - fallback / 2), round(face[0] + fallback / 2)
        spans[i] = (left, right)
    if layout is not None:
        context = (
            view.game,
            view.game_bounds,
            monitor["left"],
            monitor["top"],
            monitor["width"],
            monitor["height"],
            len(groups),
            bool(faces),
        )
        h, bottom, spans = layout.align(context, captured, h, bottom, spans)
    # Apply the current IDs and occlusion after alignment. No former choice or
    # temporary adjustment for a panel may leak into the next frame.
    height = max(28, round(0.103 * h))
    y = bottom - height
    inset = max(1, round(0.003 * h))
    positions = {
        i: (left + inset, right - left - 2 * inset)
        for i, (left, right) in spans.items()
        if len(groups[i]) == 1
    }
    # If a panel just grazes a corner, move the entire row together and
    # shorten it vertically if necessary. Never crop or shift just one side.
    low = bottom + math.ceil(0.013 * h)
    for left, w in positions.values():
        region = {"left": left, "top": y, "width": w, "height": height}
        if (cover := view.cover(region)) and cover.top == 0:
            start = y + cover.bottom + inset
            if low - start >= max(26, round(0.078 * h)):
                y, height = start, min(height, low - start)
    slots: list[Anchor | None] = [None] * len(groups)
    for i, (left, w) in positions.items():
        region = {"left": left, "top": y, "width": w, "height": height}
        if (
            not 3.5 * height <= w <= 7.5 * height
            or left < monitor["left"]
            or y < monitor["top"]
            or left + w > monitor["left"] + monitor["width"]
            or y + height > monitor["top"] + monitor["height"]
            or not view.inside_game(region)
            or view.cover(region)
        ):
            continue
        slots[i] = Anchor(groups[i][0], left, y, w, height)
    return CardRow(view.game, captured, tuple(slots)) if any(slots) else None


def score_line(row: CardRow | None, state: dict, now: float) -> str | None:
    """Slot index *and* ID must agree. A reroll can never borrow another score."""
    vision = state.get("vision", {})
    offers = state.get("offers", [])
    if (
        not row
        or not 0 <= now - row.captured <= MAX_ROW_AGE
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
