"""Small unmasked shortlist, followed by masked full-resolution CPU matching."""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from backend.vision_matcher.icon_indexer import IconIndex, Pattern, gradient

MIN_SCORE = 0.72


@dataclass(frozen=True, slots=True)
class Hit:
    id: str
    score: float
    candidates: tuple[str, ...]
    rarity: str
    uncertain: bool = False


def rarity_hint(bgr: np.ndarray) -> str | None:
    """Only a dominant, bright rim is trusted. Unknown or mixed hues search all cards."""
    if bgr.ndim != 3:
        return None
    width = max(1, round(min(bgr.shape[:2]) * 0.03))
    rim = np.concatenate(
        [
            strip[..., :3].reshape(-1, 3)
            for strip in (bgr[:width], bgr[-width:], bgr[:, :width], bgr[:, -width:])
        ]
    )
    hsv = cv2.cvtColor(rim[None, ...], cv2.COLOR_BGR2HSV)[0]
    h, s, v = hsv.T
    bright = v >= 95
    gold = bright & (s > 75) & (h >= 10) & (h <= 38)
    purple = bright & (s > 50) & (h >= 120) & (h <= 175)
    silver = bright & ((s < 53) | ((s < 96) & (h >= 88) & (h <= 117)))
    for label, signal in (("Gold", gold), ("Prismatic", purple), ("Silver", silver)):
        if np.count_nonzero(signal) >= len(rim) * 0.52:
            return label
    # A Mayhem card often only shows its horizontal upper trim in the
    # icon crop. Gold has a pale highlight *above* a darker bronze line.
    # Require horizontal continuity and the dark card below, not a glint
    # or the colour of the central glyph itself.
    side = min(bgr.shape[:2])
    if side >= 96:
        top = cv2.cvtColor(bgr[: round(side * 0.17)], cv2.COLOR_BGR2HSV)
        h, s, v = cv2.split(top)
        highlight = (h >= 10) & (h <= 34) & (s >= 18) & (s <= 90) & (v >= 205)
        bronze = (h >= 6) & (h <= 27) & (s >= 55) & (s <= 170) & (v >= 106) & (v < 235)
        warm = np.flatnonzero(np.count_nonzero(highlight, axis=1) > side * 0.58)
        trim = np.flatnonzero(np.count_nonzero(bronze, axis=1) > side * 0.58)
        if (
            warm.size >= max(2, round(side * 0.01))
            and trim.size >= max(1, round(side * 0.006))
            and warm[0] < trim[-1]
            and np.count_nonzero(v[-1] < 100) > side * 0.65
        ):
            return "Gold"
    return None


def ncc(image: np.ndarray, reference: np.ndarray, mask: np.ndarray | None = None):
    if mask is None:
        return cv2.matchTemplate(image, reference, cv2.TM_CCOEFF_NORMED)
    result = cv2.matchTemplate(image, reference, cv2.TM_CCOEFF_NORMED, mask=mask)
    # Constant image regions yield undefined normalized correlations on some builds.
    result[~np.isfinite(result)] = -1
    return result


def peak(gray: np.ndarray, pattern: Pattern, grad: np.ndarray | None = None) -> float:
    result = ncc(gray, pattern.gray, pattern.mask)
    if grad is not None:
        edges = ncc(grad, pattern.grad, pattern.mask)
        # Combine at a common translation. Separate maxima could describe two objects.
        result = cv2.addWeighted(result, 0.7, edges, 0.3, 0)
    return min(1.0, float(cv2.minMaxLoc(result)[1]))


def normalized(rows: np.ndarray) -> np.ndarray:
    values = np.ascontiguousarray(rows, dtype=np.float32)
    values -= values.mean(axis=1, keepdims=True)
    values /= np.maximum(np.linalg.norm(values, axis=1, keepdims=True), 1e-6)
    return values


class TemplateMatcher:
    def __init__(self, index: IconIndex):
        self.index = index
        self.pools = {**index.buckets, None: index.views}
        self.descriptors = normalized(np.stack([t.small.ravel() for t in index.views]))
        self.in_bucket = {
            rarity: np.array([t.rarity == rarity for t in index.views])
            for rarity, pool in index.buckets.items()
            if pool
        }

    def match_slot(self, crop: np.ndarray) -> Hit | None:
        if not crop.size:
            return None
        hint = rarity_hint(crop)
        gray = crop if crop.ndim == 2 else cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        if gray.shape != (64, 64):
            gray = cv2.resize(gray, (64, 64), interpolation=cv2.INTER_AREA)
        if cv2.meanStdDev(gray)[1][0, 0] < 6:
            return None
        gray = gray.copy()
        gray[:2] = gray[-2:] = 20
        gray[:, :2] = gray[:, -2:] = 20
        small = cv2.resize(gray[2:-2, 2:-2], (20, 20), interpolation=cv2.INTER_AREA)
        if hint not in self.in_bucket:
            hint = None
        # 25 translated views compared to an entire rarity in one matrix multiply.
        windows = np.lib.stride_tricks.sliding_window_view(small, (16, 16))
        views = normalized(windows.reshape(-1, 256))
        scores = cv2.gemm(self.descriptors, views, 1, None, 0, flags=cv2.GEMM_2_T).max(axis=1)
        conflict = False
        if hint:
            # A glow can make silver or prismatic frames look gold. Check every
            # cheap descriptor before spending full-resolution work on one rarity.
            mask = self.in_bucket[hint]
            bucket = scores[mask]
            gap = scores[~mask].max(initial=-1) - bucket.max()
            conflict = bool(gap >= -0.012)
            # Respect the border on identical art; if a different rarity
            # wins, let full-sized textures compete instead of discarding it.
            if gap > 0.001:
                hint = None
            else:
                scores = bucket
        if scores.max() < 0.39:
            return None
        aligned = []
        for ix in np.argsort(-scores)[: 8 if hint else 16]:
            t = self.pools[hint][ix]
            # A mask alone cannot penalize missing parts of an icon's outline.
            # Verify the silhouette and align before measuring masked detail.
            matches = [(cv2.minMaxLoc(ncc(gray, p.gray))[1], p) for p in (t.base, *t.scales)]
            shape, pattern = max(matches, key=lambda row: row[0])
            aligned.append((shape, t, pattern))
        aligned.sort(key=lambda row: -row[0])
        unique = {}
        for row in aligned:
            unique.setdefault(row[1].id, row)
        aligned = list(unique.values())
        if aligned[0][0] < 0.54:
            return None
        initial = peak(gray, aligned[0][1].base)
        grad = gradient(gray)
        refine = 0.65 <= initial <= 0.78
        best = []
        for shape, t, pattern in aligned[: 5 if refine else 3]:
            detail = peak(gray, pattern, grad)
            if refine:
                for variant in t.scales[:2]:
                    if variant is not pattern:
                        detail = max(detail, peak(gray, variant, grad))
            best.append((0.75 * shape + 0.25 * detail, detail, t))
        best.sort(key=lambda row: -row[0])
        confidence, score, winner = best[0]
        if score < MIN_SCORE or confidence < MIN_SCORE:
            return None
        ids = set(self.index.groups[winner.id])
        # A native texture and a tightly cropped icon can also be very close,
        # even across rarity buckets when the card border is not visible.
        for other_score, other_detail, other in best[1:]:
            if other_score < confidence - 0.015:
                break
            if other_detail >= MIN_SCORE:
                ids.update(self.index.groups[other.id])
        # Within a collision group display the closest template first, then
        # list all alternatives. Never substitute the smallest numeric ID.
        uncertain = conflict or confidence < 0.88
        return Hit(
            winner.id, score, (winner.id, *sorted(ids - {winner.id})), winner.rarity, uncertain
        )

    def match(self, slots) -> list[Hit | None]:
        return [self.match_slot(slot) for slot in slots]
