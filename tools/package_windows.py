"""Package reviewed source files. Never redistribute the user's game-data cache."""

from __future__ import annotations

import argparse
import json
import tomllib
import zipfile
from pathlib import Path

if __package__:
    from . import build_native, windows_host
else:
    import build_native
    import windows_host

ROOT = Path(__file__).resolve().parents[1]
PREFIX = "aram-mayhem-pilot/"
DIST = ROOT / "dist"


def project_files(root: Path | None = None):
    """Names are exact so extra files in docs/, config/ or web/ cannot leak."""
    root = (root or ROOT).resolve()
    names = (root / "tools/source-files.txt").read_text("utf-8").splitlines()
    if len(names) != len(set(map(str.casefold, names))):
        raise ValueError("清单中存在重名文件")
    for name in names:
        path = root / name
        parts = name.lower().split("/")
        if (
            not name
            or any(v in name for v in ("\\", ":"))
            or any(
                part
                in {
                    "",
                    ".",
                    "..",
                    "data",
                    "records",
                    "runtime",
                    ".build",
                    ".git",
                    "target",
                    ".rust-anything",
                }
                for part in parts
            )
            or (name != ".env.example" and any(part.startswith(".env") for part in parts))
            or path.suffix.lower()
            in {
                ".png",
                ".jpg",
                ".bmp",
                ".webp",
                ".npz",
                ".zip",
                ".exe",
                ".dll",
                ".pyd",
                ".so",
                ".jsonl",
                ".pfx",
                ".pem",
                ".key",
                ".log",
            }
            or not path.is_file()
            or path.resolve() != path
        ):
            raise ValueError(f"非法发布文件 {name}")
        yield path


def check_defaults(root: Path):
    config = root / "config"
    settings = json.loads((config / "settings.json").read_bytes())
    roi = json.loads((config / "roi_profile.json").read_bytes())
    if (
        any(v for k, v in settings.items() if k.startswith("enable_"))
        or settings.get("show_card_scores") is not True
        or settings["lcu_lockfile"]
        or settings["host"] != "127.0.0.1"
        or roi["calibrated"]
        or roi["hud_centers"]
        or roi["monitor"] != 1
        or set(settings)
        != {
            "host",
            "port",
            "default_tier",
            "live_interval",
            "live_timeout",
            "lcu_interval",
            "lcu_lockfile",
            "thresholds",
            "enable_icon_matcher",
            "show_card_scores",
            "windows_ocr_fallback",
            "enable_auto_record",
            "enable_death_recap",
            "enable_auto_accept",
            "enable_quick_swap",
            "enable_ai",
        }
        or set(roi)
        != {
            "reference_height",
            "centers",
            "icon_size",
            "padding",
            "monitor",
            "calibrated",
            "hud_centers",
            "hud_size",
        }
    ):
        raise ValueError("发布前请恢复默认配置，清空客户端路径及显示器校准")
    for line in (root / ".env.example").read_text("utf-8").splitlines():
        if (
            line.strip()
            and not line.startswith("#")
            and line not in ("OPENAI_API_KEY=", "OPENAI_MODEL=", "OPENAI_BASE_URL=")
        ):
            raise ValueError("示例环境配置只能包含空值")


def include_runtime(archive, runtime: Path):
    for name in (
        "python.exe",
        "python3.dll",
        "native/_pilot.pyd",
        "native/COPYRIGHT-library.html",
        "RUST-NOTICES.txt",
        "python314.dll",
        "DLLs/_ssl.pyd",
        "LICENSE.txt",
        "Lib/site-packages/winrt/_winrt.cp314-win_amd64.pyd",
        *(
            f"Lib/site-packages/winrt/windows/{part}/_table.pywinrt"
            for part in (
                "media/ocr",
                "graphics/imaging",
                "storage/streams",
                "globalization",
                "foundation",
                "foundation/collections",
            )
        ),
    ):
        if not (runtime / name).is_file():
            raise ValueError(f"缺少运行时文件 {name}")
    extension = runtime / "native/_pilot.pyd"
    build_native.check_binary(extension.read_bytes())
    archive.write(extension, PREFIX + build_native.EXTENSION)
    archive.write(runtime / "native/COPYRIGHT-library.html", PREFIX + build_native.COPYRIGHT)
    for source in sorted(runtime.rglob("*")):
        relative = source.relative_to(runtime)
        if (
            not source.is_file()
            or "__pycache__" in relative.parts
            or source.name.casefold().startswith(".env")
            or source.name == "python314._pth"
            or source.suffix in (".pyc", ".pyo")
        ):
            continue
        if relative.parts[0] not in ("DLLs", "Lib") and len(relative.parts) > 1:
            continue
        if relative.parts[:3] == ("Lib", "site-packages", "numpy") and "tests" in relative.parts:
            continue
        if len(relative.parts) == 1 and source.suffix.lower() not in (".exe", ".dll", ".txt"):
            continue
        if relative.as_posix().startswith(
            (
                "Lib/site-packages/pip/",
                "Lib/site-packages/pip-",
                "Lib/site-packages/bin/",
                "Lib/ensurepip/",
            )
        ):
            continue
        archive.write(source, PREFIX + "runtime/" + relative.as_posix())
    archive.writestr(PREFIX + "runtime/python314._pth", "DLLs\nLib\nLib/site-packages\n.\n..\n")


def checksum(target: Path) -> str:
    digest = windows_host.digest(target)
    print(f"{target.name} · {target.stat().st_size / 2**20:.1f} MiB · {digest}", flush=True)
    return f"{digest}  {target.name}\n"


def package(runtime: Path | None, webview: Path | None = None):
    version = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
    suffix = "Windows-x64" if runtime else "source"
    DIST.mkdir(exist_ok=True)
    target = DIST / f"AramMayhem-Pilot-{version}-{suffix}.zip"
    check_defaults(ROOT)
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in project_files():
            dest = PREFIX + path.relative_to(ROOT).as_posix()
            if path.suffix == ".cmd":
                archive.writestr(dest, path.read_text(encoding="utf-8").replace("\n", "\r\n"))
            else:
                archive.write(path, dest)
        if runtime:
            include_runtime(archive, runtime)
            windows_host.prepare(webview)
            for launcher in windows_host.compile_launchers(windows_host.STAGE):
                archive.write(launcher, PREFIX + launcher.name)
            for name in windows_host.FILES:
                filename = Path(name).name
                archive.write(windows_host.SDK / filename, PREFIX + "desktop/" + filename)
    with zipfile.ZipFile(target) as archive:
        if archive.testzip() or any(Path(n).name.casefold() == ".env" for n in archive.namelist()):
            raise ValueError("打包校验失败")
    result = checksum(target)
    if runtime:
        for launcher in windows_host.compile_launchers(DIST, target):
            result += checksum(launcher)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="打包纯源码和 Windows 便携版，不包含游戏资源")
    parser.add_argument("--runtime", type=Path)
    parser.add_argument("--webview", type=Path, help="已下载的 Microsoft.Web.WebView2 离线包")
    args = parser.parse_args()
    checksums = package(None)
    if args.runtime:
        checksums += package(args.runtime, args.webview)
    (DIST / "SHA256SUMS.txt").write_text(checksums, encoding="ascii")
