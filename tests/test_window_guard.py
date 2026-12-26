"""Window ownership and capture scope. Uses no real windows, MSS or processes."""

import asyncio
from dataclasses import replace
from types import SimpleNamespace

import cv2
import numpy as np
import psutil
import pytest

from backend.vision_matcher import card_watcher, window_guard
from backend.vision_matcher.card_layout import offer_band
from backend.vision_matcher.roi_locator import ROIProfile
from backend.vision_matcher.window_guard import Rect, View
from tests.test_card_recognition import KEYS, crop, scene

DISPLAY = {"width": 1920, "height": 1080, "left": -1920, "top": -80}
PANEL = Rect(-1904, -80, -1400, 546)
GAME = 0x123400001234
HOST = 0x223400001234
OTHER = 0x323400001234


class Desktop:
    parent = 50
    panel = HOST
    front = HOST

    def __init__(self):
        self.boxes = {HOST: PANEL, GAME: Rect.of(DISPLAY)}
        self.pids = {HOST: self.parent, GAME: 51, OTHER: 52}
        self.points = []

    def foreground(self):
        return self.front

    def at(self, x, y):
        self.points.append((x, y))
        if self.boxes[HOST] and self.boxes[HOST].contains(x, y):
            return HOST
        return GAME

    def pid(self, window):
        return self.pids.get(window)

    def bounds(self, window):
        return self.boxes.get(window)

    def pinned_pass_through(self):
        return False

    def cursor(self):
        return (-1335, 930)


def test_click_through_overlays_are_masked_and_cursor_is_foreground_only(desktop):
    desktop.front = GAME
    desktop.at = lambda x, y: GAME
    desktop.pinned_pass_through = lambda: True
    view = window_guard.capture_view(DISPLAY)
    assert view.panel == PANEL
    assert window_guard.game_cursor(view) == (-1335, 930)
    desktop.at = lambda x, y: OTHER
    assert window_guard.game_cursor(view) is None
    desktop.at = lambda x, y: GAME
    desktop.cursor = lambda: (-1700, 200)
    assert window_guard.game_cursor(view) is None
    desktop.cursor = lambda: pytest.fail("no cursor sampling outside a verified foreground game")
    desktop.front = HOST
    assert window_guard.game_cursor(view) is None
    assert window_guard.game_cursor(View("panel", GAME)) is None


@pytest.fixture
def desktop(monkeypatch):
    stub = Desktop()
    monkeypatch.setattr(window_guard, "_desktop", lambda: stub)
    monkeypatch.setattr(window_guard, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(
        psutil,
        "Process",
        lambda pid: SimpleNamespace(
            name=lambda: "LEAGUE OF LEGENDS.EXE" if pid == 51 else "Browser.exe"
        ),
    )
    return stub


def test_verified_panel_over_visible_game_and_pin(desktop):
    assert window_guard.capture_view(DISPLAY) == View("panel", GAME, PANEL)
    assert len(desktop.points) >= 4 and all(x < 0 for x, y in desktop.points)
    desktop.front = GAME
    assert window_guard.capture_view(DISPLAY) == View("active", GAME, PANEL)
    desktop.at = lambda *args: GAME
    assert window_guard.capture_view(DISPLAY) == View("active", GAME)
    desktop.boxes[HOST] = None
    assert window_guard.capture_view(DISPLAY) == View("active", GAME)


def test_other_program_minimized_mixed_windows_or_stale_host_blocks_capture(desktop):
    desktop.front = OTHER
    assert not window_guard.capture_view(DISPLAY).active and not desktop.points
    desktop.front = HOST
    desktop.pids[HOST] = 999
    assert not window_guard.capture_view(DISPLAY).active and not desktop.points
    desktop.pids[HOST] = desktop.parent
    desktop.boxes[GAME] = None
    assert not window_guard.capture_view(DISPLAY).active
    desktop.boxes[GAME] = Rect.of(DISPLAY)
    desktop.at = lambda x, y: OTHER if x < -970 else GAME
    assert not window_guard.capture_view(DISPLAY).active
    desktop.at = lambda x, y: OTHER
    assert not window_guard.capture_view(DISPLAY).active
    desktop.at = lambda x, y: 0
    assert not window_guard.capture_view(DISPLAY).active
    desktop.at = lambda x, y: HOST
    assert not window_guard.capture_view(DISPLAY).active
    desktop.front = None
    assert not window_guard.capture_view(DISPLAY).active


def test_wrong_screen_too_much_occlusion_and_process_permissions_are_distinct(desktop, monkeypatch):
    desktop.boxes[HOST] = Rect(-1920, -80, -770, 680)
    assert window_guard.capture_view(DISPLAY) == View("covered")
    desktop.front = GAME
    wrong = dict(DISPLAY, left=0)
    assert window_guard.capture_view(wrong) == View("display")

    def denied(pid):
        raise psutil.AccessDenied(pid)

    monkeypatch.setattr(psutil, "Process", denied)
    assert window_guard.capture_view(DISPLAY) == View("permission")


def test_a_window_covering_the_offer_band_does_not_authorize_an_outside_hud(desktop):
    desktop.front = GAME
    desktop.boxes[GAME] = Rect(-1920, -80, 0, 850)
    view = window_guard.capture_view(DISPLAY)
    assert view.active and view.inside_game(offer_band(DISPLAY))
    assert not view.inside_game(card_watcher.lower_hud(DISPLAY, tray_only=True))
    frame = card_watcher._Frame(
        SimpleNamespace(grab=lambda box: pytest.fail(str(box))), DISPLAY, view
    )
    paused = []
    reader = SimpleNamespace(
        absent=2,
        options=(),
        observe=lambda *args: None,
        due=lambda now: True,
        pause=lambda: paused.append(True),
    )
    assert not frame.picks(reader, [], [], ())
    assert paused == [True]


def test_visible_panel_never_enters_icon_title_or_hud_regions():
    region = {"left": -1408, "top": 538, "width": 14, "height": 11}
    original = np.full((11, 14, 4), 203, np.uint8)
    original.flags.writeable = False
    filtered = View("panel", GAME, PANEL).mask(original, region)
    assert (filtered[:8, :8] == 18).all()
    assert (filtered[8:] == 203).all() and (filtered[:, 8:] == 203).all()
    assert (original == 203).all()
    assert View("active", GAME).mask(original, region) is original


def test_focus_change_during_grab_discards_pixels_before_processing(desktop):
    view = window_guard.capture_view(DISPLAY)

    def switch_window(region):
        desktop.front = OTHER
        return np.zeros((12, 12, 4), np.uint8)

    frame = card_watcher._Frame(SimpleNamespace(grab=switch_window), DISPLAY, view)
    with pytest.raises(card_watcher._ViewChanged):
        frame.grab(offer_band(DISPLAY))
    assert desktop.front == OTHER


async def test_worker_reads_panel_offer_but_never_confuses_focus_with_a_selection(
    desktop, db, monkeypatch
):
    import mss

    # Every pixel comes from an offline synthetic frame.
    image = scene(db, KEYS[:3])
    image[:626, :520] = 17
    visible = cv2.cvtColor(crop(image), cv2.COLOR_BGR2BGRA)
    calls = []
    events = asyncio.Queue()
    picks = []
    show_cards = True

    class Display:
        monitors = (None, DISPLAY)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def grab(self, box):
            assert box == offer_band(DISPLAY)
            calls.append(box)
            return visible.copy() if show_cards else np.zeros_like(visible)

    monkeypatch.setattr(mss, "MSS", Display)
    monkeypatch.setattr(card_watcher, "enable_dpi_awareness", lambda: None)
    monkeypatch.setattr(ROIProfile, "load", lambda: replace(ROIProfile.standard(), calibrated=True))
    worker = card_watcher.ScreenWorker(
        db, events.put_nowait, picks.append, events.put_nowait, windows_ocr=False
    )
    worker.match = 2
    worker.level = 3
    worker.start()
    try:
        async with asyncio.timeout(6):
            assert await events.get() == "panel"
            groups = await events.get()
            assert len(calls) >= 2
            assert all(k in g for k, g in zip(KEYS[:3], groups, strict=True))
            show_cards = False
            before = len(calls)
            while len(calls) < before + 3:
                await asyncio.sleep(0.05)
            assert events.empty() and not picks
            desktop.front = OTHER
            assert await events.get() == "paused"
            before = len(calls)
            await asyncio.sleep(0.55)
            assert len(calls) == before and events.empty() and not picks
    finally:
        await worker.close()
    assert not worker.thread.is_alive()
