"""Calibrate from one user-supplied screenshot or one explicit local capture."""

from __future__ import annotations

import argparse
import json
import sys
from contextlib import suppress
from dataclasses import asdict, replace
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.vision_matcher.roi_locator import PROFILE, ROIProfile, enable_dpi_awareness


def choose_points(image):
    import tkinter as tk

    from PIL import ImageTk

    root = tk.Tk()
    root.title("图标校准 · 从左到右点三个中心，最后点中间图标的右边缘")
    scale = min(
        (root.winfo_screenwidth() - 120) / image.width,
        (root.winfo_screenheight() - 160) / image.height,
        1.0,
    )
    view = ImageTk.PhotoImage(
        image.resize((round(image.width * scale), round(image.height * scale)))
    )
    canvas = tk.Canvas(root, width=view.width(), height=view.height(), cursor="crosshair")
    canvas.pack()
    canvas.create_image(0, 0, anchor="nw", image=view)
    points = []

    def collect(event):
        x, y = event.x, event.y
        points.append((round(x / scale), round(y / scale)))
        canvas.create_oval(x - 4, y - 4, x + 4, y + 4, fill="#54e5c0")
        if len(points) == 4:
            root.destroy()

    canvas.bind("<Button-1>", collect)
    root.bind("<Escape>", lambda _: root.destroy())
    root.mainloop()
    if len(points) < 4:
        raise SystemExit("已取消校准")
    return points[:3], 2 * abs(points[3][0] - points[1][0])


def main():
    parser = argparse.ArgumentParser(description="海克斯大乱斗 · 单张截图校准")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--image", type=Path, help="本地无边框对局截图")
    source.add_argument("--capture", action="store_true", help="只截取当前显示器一次，不保存原图")
    parser.add_argument("--monitor", type=int)
    parser.add_argument("--centers", nargs=6, type=int, metavar="像素")
    parser.add_argument("--size", type=int, help="图标边长，不含留白")
    parser.add_argument("--output", type=Path, default=PROFILE)
    args = parser.parse_args()
    current = None
    if args.output.is_file():
        with suppress(ValueError, TypeError):
            current = ROIProfile.load(args.output)
    if args.monitor is None:
        args.monitor = current.monitor if current else 1
    enable_dpi_awareness()
    from PIL import Image

    if args.capture:
        from mss import MSS

        with MSS() as grabber:
            shot = grabber.grab(grabber.monitors[args.monitor])
            image = Image.frombytes("RGB", shot.size, shot.rgb)
    else:
        with Image.open(args.image) as fp:
            image = fp.convert("RGB")
    if args.centers and args.size:
        points = list(zip(args.centers[::2], args.centers[1::2], strict=True))
        size = args.size
    else:
        points, size = choose_points(image)
    profile = ROIProfile.calibrated_at(*image.size, points, size, args.monitor)
    profile.regions(*image.size)
    if current and current.hud_centers and current.monitor == args.monitor:
        scale = image.height / current.reference_height
        profile = replace(
            profile,
            hud_centers=[[x * scale, y * scale] for x, y in current.hud_centers],
            hud_size=current.hud_size * scale,
        )
        profile.equipped_regions(*image.size)
    args.output.write_text(json.dumps(asdict(profile), indent=2) + "\n", encoding="utf-8")
    print(f"校准已保存至 {args.output}")


if __name__ == "__main__":
    main()
