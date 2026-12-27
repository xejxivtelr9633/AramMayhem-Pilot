"""Visible game offer recognition and opt-in verification in the equipped HUD."""

from __future__ import annotations

import asyncio
import contextlib
import threading
import time

import cv2
import numpy as np

from backend import BASE_PICKS, MAX_PICKS
from backend.vision_matcher.card_layout import locate, offer_band, shard_row
from backend.vision_matcher.equipped import EquippedReader, lower_hud
from backend.vision_matcher.hover_review import INTERVAL, HoverReview
from backend.vision_matcher.icon_indexer import IconIndex, get_index
from backend.vision_matcher.roi_locator import ROIProfile, enable_dpi_awareness
from backend.vision_matcher.score_overlay import ScoreLayout, locate_scores
from backend.vision_matcher.template_matcher import MIN_SCORE, Hit, TemplateMatcher
from backend.vision_matcher.window_guard import View, capture_view
from backend.vision_matcher.windows_titles import ANVIL, WindowsTitles, title_gray, title_key

ROW_END_FRAMES = 3


def fps(level: int) -> int:
    return 3 if any(abs(level - n) <= 1 for n in (1, 3, 7, 11, 15)) else 1


class _ViewChanged(Exception):
    """The game, visible panel or foreground changed during a capture."""


class FourCardTracker:
    """Track physical cards separately from cached recommendations and HUD review."""

    def __init__(self):
        self.state = "none"
        self.interrupt()

    def interrupt(self):
        # An Alt+Tab or moving window is not evidence that the offer ended.
        self.pending = None
        self.count = 0

    def observe(self, state):
        if state == self.state:
            self.interrupt()
            return None
        self.count = self.count + 1 if self.pending == state else 1
        self.pending = state
        if self.count < (ROW_END_FRAMES if state == "none" else 2):
            return None
        self.state = state
        self.interrupt()
        return state


class _Frame:
    def __init__(self, capture, monitor, view):
        self.capture = capture
        self.monitor = monitor
        self.view = view

    def verify(self):
        if capture_view(self.monitor) != self.view:
            raise _ViewChanged

    def grab(self, region):
        self.verify()
        pixels = np.asarray(self.capture.grab(region))
        # Discard a racing Alt+Tab before any text can reach Windows OCR.
        self.verify()
        return self.view.mask(pixels, region)

    def offers(self, watcher, band, boxes):
        hits = watcher.process_band(
            self.grab(band), self.monitor["height"], cover=self.view.cover(band)
        )
        if hits is None:
            # A calibration may point outside the verified band. It is only
            # eligible while the game itself has focus and never uses OCR.
            if watcher.four_gap:
                # A flash between rerolls must not switch to the legacy three boxes.
                hits = []
            elif boxes and self.view.status == "active" and all(map(self.view.inside_game, boxes)):
                hits = watcher.process([self.grab(box) for box in boxes])
            else:
                watcher.reset()
                hits = []
        self.verify()
        return [list(v.candidates) if v else [] for v in hits] if any(hits) else []

    def picks(self, reader, groups, sockets, taken):
        if self.view.status != "active":
            # Remember the visible choices for later verification, but never
            # interpret panel occlusion as a selection or scan the HUD here.
            if self.view.status == "panel" and groups:
                reader.observe(groups, time.monotonic())
            else:
                reader.pause()
            return []
        now = time.monotonic()
        reader.observe(groups, now)
        if reader.absent < 2 or sum(bool(k) for k in taken) >= MAX_PICKS:
            return []
        if sockets:
            if not all(map(self.view.inside_game, sockets)):
                reader.pause()
                return []
            return reader.read_slots([self.grab(box) for box in sockets], taken)
        if reader.due(now):
            area = lower_hud(self.monitor, tray_only=not reader.options)
            if not self.view.inside_game(area):
                reader.pause()
                return []
            return reader.scan(self.grab(area), taken)
        return []


def dhash(image: np.ndarray) -> int:
    gray = image if image.ndim == 2 else cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    values = cv2.resize(gray, (9, 8), interpolation=cv2.INTER_AREA)
    return int.from_bytes(np.packbits(values[:, 1:] > values[:, :-1]).tobytes(), "little")


class CardWatcher:
    def __init__(self, matcher: TemplateMatcher, titles: WindowsTitles | None = None):
        self.matcher = matcher
        self.titles = titles
        self.reset()

    def reset(self, count=3, *, keep_layout=False):
        self.four_cards = "none"
        self.visible_row = ()
        self.crop_row = ()
        self.labels = ()
        self.score_layout = ScoreLayout()
        # A window move can race a reroll. Keep only the coordinates of the
        # known row, never the identities, images or confirmation history.
        if not keep_layout:
            self.four_positions = ()
            self.four_shape = None
        self.four_gap = 0
        self.hashes: list[int | None] = [None] * count
        self.keys: list[bytes | None] = [None] * count
        self.matches: list[Hit | None] = [None] * count
        self.previous: list[Hit | None] = [None] * count
        self.confirmed: list[Hit | None] = [None] * count
        self.shards = [False] * count

    def _unchanged(self, n, value, key):
        return (
            self.hashes[n] is not None
            and (self.hashes[n] ^ value).bit_count() <= 2
            and self.keys[n] == key
        )

    def _crop_face(self, band, n, face, prior):
        # A bright lower edge can shift the derived title strip off the text.
        # Recheck the former crop against *this* capture before trusting it.
        if (
            prior is None
            or face.hidden
            or face == prior
            or abs(face.x - prior.x) > 0.07 * prior.height
            or abs(face.top - prior.top) > 0.07 * prior.height
            or abs(face.height - prior.height) > 0.08 * prior.height
        ):
            return face
        icon, title = prior.crops(band)
        if (
            icon.size
            and title.size
            and self._unchanged(n, dhash(icon), title_key(title_gray(title)))
        ):
            return prior
        return face

    def process_band(self, band, height, *, cover=None):
        self.visible_row = ()
        self.four_cards = "none"
        shape = (band.shape[:2], height)
        if self.four_positions and self.four_shape != shape:
            self.reset()
        labels, self.labels = self.labels, ()
        prior, self.crop_row = self.crop_row, ()
        row = locate(band, height, cover=cover, previous=self.four_positions, labels=labels)
        if not row:
            if self.four_positions:
                self.four_gap += 1
                self.previous = self.confirmed = [None] * 4
                if self.four_gap >= ROW_END_FRAMES:
                    self.reset()
            return None
        if shard_row(band, row):
            self.reset()
            return []
        crops = (
            [self._crop_face(band, i, face, prior[i]) for i, face in enumerate(row)]
            if len(prior) == len(row) == len(self.hashes)
            else row
        )
        icons, titles = zip(
            *((None, None) if face.hidden else face.crops(band) for face in crops), strict=True
        )
        hits = self.process(icons, titles)
        if any(hits):
            self.crop_row = tuple(
                face if hit and len(hit.candidates) == 1 else None
                for face, hit in zip(crops, hits, strict=True)
            )
            self.visible_row = tuple(face.measure_rails(band) for face in row)
        self.four_gap = 0
        if len(row) == 4 and not any(self.shards):
            self.four_positions = tuple(row)
            self.four_shape = shape
            self.four_cards = (
                "blocked" if any(face.blocked_by(cover) for face in row) else "visible"
            )
        else:
            self.four_positions = ()
        return hits

    def score_row(self, view, monitor, band, boxes, groups, captured):
        row = locate_scores(
            view, monitor, band, self.visible_row, boxes, groups, captured, layout=self.score_layout
        )
        # Mask exactly the rectangles sent to the overlay on the next capture.
        self.labels = row.footprints(band) if row else ()
        return row

    def process(self, slots, names=None) -> list[Hit | None]:
        count = len(slots)
        if count not in (3, 4) or (names is not None and len(names) != count):
            raise ValueError("需要三张或四张卡片")
        if count != len(self.hashes):
            self.reset(count)
        for n, crop in enumerate(slots):
            if crop is None:
                self.hashes[n] = self.keys[n] = self.matches[n] = None
                self.shards[n] = False
                continue
            value = dhash(crop)
            gray = title_gray(names[n]) if names is not None else None
            key = title_key(gray) if gray is not None else None
            if not self._unchanged(n, value, key):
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
                # A small movement may reorder an unresolved group. Preserve
                # that group, never transfer its confirmation to a single ID.
                and set(hit.candidates) == set(old.candidates)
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
        self,
        db,
        on_change,
        on_pick=None,
        on_status=None,
        *,
        windows_ocr=True,
        on_ocr_status=None,
        on_four_cards=None,
        on_hover=None,
        on_score_row=None,
    ):
        self.db, self.on_change = db, on_change
        self.on_pick, self.on_status = on_pick, on_status
        self.windows_ocr, self.on_ocr_status = windows_ocr, on_ocr_status
        self.on_four_cards = on_four_cards
        self.on_hover = on_hover
        self.on_score_row = on_score_row
        self.loop = asyncio.get_running_loop()
        self.stop = threading.Event()
        self.level = 0
        self.match = 0
        self.slots = (None,) * BASE_PICKS
        self.thread = threading.Thread(target=self.run, name="local-icon-matcher", daemon=True)

    def start(self):
        self.thread.start()

    async def close(self):
        self.stop.set()
        await asyncio.to_thread(self.thread.join, 2.0)

    def deliver(self, callback, payload, match, *, expected=None):
        if callback:

            def emit():
                if (
                    not self.stop.is_set()
                    and (match is None or match == self.match)
                    and (expected is None or self.slots == expected)
                ):
                    callback(payload)

            self.loop.call_soon_threadsafe(emit)

    def _review_between_frames(self, review, frame, sockets, match, delay):
        # Poll only the foreground pointer while the regular card detector sleeps.
        # A visit neither increases the card scan rate nor blocks the event loop.
        until = time.monotonic() + delay
        while not self.stop.is_set() and match == self.match and self.level:
            try:
                result = review.poll(frame, sockets, self.slots, time.monotonic())
                if result and self.level and frame.view == capture_view(frame.monitor):
                    self.deliver(self.on_hover, result, match)
            except _ViewChanged:
                review.reset()
                return
            except Exception:  # noqa: BLE001 - keep the normal reader alive on a cursor/driver error
                review.reset()
                self.stop.wait(max(0, until - time.monotonic()))
                return
            left = until - time.monotonic()
            if left <= 0 or self.stop.wait(min(INTERVAL, left)) or left <= INTERVAL:
                return
        review.reset()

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
            hover = HoverReview(reader, titles) if reader and self.on_hover else None
            last = []
            had_labels = False
            last_match = last_status = None
            prior_slots = self.slots
            with MSS() as capture:
                if profile.monitor >= len(capture.monitors):
                    self.deliver(self.on_status, "display", None)
                    return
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
                        four = FourCardTracker()
                        if reader:
                            reader.reset()
                        if hover:
                            hover.reset()
                        last, last_match = [], match
                    if reader and prior_slots != self.slots:
                        prior_slots = self.slots
                        reader.emitted.intersection_update(prior_slots)
                        reader.streak.clear()
                    view = capture_view(monitor) if level else View("waiting")
                    resuming = bool(view.active and last and last_status not in ("active", "panel"))
                    if view.status != last_status:
                        self.deliver(self.on_status, view.status, None)
                        last_status = view.status
                    labels = None
                    if view.active:
                        frame = _Frame(capture, monitor, view)
                        try:
                            captured = time.monotonic()
                            current = frame.offers(watcher, band, boxes)
                            if self.stop.is_set() or match != self.match or not self.level:
                                raise _ViewChanged
                            # Only this capture can place a label. The panel may retain
                            # previous choices during a reroll or a HUD review.
                            if self.on_score_row and current:
                                labels = watcher.score_row(
                                    view, monitor, band, boxes, current, captured
                                )
                            # Do not mistake a re-layout or a reroll for a selection.
                            waiting = (
                                watcher.four_cards != "none" or watcher.four_gap
                            ) and not current
                            if resuming or (view.status == "panel" and not current) or waiting:
                                current = last
                            if reader and waiting:
                                reader.pause()
                            elif reader and (
                                picked := frame.picks(reader, current, sockets, prior_slots)
                            ):
                                self.deliver(
                                    self.on_pick,
                                    reader.positions or picked,
                                    match,
                                    expected=prior_slots,
                                )
                            if event := four.observe(watcher.four_cards):
                                self.deliver(self.on_four_cards, event, match)
                        except _ViewChanged:
                            if had_labels:
                                self.deliver(self.on_score_row, None, match)
                                had_labels = False
                            watcher.reset(keep_layout=four.state != "none")
                            four.interrupt()
                            if reader:
                                reader.pause()
                            if hover:
                                hover.reset()
                            last_status = None
                            self.stop.wait(0.1)
                            continue
                    else:
                        ended = not level or view.status == "display"
                        watcher.reset(keep_layout=not ended and four.state != "none")
                        four.interrupt()
                        if ended:
                            four = FourCardTracker()
                        if reader:
                            reader.pause()
                        current = last if level else []
                    if current != last:
                        self.deliver(self.on_change, current, match)
                        last = current
                    if labels or had_labels:
                        self.deliver(self.on_score_row, labels, match)
                        had_labels = labels is not None
                    tracking = reader and (reader.streak or (reader.options and reader.absent > 0))
                    fast = (
                        tracking
                        or last
                        or any(watcher.matches)
                        or four.pending
                        or four.state != "none"
                    )
                    rate = 3 if fast else fps(level)
                    delay = 1 / rate if view.active else 0.5
                    if (
                        hover
                        and view.status == "active"
                        and reader.absent >= 2
                        and not last
                        and not any(watcher.matches)
                        and four.state == "none"
                        and not four.pending
                        and not watcher.four_gap
                    ):
                        self._review_between_frames(hover, frame, sockets, match, delay)
                    else:
                        if hover:
                            hover.reset()
                        self.stop.wait(delay)
        except Exception:  # noqa: BLE001 - isolate optional capture backend and driver failures
            # Capture or package unavailable: leave the manual controls untouched.
            if not self.stop.is_set():
                self.deliver(self.on_change, [], None)
                self.deliver(self.on_status, "unavailable", None)
        finally:
            self.deliver(self.on_score_row, None, None)
            if titles:
                titles.close()
