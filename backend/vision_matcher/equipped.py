"""Second visual observation of a pick. No mouse, keyboard, text or screen persistence."""

from __future__ import annotations

import math

import cv2
import numpy as np

from backend.vision_matcher.icon_indexer import IconIndex, gradient
from backend.vision_matcher.template_matcher import Hit, TemplateMatcher, ncc

FOLLOW_SECONDS = 24


def lower_hud(monitor: dict) -> dict:
    """Only used after an offer and only when automatic recording is enabled."""
    height = round(monitor["height"] * 0.22)
    return {
        "left": monitor["left"],
        "top": monitor["top"] + monitor["height"] - height,
        "width": monitor["width"] // 2,
        "height": height,
    }


def mono(frame):
    return frame if frame.ndim == 2 else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)


class EquippedReader:
    """Use small HUD art, and require agreement with the preceding offer when possible."""

    def __init__(self, index: IconIndex):
        self.matcher = TemplateMatcher(index)
        self.sources = {item.id: item.base.gray for item in index.originals or index.templates}
        # The HUD has no reliable card border. Keep identical textures together
        # even when the offer templates put them in different rarity buckets.
        by_pixels = {}
        for key, texture in self.sources.items():
            by_pixels.setdefault(texture.tobytes(), set()).add(key)
        self.identical = {k: ids - {k} for ids in by_pixels.values() for k in ids}
        self.scales = {}
        self.tiny = {}
        self.reset()

    def reset(self):
        self.options = ()
        self.until = 0
        self.absent = 0
        self.streak = {}
        self.emitted = set()
        self.cached = {}
        self.track = None

    def pause(self):
        """Keep the last candidates, never a partial confirmation or pick."""
        self.streak.clear()
        self.track = None
        self.absent = 0

    def observe(self, groups, now: float):
        if groups:
            options = tuple(tuple(group) for group in groups)
            if options != self.options:
                self.cached.clear()
            self.options = options
            self.until = now + FOLLOW_SECONDS
            self.pause()
            return
        self.absent += 1
        if now > self.until:
            self.options = ()
            self.track = None
            self.cached.clear()

    def _resolve(self, hit: Hit | None, taken, calibrated):
        if not hit or hit.score < 0.79 or set(hit.candidates).intersection(taken):
            return None
        possible = set(hit.candidates)
        if self.options:
            # A large option and a small equipped icon are independent observations.
            # Recognizing one of several indistinguishable icons is never sufficient.
            offered = {k for group in self.options for k in group}
            possible.intersection_update(offered)
            if len(possible) != 1:
                return None
            key = next(iter(possible))
            if self.identical.get(key, set()).intersection(offered | taken):
                return None
            if not all(self.options) and len(hit.candidates) != 1:
                return None
            return key
        # With no preceding offer, require a user-calibrated slot and unique strong art.
        if calibrated and len(possible) == 1 and hit.score >= 0.88:
            key = next(iter(possible))
            if not self.identical.get(key):
                return key
        return None

    def _stable(self, readings, taken, calibrated):
        next_streak = {}
        for pos, hit in readings:
            aid = self._resolve(hit, taken | self.emitted, calibrated)
            if aid:
                key = (pos, aid)
                next_streak[key] = self.streak.get(key, 0) + 1
        self.streak = next_streak
        needed = 2 if self.options else 3
        if self.options and len(next_streak) != 1:
            return []
        picked = [aid for (_, aid), n in next_streak.items() if n >= needed]
        if len(set(picked)) != len(picked):
            return []
        if picked:
            self.emitted.update(picked)
            self.options = ()
            self.streak.clear()
            self.track = None
            self.cached.clear()
        return picked

    def _native_tile(self, key, side):
        if (key, side) not in self.tiny:
            self.tiny[key, side] = cv2.resize(
                self.sources[key], (side, side), interpolation=cv2.INTER_AREA
            )
        return self.tiny[key, side]

    def _check_shared_art(self, gray, size, hit, taken):
        """Recheck the entire small texture, including translucent peripheral marks.

        Tight alpha masks may leave only the runner shared by several different
        augments. A weak lead or identical art must still require manual review.
        """
        if not hit or not self.options or any(len(group) != 1 for group in self.options):
            return hit
        options = {group[0] for group in self.options}
        previous = set(taken) | self.emitted
        allowed = options | previous
        competing = allowed.intersection(hit.candidates)
        if len(competing) < 2 or not competing.intersection(options):
            return hit
        if not 13 <= size <= 68 or not allowed.issubset(self.sources):
            return hit
        edge = gradient(gray)
        scores = []
        margin = max(3, round(size * 0.10))
        for key in allowed:
            best = 0.0
            for side in range(max(12, size - margin), min(size + margin + 1, min(gray.shape))):
                tile = self._native_tile(key, side)
                shape = ncc(gray, tile)
                if cv2.minMaxLoc(shape)[1] < 0.76:
                    continue
                # Shape and edges must agree at the same location and scale.
                detail = ncc(edge, gradient(tile))
                best = max(best, cv2.minMaxLoc(cv2.addWeighted(shape, 0.7, detail, 0.3, 0))[1])
            scores.append((best, key))
        scores.sort(reverse=True)
        score, winner = scores[0]
        if (
            score >= 0.91
            and score - scores[1][0] >= 0.055
            and winner in competing
            and winner not in previous
        ):
            return Hit(winner, score, (winner,), hit.rarity)
        return None

    def _small_icon(self, gray, estimated):
        """At 16–30 pixels, favour a native-resolution silhouette over upscaling."""
        if not self.options or estimated > 34 or estimated < 13:
            return None
        rows = []
        for key in dict.fromkeys(k for group in self.options for k in group):
            if key not in self.sources:
                continue
            for side in range(max(12, estimated - 3), min(estimated + 4, min(gray.shape))):
                tile = self._native_tile(key, side)
                val = cv2.minMaxLoc(ncc(gray, tile))[1]
                if val >= 0.87:
                    rows.append((val, key, side))
        if not rows:
            return None
        shape, key, side = max(rows)
        tile = self.tiny[key, side]
        detail = cv2.minMaxLoc(ncc(gradient(gray), gradient(tile)))[1]
        combined = 0.7 * shape + 0.3 * detail
        if combined < 0.84:
            return None
        ids = set(self.matcher.index.groups[key])
        ids.update(k for score, k, _ in rows if score >= shape - 0.03)
        return Hit(key, combined, tuple(sorted(ids)), "")

    def read_slots(self, images, taken):
        if self.absent < 2:
            return []
        readings = []
        for pos, image in enumerate(images):
            gray = mono(image)
            # Real HUD sockets often have a coloured rim unrelated to rarity.
            prior = self.cached.get(pos)
            if prior and np.array_equal(prior[0], gray):
                hit = prior[1]
            else:
                hit = self.matcher.match_slot(gray)
                if not hit or hit.score < 0.81:
                    hit = self._small_icon(gray, round(gray.shape[0] / 1.3)) or hit
                self.cached[pos] = (gray.copy(), hit)
            hit = self._check_shared_art(gray, round(gray.shape[0] / 1.3), hit, taken)
            readings.append((pos, hit))
        return self._stable(readings, set(taken), True)

    def _coarse_candidates(self, gray):
        # Multi-scale shortlist in a bounded 96-pixel-high strip. Confirm against
        # the full icon pool at the original resolution, never by the coarse score.
        ratio = gray.shape[0] / 96
        small = cv2.resize(gray, (round(gray.shape[1] / ratio), 96), interpolation=cv2.INTER_AREA)
        sources = set()
        regions = []
        for group in self.options:
            for key in group:
                if key not in self.sources:
                    continue
                tile = self.sources[key]
                fingerprint = tile.tobytes()
                if fingerprint in sources:
                    continue
                sources.add(fingerprint)
                if key not in self.scales:
                    self.scales[key] = [
                        cv2.resize(tile, (s, s), interpolation=cv2.INTER_AREA)
                        for s in (8, 10, 12, 14, 16, 18, 21, 24, 27)
                    ]
                for pattern in self.scales[key]:
                    side = pattern.shape[0]
                    if small.shape[1] < side:
                        continue
                    _, peak, _, (x, y) = cv2.minMaxLoc(ncc(small, pattern))
                    if peak > 0.715:
                        regions.append(
                            (
                                peak,
                                round(ratio * (x + side / 2)),
                                round(ratio * (y + side / 2)),
                                round(ratio * side),
                            )
                        )
        return sorted(regions, reverse=True)[:6]

    def _match_area(self, gray, cx, cy, size, taken):
        for factor in (1, 0.94, 1.06):
            side = round(size * factor)
            r = math.ceil(side * 0.65)
            if cx < r or cy < r or cx + r > gray.shape[1] or cy + r > gray.shape[0]:
                continue
            crop = gray[cy - r : cy + r, cx - r : cx + r]
            if factor == 1 and side <= 34 and (hit := self._small_icon(crop, side)):
                return self._check_shared_art(crop, side, hit, taken)
            hit = self.matcher.match_slot(crop)
            if hit and hit.score >= 0.81:
                return self._check_shared_art(crop, side, hit, taken)
        return None

    def scan(self, image, taken):
        if not self.options or self.absent < 2:
            return []
        gray = mono(image)
        taken = set(taken)
        if self.track:
            x, y, size = self.track
            hit = self._match_area(gray, x, y, size, taken)
            if self._resolve(hit, taken | self.emitted, False):
                return self._stable([((x, y), hit)], taken, False)
            self.track = None
        found = {}
        for _, x, y, size in self._coarse_candidates(gray):
            if any(abs(x - px) + abs(y - py) < size // 2 for px, py in found):
                continue
            hit = self._match_area(gray, x, y, size, taken)
            if self._resolve(hit, taken | self.emitted, False):
                found[x, y] = (size, hit)
        if len(found) != 1:
            self.streak.clear()
            return []
        (x, y), (size, hit) = next(iter(found.items()))
        self.track = (x, y, size)
        return self._stable([((x, y), hit)], taken, False)
