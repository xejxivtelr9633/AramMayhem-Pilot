"""Offline, synthetic foreground HUD. No system input, screen, game or service."""

import asyncio
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from backend.vision_matcher import card_watcher, hover_review
from backend.vision_matcher.card_watcher import ScreenWorker, _Frame
from backend.vision_matcher.equipped import EquippedReader, lower_hud
from backend.vision_matcher.hover_review import HoverReview, tooltip_title
from backend.vision_matcher.icon_indexer import IconIndex
from backend.vision_matcher.roi_locator import ROIProfile
from backend.vision_matcher.template_matcher import Hit
from backend.vision_matcher.window_guard import Rect, View
from backend.vision_matcher.windows_titles import TitleCatalog, WindowsTitles
from tests.test_equipped_grid import SHIELD, TAKEN, scene

FOUR = (*TAKEN, SHIELD, "1048")
WRONG = ("3078", "1205", "1195", "1058")
CENTERS = ((780, 1349), (834, 1349), (888, 1349), (780, 1405), (834, 1405), (888, 1405))


@pytest.fixture(scope="module")
def icons(db):
    return IconIndex.build(db, hud=True)


class Desktop:
    def __init__(self, db, height=1440, cards=FOUR):
        self.scale = height / 1440
        w = round(2560 * self.scale)
        self.monitor = {"left": -w, "top": -53, "width": w, "height": height}
        self.image = np.full((height, w, 3), 71, np.uint8)
        tray = cv2.resize(
            scene(db, cards), None, fx=self.scale, fy=self.scale, interpolation=cv2.INTER_AREA
        )
        self.image[-tray.shape[0] :, : tray.shape[1]] = tray
        self.calls = []
        self.view = View("active", 4)
        self.frame = _Frame(self, self.monitor, self.view)
        self.point = None

    def aim(self, pos):
        x, y = CENTERS[pos]
        self.point = (self.monitor["left"] + round(x * self.scale), -53 + round(y * self.scale))

    def grab(self, box):
        self.calls.append(box)
        assert Rect.of(self.monitor).overlap(Rect.of(box)) == Rect.of(box)
        x = box["left"] - self.monitor["left"]
        y = box["top"] - self.monitor["top"]
        return self.image[y : y + box["height"], x : x + box["width"]].copy()

    def install(self, monkeypatch):
        monkeypatch.setattr(card_watcher, "capture_view", lambda _: self.view)
        monkeypatch.setattr(hover_review, "game_cursor", lambda v: self.point)
        return self

    def tip(self):
        cv2.rectangle(self.image, (805, 900), (1700, 1300), (63, 102, 120), -1)
        cv2.rectangle(self.image, (808, 903), (1697, 1297), (14, 11, 8), -1)
        self.image[1006:1008, 822:1683] = 118
        self.image[928:980, 835:883] = 175
        self.image[921:951, 904:1064] = 231


def sample(probe, desktop, count, start=0, slots=WRONG, boxes=()):
    reads = [probe.poll(desktop.frame, boxes, slots, start + i / 10) for i in range(count)]
    return [r for r in reads if r is not None]


@pytest.mark.parametrize("height", [720, 900, 1080, 1440, 2160])
def test_single_visit_full_tray_switch_rearm_and_no_duplicates(height, db, icons, monkeypatch):
    desktop = Desktop(db, height).install(monkeypatch)
    probe = HoverReview(EquippedReader(icons), None)
    desktop.aim(2)
    assert not sample(probe, desktop, 2)
    assert sample(probe, desktop, 7, 0.21) == [(2, SHIELD, WRONG)]
    calls = len(desktop.calls)
    assert not sample(probe, desktop, 20, 2) and len(desktop.calls) == calls
    desktop.aim(3)
    assert sample(probe, desktop, 6, 5) == [(3, "1048", WRONG)]
    desktop.point = None
    assert not sample(probe, desktop, 1, 6)
    desktop.aim(3)
    assert sample(probe, desktop, 6, 7) == [(3, "1048", WRONG)]


@pytest.mark.parametrize("count", [0, 4, 6])
def test_bottom_middle_and_right_before_and_after_expansion(db, icons, monkeypatch, count):
    desktop = Desktop(db, cards=(*FOUR, "1195", "1058")).install(monkeypatch)
    boxes = []
    if count:
        profile = ROIProfile.standard().with_calibration(
            2560, 1440, [*CENTERS[:count], (804, 1349)], hud=True
        )
        boxes = profile.equipped_regions(2560, 1440, -2560, -53)
        assert len(boxes) == 6 and len(profile.hud_centers) == count
        assert len(profile.equipped_regions(1920, 1080)) == 6
    reader = EquippedReader(icons)
    probe = HoverReview(reader, None)
    desktop.aim(5)
    assert sample(probe, desktop, 6, boxes=boxes, slots=FOUR) == [(5, "1058", FOUR)]
    desktop.aim(4)
    full = (*FOUR, "1105", "1058")
    assert sample(probe, desktop, 6, 2, full, boxes) == [(4, "1195", full)]
    desktop.aim(5)
    assert not sample(probe, desktop, 6, 4, full, boxes)
    if boxes:
        crops = [desktop.grab(box) for box in boxes]
        reader.absent = 3
        for _ in range(3):
            picks = reader.read_slots(crops, FOUR)
        assert picks == ["1195", "1058"]
        assert reader.positions == {4: "1195", 5: "1058"}


def test_empty_sixth_socket_never_records_portrait(db, icons, monkeypatch):
    desktop = Desktop(db).install(monkeypatch)
    probe = HoverReview(EquippedReader(icons), None)
    desktop.aim(5)
    assert not sample(probe, desktop, 12, slots=FOUR)


def test_hover_uses_only_calibrated_socket_and_respects_mask(db, icons, monkeypatch):
    desktop = Desktop(db).install(monkeypatch)
    boxes = (
        ROIProfile.standard()
        .with_calibration(2560, 1440, [*CENTERS, (804, 1349)], hud=True)
        .equipped_regions(2560, 1440, -2560, -53)
    )
    desktop.aim(2)
    probe = HoverReview(EquippedReader(icons), None)
    assert sample(probe, desktop, 6, boxes=boxes) == [(2, SHIELD, WRONG)]
    assert desktop.calls == [boxes[2]] * 3
    desktop.calls.clear()
    probe.reset()
    desktop.view = desktop.frame.view = View("active", 4, Rect.of(boxes[2]))
    assert not sample(probe, desktop, 6, boxes=boxes)
    desktop.aim(3)
    desktop.view = desktop.frame.view = View("active", 4, game_bounds=Rect(-2560, -53, 0, 1200))
    assert not sample(probe, desktop, 6, 2, boxes=boxes)
    assert not desktop.calls


def test_focus_slot_change_and_one_frame_never_commit(db, icons, monkeypatch):
    desktop = Desktop(db).install(monkeypatch)
    probe = HoverReview(EquippedReader(icons), None)
    desktop.point = (-2, -50)
    assert not sample(probe, desktop, 5) and not desktop.calls
    desktop.aim(2)
    assert not sample(probe, desktop, 2, 1)
    desktop.aim(3)
    assert not sample(probe, desktop, 2, 1.2)
    desktop.point = None
    assert not sample(probe, desktop, 1, 1.4)
    desktop.aim(2)
    assert not sample(probe, desktop, 2, 1.5)
    assert not sample(probe, desktop, 8, 1.7, (None,) * 4)
    desktop.calls.clear()
    for status in ("paused", "panel", "waiting", "display"):
        desktop.frame.view = View(status)
        assert not sample(probe, desktop, 6, 3)
    assert desktop.calls == []


@pytest.mark.parametrize("key", ["1206", "1195", None])
def test_shared_art_needs_two_matching_local_tooltip_names(db, icons, monkeypatch, key):
    desktop = Desktop(db).install(monkeypatch)
    desktop.aim(1)
    desktop.tip()
    reads = []

    def resolve(strip, icon, *, equipped):
        reads.append(strip.shape)
        assert equipped and icon is None and strip.ndim == 2 and 30 <= strip.shape[0] <= 60
        return Hit(key, 1, (key,), "") if key else None

    probe = HoverReview(EquippedReader(icons), SimpleNamespace(resolve=resolve))
    assert not sample(probe, desktop, 4)
    assert len(reads) == 1
    hits = sample(probe, desktop, 16, 0.4)
    assert hits == ([(1, "1206", WRONG)] if key == "1206" else [])
    assert 2 <= len(reads) <= 4


@pytest.mark.parametrize(
    "position,title,expected",
    [
        (1, "已质变：点亮他们\uff01", "1051"),
        (1, "已 质 变 : 点 亮 他 们 !", "1051"),
        (1, "已质变点亮他们", "1051"),
        (2, "已质变：防护面纱", "1034"),
        (2, "已质变：吵闹鬼", "1347"),
        (1, "已质变：防护面纱", None),  # Real name, wrong icon for this socket.
        (2, "已质变：点亮他们!", None),
        (1, "已质变：点亮它们!", None),  # No approximate spelling on a shared icon.
        (1, "已质变：罪恶快感", None),  # Non-unique after punctuation removal.
        (1, "已质变：已质变：点亮他们!", None),
        (1, "已质变：", None),
        (1, "未知前缀：点亮他们!", None),
    ],
)
def test_transmuted_socket_requires_two_exact_matching_titles(
    position, title, expected, db, icons, monkeypatch
):
    class Reader:
        async def read(self, _line):
            return title

        def close(self):
            pass

    desktop = Desktop(db, cards=("3132", "1051", "1034", "1315")).install(monkeypatch)
    desktop.aim(position)
    desktop.tip()
    slots = ("3132", None, None, "1315")
    titles = WindowsTitles(db, factory=Reader)
    try:
        review = HoverReview(EquippedReader(icons), titles)
        assert not sample(review, desktop, 4, slots=slots)
        assert review.attempts == 1
        hits = sample(review, desktop, 16, start=0.4, slots=slots)
        assert hits == ([(position, expected, slots)] if expected else [])
        assert titles.status == "ready"
    finally:
        titles.close()


def test_transmutation_marker_is_only_for_equipped_titles(db):
    catalog = TitleCatalog(db)
    assert catalog.exact("已质变：点亮他们!", None) is None
    assert catalog.exact("已质变：质变：混沌", None, equipped=True) == "1243"
    assert catalog.exact("质变：混沌", None, equipped=True) == "1243"
    assert catalog.exact("升级：贪欲九头蛇", None, equipped=True) == "2140"
    assert catalog.exact("质变：点亮他们!", None, equipped=True) is None
    assert catalog.exact("已质变：王冠之重", None, equipped=True) == "3132"


def test_no_tooltip_read_when_not_needed_or_disabled(db, icons, monkeypatch):
    desktop = Desktop(db).install(monkeypatch)
    desktop.tip()
    assert tooltip_title(np.zeros((450, 900), np.uint8), 48) is None
    desktop.aim(1)
    reader = EquippedReader(icons)
    assert not sample(HoverReview(reader, None), desktop, 15)
    desktop.aim(2)
    titles = SimpleNamespace(resolve=lambda *args, **kwargs: pytest.fail("clear art needs no OCR"))
    assert sample(HoverReview(reader, titles), desktop, 6) == [(2, SHIELD, WRONG)]
    allowed = lower_hud(desktop.monitor, tray_only=True)
    assert all(box == allowed or box["width"] <= 64 for box in desktop.calls)
    reader.complete_hud = False
    desktop.calls.clear()
    assert not sample(HoverReview(reader, titles), desktop, 8)
    assert not desktop.calls


def test_software_pointer_occlusion_requires_exact_title_and_fresh_focus(db, icons, monkeypatch):
    desktop = Desktop(db).install(monkeypatch)
    desktop.aim(2)
    desktop.tip()
    x, y = CENTERS[2]
    cursor = np.array([(x, y), (x + 27, y + 19), (x + 14, y + 25), (x + 3, y + 33)])
    cv2.fillConvexPoly(desktop.image, cursor, (80, 146, 184))
    reader = EquippedReader(icons)
    assert not sample(HoverReview(reader, None), desktop, 18)
    title = Hit(SHIELD, 1, (SHIELD,), "")
    results = []

    def resolve(strip, icon, *, equipped):
        results.append(strip.shape)
        return title

    probe = HoverReview(reader, SimpleNamespace(resolve=resolve))
    assert sample(probe, desktop, 15) == [(2, SHIELD, WRONG)]
    assert len(results) == 2
    probe.reset()
    assert not sample(probe, desktop, 4)
    desktop.view = View("paused")
    with pytest.raises(card_watcher._ViewChanged):
        probe.poll(desktop.frame, [], WRONG, 0.5)


def test_unreliable_or_stale_tooltip_cannot_change_record(db, icons, monkeypatch):
    desktop = Desktop(db).install(monkeypatch)
    desktop.aim(1)
    desktop.tip()
    guessed = iter(("1206", "1205", "1206", "1205"))

    def resolve(strip, icon, *, equipped):
        key = next(guessed)
        return Hit(key, 1, (key,), "")

    probe = HoverReview(EquippedReader(icons), SimpleNamespace(resolve=resolve))
    assert not sample(probe, desktop, 20)
    probe.reset()
    desktop.image[1006:1008, 822:1683] = 12
    assert not sample(probe, desktop, 20)


async def test_hover_worker_ignores_previous_match_and_driver_failure(db, icons, monkeypatch):
    desktop = Desktop(db).install(monkeypatch)
    desktop.aim(3)
    results = []
    worker = ScreenWorker(db, lambda _: None, lambda _: None, on_hover=results.append)
    worker.slots = WRONG
    worker.match, worker.level = 4, 15
    probe = HoverReview(EquippedReader(icons), None)
    await asyncio.to_thread(worker._review_between_frames, probe, desktop.frame, [], 4, 0.48)
    assert results == [(3, "1048", WRONG)]
    worker.deliver(results.append, (0, "1058", WRONG), 4)
    worker.match = 5
    await asyncio.sleep(0)
    assert len(results) == 1
    monkeypatch.setattr(probe, "poll", lambda *args: 1 / 0)
    worker._review_between_frames(probe, desktop.frame, [], 5, 0.01)
    assert not worker.stop.is_set()


@pytest.mark.parametrize("bonus", [False, True])
async def test_real_worker_loop_with_four_taken_and_synthetic_monitor(db, monkeypatch, bonus):
    import mss

    cards = (*FOUR, "1195", "1058") if bonus else FOUR
    desktop = Desktop(db, cards=cards).install(monkeypatch)
    if not bonus:
        desktop.aim(2)
    queue = asyncio.Queue()
    picks = []

    class Capture:
        monitors = (None, desktop.monitor)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def grab(self, box):
            return cv2.cvtColor(desktop.grab(box), cv2.COLOR_BGR2BGRA)

    monkeypatch.setattr(mss, "MSS", Capture)
    monkeypatch.setattr(card_watcher, "enable_dpi_awareness", lambda: None)
    monkeypatch.setattr(ROIProfile, "load", lambda: ROIProfile.standard())
    worker = ScreenWorker(
        db,
        picks.append,
        queue.put_nowait if bonus else picks.append,
        on_hover=queue.put_nowait,
        windows_ocr=False,
    )
    worker.match = 3
    worker.level = 15
    worker.slots = FOUR if bonus else WRONG
    worker.start()
    try:
        async with asyncio.timeout(6):
            if bonus:
                assert await queue.get() == {4: "1195", 5: "1058"}
                worker.slots = (*FOUR, "1195", "1105")
                desktop.aim(5)
                assert await queue.get() == (5, "1058", worker.slots)
            else:
                assert await queue.get() == (2, SHIELD, WRONG)
                desktop.aim(3)
                assert await queue.get() == (3, "1048", WRONG)
        assert not picks
    finally:
        await worker.close()
    assert not worker.thread.is_alive()
