"""Recognition and recording from deterministic native textures and in-memory transports."""

import asyncio
import json
import random
import time

import cv2
import httpx
import numpy as np
import pytest
from PIL import Image

from backend.assets import ASSETS, asset_name
from backend.collectors.lcu_client import LCUSample
from backend.main import create_app, load_settings
from backend.models.schemas import VisionOptions
from backend.preferences import Preferences, SettingsError
from backend.runtime import Runtime, Services
from backend.selection_history import SelectionHistory
from backend.vision_matcher.card_layout import offer_band
from backend.vision_matcher.card_watcher import CardWatcher, ScreenWorker
from backend.vision_matcher.equipped import EquippedReader, lower_hud
from backend.vision_matcher.icon_indexer import IconIndex
from backend.vision_matcher.roi_locator import ROIProfile
from backend.vision_matcher.template_matcher import Hit, TemplateMatcher
from tests.test_vision_matcher import render_card

OPTIONS = [["1048"], ["1195"], ["1058"]]
GO = {"enabled": True, "auto_record": True, "monitor": 1}


@pytest.fixture(scope="module")
def hud(db):
    return IconIndex.build(db, hud=True)


@pytest.fixture(scope="module")
def big(db):
    return IconIndex.load(db)


@pytest.fixture(scope="module")
def services(db):
    return Services(db, load_settings())


@pytest.fixture
def pilot(tmp_path, services, fixture_json):
    settings = load_settings()
    settings.enable_icon_matcher = settings.enable_auto_record = True
    # Explicitly feed state. Never call begin() or connect to a game.
    matched = Runtime(settings, False, services)
    matched.history = SelectionHistory(tmp_path)
    matched.preferences = Preferences(tmp_path)
    matched.preferences.settings.parent.mkdir()
    matched.preferences.settings.write_text('{"port":8765,"enable_ai":false}')
    matched.receive_live(fixture_json("mock_live_allgamedata.json"))
    return matched


def native(db, key, side=32, width=960, height=238, x=285, y=65, noise=0):
    with Image.open(ASSETS / asset_name(db["augments"][key]["small_icon"])) as file:
        art = file.convert("RGBA").resize((side, side), Image.Resampling.LANCZOS)
    img = Image.new("RGB", (width, height), (14, 23, 29))
    img.paste(art, (x, y), mask=art.getchannel("A"))
    bgr = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)
    if noise:
        rng = np.random.default_rng(456 + side)
        bgr = (
            (bgr.astype(np.int16) + rng.integers(-noise, noise + 1, bgr.shape))
            .clip(0, 255)
            .astype(np.uint8)
        )
    return bgr


def arm(reader, groups=OPTIONS):
    reader.observe(groups, 100)
    reader.observe([], 101)
    reader.observe([], 102)


def test_real_large_and_small_assets_and_offer_score(db, big, hud, pilot):
    assert len(hud.templates) == len(db["augments"])
    assert all(
        (ASSETS / asset_name(row["small_icon"])).is_file() for row in db["augments"].values()
    )
    watcher = CardWatcher(TemplateMatcher(big))
    imgs = [render_card(db["augments"][r[0]], random.Random(9)) for r in OPTIONS]
    assert not any(watcher.process(imgs))
    groups = [list(x.candidates) for x in watcher.process(imgs)]
    assert groups == OPTIONS
    start = time.perf_counter()
    pilot.receive_cards(groups)
    s = pilot.snapshot["state"]
    assert (time.perf_counter() - start) < 0.015
    assert s["selected"] == [None] * 4
    assert [g[0]["id"] for g in s["offers"]] == [g[0] for g in OPTIONS]
    rows = [g[0] for g in s["offers"]]
    assert all(0 <= r["value"] <= 100 and r["reason"] and r["games"] for r in rows)
    assert all(r["best"] == (r["value"] == max(k["value"] for k in rows)) for r in rows)
    assert rows[0]["win_rate"] == db["tiers"]["high"]["hero_augments"]["222"]["1048"]["win_rate"]
    pilot.set_tier("mid")
    assert pilot.snapshot["state"]["offers"][0][0]["tier"] == "mid"
    pilot.receive_cards([["1022", "1007"], ["1048"], ["3081"]])
    assert not any(r["best"] for r in pilot.snapshot["state"]["offers"][0])


def test_no_single_frame_or_card_disappearance_shortcut(db, hud):
    reader = EquippedReader(hud)
    image = native(db, "1048")
    reader.observe(OPTIONS, 1)
    assert reader.scan(image, []) == []
    reader.observe([], 2)
    assert reader.scan(image, []) == []
    reader.observe([], 3)
    assert not reader.scan(image, [])
    for _ in range(3):
        assert not reader.scan(np.zeros_like(image), [])
    assert not reader.scan(image, [])
    assert reader.scan(image, []) == ["1048"]
    assert not reader.scan(image, [])
    reader.reset()
    arm(reader)
    reader.observe([], 150)
    assert not reader.scan(image, []) and not reader.options


def test_scan_30_native_hud_frames_at_different_sizes(db, hud, big):
    reader = EquippedReader(hud)
    keys = [k for k in big.groups if len(big.groups[k]) == 1]
    rng = random.Random(412)
    rng.shuffle(keys)
    passed = 0
    for i in range(30):
        key = keys[i]
        others = rng.sample([k for k in keys if k not in hud.groups[key]], 2)
        group = [[k] for k in others]
        group.insert(i % 3, [key])
        reader.reset()
        arm(reader, group)
        img = native(
            db,
            key,
            side=(23, 28, 32, 36, 42)[i % 5],
            x=rng.randint(67, 855),
            y=rng.randint(18, 147),
            noise=3,
        )
        assert not reader.scan(img, [])
        found = reader.scan(img, [])
        assert found in ([], [key])
        passed += found == [key]
    print(f"已选栏不同尺寸独立合成样例 {passed}/30")
    assert passed >= 29


def test_ambiguous_owned_reroll_and_noise_never_guessed(db, hud):
    reader = EquippedReader(hud)
    collision = Hit("1007", 0.99, ("1007", "1022"), "Silver")
    arm(reader, [["1022", "1007"], ["1048"], ["1195"]])
    assert reader._resolve(collision, set(), True) is None
    arm(reader)
    assert not reader.scan(native(db, "1048"), ["1048"])
    reader.observe([["1004"], ["1195"], ["1058"]], 110)
    reader.observe([], 111)
    reader.observe([], 112)
    for _ in range(3):
        assert not reader.scan(native(db, "1048"), [])
    rng = np.random.default_rng(92)
    for _ in range(10):
        noise = rng.integers(0, 256, (238, 960, 3), dtype=np.uint8)
        for _ in range(2):
            assert not reader.scan(noise, [])


def test_calibrated_slots_confirm_unique_known_choices(db, hud):
    reader = EquippedReader(hud)
    img = native(db, "1048", 32, 42, 42, 5, 5)
    blank = np.zeros_like(img)
    arm(reader)
    assert not reader.read_slots([blank, img, blank, blank], [])
    assert reader.read_slots([blank, img, blank, blank], []) == ["1048"]
    assert not reader.read_slots([blank, img, blank, blank], [])
    reader.reset()
    reader.observe([], 1)
    reader.observe([], 2)
    seen = native(db, "1195", 32, 42, 42, 5, 5)
    for _ in range(2):
        assert not reader.read_slots([seen, blank, blank, blank], [])
    assert reader.read_slots([seen, blank, blank, blank], []) == ["1195"]


async def test_auto_rebuild_persist_retract_and_clear(pilot, fixture_json):
    pilot.receive_cards(OPTIONS)
    pilot.receive_equipped(["1048"])
    assert not pilot.selection.ids
    pilot.receive_cards([])
    assert pilot.snapshot["state"]["reviewing"]
    pilot.receive_equipped(["1048"])
    state = pilot.snapshot["state"]
    assert state["auto_ids"] == ["1048"] and state["selected"][0] == "1048"
    assert not state["reviewing"]
    assert state["build"]["next_item"]["id"] == "3031"
    assert (await pilot.read_history())[0]["cards"] == ["珠光护手"]
    assert "召唤师" not in pilot.history.path.read_text("utf-8")
    pilot.change_card(1048, True)
    pilot.receive_equipped(["1048"])
    assert not pilot.selection.ids and await pilot.read_history() == []
    pilot.change_card(1048)
    pilot.receive_equipped(["1048", "3081", "1195", "1058", "1105", "not-a-card"])
    assert pilot.selection.ids == ["1048", "3081", "1195", "1058", "1105"]
    pilot.receive_equipped(["1080", "1205"])
    assert pilot.selection.full and pilot.selection.ids[-1] == "1080"
    assert len(await pilot.read_history()) == 1
    pilot.receive_lcu(LCUSample("EndOfGame"))
    pilot.receive_live(None)
    pilot.receive_live(None)
    pilot.receive_lcu(LCUSample("ChampSelect"))
    pilot.receive_live(fixture_json("mock_live_allgamedata.json"))
    assert not pilot.selection.ids and not pilot.auto_ids
    pilot.receive_equipped(["1048"])
    assert len(await pilot.read_history()) == 2
    assert await pilot.read_history(True) == [] and not pilot.history.path.exists()
    await pilot.close()


async def test_extra_picks_keep_positions_preview_order_and_six_name_history(pilot, db):
    pilot.receive_vision_status("active")
    first = ["1195", "1205", "1080", "1058"]
    pilot.receive_equipped(first)
    assert pilot.preview(1048)["next_item"]["id"] == "3031"
    pilot.receive_equipped({2: "3081", 5: "1048"})
    state = pilot.snapshot["state"]
    assert state["selected"] == [*first, None, "1048"]
    assert state["pick_limit"] == 6 and state["build"]["next_item"]["id"] == "3031"
    assert "1048" not in state["values"]
    assert pilot.preview(1105)
    pilot.receive_equipped({4: "1105"})
    assert not pilot.preview(3081)
    full = tuple(pilot.selection.slots)
    pilot.receive_hover((5, "3081", full))
    expected = [*first, "1105", "3081"]
    assert pilot.selection.slots == expected
    assert "命运之武器" in pilot.snapshot["state"]["build"]["slots"][0]["reason"]
    assert (await pilot.read_history())[0]["cards"] == [db["augments"][k]["name"] for k in expected]
    with pytest.raises(ValueError, match="六个"):
        pilot.change_card(1048)
    pilot.change_card(1105, True)
    pilot.change_card(3081, True)
    assert pilot.selection.slots == first
    pilot.receive_hover((5, "1048", tuple(first)))
    assert pilot.selection.slots == [*first, None, "1048"]
    pilot.change_card(1243)
    assert pilot.selection.slots == [*first, "1243", "1048"]
    pilot.receive_hover((4, "1105", tuple(pilot.selection.slots)))
    assert pilot.selection.slots[4] == "1243"
    await pilot.close()


async def test_hover_fixes_one_of_four_rebuilds_and_updates_same_history(pilot):
    pilot.receive_vision_status("active")
    pilot.receive_equipped(["1195", "1205", "1080", "1058"])
    before = tuple(pilot.selection.slots)
    record = (0, "1048", before)
    pilot.receive_hover(record)
    state = pilot.snapshot["state"]
    assert state["selected"] == ["1048", "1205", "1080", "1058"]
    assert set(state["auto_ids"]) == set(state["selected"])
    assert state["build"]["next_item"]["id"] == "3031"
    revision = pilot.revision
    pilot.receive_hover(record)
    pilot.receive_hover((1, "1048", tuple(pilot.selection.slots)))
    assert pilot.revision == revision
    history = await pilot.read_history()
    assert len(history) == 1 and history[0]["cards"][0] == "珠光护手"
    await pilot.close()


async def test_chaos_or_field_bonuses_do_not_change_four_card_offer_limit(pilot):
    pilot.receive_equipped(["1195", "1058", "1080", "1243"])
    choices = [["1048"], ["3081"], ["1105"], ["1205"]]
    pilot.receive_cards(choices)
    assert len(pilot.snapshot["state"]["offers"]) == 4
    pilot.receive_cards([])
    pilot.receive_equipped({4: "1048", 5: "3081"})
    assert len(pilot.selection.ids) == 4
    pilot.receive_equipped({4: "1048"})
    assert pilot.selection.slots[-2:] == ["1048", None]
    pilot.receive_equipped({5: "3081"})
    assert pilot.selection.full
    await pilot.close()


async def test_random_pair_only_after_verified_chaos_offer(pilot):
    pilot.receive_equipped(["3078", "1206", "1080", "1048"])
    pilot.receive_cards([["1243"], ["1105"], ["3081"]])
    pilot.receive_cards([])
    for invalid in (["1195", "1058"], {4: "1195"}, {3: "1195", 4: "1058"}, {4: "1195", 5: "1195"}):
        pilot.receive_equipped(invalid)
        assert len(pilot.selection.ids) == 4
    pilot.receive_equipped({4: "1195", 5: "1058"})
    assert pilot.selection.ids[-2:] == ["1195", "1058"] and "1243" not in pilot.auto_ids
    assert not pilot.snapshot["state"]["reviewing"]
    assert len((await pilot.read_history())[0]["cards"]) == 6
    await pilot.close()


async def test_hover_respects_opt_out_manual_edits_and_pending_offers(pilot):
    pilot.change_card(1048)
    expected = ("1048", None, None, None)
    observation = (2, "1080", expected)
    for status in ("waiting", "paused", "panel", "unavailable"):
        pilot.receive_vision_status(status)
        pilot.receive_hover(observation)
    pilot.receive_vision_status("active")
    pilot.settings.enable_auto_record = False
    pilot.receive_hover(observation)
    pilot.settings.enable_auto_record = True
    pilot.receive_cards(OPTIONS)
    pilot.receive_hover(observation)
    pilot.receive_cards([])
    pilot.receive_hover((0, "1205", expected))
    pilot.receive_hover((1, "1048", expected))
    pilot.receive_hover((6, "1080", expected))
    pilot.receive_hover((1, "unknown", expected))
    assert tuple(pilot.selection.slots) == expected
    pilot.receive_hover(observation)
    assert pilot.selection.slots == ["1048", None, "1080", None]
    pilot.change_card(1080, True)
    pilot.receive_hover(observation)
    assert tuple(pilot.selection.slots) == expected
    assert not pilot.auto_ids
    await pilot.close()


async def test_hover_repositions_missed_auto_pick_without_duplication(pilot):
    pilot.receive_vision_status("active")
    pilot.receive_equipped(["1080"])
    pilot.receive_hover((2, "1080", tuple(pilot.selection.slots)))
    assert pilot.selection.slots == [None, None, "1080", None]
    pilot.change_card(1080)
    pilot.receive_hover((2, "1195", tuple(pilot.selection.slots)))
    assert pilot.selection.ids == ["1080"] and not pilot.auto_ids
    await pilot.close()


def test_keep_newest_ten_without_account(tmp_path, db):
    history = SelectionHistory(tmp_path)
    for n in range(14):
        history.update({"key": str(n), "date": "2026-12-18", "hero": "222", "cards": ["1048"]})
    assert len(history.view(db)) == 10 and history.entries()[-1]["key"] == "4"
    assert "key" not in history.view(db)[0]


async def test_synthetic_worker_to_score_to_auto_history(db, pilot, monkeypatch):
    import mss

    from backend.vision_matcher import card_watcher
    from backend.vision_matcher.window_guard import View

    # This is a synthetic desktop, with the game on the monitor left of main.
    monitor = {"width": 1920, "height": 1080, "left": -1920, "top": 0}
    roi = ROIProfile.standard()
    boxes = roi.regions(1920, 1080, -1920, 0)
    hud_box = lower_hud(monitor)
    cards = [
        cv2.resize(
            render_card(db["augments"][row[0]], random.Random(9)),
            (boxes[0]["width"], boxes[0]["height"]),
        )
        for row in OPTIONS
    ]
    band = offer_band(monitor)
    row = np.full((band["height"], band["width"], 3), 33, np.uint8)
    for rect, card in zip(boxes, cards, strict=True):
        left, top = rect["left"] - band["left"], rect["top"] - band["top"]
        cx = left + rect["width"] // 2
        row[112:639, cx - 160 : cx + 160] = (155, 160, 195)
        row[135:615, cx - 138 : cx + 138] = (25, 17, 5)
        row[135 : top + rect["height"], left : left + rect["width"]] = card[135 - top :]
    end = np.zeros_like(row)
    selected = native(db, "1048")
    events = asyncio.Queue()
    in_front = False
    calls = []

    class TestMonitor:
        def __init__(self):
            self.monitors = [None, monitor]
            self.number = 0

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def grab(self, box):
            assert in_front
            assert box in (band, hud_box)
            calls.append(box)
            if box == hud_box:
                assert self.number >= 4
                frame = selected
            else:
                frame = row if self.number < 3 else end
                self.number += 1
            return cv2.cvtColor(frame, cv2.COLOR_BGR2BGRA)

    monkeypatch.setattr(card_watcher, "enable_dpi_awareness", lambda: None)
    monkeypatch.setattr(
        card_watcher,
        "capture_view",
        lambda display: View("active", 3) if display == monitor and in_front else View("paused"),
    )
    monkeypatch.setattr(mss, "MSS", TestMonitor)
    monkeypatch.setattr(ROIProfile, "load", lambda: roi)

    def changed(groups):
        pilot.receive_cards(groups)
        events.put_nowait("offer" if groups else "gone")

    def picked(ids):
        pilot.receive_equipped(ids)
        events.put_nowait("recorded")

    worker = ScreenWorker(db, changed, picked, events.put_nowait)
    pilot.screen = worker
    worker.match = pilot.match_number
    worker.level = 7
    worker.start()
    try:
        async with asyncio.timeout(9):
            assert await events.get() == "paused" and not calls
            in_front = True
            assert await events.get() == "active"
            assert await events.get() == "offer"
            assert pilot.detected == OPTIONS
            assert any(row[0]["best"] for row in pilot.snapshot["state"]["offers"])
            in_front = False
            assert await events.get() == "paused"
            count = len(calls)
            await asyncio.sleep(0.55)
            assert pilot.detected == OPTIONS and not pilot.review
            assert events.empty() and len(calls) == count
            in_front = True
            assert await events.get() == "active"
            assert await events.get() == "gone"
            assert pilot.snapshot["state"]["reviewing"] and not pilot.selection.ids
            assert await events.get() == "recorded"
            assert pilot.selection.ids == ["1048"] and pilot.auto_ids == {"1048"}
            assert pilot.snapshot["state"]["build"]["next_item"]["id"] == "3031"
            assert (await pilot.read_history())[0]["cards"] == ["珠光护手"]
            assert calls.count(hud_box) == 2
    finally:
        await pilot.close()
    assert not worker.thread.is_alive()


async def test_disabled_auto_and_prior_manual_choice_do_not_get_overwritten(pilot):
    pilot.settings.enable_auto_record = False
    pilot.receive_equipped(["1048"])
    assert not pilot.selection.ids
    pilot.settings.enable_auto_record = True
    pilot.receive_cards(OPTIONS)
    pilot.change_card(1195)
    pilot.receive_cards([])
    pilot.receive_equipped(["1048"])
    assert pilot.selection.ids == ["1195"] and not pilot.auto_ids
    await pilot.close()


async def test_manual_lock_protects_one_offer_without_disabling_future_recovery(pilot):
    pilot.receive_cards(OPTIONS)
    pilot.change_card(1195)
    pilot.receive_cards([])
    pilot.receive_equipped(["1048"])
    assert pilot.selection.ids == ["1195"]
    pilot.review_until = 0
    pilot.receive_equipped(["1080"])
    assert pilot.selection.ids == ["1195", "1080"] and pilot.auto_ids == {"1080"}
    pilot.change_card(1080, True)
    pilot.receive_equipped(["1080"])
    assert pilot.selection.ids == ["1195"]
    await pilot.close()


async def test_four_card_obstruction_is_not_a_selection_and_expires_with_game(pilot):
    pilot.receive_vision_status("panel")
    pilot.receive_cards([[], ["1373"], ["1038"], ["2140"]])
    pilot.receive_four_cards("blocked")
    assert pilot.snapshot["state"]["vision"]["four_cards"] == "blocked"
    assert not pilot.selection.ids and not pilot.review
    pilot.receive_vision_status("active")
    pilot.receive_cards([["3086"], ["1373"], ["1038"], ["2140"]])
    pilot.receive_four_cards("visible")
    state = pilot.snapshot["state"]
    assert state["vision"]["four_cards"] == "visible"
    assert [items[0]["id"] for items in state["offers"]] == ["3086", "1373", "1038", "2140"]
    assert state["selected"] == [None] * 4 and not state["reviewing"]
    pilot.receive_cards([])
    pilot.receive_four_cards("none")
    assert pilot.snapshot["state"]["reviewing"]
    assert pilot.snapshot["state"]["vision"]["four_cards"] == "none"
    pilot.receive_four_cards("blocked")
    pilot.receive_live(None)
    pilot.receive_live(None)
    pilot.receive_four_cards("blocked")
    assert pilot.snapshot["state"]["vision"]["four_cards"] == "none"
    assert not pilot.selection.ids
    await pilot.close()


async def test_wrong_or_multiple_equipped_ids_excluded_during_review(pilot):
    pilot.receive_cards(OPTIONS)
    pilot.receive_cards([])
    pilot.receive_equipped(["3081"])
    pilot.receive_equipped(["1048", "1195"])
    assert not pilot.selection.ids and pilot.review
    pilot.receive_equipped(["1195"])
    assert pilot.selection.ids == ["1195"]
    await pilot.close()


async def test_demo_shows_three_values_without_screen_or_history(services, tmp_path):
    from backend.collectors.lcu_client import State

    demo = Runtime(load_settings(), True, services)
    demo.preferences = Preferences(tmp_path)
    await demo.configure_vision(VisionOptions(**GO))
    demo.mock_phase(State.IN_GAME)
    assert demo.detected == OPTIONS and not demo.screen
    assert len(demo.snapshot["state"]["offers"]) == 3
    demo.change_card(1048)
    assert await demo.read_history() == [] and not list(tmp_path.iterdir())
    await demo.configure_vision(VisionOptions(enabled=False, auto_record=False, monitor=1))
    assert not demo.detected and not demo.snapshot["state"]["offers"]
    await demo.close()


async def test_no_capture_or_record_when_settings_disabled(services, fixture_json, tmp_path):
    off = load_settings()
    assert not off.enable_icon_matcher and not off.enable_auto_record
    p = Runtime(off, False, services)
    p.history = SelectionHistory(tmp_path)
    p.receive_live(fixture_json("mock_live_allgamedata.json"))
    p.change_card(1048)
    p.receive_equipped(["1195"])
    assert not p.history.path.exists() and p.selection.ids == ["1048"] and p.screen is None
    await p.close()


async def test_calibration_validation_and_api_privacy(pilot, monkeypatch):
    async def no_screen():
        pilot.recompute()

    monkeypatch.setattr(pilot, "_start_screen", no_screen)
    cards = {
        "width": 1920,
        "height": 1080,
        "points": [[632, 436], [960, 436], [1288, 436], [1004, 436]],
    }
    hud = {
        "width": 1920,
        "height": 1080,
        "points": [[420, 940], [470, 940], [420, 985], [470, 985], [436, 940]],
    }
    data = {
        **GO,
        "monitor": 2,
        "cards": cards,
        "hud": hud,
        "windows_ocr": False,
        "show_card_scores": False,
    }
    app = create_app(runtime=pilot)
    app.state.pilot = pilot
    host = "http://127.0.0.1:8765"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url=host) as client:
        assert (await client.post("/api/vision/settings", json=data)).status_code == 403
        token = (await client.get("/api/panel", headers={"X-Pilot-Panel": "1"})).json()["token"]
        client.headers.update({"Origin": host, "X-Pilot-Token": token})
        assert (
            await client.post("/api/vision/settings", json={**data, "image": "no"})
        ).status_code == 422
        result = await client.post("/api/vision/settings", json=data)
        assert result.status_code == 200
        profile = (await client.get("/api/vision/settings")).json()
        assert profile["cards_calibrated"] and profile["hud_calibrated"] and profile["monitor"] == 2
        assert not profile["windows_ocr"]
        assert not profile["show_card_scores"]
        assert not json.loads(pilot.preferences.settings.read_bytes())["show_card_scores"]
        assert not pilot.snapshot["state"]["vision"]["show_card_scores"]
        assert not json.loads(pilot.preferences.settings.read_bytes())["windows_ocr_fallback"]
        bad_ocr = await client.post("/api/vision/settings", json={**data, "windows_ocr": "yes"})
        assert bad_ocr.status_code == 422
        assert "points" not in profile
        assert (await client.get("/api/vision/history")).json() == []
        assert (await client.post("/api/vision/history/clear", json={})).json() == []
    roi = pilot.preferences.read_vision()
    assert len(roi.equipped_regions(1920, 1080)) == 4 and roi.hud_size == 32
    manual = ROIProfile([[-328, -104], [0, -104], [328, -104]], 88, calibrated=True)
    assert roi.regions(1920, 1080) == manual.regions(1920, 1080)
    assert lower_hud({"left": -1920, "top": 0, "width": 1920, "height": 1080}) == {
        "left": -1920,
        "top": 842,
        "width": 960,
        "height": 238,
    }
    assert json.loads(pilot.preferences.settings.read_bytes())["enable_auto_record"]
    bad = {**cards, "points": [[940, 55], [632, 436], [1288, 436], [640, 436]]}
    with pytest.raises(SettingsError):
        pilot.preferences.save_vision(VisionOptions(**GO, cards=bad))
    assert pilot.preferences.read_vision() == roi
    with pytest.raises(SettingsError):
        pilot.preferences.save_vision(VisionOptions(enabled=False, auto_record=True, monitor=1))
    await pilot.close()


def test_repair_or_disable_after_broken_roi(pilot):
    pilot.preferences.roi.write_bytes(b"{invalid")
    assert pilot.preferences.read_vision() == ROIProfile.standard()
    pilot.preferences.save_vision(VisionOptions(enabled=False, auto_record=False, monitor=1))
    assert ROIProfile.load(pilot.preferences.roi) == ROIProfile.standard()
    stored = json.loads(pilot.preferences.settings.read_bytes())
    assert not stored["enable_icon_matcher"] and not stored["enable_auto_record"]


def test_cli_calibration_preserves_existing_equipped_sockets(tmp_path, monkeypatch):
    import sys
    from dataclasses import asdict

    from tools import calibrate_roi

    profile = ROIProfile(
        monitor=2,
        centers=[[-328, -104], [0, -104], [328, -104]],
        icon_size=88,
        hud_centers=[[-540, 400], [-490, 400], [-540, 445], [-490, 445]],
        hud_size=32,
    )
    path = tmp_path / "roi.json"
    path.write_text(json.dumps(asdict(profile)), encoding="utf8")
    img = tmp_path / "blank.png"
    Image.new("RGB", (1280, 720)).save(img)
    monkeypatch.setattr(calibrate_roi, "enable_dpi_awareness", lambda: None)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "tool",
            "--image",
            str(img),
            "--output",
            str(path),
            "--centers",
            "421",
            "291",
            "640",
            "291",
            "859",
            "291",
            "--size",
            "58",
        ],
    )
    calibrate_roi.main()
    updated = ROIProfile.load(path)
    assert updated.monitor == 2 and updated.calibrated
    assert updated.equipped_regions(1280, 720) == profile.equipped_regions(1280, 720)


def test_combined_local_decision_budget_with_offers(pilot):
    pilot.settings.enable_auto_record = False
    pilot.receive_cards(OPTIONS)
    times = []
    for _ in range(250):
        start = time.perf_counter_ns()
        pilot.change_card(1048)
        found = pilot.svc.advisor.search("zghs", "Jinx")
        times.append((time.perf_counter_ns() - start) / 1e6)
        assert found[0]["name"] == "珠光护手"
        assert pilot.snapshot["state"]["offers"][0][0]["selected"]
        pilot.change_card(1048, True)
    times.sort()
    print(f"同时搜索、更新三卡推荐与出装 P95 {times[237]:.3f} ms，P99 {times[247]:.3f} ms")
    assert times[247] < 15


@pytest.mark.parametrize("key", ["1116", "1071", "1063"])
def test_resolved_titles_distinguish_similar_hud_icons_at_native_scale(db, hud, key):
    reader = EquippedReader(hud)
    options = [["1116"], ["1071"], ["1063"]]
    assert "1063" in hud.groups["1116"]
    for side in [18, 20, 22, 23, 24, 25, 26, 28, 30, 32, 34, 36, 39, 42, 46, 50]:
        reader.reset()
        arm(reader, options)
        img = native(db, key, side=side, noise=3)
        assert not reader.scan(img, [])
        assert reader.scan(img, []) == [key], (key, side)
        assert not reader.scan(img, [])
        reader.reset()
        arm(reader, options)
        pad = round(side * 0.15)
        slot = native(db, key, side, side + 2 * pad, side + 2 * pad, pad, pad, noise=3)
        assert not reader.read_slots([slot], [])
        assert reader.read_slots([slot], []) == [key], (key, side)


def test_true_ties_and_held_icons_still_need_review(db, hud):
    reader = EquippedReader(hud)
    assert np.array_equal(reader.sources["1022"], reader.sources["1214"])
    for options, key, owned in [
        ([["1022"], ["1214"], ["1071"]], "1022", []),
        ([["1022"], ["1048"], ["1071"]], "1214", ["1214"]),
        ([["1006"], ["1048"], ["1071"]], "1007", ["1007"]),
        ([["1063"], ["1048"], ["1071"]], "1116", ["1116"]),
        ([["1116"], ["1063"], ["1071"]], "1116", ["1116"]),
        ([["1116", "1063"], ["1071"], ["1048"]], "1116", []),
        ([["1116"], ["1063"], []], "1063", []),
    ]:
        reader.reset()
        arm(reader, options)
        img = native(db, key)
        slot = native(db, key, 32, 42, 42, 5, 5)
        for _ in range(3):
            assert not reader.scan(img, owned)
        for _ in range(3):
            assert not reader.read_slots([slot], owned)


def test_same_hud_pixels_after_reroll_cannot_reuse_stale_identity(db, hud):
    reader = EquippedReader(hud)
    slot = native(db, "1116", 32, 42, 42, 5, 5)
    arm(reader, [["1116"], ["1071"], ["1063"]])
    assert not reader.read_slots([slot], [])
    assert reader.cached
    reader.observe([["1116", "1063"], ["1071"], ["1058"]], 105)
    assert not reader.cached
    reader.observe([], 106)
    reader.observe([], 107)
    for _ in range(3):
        assert not reader.read_slots([slot], [])
