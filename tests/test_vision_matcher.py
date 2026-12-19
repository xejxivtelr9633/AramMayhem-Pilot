from __future__ import annotations

import json
import random
import time
from functools import lru_cache

import cv2
import numpy as np
import pytest
from PIL import Image

from backend.assets import ASSETS, asset_name
from backend.vision_matcher.card_watcher import CardWatcher, dhash, fps
from backend.vision_matcher.icon_indexer import (
    GROUPS,
    IconIndex,
    asset_url,
    prepare_icon,
)
from backend.vision_matcher.roi_locator import ROIProfile
from backend.vision_matcher.template_matcher import Hit, TemplateMatcher, rarity_hint

RIM_BGR = {"Silver": (195, 177, 166), "Gold": (75, 178, 228), "Prismatic": (240, 139, 188)}
PROFILE = ROIProfile([[-80, 0], [0, 0], [80, 0]], icon_size=48, reference_height=128)


@pytest.fixture(scope="module")
def index(db):
    return IconIndex.load(db)


@lru_cache(maxsize=300)
def source_texture(path):
    # Render independently from the cached RGBA source, never the matcher's arrays.
    # imread's narrow filename API can reject Chinese directories on Windows.
    src = np.frombuffer((ASSETS / asset_name(path)).read_bytes(), dtype=np.uint8)
    return cv2.imdecode(src, cv2.IMREAD_UNCHANGED)


def read_icon(path):
    rgba = source_texture(path)
    x, y, w, h = cv2.boundingRect((rgba[:, :, 3] > 128).astype(np.uint8))
    return rgba[y : y + h, x : x + w]


def render_card(card, rng, *, rim=True, glare=True):
    raw = read_icon(card["icon"])
    target = round(48 * rng.uniform(0.95, 1.05))
    x = (64 - target) // 2 + rng.randint(-6, 6)
    y = (64 - target) // 2 + rng.randint(-6, 6)
    color = np.array(RIM_BGR[card["rarity"]], dtype=np.float32)
    canvas = np.full((64, 64, 3), [32, 21, 13], dtype=np.float32) + color * 0.035
    resized = cv2.resize(raw, (target, target), interpolation=cv2.INTER_AREA).astype(np.float32)
    alpha = resized[:, :, 3:] / 255
    block = canvas[y : y + target, x : x + target]
    block[:] = block * (1 - alpha) + resized[:, :, :3] * alpha
    if rim:
        cv2.rectangle(canvas, (0, 0), (63, 63), tuple(map(float, color)), 2)
    if glare:
        iy, ix = np.ogrid[:64, :64]
        stripe = np.abs(ix - iy + rng.randint(-24, 24)) <= rng.randint(1, 3)
        intensity = rng.uniform(0.10, 0.23)
        canvas[stripe] += (255 - canvas[stripe]) * intensity
    return canvas.clip(0, 255).astype(np.uint8)


def make_frames(index, db, seed, *, rim=True, n=30):
    rng = random.Random(seed)
    keys = [key for key, group in index.groups.items() if len(group) == 1]
    assert len(keys) >= 75
    rng.shuffle(keys)
    frames = []
    for nframe in range(n):
        frame = np.full((128, 256, 3), [27, 18, 11], np.uint8)
        ids = [keys[(nframe * 3 + nslot) % len(keys)] for nslot in range(3)]
        for dest, key in zip(PROFILE.extract(frame), ids, strict=True):
            dest[:] = render_card(db["augments"][key], rng, rim=rim)
        frames.append((frame, ids))
    return frames


def measure(frames, matcher):
    outputs, timings = [], []
    start_cpu = time.process_time_ns()
    for frame, ids in frames:
        start = time.perf_counter_ns()
        hits = matcher.match(PROFILE.extract(frame))
        timings.append((time.perf_counter_ns() - start) / 1e6)
        outputs.append((ids, hits))
    cpu_ms = (time.process_time_ns() - start_cpu) / 1e6 / len(frames)
    failures = [
        (aid, None if hit is None else (hit.id, round(hit.score, 3)))
        for ids, hits in outputs
        for aid, hit in zip(ids, hits, strict=True)
        if not hit or hit.id != aid
    ]
    accuracy = 1 - len(failures) / (3 * len(frames))
    print(
        f"三卡 {len(frames)} 帧 · 首选 {accuracy:.2%} · 平均 {np.mean(timings):.3f} ms"
        f" · P95 {np.percentile(timings, 95):.3f} ms · CPU 均值 {cpu_ms:.3f} ms"
        f" · 未命中 {failures[:10]}"
    )
    return accuracy, timings, cpu_ms


def test_synthetic_30_frames(index, db):
    frames = make_frames(index, db, 42)
    accuracy, times, cpu = measure(frames, TemplateMatcher(index))
    assert accuracy >= 0.98
    assert cpu < 15 and np.percentile(times, 95) < 15


def test_no_rim_fallback(index, db):
    frames = make_frames(index, db, 63, rim=False)
    accuracy, times, _ = measure(frames, TemplateMatcher(index))
    assert accuracy >= 0.98
    assert np.mean(times) < 15


def native_card(card, height, rng, rim):
    # Retain the transparent padding of the whole PNG as a second independent
    # rendering path. Source artwork occupies between half and all of the square.
    profile = ROIProfile([[-328, -104], [0, -104], [328, -104]], 88)
    side = profile.regions(2560, height)[0]["width"]
    canvas = np.full((side, side, 3), [32, 21, 13], np.float32)
    size = round(profile.icon_size * height / 1080 * rng.uniform(0.95, 1.05))
    raw = source_texture(card["icon"])
    image = cv2.resize(raw, (size, size), interpolation=cv2.INTER_LINEAR).astype(np.float32)
    x = (side - size) // 2 + rng.randint(-6, 6)
    y = (side - size) // 2 + rng.randint(-6, 6)
    alpha = image[:, :, 3:] / 255
    zone = canvas[y : y + size, x : x + size]
    zone[:] = zone * (1 - alpha) + image[:, :, :3] * alpha
    yy, xx = np.ogrid[:side, :side]
    stripe = np.abs(yy - xx + rng.randint(-size // 2, size // 2)) < max(1, int(size * 0.04))
    canvas[stripe] += (255 - canvas[stripe]) * rng.uniform(0.1, 0.23)
    if rim:
        color = RIM_BGR[card["rarity"]]
        cv2.rectangle(canvas, (0, 0), (side - 1, side - 1), color, max(2, round(side * 0.035)))
    return canvas.clip(0, 255).astype(np.uint8)


def test_native_png_margins_across_resolutions(index, db):
    assert len(index.originals) == len(index.templates)
    matcher = TemplateMatcher(index)
    rng = random.Random(12)
    keys = [key for key, group in index.groups.items() if len(group) == 1]
    for rim in (True, False):
        correct = total = 0
        for height in (720, 900, 1080, 1440, 2160):
            for key in keys:
                hit = matcher.match_slot(native_card(db["augments"][key], height, rng, rim))
                total += 1
                assert hit and key in hit.candidates, (height, key, hit)
                correct += int(hit.id == key)
        print(
            f"保留原图边距，{'有边框' if rim else '无边框'} · {correct}/{total} · 首选 {correct / total:.2%}"
        )
        assert correct / total >= 0.98


def test_10_negative_battle_and_noise_frames(index, db):
    rng = np.random.default_rng(77)
    watcher = CardWatcher(TemplateMatcher(index))
    positives = 0
    players = list(db["champions"].values())
    for n in range(10):
        if n < 5:
            frame = rng.integers(0, 256, (128, 256, 3), np.uint8)
        else:
            frame = rng.integers(25, 115, (128, 256, 3), np.uint8)
            frame = cv2.GaussianBlur(frame, (11, 11), 3)
            for slot in PROFILE.extract(frame):
                champ = players[int(rng.integers(0, len(players)))]
                src = np.frombuffer((ASSETS / asset_name(champ["icon"])).read_bytes(), np.uint8)
                art = cv2.imdecode(src, cv2.IMREAD_COLOR)
                slot[9:55, 9:55] = cv2.resize(art, (46, 46))
                cv2.rectangle(slot, (7, 5), (49, 8), (92, 226, 53), -1)
                cv2.circle(slot, (35, 31), 25, (248, 128, 66), 2)
                cv2.line(slot, (10, 24), (51, 48), (174, 193, 251), 3)
        for _ in range(2):
            detection = watcher.process(PROFILE.extract(frame))
        positives += int(any(detection))
    print(f"非卡面误报 {positives}/10")
    assert positives == 0


def test_every_card_returns_candidate_including_collisions(index, db):
    matcher = TemplateMatcher(index)
    rng = random.Random(816)
    assert len(index.templates) == len(db["augments"])
    for key, card in db["augments"].items():
        hit = matcher.match_slot(render_card(card, rng))
        assert hit and key in hit.candidates, key
    manifest = json.loads(GROUPS.read_bytes())
    assert manifest["threshold"] == 0.88
    assert manifest["pairs"] and all(p["similarity"] > 0.88 for p in manifest["pairs"])
    for row in manifest["pairs"]:
        left, right = row["ids"]
        assert right in index.groups[left]
        assert db["augments"][left]["rarity"] == db["augments"][right]["rarity"]


def test_pool_filter_url_and_alpha(db):
    card = db["augments"]["1048"]
    assert asset_url(card["icon"]).endswith(
        "/global/default/assets/ux/cherry/augments/icons/jeweledgauntlet_large.png"
    )
    own = IconIndex.build(
        db, lists=[{"modeName": "KIWI", "augmentList": ["x/" + card["internal"]]}]
    )
    assert [row.id for row in own.all] == ["1048"]
    pixels = np.full((50, 48, 4), (255, 255, 255, 0), np.uint8)
    pixels[3:43, 4:44] = [240, 180, 20, 255]
    pixels[17:31, 16:30] = [255, 255, 255, 0]
    gray, mask = prepare_icon(Image.fromarray(pixels))
    assert gray.shape == mask.shape == (48, 48)
    assert mask[0, 0] == 255 and mask[23, 23] == 0
    assert gray[23, 23] == cv2.cvtColor(np.uint8([[[13, 21, 32]]]), cv2.COLOR_RGB2GRAY)[0, 0]
    assert own.all[0].base.grad.any()
    assert {p.gray.shape[0] for p in own.all[0].scales[:2]} == {46, 50}


def test_roi_height_anchor_ultrawide_and_calibration():
    profile = ROIProfile.load()
    normal = profile.regions(1920, 1080)
    wide = profile.regions(2560, 1080)
    for a, b in zip(normal, wide, strict=True):
        assert b == {**a, "left": a["left"] + 320}
        assert a["width"] == a["height"] == 162 + 2 * 25
    double = profile.regions(3840, 2160)
    assert all(abs(2 * a["width"] - b["width"]) <= 2 for a, b in zip(normal, double, strict=True))
    calibrated = ROIProfile.calibrated_at(1920, 1080, [(630, 450), (960, 450), (1290, 450)], 90)
    assert calibrated.calibrated
    assert calibrated.regions(2560, 1080, -2560, 0)[1]["left"] == -1280 - 59
    with pytest.raises(ValueError):
        ROIProfile.calibrated_at(800, 600, [(1, 2)], 90)


def test_hsv_and_watch_debounce_skip_reroll(index, db, monkeypatch):
    matcher = TemplateMatcher(index)
    calls = []
    original = matcher.match_slot

    def count(image):
        calls.append(1)
        return original(image)

    monkeypatch.setattr(matcher, "match_slot", count)
    watcher = CardWatcher(matcher)
    frames = make_frames(index, db, 128, n=2)
    first, ids = frames[0]
    slots = PROFILE.extract(first)
    assert [rarity_hint(slot) for slot in slots] == [db["augments"][key]["rarity"] for key in ids]
    assert all(0 <= dhash(slot) < 2**64 for slot in slots)
    assert not any(watcher.process(slots))
    assert [h.id for h in watcher.process(slots)] == ids
    assert len(calls) == 3
    watcher.hashes[0] ^= 3  # exactly two differing bits, still a repeat
    watcher.process(slots)
    assert len(calls) == 3
    slots[1] = PROFILE.extract(frames[1][0])[1]
    hits = watcher.process(slots)
    assert hits[0] and hits[2] and hits[1] is None
    assert [h.id for h in watcher.process(slots)] == [ids[0], frames[1][1][1], ids[2]]
    assert len(calls) == 4
    watcher.reset()
    for _ in range(2):
        assert not any(watcher.process([slots[0]] * 3))
    assert all(fps(lv) == 3 for lv in (1, 3, 7, 11, 15))
    assert fps(5) == fps(9) == fps(18) == 1


def test_stock_roi_upgrade_preserves_manual_profile_and_hud(tmp_path):
    from dataclasses import asdict, replace

    old = ROIProfile(
        [[-328, -104], [0, -104], [328, -104]],
        88,
        monitor=2,
        hud_centers=[[-560, 400], [-508, 400], [-560, 450], [-508, 450]],
        hud_size=34,
    )
    path = tmp_path / "roi_profile.json"
    path.write_text(json.dumps(asdict(old)), encoding="utf8")
    new = ROIProfile.load(path)
    assert new == old.reset_cards()
    assert new.regions(2560, 1440) == ROIProfile.standard().regions(2560, 1440)
    assert old.equipped_regions(2560, 1440) == new.equipped_regions(2560, 1440)
    assert new.monitor == 2
    for custom in (replace(old, calibrated=True), replace(old, icon_size=100)):
        path.write_text(json.dumps(asdict(custom)), encoding="utf8")
        assert ROIProfile.load(path) == custom
    assert ROIProfile.load() == ROIProfile.standard()


def render_offer_layout(db, width, height, ids, *, reference=1440, tint=True):
    """Place native game textures independently of all matcher ROI definitions."""
    scale = height / reference
    image = np.full((height, width, 3), (20, 17, 3), np.uint8)
    size = round(216 * scale)
    for i, key in enumerate(ids):
        cx = width // 2 + round((i - 1) * 490 * scale)
        left, right = cx - round(188 * scale), cx + round(188 * scale)
        if tint:
            image[round(258 * scale) : round(278 * scale), left:right] = (220, 242, 250)
            image[round(278 * scale) : round(286 * scale), left:right] = (117, 140, 176)
        tex = cv2.resize(
            source_texture(db["augments"][key]["icon"]), (size, size), interpolation=cv2.INTER_AREA
        )
        x, y = cx - size // 2, round(414 * scale) - size // 2
        slot = image[y : y + size, x : x + size]
        alpha = tex[:, :, 3:] / 255
        slot[:] = np.rint(slot * (1 - alpha) + tex[:, :, :3] * alpha)
    return image


def test_native_offer_row_with_pale_gold_header_across_monitors(db, index):
    expected = ["1116", "1071", "1063"]
    matcher = TemplateMatcher(index)
    watcher = CardWatcher(matcher)
    sizes = [(1280, 720), (1366, 768), (1920, 1080), (2560, 1440), (3440, 1440), (3840, 2160)]
    for width, height in sizes:
        for reference in (1440, 1392):
            canvas = render_offer_layout(db, width, height, expected, reference=reference)
            tiles = ROIProfile.load().extract(canvas)
            assert all(rarity_hint(t) == "Gold" for t in tiles)
            watcher.reset()
            assert not any(watcher.process(tiles))
            hits = watcher.process(tiles)
            assert [hit.id if hit else None for hit in hits] == expected, (width, height, hits)
            assert hits[1].candidates[0] == "1071" and "2103" in hits[1].candidates
            assert "1170" not in hits[1].candidates
            assert all(h.score >= 0.8 for h in hits)
    for template in tiles:
        blank = np.full_like(template, (20, 17, 3))
        blank[:4] = (220, 242, 250)
        assert rarity_hint(blank) is None
        assert matcher.match_slot(blank) is None


def test_native_layout_indexes_full_pool_without_a_fixed_card_list(db, index):
    rng = random.Random(802)
    keys = [k for k, group in index.groups.items() if len(group) == 1]
    rng.shuffle(keys)
    matcher = TemplateMatcher(index)
    correct = included = 0
    for i in range(0, 90, 3):
        real = keys[i : i + 3]
        canvas = render_offer_layout(db, 1600, 900, real, tint=False)
        hits = matcher.match(ROIProfile.standard().extract(canvas))
        correct += sum(hit is not None and hit.id == k for k, hit in zip(real, hits, strict=True))
        included += sum(
            hit is not None and k in hit.candidates for k, hit in zip(real, hits, strict=True)
        )
    print(f"默认定位与完整图标，首选 {correct}/90，包含正确候选 {included}/90")
    assert correct / 90 >= 0.98
    assert included == 90


def test_identical_art_keeps_all_options_until_gold_header_is_available(db, index):
    matcher = TemplateMatcher(index)
    keys = ["2111", "1116", "1063"]
    profile = ROIProfile.standard()
    for tint in (False, True):
        tile = profile.extract(render_offer_layout(db, 1920, 1080, keys, tint=tint))[0]
        hit = matcher.match_slot(tile)
        assert hit is not None
        if tint:
            assert hit.id == "2111" and hit.candidates == ("2111",)
        else:
            assert {"2111", "3052", "1415"}.issubset(hit.candidates)


def test_consecutive_distinct_threshold(monkeypatch):
    def simulate(value):
        return Hit(str(value), 0.72 if value else 0.71, (str(value),), "Silver")

    class Fake:
        def match_slot(self, crop):
            return simulate(crop)

    monkeypatch.setattr(
        "backend.vision_matcher.card_watcher.dhash", lambda image: image * 0x11111111
    )
    watcher = CardWatcher(Fake())
    assert not any(watcher.process([1, 1, 0]))
    assert not any(watcher.process([1, 1, 0]))
    assert not any(watcher.process([1, 2, 0]))
    assert sum(bool(h) for h in watcher.process([1, 2, 0])) == 2


def test_screen_disabled_by_default_and_groups_are_manual(db):
    from backend.main import load_settings
    from backend.runtime import Runtime, Services

    settings = load_settings()
    assert not settings.enable_icon_matcher
    pilot = Runtime(settings, True, Services(db, settings))
    pilot.begin()
    groups = [["1048"], ["1022", "1007"], []]
    pilot.receive_cards(groups)
    assert pilot.snapshot["state"]["detected"] == groups
    assert pilot.selection.ids == [] and pilot.screen is None


async def test_worker_limits_legacy_fallback_to_calibrated_positions(db, index, monkeypatch):
    import asyncio

    import mss

    from backend.vision_matcher import card_watcher
    from backend.vision_matcher.card_layout import offer_band
    from backend.vision_matcher.window_guard import View

    frame, keys = make_frames(index, db, 909, n=1)[0]
    boxes = PROFILE.regions(256, 128)
    calls = []

    class SimulatedDisplay:
        def __init__(self):
            self.monitors = [
                None,
                {"left": 0, "top": 0, "width": 256, "height": 128, "is_primary": True},
            ]

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def grab(self, rect):
            if rect == offer_band(self.monitors[1]):
                return np.zeros((rect["height"], rect["width"], 4), np.uint8)
            assert rect in boxes
            calls.append(rect)
            img = PROFILE.extract(frame)[boxes.index(rect)]
            return cv2.cvtColor(img, cv2.COLOR_BGR2BGRA)

    monkeypatch.setattr(card_watcher, "enable_dpi_awareness", lambda: None)
    from dataclasses import replace

    monkeypatch.setattr(card_watcher, "capture_view", lambda monitor: View("active", 3))
    monkeypatch.setattr(card_watcher.ROIProfile, "load", lambda: replace(PROFILE, calibrated=True))
    monkeypatch.setattr(mss, "MSS", SimulatedDisplay)
    queue = asyncio.Queue()
    worker = card_watcher.ScreenWorker(db, queue.put_nowait)
    worker.level = 7
    worker.start()
    try:
        detected = await asyncio.wait_for(queue.get(), 3)
        assert detected == [[key] for key in keys]
        assert calls[:6] == boxes * 2
    finally:
        await worker.close()
    assert not worker.thread.is_alive()
