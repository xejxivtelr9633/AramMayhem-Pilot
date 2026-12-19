"""Foreground-only offer recognition and opt-in verification in the equipped HUD."""

from __future__ import annotations

import asyncio
import contextlib
import ctypes
import sys
import threading
import time

import cv2
import numpy as np
import psutil

from backend.vision_matcher.card_layout import locate, offer_band, shard_row
from backend.vision_matcher.equipped import EquippedReader, lower_hud
from backend.vision_matcher.icon_indexer import IconIndex, get_index
from backend.vision_matcher.roi_locator import ROIProfile, enable_dpi_awareness
from backend.vision_matcher.template_matcher import MIN_SCORE, Hit, TemplateMatcher
from backend.vision_matcher.windows_titles import ANVIL, WindowsTitles, title_gray, title_key


def fps(level: int) -> int:
    return 3 if any(abs(level - n) <= 1 for n in (1, 3, 7, 11, 15)) else 1


def game_foreground(monitor=None) -> bool:
    """Do not inspect another application when the user switches windows."""
    if sys.platform != "win32":
        return False
    try:
        user = ctypes.windll.user32
        user.GetForegroundWindow.restype = ctypes.c_void_p
        window = ctypes.c_void_p(user.GetForegroundWindow())
        if not window:
            return False
        pid = ctypes.c_ulong()
        user.GetWindowThreadProcessId(window, ctypes.byref(pid))
        if not pid.value or psutil.Process(pid.value).name().casefold() != "league of legends.exe":
            return False
        if monitor:
            from ctypes.wintypes import RECT

            rect = RECT()
            if not user.GetWindowRect(window, ctypes.byref(rect)):
                return False
            # Do not read another monitor when the user's display number is wrong.
            region = offer_band(monitor)
            return (
                rect.left <= region["left"]
                and rect.right >= region["left"] + region["width"]
                and rect.top <= region["top"]
                and rect.bottom >= region["top"] + region["height"]
            )
        return True
    except (AttributeError, OSError, psutil.Error):
        return False


def dhash(image: np.ndarray) -> int:
    gray = image if image.ndim == 2 else cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    values = cv2.resize(gray, (9, 8), interpolation=cv2.INTER_AREA)
    return int.from_bytes(np.packbits(values[:, 1:] > values[:, :-1]).tobytes(), "little")


class CardWatcher:
    def __init__(self, matcher: TemplateMatcher, titles: WindowsTitles | None = None):
        self.matcher = matcher
        self.titles = titles
        self.reset()

    def reset(self, count=3):
        self.hashes: list[int | None] = [None] * count
        self.keys: list[bytes | None] = [None] * count
        self.matches: list[Hit | None] = [None] * count
        self.previous: list[Hit | None] = [None] * count
        self.confirmed: list[Hit | None] = [None] * count
        self.shards = [False] * count

    def process_band(self, band, height):
        row = locate(band, height)
        if not row:
            return None
        if shard_row(band, row):
            self.reset()
            return []
        icons, titles = zip(*(face.crops(band) for face in row), strict=True)
        return self.process(icons, titles)

    def process(self, slots, names=None) -> list[Hit | None]:
        count = len(slots)
        if count not in (3, 4) or (names is not None and len(names) != count):
            raise ValueError("需要三张或四张卡片")
        if count != len(self.hashes):
            self.reset(count)
        for n, crop in enumerate(slots):
            value = dhash(crop)
            gray = title_gray(names[n]) if names is not None else None
            key = title_key(gray) if gray is not None else None
            if (
                self.hashes[n] is None
                or (self.hashes[n] ^ value).bit_count() > 2
                or self.keys[n] != key
            ):
                hit = self.matcher.match_slot(crop)
                if gray is not None and self.titles:
                    hit = self.titles.resolve(gray, hit)
                self.shards[n] = hit == ANVIL
                self.matches[n] = None if self.shards[n] else hit
                self.keys[n] = key
                self.hashes[n] = value
        if any(self.shards):
            self.previous = self.confirmed = [None] * count
            return self.confirmed.copy()
        # A fresh unchanged capture is also a confirmation; no repeated NCC is needed.
        stable, used = [None] * count, set()
        for n, hit in enumerate(self.matches):
            old = self.previous[n]
            if (
                hit
                and old
                and min(hit.score, old.score) >= MIN_SCORE
                and hit.id == old.id
                and not used.intersection(hit.candidates)
            ):
                stable[n] = hit
                used.update(hit.candidates)
        self.previous = self.matches.copy()
        if sum(v is not None for v in stable) >= 2:
            self.confirmed = stable
        else:
            self.confirmed = [None] * count
        return self.confirmed.copy()


class ScreenWorker:
    def __init__(
        self, db, on_change, on_pick=None, on_status=None, *, windows_ocr=True, on_ocr_status=None
    ):
        self.db, self.on_change = db, on_change
        self.on_pick, self.on_status = on_pick, on_status
        self.windows_ocr, self.on_ocr_status = windows_ocr, on_ocr_status
        self.loop = asyncio.get_running_loop()
        self.stop = threading.Event()
        self.level = 0
        self.match = 0
        self.taken = ()
        self.thread = threading.Thread(target=self.run, name="local-icon-matcher", daemon=True)

    def start(self):
        self.thread.start()

    async def close(self):
        self.stop.set()
        await asyncio.to_thread(self.thread.join, 2.0)

    def deliver(self, callback, payload, match):
        if callback:

            def emit():
                if not self.stop.is_set() and (match is None or match == self.match):
                    callback(payload)

            self.loop.call_soon_threadsafe(emit)

    def run(self):
        titles = None
        try:
            enable_dpi_awareness()
            from mss import MSS

            profile = ROIProfile.load()
            if self.windows_ocr:
                titles = WindowsTitles(self.db, lambda s: self.deliver(self.on_ocr_status, s, None))
            watcher = CardWatcher(TemplateMatcher(get_index(self.db)), titles)
            reader = EquippedReader(IconIndex.build(self.db, hud=True)) if self.on_pick else None
            last = []
            last_match = last_status = None
            with MSS() as capture:
                monitor = capture.monitors[profile.monitor]
                band = offer_band(monitor)
                # Manual coordinates may be from another aspect ratio. A stale
                # backup must not disable the primary dynamic card detector.
                size = (monitor["width"], monitor["height"], monitor["left"], monitor["top"])
                boxes, sockets = [], []
                if profile.calibrated:
                    with contextlib.suppress(ValueError):
                        boxes = profile.regions(*size)
                if reader:
                    with contextlib.suppress(ValueError):
                        sockets = profile.equipped_regions(*size)
                while not self.stop.is_set():
                    match, level = self.match, self.level
                    if last_match != match:
                        watcher.reset()
                        if reader:
                            reader.reset()
                        last, last_match = [], match
                    active = bool(level and game_foreground(monitor))
                    status = "active" if active else "paused" if level else "waiting"
                    resuming = bool(active and last and last_status == "paused")
                    if status != last_status:
                        self.deliver(self.on_status, status, None)
                        last_status = status
                    if active:
                        image = np.asarray(capture.grab(band))
                        hits = watcher.process_band(image, monitor["height"])
                        if hits is None:
                            # Keep old manual placements usable without scanning arbitrary
                            # text. In the absence of a face, never pass pixels to OCR.
                            if boxes:
                                hits = watcher.process(
                                    [np.asarray(capture.grab(box)) for box in boxes]
                                )
                            else:
                                watcher.reset()
                                hits = []
                        del image
                        if (
                            self.stop.is_set()
                            or match != self.match
                            or not game_foreground(monitor)
                        ):
                            watcher.reset()
                            continue
                        current = (
                            [list(v.candidates) if v else [] for v in hits] if any(hits) else []
                        )
                        if resuming:
                            # The first fresh frame only primes the two-frame gate.
                            current = last
                        elif reader:
                            reader.observe(current, time.monotonic())
                            picked = []
                            if reader.absent >= 2 and len(self.taken) < 4:
                                if sockets:
                                    equipped = [np.asarray(capture.grab(box)) for box in sockets]
                                    picked = reader.read_slots(equipped, self.taken)
                                elif reader.options:
                                    strip = np.asarray(capture.grab(lower_hud(monitor)))
                                    picked = reader.scan(strip, self.taken)
                            if picked:
                                self.deliver(self.on_pick, picked, match)
                    else:
                        watcher.reset()
                        if reader:
                            reader.streak.clear()
                            reader.track = None
                            reader.absent = 0
                        # Keep the buttons clickable when the user focuses the pilot.
                        # A focus change is not evidence of a pick.
                        current = last if level else []
                    if current != last:
                        self.deliver(self.on_change, current, match)
                        last = current
                    tracking = reader and reader.options and reader.absent > 0
                    rate = 3 if tracking or last or any(watcher.matches) else fps(level)
                    self.stop.wait(1 / rate if active else 0.5)
        except Exception:  # noqa: BLE001 - isolate optional capture backend and driver failures
            # Capture or package unavailable: leave the manual controls untouched.
            if not self.stop.is_set():
                self.deliver(self.on_change, [], None)
                self.deliver(self.on_status, "unavailable", None)
        finally:
            if titles:
                titles.close()
