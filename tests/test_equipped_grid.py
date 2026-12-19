"""In-memory HUD geometry. Fixtures are drawn locally from the installed small icons."""

from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from backend.vision_matcher import card_watcher
from backend.vision_matcher.equipped import EquippedReader, lower_hud, mono
from backend.vision_matcher.equipped_grid import find_tray
from backend.vision_matcher.icon_indexer import IconIndex
from backend.vision_matcher.window_guard import View
from tests.test_auto_picks import arm, native

TAKEN = ("3078", "1206")
SHIELD = "1080"
GROUPS = [[SHIELD], ["1048"], ["1116"]]


@pytest.fixture(scope="module")
def icons(db):
    return IconIndex.build(db, hud=True)


def scene(db, cards=(*TAKEN, SHIELD)):
    # Render the tray independently of the locator. A moving textured background,
    # inset rim, empty sockets, gold portrait ring and level badge cover slot 3.
    rng = np.random.default_rng(940)
    frame = rng.integers(70, 155, (317, 1280, 3), dtype=np.uint8)
    frame[192:316, 745:924] = (54, 116, 155)
    frame[194:314, 747:922] = (19, 18, 9)
    for key, (x, y) in zip(cards, [(756, 202), (810, 202), (864, 202), (756, 258)], strict=False):
        if key:
            frame[y : y + 48, x : x + 48] = native(db, key, 48, 48, 48, 0, 0)
    cv2.circle(frame, (960, 248), 55, (50, 32, 29), -1)
    cv2.circle(frame, (960, 248), 55, (61, 173, 212), 4)
    cv2.fillConvexPoly(frame, np.array([(890, 247), (915, 240), (925, 289)]), (47, 148, 175))
    return frame


def late(reader):
    arm(reader, GROUPS)
    reader.observe([], 128)
    assert not reader.options


@pytest.mark.parametrize("height", [720, 900, 1080, 1440, 2160])
def test_overlapped_third_slot_after_offer_or_timeout(db, icons, height):
    image = cv2.resize(
        scene(db), None, fx=height / 1440, fy=height / 1440, interpolation=cv2.INTER_AREA
    )
    reader = EquippedReader(icons)
    arm(reader, GROUPS)
    assert not reader.scan(image, TAKEN)
    assert reader.scan(image, TAKEN) == [SHIELD]
    reader.reset()
    late(reader)
    narrow = image[:, -round(2.1 * image.shape[0]) :]
    assert not reader.scan(narrow, TAKEN)
    assert not reader.scan(narrow, TAKEN)
    assert reader.scan(narrow, TAKEN) == [SHIELD]
    for _ in range(4):
        assert not reader.scan(narrow, TAKEN)


def test_recovery_requires_prior_order_complete_index_and_unambiguous_art(db, icons):
    image = scene(db)
    reader = EquippedReader(icons)
    late(reader)
    for previous in (TAKEN[::-1], ("1048", "1206"), ("3078",)):
        for _ in range(4):
            # Second slot has several near-identical icons. Never guess the conversion.
            assert not reader.scan(image, previous)
    reader.complete_hud = False
    assert not reader.due(150)
    for _ in range(4):
        assert not reader.scan(image, TAKEN)


def test_unchanged_or_incomplete_tray_and_lost_focus(db, icons):
    reader = EquippedReader(icons)
    late(reader)
    image = scene(db)
    no_rim = image.copy()
    no_rim[170:194, :] = 5
    assert find_tray(mono(no_rim)) is None
    for bad in (no_rim, scene(db, TAKEN), scene(db, (*TAKEN, "1022")), np.zeros_like(image)):
        for _ in range(3):
            assert not reader.scan(bad, TAKEN)
    for _ in range(2):
        assert not reader.scan(image, TAKEN)
    reader.pause()
    reader.observe([], 130)
    reader.observe([], 131)
    for _ in range(2):
        assert not reader.scan(image, TAKEN)
    assert reader.scan(image, TAKEN) == [SHIELD]


def test_tray_fourth_slot_wrap_and_manual_socket(db, icons):
    reader = EquippedReader(icons)
    image = scene(db, (*TAKEN, SHIELD, "1048"))
    arm(reader)
    assert not reader.scan(image, (*TAKEN, SHIELD))
    assert reader.scan(image, (*TAKEN, SHIELD)) == ["1048"]
    reader.reset()
    arm(reader, GROUPS)
    cropped = [image[195:257, x - 31 : x + 31] for x in (780, 834, 888)]
    assert not reader.read_slots(cropped, TAKEN)
    assert reader.read_slots(cropped, TAKEN) == [SHIELD]


def test_without_offer_only_check_small_strip_in_foreground_and_back_off(db, icons, monkeypatch):
    monitor = {"left": -2560, "top": 10, "width": 2560, "height": 1440}
    reader = EquippedReader(icons)
    area = lower_hud(monitor, tray_only=True)
    assert area["width"] < monitor["width"] / 3
    assert area["left"] + area["width"] == -1280
    current = scene(db, TAKEN)
    calls = []

    def grab(box):
        assert box == area
        calls.append(box)
        return current[:, -box["width"] :]

    now = 100.0
    active = View("active", 1)
    frame = card_watcher._Frame(SimpleNamespace(grab=grab), monitor, active)
    monkeypatch.setattr(card_watcher, "capture_view", lambda monitor: frame.view)
    monkeypatch.setattr(card_watcher, "time", SimpleNamespace(monotonic=lambda: now))
    for _ in range(5):
        assert not frame.picks(reader, [], [], TAKEN)
        now += 0.33
    assert len(calls) == 1
    now += 3
    for status in ("panel", "paused", "waiting"):
        frame.view = View(status)
        assert not frame.picks(reader, [], [], TAKEN)
    assert len(calls) == 1
    frame.view = active
    current = scene(db)
    for _ in range(3):
        assert not frame.picks(reader, [], [], TAKEN)
        now += 0.34
    assert frame.picks(reader, [], [], TAKEN) == [SHIELD]
    assert len(calls) == 4
