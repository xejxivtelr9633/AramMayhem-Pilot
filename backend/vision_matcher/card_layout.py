"""Find the dark inner faces of a single row of three or four Mayhem cards."""

from __future__ import annotations

from dataclasses import dataclass, replace
from itertools import combinations
from math import ceil

import cv2
import numpy as np


def offer_band(monitor: dict) -> dict:
    """A single physical-pixel capture. Never stitch cards from different frames."""
    height = monitor["height"]
    width = min(round(height * 1.58), monitor["width"])
    return {
        "left": monitor["left"] + (monitor["width"] - width) // 2,
        "top": monitor["top"] + round(0.075 * height),
        "width": width,
        "height": round(0.70 * height),
    }


@dataclass(frozen=True, slots=True)
class Face:
    """Measurements relative to the inner face, excluding the bright frame."""

    x: float
    top: float
    height: float
    hidden: bool = False
    rails: tuple[int, int] | None = None

    def measure_rails(self, band: np.ndarray) -> Face:
        """Resolve both inner edges in native pixels, above the label and below the waist."""
        if self.hidden:
            return self
        h = self.height
        y1, y2 = round(self.top + 0.763 * h), round(self.top + 0.810 * h)
        # The contour used to find glyphs is downsampled, and a partly covered
        # row can be reconstructed from a single pitch. Neither is precise enough
        # for aligning a border. Sample only two narrow strips of the same frame.
        near, far = round(0.222 * h), round(0.325 * h)
        cx = round(self.x)
        if y1 < 0 or y2 > len(band) or cx < far or cx + far > band.shape[1]:
            return self
        step = max(1, round(h / 360))
        edges = []
        for side in (-1, 1):
            a, b = sorted((cx + side * near, cx + side * far))
            strip = band[y1:y2, a:b]
            if strip.ndim == 3:
                strip = cv2.cvtColor(strip, cv2.COLOR_BGR2GRAY)
            # A local rise survives highlights on a hovered card. A median
            # rejects sparkles and the thin ends of an occasional long line.
            profile = np.median(strip, axis=0)[::side]
            rising = (profile[step:] >= 70) & (profile[step:] - profile[:-step] >= 27)
            transitions = np.flatnonzero(rising)
            if not transitions.size:
                return self
            edges.append(cx + side * (near + step + int(transitions[0])))
        left, right = edges
        if not 0.50 * h <= right - left <= 0.60 * h or abs(left + right - 2 * cx) > 0.07 * h:
            return self
        return replace(self, rails=(left, right))

    def blocked_by(self, cover) -> bool:
        """Only count our verified panel over the glyph or title, not the trim."""
        if cover is None:
            return False
        h = self.height
        for half, start, end in ((0.155, 0.055, 0.345), (0.22, 0.434, 0.51)):
            if (
                cover.left < self.x + half * h
                and cover.right > self.x - half * h
                and cover.top < self.top + end * h
                and cover.bottom > self.top + start * h
            ):
                return True
        return False

    def obscured(self, cover) -> bool:
        """Both centres are behind the panel. Do not classify even a partial glyph."""
        return bool(
            cover
            and cover.left < self.x + 0.06 * self.height
            and cover.right > self.x - 0.06 * self.height
            and cover.top <= self.top + 0.195 * self.height
            and cover.bottom >= self.top + 0.47 * self.height
        )

    def crops(self, band: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        h = self.height
        # Icon texture is ~34% of the inner height. Include 15% padding either side.
        side = round(0.437 * h)
        left = round(self.x - side / 2)
        top = round(self.top + 0.195 * h - side / 2)
        icon = band[top : top + side, left : left + side]
        # Isolate the name between the glyph and the smaller category badges.
        name = band[
            round(self.top + 0.434 * h) : round(self.top + 0.510 * h),
            round(self.x - 0.27 * h) : round(self.x + 0.27 * h),
        ]
        return icon, name


def _lit_top(gray, x, y, w, h):
    """Recover a top lost to coloured light using the intact width and bottom."""
    # The 368 x 640 inner face keeps its aspect ratio even with a portrait
    # above it. Only extend a short contour when the actual upper trim and
    # side rails corroborate the predicted bounds, never from width alone.
    full = round(w * 640 / 368)
    top = y + h - full
    if top < 0.04 * full:
        return None
    trim = gray[max(0, top - round(0.07 * full)) : top, x : x + w]
    if np.count_nonzero((trim > 115).mean(axis=1) >= 0.75) < 0.012 * full:
        return None
    face = Face(x + w / 2, top, full)
    return face if _partly_visible(gray, 1.0, face) else None


def _faces(gray: np.ndarray, scale: float, height: int) -> list[Face]:
    # Inner contours survive glowing, pale, and multicoloured borders. Decorative
    # corners, a champion portrait and the central glyph can all interrupt them.
    dark = cv2.inRange(gray, 0, 58)
    # The outer edge of a bright frame is a hole in the dark background.
    # Only the dark components themselves can supply an inner width.
    contours, hierarchy = cv2.findContours(dark, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    choices = []
    for index, contour in enumerate(contours):
        x, y, w, h = cv2.boundingRect(contour)
        if not (0.28 * height < h < 0.61 * height and 1.30 < h / w < 1.91):
            continue
        if hierarchy[0, index, 3] != -1:
            continue
        if y < 0.04 * h or y + h >= gray.shape[0] or x <= 0 or x + w >= gray.shape[1]:
            continue
        # An illuminated glyph or glint can join the top border, carving a
        # deep notch in the contour. Check the outline and actual fill separately.
        if cv2.contourArea(cv2.convexHull(contour)) < 0.86 * h * w:
            continue
        if cv2.countNonZero(dark[y : y + h, x : x + w]) < 0.70 * h * w:
            continue
        if h / w < 1.71 and (lit := _lit_top(gray, x, y, w, h)) and lit.height < 0.61 * height:
            choices.append(Face(lit.x / scale, lit.top / scale, lit.height / scale))
            continue
        trim = gray[max(0, y - round(0.085 * h)) : y, x : x + w]
        if h / w <= 1.54 or trim.mean(axis=1).max() < 107:
            continue
        choices.append(Face((x + w / 2) / scale, y / scale, h / scale))
    return sorted(choices, key=lambda card: card.x)


def _partly_visible(gray, scale, face):
    """Keep a broken contour only when the remaining edges corroborate it."""
    x, y, h = face.x * scale, face.top * scale, face.height * scale
    rows = gray[round(y + 0.33 * h) : round(y + 0.87 * h)]
    if not len(rows):
        return False
    fill = rows[:, round(x - 0.24 * h) : round(x + 0.24 * h)]
    if (fill < 70).mean() < 0.67:
        return False
    rails = 0
    for sign in (-1, 1):
        edge = x + sign * 0.31 * h
        rail = rows[:, round(edge - 0.032 * h) : round(edge + 0.032 * h)]
        if rail.size and rail.mean(axis=0).max() >= 81:
            rails += 1
    if rails != 1:
        return rails == 2
    # A pinned panel may hide a side of the frame but leave the icon and
    # title intact. In this case require *both* horizontal trims, each with
    # a majority of bright pixels across the centre, at the predicted height.
    for start, stop in ((-0.085, 0.015), (0.985, 1.085)):
        trim = gray[
            max(0, round(y + start * h)) : round(y + stop * h),
            round(x - 0.21 * h) : round(x + 0.21 * h),
        ]
        if not trim.size or np.count_nonzero((trim > 105).mean(axis=1) >= 0.62) < 2:
            return False
    return True


def _panel_row(gray, scale, width, faces, cover):
    """Restore only a centred row with a known obstruction and two visible faces.

    The panel may hide a complete card *and* cut into the next outline. Use
    a complete face as a ruler, then independently verify every other position.
    The stock layout has a 490 px pitch per 640 px of inner card height.
    """
    for anchor in faces:
        h, y = anchor.height, anchor.top
        for count in (4, 3):
            pitch = h * 490 / 640
            start = (width - (count - 1) * pitch) / 2
            if start < 0.35 * h:
                continue
            positions = [start + i * pitch for i in range(count)]
            if min(abs(x - anchor.x) for x in positions) > 0.035 * h:
                continue
            row = []
            for x in positions:
                face = Face(x, y, h)
                if abs(x - anchor.x) < 0.035 * h:
                    row.append(anchor)
                elif face.obscured(cover):
                    # The central part of both icon and title is obstructed.
                    # Keep the order but never match or OCR this position.
                    row.append(Face(x, y, h, hidden=True))
                elif _partly_visible(gray, scale, face):
                    row.append(face)
                else:
                    break
            if len(row) != count:
                continue
            visible = sum(not face.hidden for face in row)
            if 2 <= visible < count:
                return row
            # At large zoom the top-right panel can interrupt the top trim of
            # two cards while leaving all glyphs exposed. Require two complete
            # measured faces and independently validated rails on every gap.
            if visible != count or count != 4 or cover.bottom > y + 0.16 * h:
                continue
            intact = [
                any(
                    abs(face.x - x) <= 0.035 * h
                    and abs(face.height - h) <= 0.05 * h
                    and abs(face.top - y) <= 0.035 * h
                    for face in faces
                )
                for x in positions
            ]
            if sum(intact) == 2 and all(
                ok or (cover.left < x + 0.32 * h and cover.right > x - 0.32 * h)
                for ok, x in zip(intact, positions, strict=True)
            ):
                return row
    return []


def _tracked_four(gray, scale, faces, previous, cover):
    """A reroll may leave three evenly spaced faces offset by half a card.

    Compare physical positions before trying the three-card layout. Never move
    identities across slots or read the title of a missing card.
    """
    if not faces or len(previous) != 4:
        return []
    row = []
    measured = 0
    for slot in previous:
        x, y, h = slot.x, slot.top, slot.height
        found = next(
            (
                f
                for f in faces
                if abs(f.x - x) < 0.07 * h
                and abs(f.top - y) < 0.06 * h
                and abs(f.height - h) < 0.08 * h
            ),
            None,
        )
        if found is not None:
            measured += 1
            row.append(found)
            continue
        # Preserve a partially covered outline only with independent evidence
        # in this frame. Never inherit the old icon or the old hidden flag.
        face = Face(x, y, h)
        if not face.obscured(cover) and _partly_visible(gray, scale, face):
            row.append(face)
        else:
            row.append(Face(x, y, h, hidden=True))
    if measured >= 2 or (measured and cover and sum(not f.hidden for f in row) >= 2):
        return row
    return []


def locate(
    band: np.ndarray, display_height: int, *, cover=None, previous=(), labels=()
) -> list[Face]:
    """Only accept a geometrically consistent row. Positions scale with height."""
    if not band.size or display_height < 240:
        return []
    scale = min(1.0, 480 / display_height)
    small = cv2.resize(band, None, fx=scale, fy=scale, interpolation=cv2.INTER_LINEAR)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY) if small.ndim == 3 else small
    # A bright horizontal outline near both rails can split the downsampled
    # dark contour in two. Exclude only the last label footprints here. Never
    # change the actual capture, glyphs, titles or the native rail samples.
    for x, y, w, h in labels:
        left, top = max(0, int(x * scale)), max(0, int(y * scale))
        right, bottom = ceil((x + w) * scale), ceil((y + h) * scale)
        if right > left and bottom > top:
            gray[top:bottom, left:right] = 18
    faces = _faces(gray, scale, round(display_height * scale))
    # Keep a repeatable crop while the same panel covers an outer card.
    panel_row = []
    if cover and 1 <= len(faces) < 4:
        panel_row = _panel_row(gray, scale, band.shape[1], faces, cover)
        if len(panel_row) == 4:
            return panel_row
    if previous and (tracked := _tracked_four(gray, scale, faces, previous, cover)):
        return tracked
    if panel_row:
        return panel_row
    if not 2 <= len(faces) <= 8:
        return []
    for count in (4, 3):
        for visible in (count, count - 1):
            for row in combinations(faces, visible):
                h = sum(c.height for c in row) / visible
                top = sum(c.top for c in row) / visible
                if any(abs(c.height - h) > 0.05 * h or abs(c.top - top) > 0.035 * h for c in row):
                    continue
                for indices in combinations(range(count), visible):
                    pitch = (row[-1].x - row[0].x) / (indices[-1] - indices[0])
                    if not 0.66 * h < pitch < 0.87 * h:
                        continue
                    start = row[0].x - indices[0] * pitch
                    end = start + (count - 1) * pitch
                    if abs(start + end - band.shape[1]) > 0.34 * display_height:
                        continue
                    if start < 0.35 * h or end + 0.35 * h > band.shape[1]:
                        continue
                    found = dict(zip(indices, row, strict=True))
                    if any(abs(c.x - start - i * pitch) > 0.04 * h for i, c in found.items()):
                        continue
                    if visible < count:
                        missing = next(i for i in range(count) if i not in found)
                        face = Face(start + missing * pitch, top, h)
                        if not _partly_visible(gray, scale, face):
                            continue
                        found[missing] = face
                    return [found[i] for i in range(count)]
    return []


def shard_row(band: np.ndarray, row: list[Face]) -> bool:
    """The identical wide single badges under all three shards are an extra veto.

    In particular, keep the icon-only fallback safe when Chinese is not installed.
    Adjacent short augment badges have a gap between them.
    """
    for face in row:
        if face.hidden:
            continue
        x, y, h = face.x, face.top, face.height
        tag = band[
            round(y + 0.510 * h) : round(y + 0.539 * h),
            round(x - 0.17 * h) : round(x + 0.17 * h),
        ]
        gray = cv2.cvtColor(tag, cv2.COLOR_BGR2GRAY) if tag.ndim == 3 else tag
        bright = np.flatnonzero((gray > 90).mean(axis=0) > 0.20)
        if not len(bright) or not 0.133 <= (bright[-1] - bright[0] + 1) / h <= 0.147:
            return False
        if np.diff(bright).max() > 0.010 * h:
            return False
    return True
