"""Locate the native equipped-augment tray without relying on absolute screen positions."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import product

import cv2
import numpy as np

from .template_matcher import Hit, normalized

# Relative to the inner tray, the top row contains three square textures. The
# fourth augment wraps to the lower left. The portrait overlaps the top right.
_CENTRES = ((33, 32), (87, 32), (141, 32), (33, 88))
_SIZE = 32


@dataclass(frozen=True, slots=True)
class Tray:
    x: int
    y: int
    width: int
    height: int

    def slot(self, index):
        x, y = _CENTRES[index]
        return (
            self.x + self.width * x / 175,
            self.y + self.height * y / 120,
            round(self.width * 48 / 175),
        )


def find_tray(gray: np.ndarray) -> Tray | None:
    """Require a dark, bottom-aligned tray with three independently verified rails."""
    height, width = gray.shape
    # Limit the contour search even on an ultrawide display.
    origin = max(0, width - round(2.1 * height))
    for threshold in (31, 43, 24, 56):
        dark = cv2.inRange(gray[:, origin:], 0, threshold)
        contours, _ = cv2.findContours(dark, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            x, y, w, h = cv2.boundingRect(contour)
            x += origin
            if not (
                max(36, height * 0.14) <= h <= height * 0.63
                and 1.37 < w / h < 1.56
                and 0 < height - y - h <= h * 0.09
                and 2.60 * w < width - x < 3.55 * w
                and cv2.contourArea(contour) >= 0.72 * w * h
            ):
                continue
            pad = max(3, round(0.038 * h))
            if x < pad or y < pad:
                continue
            top = gray[y - pad : y, x : x + w]
            left = gray[y : y + h, x - pad : x]
            bottom = gray[y + h : y + h + pad, x : x + round(0.8 * w)]
            if (
                (top >= 45).mean(axis=1).max() > 0.65
                and (left >= 42).mean(axis=0).max() > 0.65
                and (bottom >= 38).mean(axis=1).max() > 0.52
            ):
                return Tray(x, y, w, h)
    return None


def _resize(tile):
    mode = cv2.INTER_AREA if tile.shape[0] >= _SIZE else cv2.INTER_CUBIC
    return cv2.resize(tile, (_SIZE, _SIZE), interpolation=mode)


class TrayMatcher:
    """Compare the original small textures, including peripheral, low-alpha details."""

    def __init__(self, sources):
        self.ids = tuple(sources)
        y, x = (np.indices((_SIZE, _SIZE)) + 0.5) / _SIZE
        # Ignore the portrait's circular gold rim and the adjoining level badge
        # in slot 3 only. Compare all templates with exactly the same mask.
        self.clear = ((x - 1.98) ** 2 + (y - 0.93) ** 2 > 1.18**2) & ((y < 0.85) | (x < 0.45))
        tiles = np.stack([_resize(tile) for tile in sources.values()])
        self.bank = (self._vectors(tiles, False), self._vectors(tiles, True))

    def _vectors(self, tiles, clipped):
        return normalized(tiles[:, self.clear] if clipped else tiles.reshape(len(tiles), -1))

    def read(self, gray, cx, cy, size, pos):
        if size < 13:
            return None
        height, width = gray.shape
        tiles = []
        for side in (size, size - 1, size + 1):
            left, top = round(cx - side / 2), round(cy - side / 2)
            for dx, dy in product((-1, 0, 1), repeat=2):
                x, y = left + dx, top + dy
                if 0 <= x <= width - side and 0 <= y <= height - side:
                    tiles.append(_resize(gray[y : y + side, x : x + side]))
        if not tiles:
            return None
        clipped = pos == 2
        views = self._vectors(np.stack(tiles), clipped)
        scores = cv2.gemm(self.bank[clipped], views, 1, None, 0, flags=cv2.GEMM_2_T).max(axis=1)
        first = int(scores.argmax())
        peak = float(scores[first])
        if peak < 0.87:
            return None
        # Retain near-ties across *all* rarities. Only an observed offer may
        # disambiguate them. A matching silhouette alone cannot select a card.
        keys = tuple(self.ids[i] for i in np.flatnonzero(scores >= peak - 0.025))
        return Hit(self.ids[first], min(1.0, peak), keys, "")
