"""Physical-pixel ROIs anchored to the display centre, scaled by height only."""

from __future__ import annotations

import contextlib
import ctypes
import json
import math
import sys
from dataclasses import dataclass, replace
from pathlib import Path

from backend import BASE_PICKS, MAX_PICKS
from backend.paths import CONFIG

PROFILE = CONFIG / "roi_profile.json"


def enable_dpi_awareness() -> None:
    if sys.platform == "win32":
        try:
            # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
            user = ctypes.windll.user32
            if not user.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
                user.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
        except (AttributeError, OSError):
            pass


@dataclass(frozen=True)
class ROIProfile:
    centers: list[list[float]]
    icon_size: float
    monitor: int = 1
    reference_height: int = 1080
    padding: float = 0.15
    calibrated: bool = False
    hud_centers: list[list[float]] | None = None
    hud_size: float | None = None

    def __post_init__(self):
        if (
            self.reference_height < 1
            or self.monitor < 1
            or len(self.centers) != 3
            or any(len(xy) != 2 for xy in self.centers)
            or self.padding != 0.15
            or not 8 <= self.icon_size <= self.reference_height / 2
        ):
            raise ValueError("请检查图标中心、显示器编号和尺寸")
        if self.hud_centers is not None and (
            len(self.hud_centers) not in (BASE_PICKS, MAX_PICKS)
            or any(len(xy) != 2 for xy in self.hud_centers)
            or self.hud_size is None
            or not 8 <= self.hud_size <= self.reference_height / 4
        ):
            raise ValueError("请检查四格或六格已选图标的位置与尺寸")

    @classmethod
    def load(cls, path: Path = PROFILE):
        profile = cls(**json.loads(path.read_bytes()))
        # Existing EXEs keep their own config across upgrades. Migrate only
        # the known stock preset, preserving custom coordinates and HUD slots.
        if (
            not profile.calibrated
            and profile.reference_height == 1080
            and profile.centers == [[-328, -104], [0, -104], [328, -104]]
            and profile.icon_size == 88
        ):
            return profile.reset_cards()
        return profile

    @classmethod
    def standard(cls):
        # 1080p reference. The live client draws the full texture (including
        # its transparent padding) above the middle of each card.
        return cls([[-367.5, -230], [0, -230], [367.5, -230]], 162)

    def reset_cards(self):
        default = self.standard()
        ratio = self.reference_height / default.reference_height
        return replace(
            self,
            centers=[[x * ratio, y * ratio] for x, y in default.centers],
            icon_size=default.icon_size * ratio,
            calibrated=False,
        )

    def with_calibration(self, width, height, points, *, hud=False):
        counts = (BASE_PICKS, MAX_PICKS) if hud else (3,)
        if len(points) - 1 not in counts or not all(
            0 <= x < width and 0 <= y < height for x, y in points
        ):
            raise ValueError("请在完整游戏截图上依次标记图标")
        marks = points[:-1]
        if not hud and not marks[0][0] < marks[1][0] < marks[2][0]:
            raise ValueError("请按从左到右的顺序标记三个选项")
        if (
            hud
            and len(marks) == MAX_PICKS
            and not (
                marks[0][0] < marks[1][0] < marks[2][0]
                and marks[3][0] < marks[4][0] < marks[5][0]
                and max(y for _, y in marks[:3]) < min(y for _, y in marks[3:])
            )
        ):
            raise ValueError("请先上排再下排，每排从左到右标记三个已选槽位")
        center = marks[0 if hud else 1]
        size = (points[-1][0] - center[0]) * 2
        if not 8 <= size <= height * (0.13 if hud else 0.34):
            raise ValueError("图标尺寸不合理，请点图标的右边缘")
        if any(math.dist(a, b) < size * 0.72 for i, a in enumerate(marks) for b in marks[i + 1 :]):
            raise ValueError("标记的图标过于接近，请重新校准")
        ratio = self.reference_height / height
        centers = [[(x - width / 2) * ratio, (y - height / 2) * ratio] for x, y in marks]
        if hud:
            result = replace(self, hud_centers=centers, hud_size=size * ratio)
            result.equipped_regions(width, height)
        else:
            result = replace(self, centers=centers, icon_size=size * ratio, calibrated=True)
            result.regions(width, height)
        return result

    @classmethod
    def calibrated_at(cls, width, height, points, icon_size, monitor=1):
        if len(points) != 3 or not all(0 <= x < width and 0 <= y < height for x, y in points):
            raise ValueError("必须按从左到右的顺序提供三个图标中心")
        centers = [[x - width / 2, y - height / 2] for x, y in points]
        return cls(centers, icon_size, monitor, height, calibrated=True)

    def regions(self, width: int, height: int, left=0, top=0) -> list[dict]:
        return self._regions(self.centers, self.icon_size, width, height, left, top)

    def equipped_regions(self, width: int, height: int, left=0, top=0) -> list[dict]:
        if self.hud_centers is None:
            return []
        marks, size = self.hud_centers, self.hud_size
        boxes = self._regions(marks, size, width, height, left, top)
        if len(marks) == BASE_PICKS:
            # Old profiles recorded only the three top sockets and bottom left.
            # Extend a regular grid in memory, never rewrite a custom 2x2 profile.
            (ax, ay), (bx, by), (cx, cy), (dx, dy) = marks
            if max(
                abs(ay - by), abs(ay - cy), abs(ax - dx), abs((bx - ax) - (cx - bx))
            ) <= size * 0.2 and all(
                0.8 * size <= step <= 1.6 * size for step in (bx - ax, cx - bx, dy - ay)
            ):
                extra = [[x + dx - ax, dy] for x in (bx, cx)]
                # Keep all original boxes if the projection falls off the display.
                with contextlib.suppress(ValueError):
                    boxes.extend(self._regions(extra, size, width, height, left, top))
        return boxes

    def _regions(self, centers, size, width, height, left, top) -> list[dict]:
        scale = height / self.reference_height
        icon = round(size * scale)
        side = icon + 2 * math.ceil(self.padding * icon)
        boxes = []
        for dx, dy in centers:
            x = round((width - side) / 2 + scale * dx)
            y = round((height - side) / 2 + scale * dy)
            if x < 0 or y < 0 or x + side > width or y + side > height:
                raise ValueError("图标区域超出屏幕，请重新校准")
            boxes.append({"left": x + left, "top": y + top, "width": side, "height": side})
        return boxes

    def extract(self, frame):
        h, w = frame.shape[:2]
        return [
            frame[r["top"] : r["top"] + r["height"], r["left"] : r["left"] + r["width"]]
            for r in self.regions(w, h)
        ]
