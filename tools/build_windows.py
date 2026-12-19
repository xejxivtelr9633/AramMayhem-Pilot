"""Build the public release from a clean CPython archive and pinned binary wheels."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from . import build_native, windows_host
else:
    import build_native
    import windows_host

ROOT = windows_host.ROOT
BUILD_DIR = ROOT / ".build"
PYTHON_ZIP = "python-3.14.11-amd64.zip"
PYTHON_URL = "https://www.python.org/ftp/python/3.14.11/" + PYTHON_ZIP
PYTHON_SHA256 = "3cc72b5a42e613a1927f9fcf8c595760164fb488ec86db37bda4d6c6f0e75d6e"


def clean_runtime(runtime: Path, wheels: Path | None):
    archive = BUILD_DIR / PYTHON_ZIP
    if not archive.exists():
        with urllib.request.urlopen(PYTHON_URL, timeout=120) as response, archive.open("xb") as dst:
            shutil.copyfileobj(response, dst)
    if windows_host.digest(archive) != PYTHON_SHA256:
        raise ValueError("Python 发行包与锁定摘要不符，请核对下载源")
    with zipfile.ZipFile(archive) as zip_file:
        zip_file.extractall(runtime)
    source = (
        ["--no-index", "--find-links", str(wheels.resolve())]
        if wheels
        else ["--index-url", "https://pypi.org/simple"]
    )
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-m",
            "pip",
            "--isolated",
            "--disable-pip-version-check",
            "install",
            "--no-compile",
            "--no-deps",
            "--require-hashes",
            "--only-binary=:all:",
            "--platform",
            "win_amd64",
            "--implementation",
            "cp",
            "--python-version",
            "3.14",
            "--abi",
            "cp314",
            "--target",
            str(runtime / "Lib/site-packages"),
            *source,
            "-r",
            str(ROOT / "tools/windows-requirements.txt"),
        ],
        check=True,
        cwd=ROOT,
    )


def main():
    parser = argparse.ArgumentParser(description="从已锁定的官方依赖构建 Windows x64 发行包")
    parser.add_argument("--wheels", type=Path, help="可选的离线 wheel 目录")
    args = parser.parse_args()
    if os.name != "nt" or sys.version_info < (3, 11):
        parser.error("需要 Windows x64 和 Python 3.11 或更高版本")
    BUILD_DIR.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=BUILD_DIR) as temp:
        runtime = Path(temp) / "runtime"
        clean_runtime(runtime, args.wheels)
        build_native.stage(runtime)
        subprocess.run(
            [sys.executable, str(ROOT / "tools/package_windows.py"), "--runtime", str(runtime)],
            cwd=ROOT,
            check=True,
        )
        subprocess.run(
            [sys.executable, str(ROOT / "tools/verify_release.py")], cwd=ROOT, check=True
        )


if __name__ == "__main__":
    main()
