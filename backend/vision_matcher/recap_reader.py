"""Read only the outgoing number beside the gold portrait in the left death recap."""

from __future__ import annotations

import asyncio
import re
import unicodedata
from collections import Counter
from contextlib import ExitStack

import cv2
import numpy as np

from backend.vision_matcher.roi_locator import ROIProfile, enable_dpi_awareness
from backend.vision_matcher.window_guard import Rect, capture_view
from backend.vision_matcher.windows_titles import NativeReader, NoChineseLanguage


def recap_region(monitor):
    """Default left dock, scaled by game height, also for ultrawide displays."""
    height = monitor["height"]
    return {
        "left": monitor["left"],
        "top": monitor["top"],
        "width": min(monitor["width"], round(0.34 * height)),
        "height": round(0.62 * height),
    }


def _portrait(gold, x, y, h):
    # In units of the vertical selection stripe, the portrait is .66 high.
    # Check three edges. Nearby golden text, the shop and other HUD highlights
    # must not be treated as a player row.
    def edge(left, top, right, bottom):
        area = gold[
            y + round(h * top) : y + round(h * bottom),
            x + round(h * left) : x + round(h * right),
        ]
        return area.size and cv2.countNonZero(area) > area.size * 0.065

    return (
        sum(
            (
                edge(0.09, 0.22, 0.23, 0.76),
                edge(0.73, 0.22, 0.87, 0.76),
                edge(0.22, 0.10, 0.73, 0.27),
                edge(0.22, 0.74, 0.73, 0.90),
            )
        )
        >= 3
    )


def _has_recap_header(hsv, x, y, h):
    # Look above the row for opposite sides of the incoming damage chart.
    # Only the shape and colours matter. Never read the number in that chart.
    cx = x + round(2.4 * h)
    left, right = cx - h, cx + h
    top = max(0, y - 10 * h)
    zone = hsv[top:y, left:right]
    if zone.shape[0] < 2 * h:
        return False
    ring = cv2.inRange(zone, (0, 94, 114), (24, 255, 255))
    ring |= cv2.inRange(zone, (88, 80, 115), (119, 255, 255))
    ring |= cv2.inRange(zone, (0, 0, 184), (179, 72, 255))
    # The physical/magic/true damage ring is interrupted by narrow separators.
    # A dark centre separates it from solid buttons and coloured progress bars.
    bright = ring > 0
    a, b = round(h * 0.4), round(h * 0.78)
    both = (
        (bright[:, h - b : h - a].mean(axis=1) > 0.24)
        & (bright[:, h + a : h + b].mean(axis=1) > 0.24)
        & (bright[:, h - a : h + a].mean(axis=1) < 0.45)
    )
    return np.count_nonzero(both) > 0.26 * h


def _digits(bgr, gold, x, y, h):
    # Position varies with the number of opponents. The distance from the
    # player's own portrait to the number, however, is stable across UI scales.
    left, top = x + round(0.84 * h), y + round(0.11 * h)
    right, bottom = x + round(1.93 * h), y + round(0.49 * h)
    ink = gold[top:bottom, left:right]
    green = bgr[top:bottom, left:right, 1]
    if not ink.any():
        return None
    visible = (green >= max(121, int(green.max() * 0.62))) & (ink != 0)
    dx, dy, w, height = cv2.boundingRect(visible.astype(np.uint8))
    if (
        not 0.875 <= (left + dx - x) / h <= 1.03
        or not 0.165 <= (top + dy - y) / h <= 0.33
        or not 0.105 <= height / h <= 0.24
        or not 0.04 <= w / h <= 0.78
        or dy + height >= green.shape[0]
    ):
        return None
    # A fragment of a portrait edge or an overlay must not fill a missing digit.
    columns = visible[dy : dy + height, dx : dx + w].any(axis=0)
    gap = max(2, round(h * 0.076))
    if np.convolve(~columns, np.ones(gap), mode="valid").max() >= gap:
        return None
    return green[dy : dy + height, dx : dx + w].copy(), h


def locate_number(bgr, game_height, cover=None):
    """Return an isolated numeric strip and row height, or abstain on ambiguity."""
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    gold = cv2.inRange(hsv, (12, 104, 155), (30, 255, 255))
    minimum = max(30, round(0.021 * game_height))
    vertical = cv2.morphologyEx(gold, cv2.MORPH_OPEN, np.ones((minimum, 1), np.uint8))
    boxes = cv2.connectedComponentsWithStats(vertical)[2][1:]
    found = None
    for box in boxes:
        x, y, w, h, area = map(int, box)
        if (
            not minimum <= h <= 0.078 * game_height
            or not 0.018 * h <= w <= 0.13 * h
            or area < w * h * 0.50
            or x > 0.085 * game_height
            or x + 3.5 * h >= bgr.shape[1]
            or y + h > bgr.shape[0]
            or y < 1.55 * h
            or (cover and cover.overlap(Rect(x, y, x + 2 * h, y + h)))
        ):
            continue
        if not _portrait(gold, x, y, h) or not _has_recap_header(hsv, x, y, h):
            continue
        strip = _digits(bgr, gold, x, y, h)
        if strip is not None:
            if found is not None:
                return None
            found = strip
    return found


def parse_damage(text, width, row_height, *, repeated=False):
    digits = "".join(unicodedata.normalize("NFKC", text).split())
    if repeated:
        if not re.fullmatch(r"([0-9])\1{3}", digits):
            return None
        digits = digits[0]
    if not re.fullmatch(r"(?:0|[1-9][0-9]{0,5})", digits):
        return None
    # A partial read like 67 from a four-digit box is not a valid vote.
    if abs(width / row_height - (0.116 * len(digits) - 0.01)) > 0.064:
        return None
    return int(digits)


def _variants(block, *, repeat=False):
    height, width = block.shape
    for target, stretch, threshold in (
        (36, 1.0, None),
        (50, 1.0, 110),
        (36, 1.25, None),
        (36, 1.25, 110),
        (50, 1.25, None),
        (50, 1.48, 85),
    ):
        size = (max(1, round(width * stretch * target / height)), target)
        line = cv2.resize(block, size, interpolation=cv2.INTER_CUBIC)
        line = np.clip((line.astype(np.float32) - 90) * 2, 0, 255).astype(np.uint8)
        if threshold is not None:
            line = cv2.threshold(line, threshold, 255, cv2.THRESH_BINARY)[1]
        if repeat:
            # Some Windows language packs ignore a single isolated digit.
            # Read four copies of that same glyph and require all four to agree.
            gap = max(3, round(line.shape[1] * 0.18))
            line = np.tile(np.pad(line, ((0, 0), (gap, 0))), (1, 4))
        yield cv2.copyMakeBorder(255 - line, 16, 16, 20, 20, cv2.BORDER_CONSTANT, value=255)


def _spaced(block, height):
    """For small, touching glyphs, add gaps at local minima in stroke density."""
    rows, width = block.shape
    digits = round((width / height + 0.01) / 0.116)
    if digits < 2 or rows > 10 or height < 37:
        return
    for target, stretch, sharpen in (
        (34, 1, False),
        (44, 1.3, False),
        (34, 1, True),
        (44, 1, False),
    ):
        size = (round(width * target * stretch / rows), target)
        line = cv2.resize(block, size, interpolation=cv2.INTER_LANCZOS4).astype(np.float32)
        if sharpen:
            blurred = cv2.GaussianBlur(line, (0, 0), target * 0.075)
            line = cv2.addWeighted(line, 1.9, blurred, -0.9, 0)
        pitch = size[0] / digits
        radius = max(1, int(pitch * 0.17))
        cuts = []
        for index in range(1, digits):
            mid = int(index * pitch)
            density = line[:, mid - radius : mid + radius].mean(axis=0)
            cuts.append(mid - radius + int(density.argmin()))
        pad = np.full((target, int(target * 0.14)), 65, dtype=np.float32)
        line = np.hstack([np.hstack((cell, pad)) for cell in np.split(line, cuts, axis=1)])
        if sharpen:
            line = ((line > 130) * 255).astype(np.uint8)
        else:
            line = np.clip((line - 88) * 2.8, 0, 255).astype(np.uint8)
        yield cv2.copyMakeBorder(255 - line, 12, 12, 20, 20, cv2.BORDER_CONSTANT, value=255)


async def read_number(reader, strip):
    block, height = strip
    single = block.shape[1] < 0.16 * height
    votes = Counter()
    async with asyncio.timeout(0.55):
        for line in _variants(block, repeat=single):
            value = parse_damage(await reader.read(line), block.shape[1], height, repeated=single)
            if value is not None:
                votes[value] += 1
                if votes[value] >= 4 and height >= 46:
                    return value
        minimum = 2 if votes else 3
        if not single and votes.total() < 2:
            for line in _spaced(block, height):
                value = parse_damage(await reader.read(line), block.shape[1], height)
                if value is not None:
                    votes[value] += 1
    # Repeated frames can contain the same systematic error at a tiny HUD scale.
    if len(votes) == 1 and votes.total() >= minimum:
        return next(iter(votes))
    return None


class Confirmation:
    def __init__(self):
        self.previous = self.confirmed = self.last_image = None

    def observe(self, number, strip=None):
        previous, self.previous = self.previous, number
        if number is None or number != previous:
            return None
        if self.confirmed is not None and number <= self.confirmed:
            return None
        self.confirmed = number
        self.last_image = strip
        return number


def grab_number(capture, monitor, region):
    view = capture_view(monitor)
    if view.status != "active":
        return (
            view.status if view.status in ("display", "covered", "permission") else "paused"
        ), None
    if not view.inside_game(region):
        return "display", None
    pixels = np.asarray(capture.grab(region))
    if capture_view(monitor) != view:
        return "paused", None
    cover = view.cover(region)
    strip = locate_number(view.mask(pixels, region), monitor["height"], cover)
    return ("reading" if strip else "covered" if cover else "hidden"), strip


def monitor_death(scan):
    """Short-lived worker. Keep the COM apartment and the MSS handle on this thread."""
    enable_dpi_awareness()
    from mss import MSS

    profile = ROIProfile.load()
    if not scan.active():
        return
    with ExitStack() as stack:
        capture = stack.enter_context(MSS())
        if profile.monitor >= len(capture.monitors):
            scan.send("display")
            return
        monitor = capture.monitors[profile.monitor]
        region = recap_region(monitor)
        reader = runner = None
        confirm = Confirmation()
        last_status = None
        while scan.active():
            status, strip = grab_number(capture, monitor, region)
            if not scan.active():
                return
            if strip is None or (
                confirm.last_image is not None and np.array_equal(strip[0], confirm.last_image)
            ):
                confirm.observe(None)
            else:
                if reader is None:
                    try:
                        reader = NativeReader(numbers=True)
                    except NoChineseLanguage:
                        scan.send("missing")
                        return
                    stack.callback(reader.close)
                    runner = stack.enter_context(asyncio.Runner())
                try:
                    value = runner.run(read_number(reader, strip))
                except TimeoutError:
                    value = None
                if (confirmed := confirm.observe(value, strip[0])) is not None:
                    scan.send("read", confirmed)
            if confirm.confirmed is None and status != last_status:
                scan.send(status)
                last_status = status
            scan.stop.wait(0.5 if confirm.confirmed is not None else 0.23)
