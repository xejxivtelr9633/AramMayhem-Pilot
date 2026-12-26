"""Uncover four visible choices without guessing the contents of a masked area."""

import asyncio

import cv2
import numpy as np
import pytest

from backend.vision_matcher import card_watcher
from backend.vision_matcher.card_layout import Face, offer_band
from backend.vision_matcher.card_watcher import CardWatcher, FourCardTracker, ScreenWorker
from backend.vision_matcher.icon_indexer import IconIndex
from backend.vision_matcher.roi_locator import ROIProfile
from backend.vision_matcher.template_matcher import Hit, TemplateMatcher
from backend.vision_matcher.window_guard import Rect, View
from tests.test_card_recognition import crop, scene

CARDS = ("3086", "1373", "1038", "2140")
MONITOR = {"width": 2560, "height": 1440, "left": 0, "top": 0}
BIG = Rect(19, 0, 589, 893)
SMALL = Rect(2024, 0, 2560, 301)


@pytest.fixture(scope="module")
def matcher(db):
    return TemplateMatcher(IconIndex.load(db))


@pytest.fixture(scope="module")
def full(db):
    return crop(cv2.resize(scene(db, CARDS), (2560, 1440), interpolation=cv2.INTER_CUBIC))


def test_overlap_ignores_trim_and_unrelated_rectangles():
    face = Face(540, 285, 640)
    assert face.blocked_by(BIG)
    assert face.blocked_by(Rect(470, 558, 590, 620))
    assert face.blocked_by(Rect(500, 321, 580, 440))
    assert not face.blocked_by(Rect(0, 0, 372, 940))
    assert not face.blocked_by(Rect(0, 0, 790, 304))
    assert not face.blocked_by(SMALL)
    assert not face.blocked_by(None)


def test_ignore_animations_focus_changes_and_short_gaps():
    tracker = FourCardTracker()
    assert tracker.observe("blocked") is None
    tracker.interrupt()
    assert tracker.observe("blocked") is None
    assert tracker.observe("none") is None
    assert tracker.observe("blocked") is None
    assert tracker.observe("blocked") == "blocked"
    for _ in range(5):
        assert tracker.observe("blocked") is None
    assert tracker.observe("visible") is None
    assert tracker.observe("visible") == "visible"
    for _ in range(2):
        assert tracker.observe("none") is None
    assert tracker.observe("visible") is None
    assert [tracker.observe("none") for _ in range(3)] == [None, None, "none"]


def test_same_group_may_reorder_but_a_new_unique_choice_needs_confirmation(monkeypatch):
    class Scores:
        def match_slot(self, value):
            group = {5: ("5", "6"), 6: ("6", "5"), 7: ("6",)}.get(value, (str(value),))
            return Hit(group[0], 0.95, group, "Gold")

    monkeypatch.setattr(card_watcher, "dhash", lambda n: n * 0x1111)
    watcher = CardWatcher(Scores())
    assert not any(watcher.process([1, 2, 3, 5]))
    assert set(watcher.process([1, 2, 3, 6])[3].candidates) == {"5", "6"}
    assert watcher.process([1, 2, 3, 7])[3] is None
    assert watcher.process([1, 2, 3, 7])[3].candidates == ("6",)


@pytest.mark.parametrize("status", ["panel", "active"])
@pytest.mark.parametrize("side", ["left", "right"])
def test_move_exposes_all_four_and_requires_fresh_frames(matcher, full, status, side):
    watcher = CardWatcher(matcher)
    box = offer_band(MONITOR)
    index = 0 if side == "left" else 3
    view = View(status, 23, BIG if not index else Rect(1971, 0, 2541, 893))
    for _ in range(2):
        row = watcher.process_band(view.mask(full.copy(), box), 1440, cover=view.cover(box))
    assert watcher.four_cards == "blocked" and len(row) == 4 and row[index] is None
    assert all(n == index or key in row[n].candidates for n, key in enumerate(CARDS))
    moved = View(status, 23, SMALL)
    frame = moved.mask(full.copy(), box)
    assert watcher.process_band(frame, 1440, cover=moved.cover(box))[index] is None
    row = watcher.process_band(frame, 1440, cover=moved.cover(box))
    assert watcher.four_cards == "visible"
    assert all(hit and key in hit.candidates for key, hit in zip(CARDS, row, strict=True))


def test_three_cards_or_missing_icon_alone_does_not_request_window_movement(db, matcher):
    watcher = CardWatcher(matcher)
    box = offer_band(MONITOR)
    view = View("panel", 1, Rect(0, 0, 905, 900))
    for keys in (CARDS[:3], CARDS):
        frame = crop(cv2.resize(scene(db, keys, omit=(0,)), (2560, 1440)))
        for _ in range(2):
            if len(keys) == 3:
                watcher.process_band(view.mask(frame.copy(), box), 1440, cover=view.cover(box))
                assert watcher.four_cards == "none"
            else:
                watcher.process_band(frame, 1440)
                assert watcher.four_cards == "visible"
    watcher.process_band(np.zeros_like(frame), 1440, cover=view.cover(box))
    assert watcher.four_cards == "none"


@pytest.mark.parametrize("slot", range(4))
def test_reroll_never_reindexes_three_remaining_choices(db, full, matcher, slot):
    watcher = CardWatcher(matcher)
    # A shift of just two pixels puts three remaining outer faces inside the
    # old three-card centring tolerance. The spacing within the row is unchanged.
    shift = -2 if slot == 0 else 2
    before = np.roll(full, shift, axis=1)
    replacement = list(CARDS)
    replacement[slot] = "1048"
    after = np.roll(
        crop(cv2.resize(scene(db, replacement), (2560, 1440), interpolation=cv2.INTER_CUBIC)),
        shift,
        axis=1,
    )
    x = round(before.shape[1] / 2 + (slot - 1.5) * 490.67) + shift
    flash = before.copy()
    flash[:, x - 226 : x + 226] = 32
    for _ in range(2):
        row = watcher.process_band(before, 1440)
    assert len(row) == 4 and all(row)
    for frame in (flash, flash, flash, flash, after):
        row = watcher.process_band(frame, 1440)
        assert watcher.four_cards == "visible" and len(row) == 4
        assert row[slot] is None
        assert all(i == slot or key in row[i].candidates for i, key in enumerate(CARDS))
    confirmed = watcher.process_band(after, 1440)
    assert all(k in h.candidates for k, h in zip(replacement, confirmed, strict=True))
    # An actual centred three-card offer must still replace the old four slots.
    three = crop(cv2.resize(scene(db, CARDS[1:]), (2560, 1440)))
    assert not any(watcher.process_band(three, 1440))
    confirmed = watcher.process_band(three, 1440)
    assert len(confirmed) == 3 and watcher.four_cards == "none"
    assert all(k in h.candidates for k, h in zip(CARDS[1:], confirmed, strict=True))


def test_reroll_and_occluded_left_slot_leave_two_independent_gaps(full, matcher):
    watcher = CardWatcher(matcher)
    view = View("panel", 45, BIG)
    box = offer_band(MONITOR)
    frame = view.mask(full.copy(), box)
    for _ in range(2):
        watcher.process_band(frame, 1440, cover=view.cover(box))
    frame[:, -640:] = 32
    for _ in range(4):
        row = watcher.process_band(frame, 1440, cover=view.cover(box))
        assert len(row) == 4 and row[0] is row[3] is None
        assert CARDS[1] in row[1].candidates and CARDS[2] in row[2].candidates
        assert watcher.four_cards == "blocked"


@pytest.mark.parametrize("slot,shift", [(0, -2), (3, 2)])
def test_window_moves_mid_reroll_keep_only_physical_positions(full, matcher, slot, shift):
    watcher = CardWatcher(matcher)
    box = offer_band(MONITOR)
    panel = View("panel", 10, BIG)
    before = panel.mask(full.copy(), box)
    for _ in range(2):
        watcher.process_band(before, 1440, cover=panel.cover(box))
    assert watcher.four_cards == "blocked" and any(watcher.confirmed)
    watcher.reset(keep_layout=True)
    assert len(watcher.four_positions) == 4
    assert not any(watcher.confirmed + watcher.previous + watcher.matches + watcher.keys)
    small = View("active", 10, SMALL)
    flash = small.mask(np.roll(full, shift, axis=1), box)
    x = round(full.shape[1] / 2 + (slot - 1.5) * 490.67) + shift
    flash[:, x - 226 : x + 226] = 32
    assert not any(watcher.process_band(flash, 1440, cover=small.cover(box)))
    row = watcher.process_band(flash, 1440, cover=small.cover(box))
    assert len(row) == 4 and row[slot] is None
    assert all(n == slot or key in row[n].candidates for n, key in enumerate(CARDS))
    # A different capture size or match must never reuse the old coordinates.
    watcher.reset(keep_layout=True)
    assert watcher.process_band(np.zeros_like(flash[:, :-2]), 1440) is None
    assert not watcher.four_positions
    watcher.process_band(full, 1440)
    assert watcher.four_positions
    watcher.reset()
    assert not watcher.four_positions


def test_short_flash_skips_legacy_three_box_fallback(full, matcher, monkeypatch):
    watcher = CardWatcher(matcher)
    view = View("active", 42)
    band = offer_band(MONITOR)
    boxes = ROIProfile.standard().regions(2560, 1440)
    calls = []
    current = full

    class Capture:
        def grab(self, rect):
            calls.append(rect)
            if rect == band:
                return current
            return np.zeros((rect["height"], rect["width"], 3), np.uint8)

    monkeypatch.setattr(card_watcher, "capture_view", lambda monitor: view)
    frame = card_watcher._Frame(Capture(), MONITOR, view)
    for _ in range(2):
        groups = frame.offers(watcher, band, boxes)
    assert len(groups) == 4
    current = np.zeros_like(full)
    for _ in range(2):
        assert frame.offers(watcher, band, boxes) == [] and watcher.four_gap
    assert calls == [band] * 4
    current = full
    assert not frame.offers(watcher, band, boxes)
    assert len(frame.offers(watcher, band, boxes)) == 4
    current = np.zeros_like(full)
    for _ in range(3):
        frame.offers(watcher, band, boxes)
    assert calls[-3:] == boxes and not watcher.four_positions


async def test_worker_reports_obstruction_then_visible_then_end_without_claiming_a_pick(
    db, full, monkeypatch
):
    import mss

    # A simulated display left of the primary screen, with only the panel changing position.
    desktop = dict(MONITOR, left=-2560, top=-40)
    area = offer_band(desktop)
    shown, panel, active = True, BIG, False
    events, changes = asyncio.Queue(), asyncio.Queue()
    layouts = []
    picks, captures = [], []

    def view(monitor):
        assert monitor == desktop
        return View(
            "active" if active else "panel",
            42,
            Rect(panel.left - 2560, panel.top - 40, panel.right - 2560, panel.bottom - 40),
        )

    class Display:
        monitors = (None, desktop)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def grab(self, rect):
            source = full if shown else np.zeros_like(full)
            captures.append(rect)
            assert rect == area
            return cv2.cvtColor(source, cv2.COLOR_BGR2BGRA)

    monkeypatch.setattr(mss, "MSS", Display)
    monkeypatch.setattr(card_watcher, "enable_dpi_awareness", lambda: None)
    monkeypatch.setattr(card_watcher, "capture_view", view)
    monkeypatch.setattr(ROIProfile, "load", ROIProfile.standard)
    worker = ScreenWorker(
        db,
        changes.put_nowait,
        picks.append,
        windows_ocr=False,
        on_four_cards=events.put_nowait,
        on_score_row=layouts.append,
    )
    worker.level = 3
    worker.match = 71
    worker.start()
    try:
        async with asyncio.timeout(10):
            assert await events.get() == "blocked"
            masked = await changes.get()
            assert len(masked) == 4 and not masked[0]
            while not layouts:
                await asyncio.sleep(0.01)
            assert layouts[-1].slots[0] is None
            assert layouts[-1].game == 42 and len(layouts[-1].slots) == 4
            panel = SMALL
            assert await events.get() == "visible"
            while not (resolved := await changes.get())[0]:
                assert len(resolved) == 4
            assert all(k in group for k, group in zip(CARDS, resolved, strict=True))
            # The first icon is shared, even when uncovered. It stays blank
            # until the title reader can resolve it (disabled for this test).
            assert layouts[-1].slots[1].key == CARDS[1]
            assert all(slot is None or slot.left < 0 for slot in layouts[-1].slots)
            # Reroll animation and switching back into the game must not toggle the window.
            before = len(captures)
            shown, active = False, True
            while len(captures) == before:
                await asyncio.sleep(0.01)
            shown = True
            while len(captures) < before + 4:
                await asyncio.sleep(0.01)
            assert events.empty() and not picks
            # Even with stale cached offers while the assistant has focus, the
            # geometry event must close the temporary window after three blanks.
            shown, active = False, False
            assert await events.get() == "none"
            assert layouts[-1] is None
            assert events.empty() and not picks
            assert all(rect == area for rect in captures)
    finally:
        await worker.close()
    assert not worker.thread.is_alive()
