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
from backend.vision_matcher.window_guard import Rect, View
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


def glowing_scene(db, keys, *, text=False, badges=False, omit=()):
    """A different depth of coloured light obscures the top of each dark face."""
    image = scene(db, keys, text=text, badges=badges, omit=omit)
    for i, depth in enumerate((36, 25, 72, 49)[: len(keys)]):
        x = round(960 + (i - (len(keys) - 1) / 2) * 368)
        glow = image[216 : 216 + depth, x - 138 : x + 138]
        np.maximum(glow, np.array([95, 90, 105], np.uint8), out=glow)
        if not text:
            image[435:454, x - 72 : x + 72] = 238
        if not badges:
            image[464:478, x - 15 : x + 15] = 158
    return image


@pytest.mark.parametrize("count", [3, 4])
@pytest.mark.parametrize("height", [720, 1080, 1440, 2160])
def test_glowing_faces_preserve_the_title_and_exclude_category_badges(db, count, height):
    image = glowing_scene(db, KEYS[:count])
    band = crop(cv2.resize(image, (round(height * 16 / 9), height)))
    row = locate(band, height)
    assert len(row) == count
    for face in row:
        assert abs(face.top / height - 0.125) < 0.01
        assert abs(face.height / height - 480 / 1080) < 0.01
        line = title_gray(face.crops(band)[1])
        assert np.count_nonzero(line.max(axis=1) > 200) >= round(height * 17 / 1080)
        assert line[0].max() < 60 and line[-1].max() < 60


def test_glow_recovery_requires_frame_evidence_and_preserves_shard_veto(db):
    image = glowing_scene(db, KEYS[:3], badges=True)
    band = crop(image)
    row = locate(band, 1080)
    assert len(row) == 3 and shard_row(band, row)
    image[175:216] = 31
    image[202:204] = 220  # a thin glint is not an intact upper frame
    assert not locate(crop(image), 1080)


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


@pytest.mark.parametrize("last,expected", [("缩小引擎", "1373"), ("缩小引拳", None)])
def test_small_print_gets_one_more_pass_without_guessing_an_unknown_title(db, last, expected):
    fake = FakeWindows(["未知"] * 4 + [last])
    reader = WindowsTitles(db, factory=lambda: fake)
    line = np.full((19, 135), 15, np.uint8)
    line[5:15, 46:88:3] = 180
    try:
        hit = reader.resolve(line, None)
        assert (hit.id if hit else None) == expected
        assert len(fake.shapes) == 5 and fake.shapes[-1] == (44, 313)
    finally:
        reader.close()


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


@pytest.mark.parametrize("count,side", [(3, 0), (3, 2), (4, 0), (4, 3)])
def test_side_panel_over_one_edge_keeps_row_and_shared_candidates(db, matcher, count, side):
    # Reproduce the proportions of a 2560x1440 borderless game with a panel
    # overlapping the outer 27% of the leftmost frame. No captured pixels.
    ids = ("2098", "1349", "2005", "1077")[:count]
    image = scene(db, ids)
    center = round(960 + (side - (count - 1) / 2) * 368)
    covered = slice(None, center - 73) if side == 0 else slice(center + 73, None)
    image[:626, covered] = 18
    frame = crop(image)
    faces = locate(frame, 1080)
    assert len(faces) == count
    assert abs(faces[side].x - (center - 107)) < 4
    reader = CardWatcher(matcher)
    assert not any(reader.process_band(frame, 1080))
    hits = reader.process_band(frame, 1080)
    assert all(hit and key in hit.candidates for key, hit in zip(ids, hits, strict=True))
    # A single bright line next to a dark rectangle is insufficient evidence.
    image[165:220, center - 164 : center + 164] = 16
    image[690:750, center - 164 : center + 164] = 16
    assert len(locate(crop(image), 1080)) < count


@pytest.mark.parametrize("count,side", [(3, 0), (3, 2), (4, 0), (4, 3)])
def test_panel_over_whole_card_leaves_only_that_position_blank(db, matcher, count, side):
    keys = KEYS[:count]
    center = round(960 + (side - (count - 1) / 2) * 368)
    overlay = Rect(0, 0, center + 166, 792) if not side else Rect(center - 166, 0, 1920, 792)
    view = View("panel", 12, overlay)
    box = offer_band({"width": 1920, "height": 1080, "left": 0, "top": 0})
    visible = crop(scene(db, keys))
    masked = view.mask(visible.copy(), box)
    reader = CardWatcher(matcher)
    assert not any(reader.process_band(visible, 1080))
    assert all(reader.process_band(visible, 1080))
    for _ in range(3):
        hits = reader.process_band(masked, 1080, cover=view.cover(box))
        assert len(hits) == count and hits[side] is None
        assert all(hit and keys[n] in hit.candidates for n, hit in enumerate(hits) if n != side)
    assert reader.process_band(visible, 1080)[side] is None
    assert all(reader.process_band(visible, 1080))
    blank = np.full_like(masked, 18)
    assert reader.process_band(blank, 1080, cover=view.cover(box)) is None


@pytest.mark.parametrize("right", [569, 584, 711, 831, 866, 899])
def test_sliding_panel_cannot_erase_the_other_two_visible_choices(db, matcher, right):
    box = offer_band({"width": 1920, "height": 1080, "left": 0, "top": 0})
    view = View("panel", 12, Rect(0, 0, right, 626))
    keys = ("2098", "1349", "2005")
    masked = view.mask(crop(scene(db, keys)), box)
    reader = CardWatcher(matcher)
    for _ in range(2):
        hits = reader.process_band(masked, 1080, cover=view.cover(box))
    assert hits and len(hits) == 3 and hits[0] is None
    assert keys[1] in hits[1].candidates and keys[2] in hits[2].candidates
    masked[:, : 1142 - box["left"]] = 18
    assert reader.process_band(masked, 1080, cover=view.cover(box)) is None


@pytest.mark.parametrize("count", [3, 4])
@pytest.mark.parametrize("width,height", [(536, 301), (693, 316), (867, 316)])
def test_readable_qhd_mini_panel_preserves_visible_glyphs(db, matcher, count, width, height):
    monitor = {"width": 2560, "height": 1440, "left": 0, "top": 0}
    box = offer_band(monitor)
    keys = KEYS[:count]
    frame = crop(cv2.resize(scene(db, keys), (2560, 1440), interpolation=cv2.INTER_AREA))
    view = View("active", 42, Rect(2560 - width, 0, 2560, height))
    masked = view.mask(frame.copy(), box)
    reader = CardWatcher(matcher)
    for _ in range(2):
        hits = reader.process_band(masked, 1440, cover=view.cover(box))
    assert hits and len(hits) == count
    assert all(hit and k in hit.candidates for k, hit in zip(keys, hits, strict=True))
    if count == 4 and width == 867:
        # The panel cuts across two top borders. The anchors alone are not enough.
        masked[:, 1720:] = 18
        assert not locate(masked, 1440, cover=view.cover(box))


def test_glowing_trim_keeps_the_title_crop_but_does_not_mask_a_reroll(db, matcher):
    fake = FakeWindows(["更万用的瞄准镜", "狙神飞星"])
    titles = WindowsTitles(db, factory=lambda: fake)
    watcher = CardWatcher(matcher, titles)
    base = scene(db, KEYS[:3])
    base[427:457, 895:1010] = 219

    def read(depth):
        frame = base.copy()
        for x in (592, 960, 1328):
            frame[696 - depth : 696, x - 138 : x + 138] = 188
        return [hit.id if hit else None for hit in watcher.process_band(crop(frame), 1080)]

    try:
        assert not any(read(0))
        for depth in (0, 5, 9, 13, 16, 12, 9):
            assert read(depth) == list(KEYS[:3])
        assert len(fake.shapes) == 1
        # The same icon is reused by a different augment. Change only the title.
        base[427:457, 1020:1051] = 219
        assert read(9) == ["1116", None, "1063"]
        assert read(9) == read(0) == ["1116", "2103", "1063"]
        assert len(fake.shapes) == 2
        # A different icon with no text must also invalidate its former score.
        base[:, 420:753] = scene(db, (KEYS[3], *KEYS[1:3]))[:, 420:753]
        assert read(5) == [None, "2103", "1063"]
        assert read(5) == ["1077", "2103", "1063"]
    finally:
        titles.close()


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


@pytest.fixture
def native_titles(db):
    if sys.platform != "win32":
        pytest.skip("需要 Windows 自带简体中文识别")
    pytest.importorskip("winrt.windows.media.ocr")
    try:
        probe = NativeReader()
    except NoChineseLanguage:
        pytest.skip("未安装简体中文文字识别")
    probe.close()
    titles = WindowsTitles(db)
    try:
        yield titles
    finally:
        titles.close()


def test_windows_resolves_glowing_row_with_a_missing_icon(db, matcher, native_titles):
    keys = ("3078", "1373", "3058")
    frame = glowing_scene(db, keys, text=True, omit=(2,))
    band = crop(cv2.resize(frame, (2560, 1440)))
    reader = CardWatcher(matcher, native_titles)
    assert not any(reader.process_band(band, 1440))
    hits = reader.process_band(band, 1440)
    assert [hit.candidates for hit in hits] == [(key,) for key in keys]
    assert hits[2].score == 1.0


def test_windows_reader_only_sees_title_strips_and_recovers_missing_art(db, matcher, native_titles):
    watcher = CardWatcher(matcher, native_titles)
    band = crop(scene(db, text=True, omit=(0, 3)))
    faces = locate(band, 1080)
    assert len(faces) == 4
    assert all(title_gray(f.crops(band)[1]).shape[0] <= 40 for f in faces)
    assert not any(watcher.process_band(band, 1080))
    hits = watcher.process_band(band, 1080)
    assert native_titles.status == "ready"
    assert [h.candidates for h in hits] == [(k,) for k in KEYS]
    assert {index for index, h in enumerate(hits) if h.score == 1.0} == {0, 1, 3}


def test_windows_resolves_ambiguous_prismatic_row_under_panel(db, matcher, native_titles):
    keys = ("2098", "1349", "2005")
    box = offer_band({"width": 1920, "height": 1080, "left": 0, "top": 0})
    view = View("panel", 12, Rect(15, 0, 520, 626))
    image = view.mask(crop(scene(db, keys, text=True)), box)
    watcher = CardWatcher(matcher, native_titles)
    assert not any(watcher.process_band(image, 1080, cover=view.cover(box)))
    hits = watcher.process_band(image, 1080, cover=view.cover(box))
    assert native_titles.status == "ready"
    assert [hit.candidates for hit in hits] == [(key,) for key in keys]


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
