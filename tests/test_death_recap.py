"""Synthetic recap panels only. Never capture a real screen, open a game or start a service."""

import asyncio
import json
import time
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from pydantic import ValidationError

from backend import death_recap
from backend.collectors.lcu_client import LCUSample
from backend.main import load_settings
from backend.models.schemas import Settings, VisionOptions
from backend.preferences import Preferences
from backend.runtime import Runtime, Services
from backend.vision_matcher import recap_reader as vision
from backend.vision_matcher.window_guard import Rect, View

OPTIONS = {"enabled": False, "auto_record": False, "monitor": 1, "death_recap": True}
MONITOR = {"left": -1920, "top": 120, "width": 1920, "height": 1080}


def panel(height=1080, opponents=3, amount="6765", *, stripe=True, ring=True):
    """Draw a procedural game-like test target, including unrelated incoming damage."""
    scale = height / 1080
    canvas = np.full((670, 367, 3), (24, 18, 4), dtype=np.uint8)
    gold = (46, 195, 248)
    red = (31, 41, 174)
    if ring:
        cv2.circle(canvas, (120, 61), 35, (57, 101, 205), 10)
        cv2.putText(canvas, "3300", (102, 65), 0, 0.40, (184, 190, 192), 1)
    for i in range(opponents):
        y = 109 + 54 * i
        cv2.rectangle(canvas, (14, y), (46, y + 31), red, 2)
        cv2.putText(canvas, "2086", (53, y + 10), 0, 0.34, (171, 184, 195), 1)
        cv2.rectangle(canvas, (53, y + 14), (104, y + 26), red, -1)
    y = 102 + 54 * opponents
    cv2.rectangle(canvas, (5, y), (221, y + 47), (18, 56, 77), -1)
    if stripe:
        cv2.rectangle(canvas, (5, y), (8, y + 47), gold, -1)
    cv2.rectangle(canvas, (12, y + 8), (43, y + 39), gold, 1)
    cv2.putText(canvas, amount, (50, y + 19), 0, 0.28, gold, 1, cv2.LINE_AA)
    cv2.rectangle(canvas, (50, y + 24), (149, y + 36), red, -1)
    cv2.putText(canvas, "+652", (101, y + 67), 0, 0.38, gold, 1)
    return cv2.resize(canvas, None, fx=scale, fy=scale, interpolation=cv2.INTER_LINEAR)


@pytest.mark.parametrize("height", [900, 1080, 1440, 2160])
@pytest.mark.parametrize("opponents", [1, 3, 5, 6])
def test_gold_portrait_location_not_enemy_incoming_or_gold(height, opponents):
    image = panel(height, opponents)
    block, size = vision.locate_number(image, height)
    assert abs(size - 48 * height / 1080) <= 2
    assert vision.parse_damage("6765", block.shape[1], size) == 6765
    assert vision.parse_damage("67", block.shape[1], size) is None
    assert block.shape[1] < size and block.shape[0] < 0.25 * size
    bgra = cv2.cvtColor(image, cv2.COLOR_BGR2BGRA)
    assert np.array_equal(block, vision.locate_number(bgra, height)[0])


def test_hidden_untrusted_and_occluded_frames_abstain():
    assert vision.locate_number(panel(stripe=False), 1080) is None
    assert vision.locate_number(panel(ring=False), 1080) is None
    assert vision.locate_number(panel(amount=""), 1080) is None
    # Occluding only the last two digits must not change 6765 to 67.
    assert vision.locate_number(panel(), 1080, Rect(61, 270, 90, 289)) is None
    sample = panel()
    sample[263:288, 42:120] = 0
    assert vision.locate_number(sample, 1080) is None
    rng = np.random.default_rng(457)
    for _ in range(10):
        assert (
            vision.locate_number(rng.integers(0, 255, sample.shape, dtype=np.uint8), 1080) is None
        )


def test_numeric_votes_are_strict_and_zero_is_real():
    assert vision.parse_damage("\uff16 \uff17 \uff16 \uff15", 22, 48) == 6765
    assert vision.parse_damage("0", 5, 48) == 0
    for bad in ("", "01", "+652", "6?65", "6.7", "3秒", "-1", "1234567", "IIII", "6,765"):
        assert vision.parse_damage(bad, 22, 48) is None


class Reader:
    def __init__(self, answers):
        self.answers = iter(answers)
        self.calls = 0
        self.closed = False

    async def read(self, line):
        assert line.ndim == 2 and line.dtype == np.uint8
        self.calls += 1
        return next(self.answers, "")

    def close(self):
        self.closed = True


async def test_reader_requires_multiple_votes_and_never_fills_missing_digits():
    strip = vision.locate_number(panel(), 1080)
    for answers, expected in [
        (["6765", "67", "", "6765", "xx", "6765"], 6765),
        (["6765", "6766"] * 3, None),
        (["67"] * 6, None),
        (["6765", "", "", "", "", ""], None),
        (["67", "67", "6165", "6765", "6765", "6165"], None),
    ]:
        assert await vision.read_number(Reader(answers), strip) == expected


async def test_reader_handles_isolated_digit_without_guessing():
    strip = (np.full((8, 5), 195, np.uint8), 48)
    assert await vision.read_number(Reader(["0 0 0 0"] * 4), strip) == 0
    assert await vision.read_number(Reader(["2222"] * 4), strip) == 2
    assert await vision.read_number(Reader(["22", "2223", "2232"] * 2), strip) is None


async def test_tiny_conflicting_readings_abstain_and_touching_strokes_retry():
    strip = np.full((7, 13), 190, np.uint8), 39
    assert await vision.read_number(Reader(["335"] * 5 + ["835"]), strip) is None
    assert await vision.read_number(Reader([""] * 6 + ["835"] * 3), strip) == 835
    assert await vision.read_number(Reader([""] * 6 + ["835"] * 2), strip) is None


def test_consecutive_frames_and_late_damage():
    stable = vision.Confirmation()
    sequence = (0, None, 12, 0, 0, 0, 269, 270, 270, 27, 27, 270, 270)
    assert [v for n in sequence if (v := stable.observe(n)) is not None] == [0, 270]


def test_capture_guard_checks_both_sides_of_grab_and_uses_physical_coordinates(monkeypatch):
    region = vision.recap_region(MONITOR)
    assert region == {"left": -1920, "top": 120, "width": 367, "height": 670}
    assert region == vision.recap_region(dict(MONITOR, width=2560))
    calls = []
    capture = SimpleNamespace(grab=lambda region: calls.append(region) or panel())
    game = View("active", 32)
    for view in (View("panel"), View("paused"), View("permission"), View("display")):
        monkeypatch.setattr(vision, "capture_view", lambda _, v=view: v)
        assert vision.grab_number(capture, MONITOR, region)[1] is None
    assert not calls
    changes = iter([game, View("paused")])
    monkeypatch.setattr(vision, "capture_view", lambda _: next(changes))
    assert vision.grab_number(capture, MONITOR, region) == ("paused", None)
    assert calls == [region]
    blocked = View("active", 32, Rect(-1860, 380, -1830, 405))
    monkeypatch.setattr(vision, "capture_view", lambda _: blocked)
    assert vision.grab_number(capture, MONITOR, region) == ("covered", None)
    small = View("active", 32, game_bounds=Rect(-1710, 100, 0, 1080))
    monkeypatch.setattr(vision, "capture_view", lambda _: small)
    assert vision.grab_number(capture, MONITOR, region) == ("display", None)
    assert len(calls) == 2


def test_worker_with_fake_screen_retries_then_skips_unchanged_frame(monkeypatch):
    import mss

    frames = iter([panel(amount=""), panel(), panel(), panel(), panel()])
    calls, sent = [], []
    reader = Reader(["6765"] * 12)

    class Screen:
        monitors = ({}, MONITOR)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            calls.append("closed")

        def grab(self, box):
            calls.append(box)
            return next(frames)

    monkeypatch.setattr(vision, "enable_dpi_awareness", lambda: None)
    monkeypatch.setattr(vision.ROIProfile, "load", lambda: SimpleNamespace(monitor=1))
    monkeypatch.setattr(mss, "MSS", Screen)
    monkeypatch.setattr(vision, "capture_view", lambda _: View("active", 123))
    monkeypatch.setattr(vision, "NativeReader", lambda *, numbers: reader if numbers else None)
    scan = SimpleNamespace(
        active=lambda: len(calls) < 5,
        stop=SimpleNamespace(wait=lambda _: None),
        send=lambda *args: sent.append(args),
    )
    vision.monitor_death(scan)
    assert sent == [("hidden",), ("reading",), ("read", 6765)]
    assert reader.calls == 8 and reader.closed and calls[-1] == "closed"


@pytest.fixture
def jobs(monkeypatch):
    scans = []

    class NoScreen:
        def __init__(self, until, report):
            self.until = until
            self.stop = asyncio.Event()
            self.thread = SimpleNamespace(start=lambda: scans.append(self))
            self.report = report

        def active(self):
            return self.until > time.monotonic() and not self.stop.is_set()

        def emit(self, value):
            self.report(self, "read", value)

    monkeypatch.setattr(death_recap, "DeathScan", NoScreen)
    return scans


@pytest.fixture(scope="module")
def services(db):
    return Services(db, load_settings())


async def test_independent_persistence_no_capture_by_default_or_in_demo(
    tmp_path, services, fixture_json, jobs
):
    assert not load_settings().enable_death_recap and not Settings().enable_death_recap
    with pytest.raises(ValidationError):
        VisionOptions(**{**OPTIONS, "death_recap": "yes"})
    live = fixture_json("mock_live_allgamedata.json")
    live["allPlayers"][0]["isDead"] = True
    pilot = Runtime(load_settings(), False, services)
    pilot.preferences = Preferences(tmp_path)
    pilot.preferences.settings.parent.mkdir()
    pilot.preferences.settings.write_text('{"port":8765}')
    pilot.receive_live(live)
    assert not jobs and not pilot.snapshot["state"].get("damage")
    await pilot.configure_vision(VisionOptions(**OPTIONS))
    assert not pilot.screen and (await pilot.vision_options())["death_recap"]
    assert json.loads(pilot.preferences.settings.read_bytes())["enable_death_recap"]
    assert len(jobs) == 1
    jobs[0].emit(987)
    assert pilot.snapshot["state"]["damage"]["total"] == 987
    await pilot.configure_vision(VisionOptions(**{**OPTIONS, "death_recap": False}))
    jobs[0].emit(1111)
    assert not pilot.snapshot["state"].get("damage") and not pilot.recap.records
    assert not json.loads(pilot.preferences.settings.read_bytes())["enable_death_recap"]
    await pilot.close()
    demo = Runtime(Settings(enable_death_recap=True), True, services)
    demo.receive_live(live)
    assert demo.snapshot["state"]["damage"]["status"] == "mock" and len(jobs) == 1
    await demo.close()


async def test_runtime_deaths_not_polls_reconnect_stale_callbacks_and_reset(
    services, fixture_json, jobs
):
    pilot = Runtime(Settings(enable_death_recap=True), False, services)
    pilot.receive_lcu(LCUSample("InProgress"))
    live = fixture_json("mock_live_allgamedata.json")
    me = live["allPlayers"][0]
    me.update(isDead=False)
    me["scores"]["deaths"] = 0
    live["allPlayers"][1]["isDead"] = True
    pilot.receive_live(live)
    assert not jobs
    me["scores"]["deaths"] = 1
    me["isDead"] = True
    for _ in range(20):
        pilot.receive_live(live)
    assert len(jobs) == 1
    first = jobs[0]
    for n in [-1, True, 1.5, 1_000_000, "1600"]:
        first.emit(n)
    assert pilot.recap.view()["current"] is None
    for n in (1400, 1400, 1630, 1600):
        first.emit(n)
    assert pilot.recap.view()["total"] == 1630
    pilot.receive_live(None)
    first.emit(1800)
    assert pilot.recap.view()["total"] == 1630
    pilot.receive_live(None)
    pilot.receive_live(live)
    assert len(jobs) == 2
    jobs[-1].emit(1630)
    me["isDead"] = False
    pilot.receive_live(live)
    assert jobs[-1].stop.is_set()
    jobs[-1].emit(3000)
    me["isDead"] = True
    pilot.receive_live(live)
    assert len(jobs) == 2 and pilot.recap.view()["total"] == 1630
    me["scores"]["deaths"] = 2
    pilot.receive_live(live)
    assert pilot.recap.view()["current"] is None and pilot.recap.view()["total"] == 1630
    jobs[-1].emit(0)
    assert pilot.recap.view()["current"] == 0
    me["scores"]["deaths"] = 3
    pilot.receive_live(live)
    me["isDead"] = False
    pilot.receive_live(live)
    assert pilot.recap.view()["status"] == "missed"
    me["scores"]["deaths"] = 4
    me["isDead"] = True
    pilot.receive_live(live)
    jobs[-1].emit(1630)
    recap = pilot.snapshot["state"]["damage"]
    assert (recap["current"], recap["total"], recap["best"]) == (1630, 3260, 1630)
    assert [row["death"] for row in recap["records"]] == [4, 2, 1]
    pilot.receive_lcu(LCUSample("EndOfGame"))
    pilot.receive_live(None)
    pilot.receive_live(None)
    assert not pilot.snapshot["state"]["damage"]
    pilot.receive_live(live)
    first.emit(4444)
    assert not pilot.recap.view()["records"]
    await pilot.close()
    assert jobs[-1].stop.is_set()


def test_no_observation_without_a_fresh_unambiguous_player(jobs):
    log = death_recap.DeathRecap(lambda: None)
    player = {"is_dead": True, "kda": [0, 3, 0], "seconds": 80}
    now = time.monotonic()
    log.observe(1, player, now - 1)
    log.observe(1, None, now + 5)
    assert not jobs
    log.observe(1, player, now + 10)
    jobs[0].until = now - 1
    jobs[0].emit(90)
    assert not log.records
    log.observe(2, player, now + 10)
    jobs[0].emit(80)
    assert not log.records
    log.reset()
