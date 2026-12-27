"""Local Windows.Media.Ocr. Card names and recap numbers use separate instances."""

from __future__ import annotations

import asyncio
import contextlib
import sys
import time
import unicodedata
from collections import defaultdict

import cv2
import numpy as np

from backend.vision_matcher.template_matcher import Hit

# Anvil offers have the exact same frame as augment offers.
ANVIL = "anvil"
TRUST_ICON = 0.86


def canonical(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKC", text).upper() if c.isalnum())


def _one_edit(left: str, right: str) -> bool:
    if len(left) == len(right):
        return sum(a != b for a, b in zip(left, right, strict=True)) == 1
    if len(left) > len(right):
        left, right = right, left
    return len(right) == len(left) + 1 and any(
        right[:i] + right[i + 1 :] == left for i in range(len(right))
    )


class TitleCatalog:
    """Only IDs in the local mode pool can ever reach recommendations."""

    def __init__(self, db):
        self.names = defaultdict(list)
        self.cards = db["augments"]
        for key, card in self.cards.items():
            if key not in db.get("excluded_augments", ()):
                self.names[canonical(card["name"])].append(key)

    def exact(self, text: str, icon: Hit | None, *, equipped: bool = False):
        title = canonical(text)
        # The equipped tooltip can prepend 已质变： to the actual reward.
        # Prefer a real full name and keep 质变：混沌 and 升级：… intact.
        if equipped and title not in self.names:
            title = title.removeprefix("已质变")
        if not title:
            return None
        if title.endswith("碎片") or title == "属性锻造器":
            return ANVIL
        ids = self.names.get(title, ())
        if len(ids) == 1 and len(title) >= 2:
            return ids[0]
        # Punctuation can be the only difference. A missing exclamation mark
        # in OCR is not proof it was absent on the screen.
        if ids and icon:
            common = set(ids).intersection(icon.candidates)
            if len(common) == 1:
                return common.pop()
        return None

    def supported_typo(self, text: str, icon: Hit | None):
        # Never guess a short name or apply fuzzy matching to the entire pool.
        title = canonical(text)
        if not icon or len(title) < 3 or title in self.names:
            return None
        similar = {
            key
            for key in icon.candidates
            if key in self.cards
            and len(expected := canonical(self.cards[key]["name"])) >= 4
            and _one_edit(title, expected)
        }
        return similar.pop() if len(similar) == 1 else None

    def resolved(self, key: str) -> Hit:
        return Hit(key, 1.0, (key,), self.cards[key]["rarity"])


def title_gray(strip: np.ndarray) -> np.ndarray:
    return strip if strip.ndim == 2 else cv2.cvtColor(strip, cv2.COLOR_BGR2GRAY)


def title_key(gray: np.ndarray) -> bytes:
    # Include the title in the change detector. Rerolls can have identical art.
    reduced = cv2.resize(gray, (96, 14), interpolation=cv2.INTER_AREA)
    return np.packbits(reduced > 112).tobytes()


def _variants(gray: np.ndarray):
    def resized(height):
        width = max(1, round(gray.shape[1] * height / gray.shape[0]))
        return cv2.resize(gray, (width, height), interpolation=cv2.INTER_CUBIC)

    # Change scale first, then separate bright strokes from glints and shadows.
    for height in (60, 84, 64):
        line = resized(height)
        if height == 64:
            yield cv2.threshold(line, 164, 255, cv2.THRESH_BINARY_INV)[1]
        else:
            yield 255 - line
    # The system reader can discard a two-character line with large margins.
    line = resized(45)
    x, y, w, h = cv2.boundingRect(cv2.inRange(line, 113, 255))
    if w and h:
        short = line[y : y + h, x : x + w]
        if w < 2.8 * h:
            short = cv2.resize(short, None, fx=1.4, fy=1.4, interpolation=cv2.INTER_CUBIC)
            short = cv2.erode(short, np.ones((2, 2), np.uint8))
        yield cv2.copyMakeBorder(255 - short, 12, 12, 22, 22, cv2.BORDER_CONSTANT, value=255)
    # At small UI scales a glyph can be only 10 pixels tall. Preserve faint
    # strokes on a final greyscale pass within the same per-title deadline.
    if gray.shape[0] <= 26:
        line = resized(44)
        blurred = cv2.GaussianBlur(line, (0, 0), sigmaX=1.5)
        yield 255 - cv2.addWeighted(line, 1.75, blurred, -0.75, 0)


class NoChineseLanguage(Exception):
    pass


class NativeReader:
    """One engine and one COM apartment, owned and released by the same thread."""

    def __init__(self, *, numbers=False):
        if sys.platform != "win32":
            raise OSError("需要 Windows")
        from winrt.runtime import MTA, init_apartment, uninit_apartment

        init_apartment(MTA)
        self.release = uninit_apartment
        self.engine = None
        try:
            from winrt.windows.globalization import Language
            from winrt.windows.media.ocr import OcrEngine

            tags = [lang.language_tag for lang in OcrEngine.available_recognizer_languages]
            if numbers:
                tags.sort(key=lambda tag: not tag.lower().startswith(("en-", "zh-hans", "zh-cn")))
            for tag in tags:
                if numbers or tag.lower().startswith(("zh-hans", "zh-cn", "zh-sg")):
                    self.engine = OcrEngine.try_create_from_language(Language(tag))
                    if self.engine is not None:
                        break
            if self.engine is None:
                raise NoChineseLanguage
        finally:
            if self.engine is None:
                self.release()

    async def read(self, line: np.ndarray) -> str:
        from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.storage.streams import Buffer

        h, w = line.shape
        data = Buffer(w * h)
        data.length = w * h
        memoryview(data)[:] = line.tobytes()
        bitmap = SoftwareBitmap.create_copy_from_buffer(data, BitmapPixelFormat.GRAY8, w, h)
        try:
            return (await self.engine.recognize_async(bitmap)).text
        finally:
            bitmap.close()

    def close(self):
        self.engine = None
        self.release()


class WindowsTitles:
    """Lazy, bounded fallback. Never run on the server's event loop."""

    def __init__(self, db, on_status=None, factory=NativeReader):
        self.catalog = TitleCatalog(db)
        self.factory = factory
        self.on_status = on_status
        self.status = "standby"
        self.reader = self.runner = None
        self.retry_at = 0.0

    def _status(self, value):
        if value != self.status:
            self.status = value
            if self.on_status:
                self.on_status(value)

    async def _resolve(self, gray, hit, *, equipped):
        guesses = set()
        async with asyncio.timeout(0.25):
            for variant in _variants(gray):
                text = await self.reader.read(variant)
                key = self.catalog.exact(text, hit, equipped=equipped)
                if key:
                    return ANVIL if key == ANVIL else self.catalog.resolved(key)
                if guess := self.catalog.supported_typo(text, hit):
                    guesses.add(guess)
        if len(guesses) == 1:
            return self.catalog.resolved(guesses.pop())
        if hit and hit.uncertain and len(hit.candidates) == 1:
            return None
        return hit

    def resolve(self, gray: np.ndarray, hit: Hit | None, *, equipped: bool = False):
        if hit and not hit.uncertain and len(hit.candidates) == 1 and hit.score >= TRUST_ICON:
            return hit
        if time.monotonic() < self.retry_at or not gray.size or gray.shape[0] < 8:
            return hit
        if np.count_nonzero(gray >= 115) < gray.size * 0.006:
            return hit
        try:
            if self.reader is None:
                self.reader = self.factory()
                self.runner = asyncio.Runner()
            result = self.runner.run(self._resolve(gray, hit, equipped=equipped))
            self._status("ready")
            return result
        except NoChineseLanguage:
            self.retry_at = time.monotonic() + 60
            self._status("missing")
        except Exception:  # noqa: BLE001 - a WinRT/COM failure never stops the icon worker
            self.close()
            self.retry_at = time.monotonic() + 15
            self._status("unavailable")
        return hit

    def close(self):
        for resource in (self.runner, self.reader):
            if resource:
                with contextlib.suppress(Exception):
                    resource.close()
        self.reader = self.runner = None
