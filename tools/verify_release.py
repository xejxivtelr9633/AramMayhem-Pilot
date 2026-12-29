"""Inspect shipped archives and PE metadata without importing or running the app."""

from __future__ import annotations

import hashlib
import zipfile
from pathlib import Path

if __package__:
    from . import build_native, windows_host
    from . import package_windows as package
else:
    import build_native
    import package_windows as package
    import windows_host

ROOT = package.ROOT
PREFIX = package.PREFIX


def require(ok, message):
    if not ok:
        raise ValueError(message)


def verify_zip(file: Path, source: bool):
    expected = {path.relative_to(ROOT).as_posix() for path in package.project_files()}
    with zipfile.ZipFile(file) as archive:
        entries = archive.namelist()
        names = {p.removeprefix(PREFIX) for p in entries}
        require(all(p.startswith(PREFIX) for p in entries), "意外文件前缀")
        require(len({p.casefold() for p in names}) == len(entries), "文件名冲突")
        require(expected <= names, "发布物缺少清单中的文件")
        for name in names:
            parts = name.lower().split("/")
            require(".." not in parts and ":" not in name and "\\" not in name, "路径不安全")
            require(parts[0] not in {"data", "records", ".git", ".build", "dist"}, "含本地内容")
            require(
                not name.lower().endswith((".npz", ".pfx", ".p12", ".jsonl")),
                "意外的缓存、录制记录或证书",
            )
            require(
                not any(p.startswith(".env") for p in parts) or name == ".env.example",
                "含环境配置",
            )
            require(
                parts[-1]
                not in {
                    "normalized_db.json",
                    "ambiguous_groups.json",
                    "icon_templates.npz",
                    "direct_url.json",
                    "window.pinned",
                    "demo.pinned",
                },
                "含缓存或本地路径记录",
            )
            if name in expected:
                raw = (ROOT / name).read_bytes()
                if name.endswith(".cmd"):
                    raw = raw.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
                require(archive.read(PREFIX + name) == raw, f"源码差异 {name}")
            else:
                require(
                    not source
                    and (
                        parts[0] in {"runtime", "desktop"}
                        or name in windows_host.NAMES
                        or name == build_native.EXTENSION
                    ),
                    "存在未列入清单的文件",
                )
        if not source:
            require(
                {
                    "desktop/LICENSE.txt",
                    "desktop/NOTICE.txt",
                    "runtime/LICENSE.txt",
                    "runtime/python314._pth",
                    "runtime/python.exe",
                    "runtime/python3.dll",
                    build_native.EXTENSION,
                    build_native.LICENSES,
                    build_native.COPYRIGHT,
                }
                <= names,
                "缺少运行时或许可",
            )
            build_native.check_binary(archive.read(PREFIX + build_native.EXTENSION))
            notices = archive.read(PREFIX + build_native.LICENSES).decode("utf-8")
            require(
                "Copyright" in notices and "pyo3 " in notices and "serde " in notices,
                "Rust 许可不全",
            )
            dists = {p.rsplit("/", 1)[0] for p in names if p.endswith(".dist-info/METADATA")}
            pinned = (ROOT / "tools/windows-requirements.txt").read_text("utf-8").splitlines()
            require(len(dists) == sum(" --hash=sha256:" in s for s in pinned), "依赖数量异常")
            for folder in dists:
                require(
                    any(
                        p.startswith(folder + "/")
                        and any(term in p.lower() for term in ("license", "licence", "copying"))
                        for p in names
                    ),
                    f"缺少依赖许可 {folder}",
                )


def main():
    version = windows_host.BUILD
    dist = package.DIST
    source = f"AramMayhem-Pilot-{version}-source.zip"
    runtime = f"AramMayhem-Pilot-{version}-Windows-x64.zip"
    expected = {source, runtime, *windows_host.NAMES}
    lines = (dist / "SHA256SUMS.txt").read_text("ascii").splitlines()
    require(len(lines) == len(expected), "校验清单不完整")
    for line in lines:
        sha, name = line.split("  ", 1)
        require(name in expected and windows_host.digest(dist / name) == sha, "摘要不一致")
        expected.remove(name)
    verify_zip(dist / source, True)
    verify_zip(dist / runtime, False)
    payload = (dist / runtime).read_bytes()
    for launcher in windows_host.NAMES:
        exe = (dist / launcher).read_bytes()
        require(exe.startswith(b"MZ") and payload in exe, "EXE 的内嵌包与已核对的包不同")
        for marker in (
            "AramMayhem-Pilot",
            windows_host.FILE_VERSION,
            windows_host.PUBLIC_VERSION,
            hashlib.sha256(payload).hexdigest(),
        ):
            require(marker.encode("utf-16le") in exe, "缺少程序标识、版本或内嵌摘要")
    print("源码、运行时许可、资源边界、EXE 内嵌包与 SHA-256 校验通过。")


if __name__ == "__main__":
    main()
