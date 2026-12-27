"""Local-only card labels. No game, mouse input, live screen or HTTP server."""

import asyncio
import json
import threading
import time

import cv2
import numpy as np
import pytest

from backend.main import load_settings
from backend.models.schemas import PlaystyleChoice
from backend.runtime import Runtime, Services
from backend.vision_matcher.card_layout import Face, locate, offer_band
from backend.vision_matcher.card_watcher import CardWatcher
from backend.vision_matcher.icon_indexer import IconIndex
from backend.vision_matcher.roi_locator import ROIProfile
from backend.vision_matcher.score_overlay import (
    Anchor,
    CardRow,
    ScoreLayout,
    ScorePipe,
    locate_scores,
    score_line,
)
from backend.vision_matcher.template_matcher import TemplateMatcher
from backend.vision_matcher.window_guard import Rect, View
from tests.test_card_recognition import KEYS, crop, scene

DISPLAY = {"left": 0, "top": 0, "width": 1920, "height": 1080}
GAME = View("active", 88001)


@pytest.mark.parametrize("count", [3, 4])
@pytest.mark.parametrize(
    "w,h,scale,dx,dy",
    [
        (1280, 720, 0.79, -18, 6),
        (1366, 768, 0.90, 14, 10),
        (1920, 1080, 1, 0, 0),
        (2560, 1440, 1.055, 61, -40),
        (3440, 1440, 0.79, 118, 98),
        (3840, 2160, 1, 0, 0),
    ],
)
def test_scores_fit_lower_face_and_do_not_break_detection(db, count, w, h, scale, dx, dy):
    keys = KEYS[:count]
    monitor = {"width": w, "height": h, "left": -w, "top": -64}
    band = offer_band(monitor)
    ratio = scale * h / 1080
    matrix = cv2.getRotationMatrix2D((960, 540), 0, ratio)
    matrix[:, 2] += [w / 2 - 960 + dx, h / 2 - 540 + dy]
    pixels = crop(cv2.warpAffine(scene(db, keys), matrix, (w, h)))
    faces = [f.measure_rails(pixels) for f in locate(pixels, h)]
    assert len(faces) == count
    assert all(f.rails for f in faces)
    row = locate_scores(GAME, monitor, band, faces, [], [[key] for key in keys], 10.0)
    assert len({(a.top, a.height) for a in row.slots}) == 1
    for i, (box, key) in enumerate(zip(row.slots, keys, strict=True)):
        assert box.key == key
        # Derive reference bounds from the test scene, not detected coordinates.
        mid = -w / 2 + dx + (i - (count - 1) / 2) * 368 * ratio
        top = -64 + h / 2 + dy - 324 * ratio
        assert abs(box.left + box.width / 2 - mid) < 5
        for gap in (box.left - (mid - 138 * ratio), mid + 138 * ratio - box.left - box.width):
            assert -1 <= gap <= 2 + 0.004 * 480 * ratio
        assert top + 0.79 * 480 * ratio < box.top
        assert box.top + box.height < top + 0.97 * 480 * ratio
        x, y = box.left - band["left"], box.top - band["top"]
        end = (x + box.width - 1, y + box.height - 1)
        cv2.rectangle(pixels, (x, y), end, (211, 248, 106), -1)
        cv2.rectangle(pixels, (x + 2, y + 2), (end[0] - 2, end[1] - 2), (56, 59, 13), -1)
        cv2.putText(
            pixels,
            "85     53.2%",
            (x + 3, y + box.height * 3 // 4),
            cv2.FONT_HERSHEY_SIMPLEX,
            box.height / 50,
            (240, 250, 250),
            2,
        )
    again = locate(pixels, h, labels=row.footprints(band))
    assert len(again) == count
    assert all(abs(a.x - b.x) < 4 for a, b in zip(again, faces, strict=True))


@pytest.mark.parametrize("count", [3, 4])
def test_lower_rails_correct_pitch_error_and_ignore_glare(count):
    monitor = dict(DISPLAY, width=2560, height=1440)
    band = offer_band(monitor)
    pixels = np.full((band["height"], band["width"], 4), 18, np.uint8)
    faces, centers = [], []
    for i in range(count):
        center = int(1280 + (i - (count - 1) / 2) * 490)
        centers.append(center)
        x = center - band["left"]
        y = 288 - band["top"]
        # Narrow lower rails, wide middle, a hover glow and a stray glint.
        pixels[y : y + 640, x - 214 : x + 214] = 155
        pixels[y : y + 640, x - 172 : x + 173] = 39 + i * 8
        pixels[y + 180 : y + 450, x - 183 : x + 184] = 18
        pixels[y + 495 : y + 498, x - 210 : x + 210] = 255
        faces.append(Face(x + 12 - 8 * i, y + 9, 630).measure_rails(pixels))
    row = locate_scores(GAME, monitor, band, faces, [], [[key] for key in KEYS[:count]], 1)
    for box, center in zip(row.slots, centers, strict=True):
        assert box.left == center - 170
        assert box.left + box.width == center + 171
        assert box.top + box.height <= 886


@pytest.mark.parametrize("ratio", [0.5, 0.75, 1, 1.5])
def test_bright_lower_trim_and_panel_corner_keep_a_common_baseline(ratio):
    monitor = dict(DISPLAY, width=round(2560 * ratio), height=round(1440 * ratio))
    band = offer_band(monitor)
    # The bloom has cut 40 px off the measured face and the panel hides one rail.
    faces = []
    for i, x in enumerate((790, 1280, 1770)):
        cx = x * ratio - band["left"]
        rails = (round(cx - 172 * ratio), round(cx + 173 * ratio)) if i else None
        faces.append(Face(cx, 288 * ratio - band["top"], 600 * ratio, rails=rails))
    panel = View("panel", 11, Rect(0, 0, round(693 * ratio), round(834 * ratio)))
    row = locate_scores(panel, monitor, band, faces, [], [["a"], ["b"], ["c"]], 1)
    assert all(row.slots) and len({(a.top, a.height) for a in row.slots}) == 1
    first = row.slots[0]
    assert panel.panel.bottom < first.top < first.top + first.height <= 892 * ratio + 1
    assert abs(first.left + first.width / 2 - 790 * ratio) <= 1


def test_score_exclusion_is_single_frame_and_never_edits_the_capture(db):
    band = offer_band(DISPLAY)
    pixels = crop(scene(db))
    watcher = CardWatcher(TemplateMatcher(IconIndex.load(db)))
    for _ in range(2):
        watcher.process_band(pixels, 1080)
    assert len(watcher.visible_row) == 4 and all(f.rails for f in watcher.visible_row)
    row = locate_scores(GAME, DISPLAY, band, watcher.visible_row, [], [[key] for key in KEYS], 1)
    watcher.labels = row.footprints(band)
    for x, y, w, h in watcher.labels:
        pixels[y : y + h, x : x + w] = 245
    before = pixels.copy()
    hits = watcher.process_band(pixels, 1080)
    assert [hit.id for hit in hits] == list(KEYS)
    assert not watcher.labels and np.array_equal(before, pixels)
    watcher.labels = row.footprints(band)
    watcher.reset(keep_layout=True)
    assert not watcher.labels


@pytest.mark.parametrize("count", [3, 4])
def test_glowing_card_edges_do_not_resize_the_drawn_scores(db, count):
    band = offer_band(DISPLAY)
    base = scene(db, KEYS[:count])
    watcher = CardWatcher(TemplateMatcher(IconIndex.load(db)))
    watcher.process_band(crop(base), 1080)
    first = None
    for t, glow in enumerate((0, 3, 6, 9, 12, 14, 9, 6, 3, 0)):
        frame = base.copy()
        for i in range(count):
            x = round(960 + (i - (count - 1) / 2) * 368)
            frame[555:615, x - 138 : x - 138 + glow] = 152
            frame[555:615, x + 138 - glow : x + 138] = 152
            frame[696 - glow : 696, x - 138 : x + 138] = 144
        pixels = crop(frame)
        for x, y, w, h in watcher.labels:
            pixels[y : y + h, x : x + w] = 174
        hits = watcher.process_band(pixels, 1080)
        groups = [list(hit.candidates) if hit else [] for hit in hits]
        row = watcher.score_row(GAME, DISPLAY, band, [], groups, t / 3)
        assert row.captured == t / 3 and sum(map(bool, row.slots)) >= 2
        if first is None:
            first = row
        assert row.slots == first.slots
        assert watcher.labels == first.footprints(band)
    watcher.reset(keep_layout=True)
    assert not watcher.labels and not watcher.score_layout.spans


def _score_faces(count=3, *, inset=0, dx=0, dy=0):
    band = offer_band(DISPLAY)
    faces = []
    for i in range(count):
        x = round(960 + (i - (count - 1) / 2) * 368) - band["left"] + dx
        edges = (x - 134 + inset, x + 134 - inset)
        faces.append(Face(x, 216 - band["top"] + dy, 480, rails=edges))
    return faces


def test_aligned_scores_refresh_rerolls_ambiguity_and_panel_occlusion():
    band = offer_band(DISPLAY)
    layout = ScoreLayout()

    def read(t, groups, view=GAME):
        faces = _score_faces(inset=0 if t == 1 else 8)
        return locate_scores(view, DISPLAY, band, faces, [], groups, t, layout=layout)

    groups = [["a"], ["b"], ["c"]]
    row = read(1, groups)
    blank = read(1.3, [[], ["x", "y"], ["c"]])
    assert blank.slots == (None, None, row.slots[2])
    groups[1] = ["new"]
    current = read(1.6, groups)
    assert current.slots[1] == row.slots[1]._replace(key="new")
    state = packet()
    assert " 1," not in score_line(current, state, 1.6)
    state["offers"][1] = [{"id": "new", "value": 91, "games": 45, "win_rate": 0.625}]
    assert ",91,625," in score_line(current, state, 1.6)
    assert score_line(current, state, 2.6) is None
    panel = View("panel", GAME.game, Rect(0, 0, 720, 820))
    covered = read(1.9, groups, panel)
    assert covered.slots == (None, *current.slots[1:])
    assert read(2.2, groups).slots == current.slots


def test_obstructed_four_card_row_tolerates_one_reconstructed_outer_center():
    band = offer_band(DISPLAY)
    layout = ScoreLayout()
    panel = View("panel", GAME.game, Rect(0, 0, 434, 680))
    groups = [[], ["b"], ["c"], ["d"]]
    rows = []
    for t, inset in enumerate((0, 4, 7, 0)):
        faces = _score_faces(4, inset=inset)
        faces[0] = Face(faces[0].x, faces[0].top, 480, hidden=True)
        if inset:
            faces[3] = Face(faces[3].x - 18, faces[3].top, 469)
        row = locate_scores(panel, DISPLAY, band, faces, [], groups, t / 3, layout=layout)
        assert not row.slots[0] and all(row.slots[1:])
        rows.append(row.slots)
    assert len(set(rows)) == 1


@pytest.mark.parametrize(
    "view,monitor,t,faces",
    [
        (GAME, DISPLAY, 1.3, _score_faces(4, inset=5)),
        (GAME, DISPLAY, 1.3, _score_faces(dx=23)),
        (GAME, DISPLAY, 1.3, _score_faces(dy=54)),
        (GAME, DISPLAY, 2.1, _score_faces(inset=6)),
        (GAME, DISPLAY, 0.8, _score_faces(inset=6)),
        (View("active", 88002), DISPLAY, 1.3, _score_faces(inset=6)),
        (
            View("active", GAME.game, game_bounds=Rect(5, 0, 1920, 1080)),
            DISPLAY,
            1.3,
            _score_faces(dx=5),
        ),
        (GAME, dict(DISPLAY, left=-6), 1.3, _score_faces(inset=6)),
        (GAME, dict(DISPLAY, width=1930), 1.3, _score_faces(inset=6)),
    ],
)
def test_score_layout_reanchors_after_context_changes(view, monitor, t, faces):
    layout = ScoreLayout()
    groups = [[key] for key in KEYS]
    first = locate_scores(
        GAME, DISPLAY, offer_band(DISPLAY), _score_faces(), [], groups[:3], 1, layout=layout
    )
    args = (view, monitor, offer_band(monitor), faces, [], groups[: len(faces)], t)
    expected = locate_scores(*args)
    assert expected and expected.slots != first.slots
    assert locate_scores(*args, layout=layout) == expected


def test_slot_identity_occlusion_and_calibrated_fallback():
    band = offer_band(DISPLAY)
    groups = [["a"], ["b"], ["c"]]
    xs = (592.5, 960, 1327.5)
    faces = [Face(x - band["left"], 216 - band["top"], 480) for x in xs]
    boxes = ROIProfile.standard().regions(1920, 1080)
    actual = locate_scores(GAME, DISPLAY, band, faces, [], groups, 1)
    manual = locate_scores(GAME, DISPLAY, band, [], boxes, groups, 1)
    for x, a, b in zip(xs, actual.slots, manual.slots, strict=True):
        assert abs(a.left + a.width / 2 - x) <= 1
        assert abs(a.left - b.left) <= 1 and abs(a.top - b.top) <= 1
    bad = [boxes[0], {**boxes[1], "left": boxes[1]["left"] + 88}, boxes[2]]
    assert locate_scores(GAME, DISPLAY, band, [], bad, groups, 1) is None
    assert locate_scores(View("paused"), DISPLAY, band, faces, [], groups, 1) is None
    assert locate_scores(GAME, DISPLAY, band, [], [], groups, 1) is None
    first = actual.slots[0]
    small = View("panel", 11, Rect(0, 0, first.left + 20, first.top + 4))
    adjusted = locate_scores(small, DISPLAY, band, faces, [], groups, 1)
    assert adjusted.slots[0].top >= small.panel.bottom
    assert len({(box.top, box.height) for box in adjusted.slots}) == 1
    assert [(a.left, a.width) for a in adjusted.slots] == [(a.left, a.width) for a in actual.slots]
    grazing = View("panel", 11, Rect(0, 0, first.left + 10, 820))
    assert locate_scores(grazing, DISPLAY, band, faces, [], groups, 1).slots[0] is None
    covered = View("panel", 11, Rect(0, 0, 720, 820))
    partial = locate_scores(covered, DISPLAY, band, faces, [], groups, 1)
    assert partial.slots[0] is None and partial.slots[1:] == actual.slots[1:]
    hidden = [Face(faces[0].x, faces[0].top, 480, True), *faces[1:]]
    assert locate_scores(GAME, DISPLAY, band, hidden, [], groups, 1).slots[0] is None
    assert locate_scores(GAME, DISPLAY, band, faces, [], [[], ["a", "b"], []], 1) is None


def fixture_row(keys, captured):
    return CardRow(
        88001,
        captured,
        tuple(Anchor(key, 100 + 310 * i, 604, 235, 51) for i, key in enumerate(keys)),
    )


def packet():
    return {
        "phase": "IN_GAME",
        "tier": "high",
        "vision": {"enabled": True, "show_card_scores": True, "status": "active"},
        "offers": [
            [{"id": "a", "value": 84, "best": True, "games": 20, "win_rate": 0.5625}],
            [{"id": "b", "value": 41, "games": 0, "win_rate": 0.57, "low_sample": True}],
            [
                {
                    "id": "c",
                    "value": 63,
                    "games": 9,
                    "tier": "all",
                    "low_sample": True,
                    "win_rate": 0.5,
                }
            ],
        ],
    }


def test_format_sample_markers_reroll_and_stale_review():
    row, state = fixture_row("abc", 12), packet()
    first = "88001 0,100,604,235,51,84,563,1"
    third = "2,720,604,235,51,63,500,6"
    assert score_line(row, state, 12) == first + " 1,410,604,235,51,41,-1,0 " + third
    assert score_line(row, state, 13) is None
    assert score_line(row, {**state, "phase": "POST_GAME"}, 12) is None
    assert score_line(row, {**state, "reviewing": True}, 12) is None
    assert score_line(row, {**state, "mock": True}, 12) is None
    assert score_line(row, {**state, "offers": [*state["offers"], []]}, 12) is None
    for opt in ({"status": "paused"}, {"show_card_scores": False}, {"enabled": False}):
        assert score_line(row, {**state, "vision": {**state["vision"], **opt}}, 12) is None
    state["offers"][1][0]["id"] = "rerolled"
    assert score_line(row, state, 12) == first + " " + third
    state["offers"][2].append({"id": "ambiguous"})
    assert score_line(row, state, 12) == first


async def test_runtime_reuses_live_board_and_never_broadcasts_coordinates(db, fixture_json):
    settings = load_settings()
    assert not settings.enable_icon_matcher and settings.show_card_scores
    settings.enable_icon_matcher = settings.enable_auto_record = True
    pilot = Runtime(settings, False, Services(db, settings))
    writes = []
    pilot.score_pipe = pipe = ScorePipe(writes.append)
    # Feed fixtures directly. Do not start any collector, desktop or screen reader.
    pilot.receive_live(fixture_json("mock_live_allgamedata.json"))
    pilot.receive_vision_status("active")
    pilot.receive_cards([[k] for k in KEYS])
    assert not writes
    piloted = fixture_row(KEYS, time.monotonic())
    pilot.receive_score_row(piloted)
    await pipe.task
    initial = writes[-1]
    assert initial.startswith("88001 0,") and len(initial.split()) == 5
    pilot.set_tier("all")
    cid = pilot.style_hero
    pilot.set_style(
        PlaystyleChoice(
            champion_id=int(cid),
            style=pilot.svc.engine.styles.choices[cid][1],
            ticket=pilot.style_ticket,
        )
    )
    await pipe.task
    assert writes[-1] != initial
    snap = pilot.snapshot["state"]
    assert "88001 0," not in json.dumps(snap) and "captured" not in snap["vision"]
    for i, (part, group) in enumerate(zip(writes[-1].split()[1:], snap["offers"], strict=True)):
        fields = list(map(int, part.split(",")))
        assert fields[0] == i and fields[5] == group[0]["value"]
        assert bool(fields[7] & 1) == bool(group[0]["best"])
    pilot.receive_cards([])
    assert pilot.snapshot["state"]["reviewing"] and pilot.snapshot["state"]["offers"]
    await pipe.task
    assert writes[-1] == "-"
    await pilot.close()


async def test_pipe_coalesces_delayed_frames_and_handles_loss():
    started, release = threading.Event(), threading.Event()
    sent = []

    def slow(line):
        sent.append(line)
        started.set()
        release.wait(2)

    pipe = ScorePipe(slow)
    row, state = fixture_row("abc", time.monotonic()), packet()
    pipe.observe(row, state)
    try:
        assert await asyncio.to_thread(started.wait, 1)
        for _ in range(15):
            pipe.observe(row, state)
        pipe.clear()
    finally:
        release.set()
    await pipe.close()
    assert len(sent) == 2 and sent[-1] == "-"

    def broken(_):
        raise BrokenPipeError

    pipe = ScorePipe(broken)
    pipe.observe(fixture_row("abc", time.monotonic()), state)
    await pipe.close()
    assert pipe.last is None
