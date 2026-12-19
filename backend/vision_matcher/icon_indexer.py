"""Generate CPU templates solely from the normalized KIWI augment list."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from backend.assets import ASSETS, asset_name, asset_url
from backend.data_sync import RARITIES, load_db, mayhem_pool
from backend.paths import DATA

SIZE = 48
BACKGROUND = (13, 21, 32)
INDEX = DATA / "cache" / "icon_templates.npz"
GROUPS = DATA / "cache" / "ambiguous_groups.json"


def gradient(gray: np.ndarray) -> np.ndarray:
    dx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    dy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    return cv2.convertScaleAbs(cv2.magnitude(dx, dy), alpha=0.25)


def prepare_icon(image: Image.Image, *, tight: bool = True) -> tuple[np.ndarray, np.ndarray]:
    rgba = image.convert("RGBA")
    mask = rgba.getchannel("A").point(lambda a: 255 if a > 128 else 0)
    bounds = mask.getbbox()
    if bounds is None:
        raise ValueError("图标全透明")
    source = rgba.crop(bounds) if tight else rgba
    cropped = source.resize((SIZE, SIZE), Image.Resampling.LANCZOS)
    mask = cropped.getchannel("A").point(lambda a: 255 if a > 128 else 0)
    background = Image.new("RGBA", cropped.size, (*BACKGROUND, 255))
    rgb = Image.alpha_composite(background, cropped).convert("RGB")
    gray = cv2.cvtColor(np.asarray(rgb), cv2.COLOR_RGB2GRAY)
    return gray, np.array(mask, dtype=np.uint8)


@dataclass(frozen=True)
class Pattern:
    gray: np.ndarray
    mask: np.ndarray
    grad: np.ndarray


@dataclass(frozen=True)
class Template:
    id: str
    rarity: str
    base: Pattern
    scales: tuple[Pattern, ...]
    small: np.ndarray


def make_template(
    aid: str, rarity: str, gray: np.ndarray, mask: np.ndarray, grad: np.ndarray | None = None
) -> Template:
    base = Pattern(gray, mask, gradient(gray) if grad is None else grad)
    variants = []
    # Outer scales are used for the required five-candidate refinement.
    # Inner scales handle a one-pixel difference from screen rounding.
    for scale in (0.95, 1.05, (SIZE - 1) / SIZE, (SIZE + 1) / SIZE):
        size = (round(SIZE * scale),) * 2
        resized = cv2.resize(gray, size, interpolation=cv2.INTER_LINEAR)
        alpha = cv2.resize(mask, size, interpolation=cv2.INTER_NEAREST)
        variants.append(Pattern(resized, alpha, gradient(resized)))
    return Template(
        aid, rarity, base, tuple(variants), cv2.resize(gray, (16, 16), interpolation=cv2.INTER_AREA)
    )


def similarities(templates: list[Template], threshold: float = 0.88) -> list[dict]:
    """Symmetric zero-mean NCC including the silhouette on the common dark field."""
    pairs = []
    for rarity in RARITIES:
        rows = [t for t in templates if t.rarity == rarity]
        if not rows:
            continue
        x = np.stack([t.base.gray.ravel() for t in rows]).astype(np.float32)
        x -= x.mean(axis=1, keepdims=True)
        x /= np.maximum(np.linalg.norm(x, axis=1, keepdims=True), 1e-6)
        matrix = cv2.gemm(x, x, 1, None, 0, flags=cv2.GEMM_2_T)
        for left, right in zip(*np.where(np.triu(matrix, k=1) > threshold), strict=True):
            pairs.append(
                {
                    "rarity": rarity,
                    "ids": [rows[left].id, rows[right].id],
                    "similarity": min(1.0, round(float(matrix[left, right]), 6)),
                }
            )
    return pairs


class IconIndex:
    def __init__(
        self,
        templates: list[Template],
        pairs: list[dict] | None = None,
        originals: list[Template] | None = None,
        *,
        complete_hud: bool = False,
    ):
        if not templates:
            raise ValueError("没有可用的图标模板")
        self.templates = templates
        self.complete_hud = complete_hud
        # Some card layouts draw the whole source texture, including transparent
        # margins. Keep that view alongside the canonical tight 48px templates.
        self.originals = originals or []
        self.pairs = similarities(templates) if pairs is None else pairs
        self.groups = {t.id: {t.id} for t in templates}
        for row in self.pairs:
            a, b = row["ids"]
            group = self.groups[a] | self.groups[b]
            for key in group:
                self.groups[key] = group
        unique = {}
        for t in templates:
            unique.setdefault((t.rarity, t.base.gray.tobytes(), t.base.mask.tobytes()), t)
        self.all = list(unique.values())
        for t in self.originals:
            unique.setdefault((t.rarity, t.base.gray.tobytes(), t.base.mask.tobytes()), t)
        self.views = list(unique.values())
        self.buckets = {key: [t for t in self.views if t.rarity == key] for key in RARITIES}

    @classmethod
    def build(
        cls, db: dict, folder: Path = ASSETS, lists: list[dict] | None = None, *, hud: bool = False
    ):
        if db["pool"] != "KIWI":
            raise ValueError("所选模式不是海克斯大乱斗")
        # data_sync has already joined augment-lists.json by modeName and augmentNameId.
        allowed = mayhem_pool(lists) if lists is not None else None
        templates, originals = [], []
        complete_hud = hud and allowed is None
        for key, row in db["augments"].items():
            if allowed is not None and row["internal"] not in allowed:
                continue
            if key in db["excluded_augments"] or row["rarity"] not in RARITIES:
                continue
            source = row.get("small_icon") if hud else None
            file = folder / asset_name(source or row["icon"])
            if hud and (not source or not file.is_file()):
                # A missing lookalike must not make another texture appear unique.
                complete_hud = False
                file = folder / asset_name(row["icon"])
            if not file.is_file():
                continue
            with Image.open(file) as image:
                gray, mask = prepare_icon(image)
                original = prepare_icon(image, tight=False)
            templates.append(make_template(key, row["rarity"], gray, mask))
            originals.append(make_template(key, row["rarity"], *original))
        return cls(templates, originals=originals, complete_hud=complete_hud)

    def save(self, db: dict, index: Path = INDEX, groups: Path = GROUPS):
        index.parent.mkdir(parents=True, exist_ok=True)
        groups.parent.mkdir(parents=True, exist_ok=True)
        records = self.templates + self.originals
        manifest = {"source": fingerprint(db), "threshold": 0.88, "pairs": self.pairs}
        with tempfile.NamedTemporaryFile(dir=index.parent, delete=False, suffix=".tmp") as f:
            np.savez_compressed(
                f,
                source=manifest["source"],
                count=len(self.templates),
                ids=[r.id for r in records],
                gray=[r.base.gray for r in records],
                mask=[r.base.mask for r in records],
                grad=[r.base.grad for r in records],
            )
        os.replace(f.name, index)
        with tempfile.NamedTemporaryFile(
            mode="w", dir=groups.parent, delete=False, suffix=".tmp", encoding="utf-8"
        ) as g:
            json.dump(manifest, g, ensure_ascii=False, indent=2)
        os.replace(g.name, groups)

    @classmethod
    def load(cls, db: dict, index: Path = INDEX, groups: Path = GROUPS):
        manifest = json.loads(groups.read_bytes())
        with np.load(index, allow_pickle=False) as packed:
            if not str(packed["source"]) == manifest["source"] == fingerprint(db):
                raise ValueError("图标缓存与版本不一致")
            templates = [
                make_template(str(aid), db["augments"][str(aid)]["rarity"], gray, mask, grad)
                for aid, gray, mask, grad in zip(
                    packed["ids"], packed["gray"], packed["mask"], packed["grad"], strict=True
                )
            ]
            count = int(packed["count"])
        return cls(templates[:count], manifest["pairs"], templates[count:])


def fingerprint(db: dict) -> str:
    data = [(key, row["rarity"], asset_url(row["icon"])) for key, row in db["augments"].items()]
    return hashlib.sha256(json.dumps([2, db["seq"], data]).encode()).hexdigest()


def get_index(db: dict) -> IconIndex:
    try:
        return IconIndex.load(db)
    except (OSError, KeyError, ValueError):
        index = IconIndex.build(db)
        if len(index.templates) == len(db["augments"]):
            index.save(db)
        return index


if __name__ == "__main__":
    database = load_db()
    icons = IconIndex.build(database)
    icons.save(database)
    print(f"生成 {len(icons.templates)} 个模板，{len(icons.pairs)} 对相似图标")
