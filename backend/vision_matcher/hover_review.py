"""Short, opt-in verification of one equipped socket under the game cursor."""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from backend import MAX_PICKS

from .equipped import lower_hud, mono
from .equipped_grid import find_tray
from .window_guard import Rect, game_cursor

INTERVAL = 0.10


@dataclass(frozen=True, slots=True)
class Socket:
    position: int
    region: dict
    side: int

    def contains(self, point):
        if point is None:
            return False
        box = Rect.of(self.region)
        x, y = point
        # Exclude the padding used by the matcher, including gaps between slots.
        return (
            abs(2 * x - box.left - box.right) < self.side
            and abs(2 * y - box.top - box.bottom) < self.side
        )


def _locate(frame, sockets, point):
    if sockets:
        candidates = [Socket(i, box, round(box["width"] / 1.3)) for i, box in enumerate(sockets)]
    else:
        area = lower_hud(frame.monitor, tray_only=True)
        if not Rect.of(area).contains(*point) or not frame.view.inside_game(area):
            return None
        if (
            point[1] < area["top"] + 0.35 * area["height"]
            or point[0] > area["left"] + area["width"] - 0.30 * area["height"]
        ):
            return None
        tray = find_tray(mono(frame.grab(area)))
        if not tray:
            return None
        candidates = []
        for i in range(MAX_PICKS):
            x, y, side = tray.slot(i)
            pad = max(3, round(side * 0.12))
            box = {
                "left": area["left"] + round(x - side / 2) - pad,
                "top": area["top"] + round(y - side / 2) - pad,
                "width": side + 2 * pad,
                "height": side + 2 * pad,
            }
            candidates.append(Socket(i, box, side))
    matches = [s for s in candidates if s.contains(point)]
    if len(matches) == 1:
        socket = matches[0]
        if frame.view.inside_game(socket.region) and not frame.view.cover(socket.region):
            return socket
    return None


def tooltip_region(monitor, socket):
    """Bound the search to the area above the bottom HUD, never the whole screen."""
    h = monitor["height"]
    bottom = monitor["top"] + h
    if socket.region["top"] < bottom - 0.20 * h:
        return None
    mid = monitor["left"] + monitor["width"] // 2
    left = max(monitor["left"], mid - round(0.50 * h))
    right = min(monitor["left"] + monitor["width"], mid + round(0.23 * h))
    top = bottom - round(0.51 * h)
    return {"left": left, "top": top, "width": right - left, "height": socket.region["top"] - top}


def tooltip_title(image, side):
    """Isolate a single dark game tooltip header with gold rails and a divider.

    The right edge and body may extend outside the capture. Only the first
    line to the right of the emblem is eligible for local name recognition.
    """
    gray = mono(image)
    regions = []
    dark = cv2.inRange(gray, 0, 35)
    contours, _ = cv2.findContours(dark, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        if x < 2 or y < 2 or w < 5 * side or h < 1.5 * side:
            continue
        if cv2.contourArea(contour) < 0.78 * w * h:
            continue
        pad = max(2, round(side * 0.10))
        top = gray[max(0, y - pad) : y, x : x + w]
        left = gray[y : y + h, max(0, x - pad) : x]
        if (top >= 49).mean(axis=1).max() < 0.7 or (left >= 49).mean(axis=0).max() < 0.6:
            continue
        block = gray[y : y + h, x : x + w]
        rules = np.flatnonzero((block[: round(3.5 * side)] >= 52).mean(axis=1) > 0.60)
        if not len(rules) or not 1.15 * side <= rules[0] <= 3.4 * side:
            continue
        unit = int(rules[0])
        # Reject plain panels and unrelated text without the HUD emblem.
        emblem = block[:unit, : round(0.84 * unit)]
        if np.count_nonzero(emblem >= 80) < 0.012 * unit**2:
            continue
        strip = block[
            round(0.055 * unit) : round(0.55 * unit), round(0.86 * unit) : min(w, round(7.5 * unit))
        ]
        if strip.size and np.count_nonzero(strip >= 130) >= 0.024 * unit**2:
            regions.append(strip)
    return regions[0] if len(regions) == 1 else None


class HoverReview:
    """One confirmation per visit, independent of the offer timer and full slots."""

    def __init__(self, reader, titles):
        self.reader = reader
        self.titles = titles
        self.reset()

    def reset(self):
        self.socket = None
        self.done = False
        self.retry_at = 0
        self.start = 0
        self.previous = ()
        self.count = 0
        self.strong = 0
        self.title = None
        self.attempts = 0

    def _name(self, frame, socket):
        region = tooltip_region(frame.monitor, socket)
        if not region or not frame.view.inside_game(region):
            return None
        strip = tooltip_title(frame.grab(region), socket.side)
        if strip is None or not socket.contains(game_cursor(frame.view)):
            return None
        # No icon hint: WindowsTitles cannot use its approximate spelling
        # fallback here. Require a unique, exact catalog name.
        result = self.titles.resolve(strip, None, equipped=True)
        return getattr(result, "id", None)

    def poll(self, frame, sockets, slots, now):
        if not self.reader.complete_hud or frame.view.status != "active":
            self.reset()
            return None
        point = game_cursor(frame.view)
        if self.socket and not self.socket.contains(point):
            self.reset()
        if point is None or self.done or now < self.retry_at:
            return None
        if self.socket is None:
            self.socket = _locate(frame, sockets, point)
            if not self.socket:
                self.retry_at = now + 0.15
                return None
            self.start = now
            self.slots = slots
        socket = self.socket
        if slots != self.slots or now - self.start > 1.6:
            self.done = True
            return None
        gray = mono(frame.grab(socket.region))
        h, w = gray.shape
        cursor = (point[0] - socket.region["left"], point[1] - socket.region["top"])
        hit = self.reader.tray.read(
            gray,
            w / 2,
            h / 2,
            socket.side,
            socket.position,
            refine=True,
            cursor=cursor if self.titles else None,
        )
        if not hit or not socket.contains(game_cursor(frame.view)):
            self.previous, self.count, self.strong, self.title = (), 0, 0, None
            return None
        ids = tuple(sorted(hit.candidates))
        if ids != self.previous:
            self.previous, self.count, self.strong, self.title = ids, 0, 0, None
        self.count += 1
        self.strong = self.strong + 1 if not hit.uncertain and hit.score >= 0.94 else 0
        if self.count < 3 or now - self.start < 0.18:
            return None
        if len(ids) == 1 and not self.reader.identical.get(hit.id) and self.strong >= 3:
            key = hit.id
        elif self.titles and self.attempts < 4:
            self.attempts += 1
            self.retry_at = now + 0.18
            key = self._name(frame, socket)
            if key not in ids or key != self.title:
                self.title = key if key in ids else None
                return None
        elif len(ids) == 1 and self.strong:
            return None
        else:
            self.done = True
            return None
        frame.verify()
        if not socket.contains(game_cursor(frame.view)):
            self.reset()
            return None
        self.done = True
        if socket.position < len(slots) and slots[socket.position] == key:
            return None
        return socket.position, key, slots
