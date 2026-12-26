"""Authorize only the game or our own desktop panel over a visible game."""

from __future__ import annotations

import ctypes
import os
import sys
from ctypes import wintypes as wt
from dataclasses import dataclass
from functools import cache
from typing import NamedTuple

import psutil

from .card_layout import offer_band


class Rect(NamedTuple):
    left: int
    top: int
    right: int
    bottom: int

    @classmethod
    def of(cls, region):
        x, y = region["left"], region["top"]
        return cls(x, y, x + region["width"], y + region["height"])

    def overlap(self, other: Rect) -> Rect | None:
        left, top = max(self.left, other.left), max(self.top, other.top)
        right, bottom = min(self.right, other.right), min(self.bottom, other.bottom)
        return Rect(left, top, right, bottom) if left < right and top < bottom else None

    def contains(self, x, y):
        return self.left <= x < self.right and self.top <= y < self.bottom


@dataclass(frozen=True, slots=True)
class View:
    status: str
    game: int = 0
    panel: Rect | None = None
    game_bounds: Rect | None = None

    @property
    def active(self):
        return self.status in ("active", "panel")

    def inside_game(self, region):
        if self.game_bounds is None:
            return True
        box = Rect.of(region)
        return self.game_bounds.overlap(box) == box

    def cover(self, region):
        if self.panel:
            box = Rect.of(region)
            if part := self.panel.overlap(box):
                return Rect(
                    part.left - box.left,
                    part.top - box.top,
                    part.right - box.left,
                    part.bottom - box.top,
                )
        return None

    def mask(self, pixels, region):
        """Keep WebView text, icons and controls out of all recognition stages."""
        if area := self.cover(region):
            if not pixels.flags.writeable:
                pixels = pixels.copy()
            pixels[area.top : area.bottom, area.left : area.right] = 18
        return pixels


class _Desktop:
    """Use pointer-sized handles and physical coordinates, including negative origins."""

    def __init__(self):
        # Keep the function prototypes private, separate from MSS's user32 instance.
        user = ctypes.WinDLL("user32", use_last_error=True)

        def bind(name, result, *args):
            function = getattr(user, name)
            function.restype, function.argtypes = result, args
            return function

        self.foreground = bind("GetForegroundWindow", wt.HWND)
        self._cursor = bind("GetCursorPos", wt.BOOL, ctypes.POINTER(wt.POINT))
        self._style = bind("GetWindowLongW", wt.LONG, wt.HWND, ctypes.c_int)
        self._point = bind("WindowFromPoint", wt.HWND, wt.POINT)
        self._ancestor = bind("GetAncestor", wt.HWND, wt.HWND, wt.UINT)
        self._visible = bind("IsWindowVisible", wt.BOOL, wt.HWND)
        self._minimized = bind("IsIconic", wt.BOOL, wt.HWND)
        self._rect = bind("GetWindowRect", wt.BOOL, wt.HWND, ctypes.POINTER(wt.RECT))
        self._pid = bind("GetWindowThreadProcessId", wt.DWORD, wt.HWND, ctypes.POINTER(wt.DWORD))
        raw = os.getenv("ARAM_MAYHEM_PANEL_HWND", "")
        self.panel = int(raw) if raw.isdecimal() and len(raw) <= 20 else 0
        self.parent = os.getppid() if self.panel else 0

    def pid(self, window):
        pid = wt.DWORD()
        self._pid(window, ctypes.byref(pid))
        return pid.value

    def at(self, x, y):
        window = self._point(wt.POINT(x, y))
        return self._ancestor(window, 2) if window else None  # GA_ROOT

    def cursor(self):
        pt = wt.POINT()
        return (pt.x, pt.y) if self._cursor(ctypes.byref(pt)) else None

    def pinned_pass_through(self):
        # WindowFromPoint deliberately sees through the pinned mini panel.
        # Still mask its pixels in screenshots. WS_EX_TOPMOST | LAYERED | TRANSPARENT.
        return self._style(self.panel, -20) & 0x80028 == 0x80028

    def bounds(self, window):
        rect = wt.RECT()
        if self._visible(window) and not self._minimized(window) and self._rect(window, rect):
            return Rect(rect.left, rect.top, rect.right, rect.bottom)
        return None


@cache
def _desktop():
    return _Desktop()


def game_cursor(view: View):
    """A point in the foreground game's own window. Never inspect buttons or install hooks."""
    if view.status != "active" or not view.game or sys.platform != "win32":
        return None
    try:
        desktop = _desktop()
        if desktop.foreground() != view.game:
            return None
        point = desktop.cursor()
        if not point or (view.panel and view.panel.contains(*point)):
            return None
        if desktop.at(*point) == view.game and desktop.foreground() == view.game:
            return point
    except (AttributeError, OSError, ValueError):
        pass
    return None


def _behind_panel(desktop, monitor, panel, game=None):
    """Verify the uncovered icon and title positions belong to one live window."""
    h = monitor["height"]
    cx = monitor["left"] + monitor["width"] / 2
    window = game
    visible = 0
    for offset in (-0.34, 0, 0.34):
        x = round(cx + offset * h)
        column = True
        for level in (0.285, 0.412):
            y = monitor["top"] + round(level * h)
            if panel.contains(x, y):
                column = False
                continue
            if game:
                # A verified foreground game only needs the occlusion check.
                continue
            root = desktop.at(x, y)
            if not root or root == desktop.panel or (window and root != window):
                return View("paused")
            window = root
        visible += column
    if visible < 2:
        return View("covered")
    return View("active" if game else "panel", window, panel)


def _inspect(desktop, monitor):
    front = desktop.foreground()
    if not front:
        return View("paused")
    band = Rect.of(offer_band(monitor))
    panel = None
    # No trust in captions, exe filenames of other overlays or arbitrary browser tabs.
    if desktop.panel and desktop.parent and desktop.pid(desktop.panel) == desktop.parent:
        panel = desktop.bounds(desktop.panel)
    if panel and front == desktop.panel:
        view = _behind_panel(desktop, monitor, panel)
        if not view.active:
            return view
    else:
        view = View("active", front)

    pid = desktop.pid(view.game)
    if not pid or psutil.Process(pid).name().casefold() != "league of legends.exe":
        return View("paused")
    game = desktop.bounds(view.game)
    if not game:
        return View("paused")
    if game.overlap(band) != band:
        return View("display")
    # Only mask a pinned panel if it is actually on top. A normal window
    # behind a foreground game must not erase the unobstructed card row.
    if view.status == "active" and panel and (area := panel.overlap(Rect.of(monitor))):
        x, y = (area.left + area.right) // 2, (area.top + area.bottom) // 2
        if desktop.at(x, y) == desktop.panel or desktop.pinned_pass_through():
            view = _behind_panel(desktop, monitor, panel, game=front)
    # The card band may be inside a window even when the bottom strip is not.
    # Keep the restriction in the view so a resize also invalidates a capture.
    if view.active and game.overlap(Rect.of(monitor)) != Rect.of(monitor):
        return View(view.status, view.game, view.panel, game)
    return view


def capture_view(monitor) -> View:
    if sys.platform != "win32":
        return View("paused")
    try:
        return _inspect(_desktop(), monitor)
    except (psutil.AccessDenied, PermissionError):
        return View("permission")
    except (AttributeError, OSError, psutil.Error, ValueError):
        return View("paused")
