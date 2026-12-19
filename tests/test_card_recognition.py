"""Isolated three-stage recognition tests. No screen, game, settings or network."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from backend.vision_matcher.card_layout import locate, offer_band, shard_row
from backend.vision_matcher.card_watcher import CardWatcher
from backend.vision_matcher.icon_indexer import IconIndex
from backend.vision_matcher.template_matcher import Hit, TemplateMatcher
from backend.vision_matcher.windows_titles import (
    ANVIL,
    NativeReader,
    NoChineseLanguage,
    TitleCatalog,
    WindowsTitles,
    title_gray,
)
from tests.test_vision_matcher import source_texture

KEYS = ("1116", "1071", "1063", "1077")


def _label(name, size=20):
    font = Path(os.environ.get("WINDIR", "")) / "Fonts" / "msyhbd.ttc"
    if not font.is_file():
        pytest.skip("未安装微软雅黑")
    line = Image.new("L", (264, 36), 12)
    ImageDraw.Draw(line).text(
        (132, 18), name, font=ImageFont.truetype(str(font), size), anchor="mm", fill=243
    )
    return np.array(line)


def scene(db, keys=KEYS, *, text=False, badges=False, omit=()):
    """Construct bordered cards independently of the production detector."""
    frame = np.full((1080, 1920, 3), (23, 32, 28), np.uint8)
    for i, key in enumerate(keys):
        x = round(960 + (i - (len(keys) - 1) / 2) * 368)
        frame[193:720, x - 160 : x + 160] = (110, 143, 175)
        frame[193:208, x - 160 : x + 160] = (222, 241, 251)
        frame[216:696, x - 138 : x + 138] = (27, 16, 5)
        card = db["augments"][key]
        if i not in omit:
            tex = cv2.resize(source_texture(card["icon"]), (162, 162), interpolation=cv2.INTER_AREA)
            icon = frame[229:391, x - 81 : x + 81]
            alpha = tex[:, :, 3:] / 255
            icon[:] = np.rint(icon * (1 - alpha) + tex[:, :, :3] * alpha)
        if badges:
            frame[464:478, x - 34 : x + 34] = 158
        if text:
            frame[426:462, x - 132 : x + 132] = _label(card["name"])[:, :, None]
    return frame


def crop(frame):
    height, width = frame.shape[:2]
    box = offer_band({"height": height, "width": width, "left": 0, "top": 0})
    x, y = box["left"], box["top"]
    return frame[y : y + box["height"], x : x + box["width"]]


@pytest.fixture(scope="module")
def matcher(db):
    return TemplateMatcher(IconIndex.load(db))


@pytest.mark.parametrize("count", [3, 4])
@pytest.mark.parametrize(
    "w,h,scale,dx,dy",
    [
        (1920, 1080, 1, 0, 0),
        (1280, 720, 0.91, -44, 34),
        (3440, 1440, 0.79, 118, 98),
        (2560, 1440, 1.055, 61, -40),
        (1366, 768, 0.82, -60, 44),
    ],
)
def test_real_texture_positions_and_monitor_offsets(db, matcher, count, w, h, scale, dx, dy):
    src = scene(db, KEYS[:count])
    matrix = cv2.getRotationMatrix2D((960, 540), 0, scale * h / 1080)
    matrix[:, 2] += [w / 2 - 960 + dx, h / 2 - 540 + dy]
    frame = crop(cv2.warpAffine(src, matrix, (w, h)))
    reader = CardWatcher(matcher)
    faces = locate(frame, h)
    assert len(faces) == count
    assert not any(reader.process_band(frame, h))
    hits = reader.process_band(frame, h)
    for hit, key in zip(hits, KEYS[:count], strict=True):
        assert hit and key in hit.candidates
    rect = offer_band({"width": w, "height": h, "left": -w, "top": -77})
    assert -w <= rect["left"] < 0 and rect["left"] + rect["width"] <= 0
    assert rect["top"] >= -77 and rect["top"] + rect["height"] <= h - 77


def test_does_not_accept_anvils_or_arbitrary_screen_regions(db, matcher):
    def unexpected():
        raise AssertionError("不应在非海克斯界面初始化文字识别")

    reader = CardWatcher(matcher, WindowsTitles(db, factory=unexpected))
    frame = crop(scene(db, KEYS[:3], badges=True))
    assert shard_row(frame, locate(frame, 1080))
    assert reader.process_band(frame, 1080) == []
    assert reader.process_band(frame, 1080) == []
    random = np.random.default_rng(850)
    for _ in range(10):
        noise = random.integers(0, 255, frame.shape, np.uint8)
        assert reader.process_band(noise, 1080) is None
    not_enough = crop(scene(db, KEYS[:2]))
    assert not locate(not_enough, 1080)
    assert reader.titles.status == "standby"


def test_names_punctuation_and_untrusted_text(db):
    lookup = TitleCatalog(db)
    assert lookup.exact("更 万 用 的 瞄 准 镜", None) == "1071"
    assert lookup.exact("升 级 : 贪 欲 九 头 蛇", None) == "2140"
    assert lookup.exact("罪恶快感", None) is None
    assert lookup.exact("罪恶快感!", None) is None
    assert lookup.exact("罪恶快感!", Hit("3004", 0.8, ("3004",), "Gold")) == "3004"
    assert lookup.exact("攻击力碎片", None) == ANVIL
    assert lookup.exact("未知强化!", None) is None
    assert lookup.supported_typo("急速之迢求", None) is None
    assert lookup.supported_typo("急速之迢求", Hit("2100", 0.8, ("2100",), "Gold")) == "2100"
    assert lookup.supported_typo("急速之迢求", Hit("1071", 0.8, ("1071",), "Gold")) is None
    assert lookup.supported_typo("夜符", Hit("1326", 0.8, ("1326",), "Gold")) is None


class FakeWindows:
    def __init__(self, outputs):
        self.outputs = iter(outputs)
        self.shapes = []
        self.closed = False

    async def read(self, line):
        self.shapes.append(line.shape)
        return next(self.outputs)

    def close(self):
        self.closed = True


def test_only_low_confidence_and_collisions_reach_native_ocr(db):
    fake = FakeWindows(["更万用的瞄准镜", "闪现向前", "狂徒豪气", *(["未知"] * 4)])
    calls = []
    fallback = WindowsTitles(db, calls.append, factory=lambda: fake)
    line = np.full((32, 267), 150, np.uint8)
    strong = Hit("1116", 0.92, ("1116",), "Gold")
    unclear = Hit("1116", 0.76, ("1116",), "Gold")
    shared = Hit("2103", 0.95, ("2103", "1071"), "Gold")
    assert fallback.resolve(line, strong) is strong and not calls and not fake.shapes
    assert fallback.resolve(line, shared).candidates == ("1071",)
    assert fallback.resolve(line, unclear).id == "1116"
    assert fallback.resolve(line, None).id == "1063"
    assert fallback.resolve(line, shared) is shared
    assert calls == ["ready"] and [h for h, w in fake.shapes] == [60, 60, 60, 60, 84, 64, 69]
    fallback.close()
    assert fake.closed


@pytest.mark.parametrize("error", [NoChineseLanguage, OSError, ImportError])
def test_absent_language_or_winrt_does_not_break_icons(db, error):
    calls, states = [], []

    def unavailable():
        calls.append(1)
        raise error

    fallback = WindowsTitles(db, states.append, factory=unavailable)
    icon = Hit("1071", 0.94, ("1071", "2103"), "Gold")
    for _ in range(10):
        assert fallback.resolve(np.full((36, 270), 180, np.uint8), icon) == icon
    assert calls == [1]
    assert states == ["missing" if error is NoChineseLanguage else "unavailable"]
    fallback.close()


def test_timeout_degrades_without_filling_a_slot(db):
    class Slow(FakeWindows):
        async def read(self, line):
            await asyncio.sleep(10)

    slow = Slow([])
    fallback = WindowsTitles(db, factory=lambda: slow)
    assert fallback.resolve(np.full((36, 270), 180, np.uint8), None) is None
    assert fallback.status == "unavailable" and slow.closed
    fallback.close()


@pytest.mark.parametrize("count,obscured", [(3, 1), (3, 2), (4, 0), (4, 2), (4, 3)])
def test_broken_border_preserves_positions_without_inventing_a_card(db, count, obscured):
    image = scene(db, KEYS[:count])
    center = round(960 + (obscured - (count - 1) / 2) * 368)
    image[175:254, center - 163 : center + 163] = 31  # panel covers top edge
    faces = locate(crop(image), 1080)
    assert len(faces) == count
    assert abs(faces[obscured].x - (center - 107)) < 4
    image[150:730, center - 163 : center + 163] = 31
    assert len(locate(crop(image), 1080)) < count


def test_repeated_icons_with_new_titles_invalidate_only_the_rerolled_card(db, matcher):
    fake = FakeWindows(["更万用的瞄准镜", "狙神飞星"])
    ocr = WindowsTitles(db, factory=lambda: fake)
    watcher = CardWatcher(matcher, ocr)
    band = crop(scene(db, KEYS[:3]))
    row = locate(band, 1080)
    icons = [c.crops(band)[0] for c in row]
    titles = [np.zeros((40, 264), np.uint8) for _ in row]
    titles[1][8:32, 70:135] = 230
    assert not any(watcher.process(icons, titles))
    assert [h.id for h in watcher.process(icons, titles)] == ["1116", "1071", "1063"]
    for _ in range(9):
        watcher.process(icons, titles)
    assert len(fake.shapes) == 1
    titles[1][8:32, 154:205] = 240
    assert watcher.process(icons, titles)[1] is None
    assert [h.id for h in watcher.process(icons, titles)] == ["1116", "2103", "1063"]
    assert len(fake.shapes) == 2
    ocr.close()


@pytest.mark.skipif(sys.platform != "win32", reason="需要 Windows 自带简体中文识别")
def test_windows_reader_only_sees_title_strips_and_recovers_missing_art(db, matcher):
    pytest.importorskip("winrt.windows.media.ocr")
    try:
        probe = NativeReader()
    except NoChineseLanguage:
        pytest.skip("未安装简体中文文字识别")
    probe.close()
    titles = WindowsTitles(db)
    try:
        watcher = CardWatcher(matcher, titles)
        band = crop(scene(db, text=True, omit=(0, 3)))
        faces = locate(band, 1080)
        assert len(faces) == 4
        assert all(title_gray(f.crops(band)[1]).shape[0] <= 40 for f in faces)
        assert not any(watcher.process_band(band, 1080))
        hits = watcher.process_band(band, 1080)
        assert titles.status == "ready"
        assert [h.candidates for h in hits] == [(k,) for k in KEYS]
        assert {index for index, h in enumerate(hits) if h.score == 1.0} == {0, 1, 3}
    finally:
        titles.close()


def test_switching_card_counts_resets_confirmation_and_stale_fourth(db, matcher):
    reader = CardWatcher(matcher)
    for keys in (KEYS[:3], KEYS, KEYS[:3]):
        img = crop(scene(db, keys))
        assert not any(reader.process_band(img, 1080))
        assert [h.id for h in reader.process_band(img, 1080)] == list(keys)


def test_ignore_a_misleading_gold_border(db, matcher):
    keys = tuple(
        next(k for k, card in db["augments"].items() if card["name"] == n)
        for n in ("暗影疾奔", "死亡之环", "家园卫士")
    )
    rendered = crop(scene(db, keys))
    fake = FakeWindows([db["augments"][k]["name"] for k in keys])
    fallback = WindowsTitles(db, factory=lambda: fake)
    reader = CardWatcher(matcher, fallback)
    assert not any(reader.process_band(rendered, 1080))
    found = reader.process_band(rendered, 1080)
    try:
        assert [c.id for c in found] == list(keys)
        # The blank strips exercised icon-only fallback. Real title pixels
        # must allow independent confirmation of the border conflict.
        assert not fake.shapes
        faces = locate(rendered, 1080)
        for face in faces:
            x, y = round(face.x), round(face.top + 0.47 * face.height)
            rendered[y - 8 : y + 8, x - 60 : x + 60] = 225
        reader.process_band(rendered, 1080)
        confirmed = reader.process_band(rendered, 1080)
        assert len(fake.shapes) == 3 and [c.id for c in confirmed] == list(keys)
    finally:
        fallback.close()


def test_broken_title_reader_can_never_publish_free_text(db):
    fake = FakeWindows(["甲乙未知", "假名", "fake string", "不存在的强化"])
    titles = WindowsTitles(db, factory=lambda: fake)
    assert titles.resolve(np.full((36, 254), 190, np.uint8), None) is None
    assert titles.status == "ready"
    titles.close()


def test_anvil_name_veto_even_with_two_strong_visual_candidates(db, matcher):
    reader = CardWatcher(matcher, WindowsTitles(db, factory=lambda: FakeWindows(["护甲碎片"])))
    frame = crop(scene(db, KEYS[:3]))
    icons = [face.crops(frame)[0] for face in locate(frame, 1080)]
    lines = [np.full((36, 274), 210, np.uint8)] * 3
    try:
        assert not any(reader.process(icons, lines))
        assert not any(reader.process(icons, lines))
    finally:
        reader.titles.close()
