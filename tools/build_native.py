"""Build the locked PyO3 extension. Only isolated contract tests are executed."""

from __future__ import annotations

import json
import os
import shutil
import struct
import subprocess
import sys
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
CRATE = ROOT / "rust" / "engine"
TARGET = ROOT / ".build" / "cargo"
EXTENSION = "backend/engine/_pilot.pyd"
LICENSES = "runtime/RUST-NOTICES.txt"
COPYRIGHT = "runtime/rust/COPYRIGHT-library.html"


def check_binary(data: bytes):
    if len(data) < 64 or data[:2] != b"MZ":
        raise ValueError("缺少 Windows 原生扩展")
    offset = struct.unpack_from("<I", data, 60)[0]
    if (
        data[offset : offset + 6] != b"PE\0\0\x64\x86"
        or b"PyInit__pilot\0" not in data
        or b"python3.dll\0" not in data.lower()
    ):
        raise ValueError("推荐内核应为使用 CPython 稳定接口的 Windows x64 扩展")


def compile_native() -> tuple[Path, list[dict]]:
    if os.name != "nt" or sys.maxsize < 2**32:
        raise RuntimeError("需要 Windows x64 和 64 位 Python")
    cargo_home = Path(os.environ.get("CARGO_HOME") or Path.home() / ".cargo").resolve()
    flags = [
        f"--remap-path-prefix={p}={label}"
        for p, label in ((ROOT, "pilot"), (cargo_home, "cargo"), (Path.home(), "home"))
    ]
    env = {
        **os.environ,
        "CARGO_TARGET_DIR": str(TARGET),
        "PYO3_PYTHON": sys.executable,
        "CARGO_ENCODED_RUSTFLAGS": "\x1f".join(flags),
    }

    def run(*args, capture=False):
        return subprocess.run(
            ["cargo", *args],
            env=env,
            cwd=CRATE,
            check=True,
            stdout=subprocess.PIPE if capture else None,
        ).stdout

    run("fmt", "--check")
    metadata = json.loads(
        run(
            "metadata", "--format-version", "1", "--locked", "--features", "extension", capture=True
        )
    )
    run("clippy", "--frozen", "--all-targets", "--features", "extension", "--", "-D", "warnings")
    run("test", "--frozen", "--lib")
    run("build", "--frozen", "--release", "--features", "extension")
    dll = TARGET / "release" / "_pilot.dll"
    binary = dll.read_bytes()
    check_binary(binary)
    for path in (ROOT, cargo_home, Path.home()):
        if str(path).encode().lower() in binary.lower():
            raise ValueError("推荐内核含本机构建目录")
    return dll, metadata["packages"]


def license_text(packages: list[dict]) -> str:
    """Preserve original license files verbatim, including Unicode data notices."""
    locked = tomllib.loads((CRATE / "Cargo.lock").read_text("utf-8"))["package"]
    expected = {(p["name"], p["version"]) for p in locked if "source" in p}
    notices = []
    for pkg in sorted(packages, key=lambda p: p["name"]):
        if pkg["source"] is None:
            continue
        expected.remove((pkg["name"], pkg["version"]))
        folder = Path(pkg["manifest_path"]).parent
        notices.append(f"{pkg['name']} {pkg['version']}  ({pkg['license']})")
        files = sorted(
            p
            for p in folder.iterdir()
            if p.is_file() and p.name.upper().startswith(("LICENSE", "COPYING", "NOTICE"))
        )
        if not files:
            raise ValueError(f"缺少 Rust 依赖许可 {pkg['name']}")
        for path in files:
            notices.extend([path.name, path.read_text("utf-8")])
    if expected:
        raise ValueError(f"Rust 依赖许可不全 {expected}")
    return "\n\n".join(notices)


def check_contract(python: Path, extension: Path):
    # Only the standard library, the two decision modules and the just-built
    # extension can be imported. Never import an app entry point during packaging.
    with TemporaryDirectory(dir=ROOT / ".build") as tmp:
        root = Path(tmp)
        for name in (
            "backend/__init__.py",
            "backend/engine/__init__.py",
            "backend/engine/decisions.py",
            "backend/engine/execution.py",
            "tests/__init__.py",
            "tests/native_contract.py",
        ):
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, root / name)
        shutil.copyfile(extension, root / EXTENSION)
        subprocess.run(
            [
                str(python),
                "-I",
                "-S",
                "-B",
                "-X",
                "utf8",
                "-c",
                "import sys, unittest\nsys.path.insert(0,sys.argv.pop())\n"
                "unittest.main(module='tests.native_contract',verbosity=2)",
                str(root),
            ],
            cwd=root,
            check=True,
        )


def stage(runtime: Path):
    dll, packages = compile_native()
    destination = runtime / "native"
    destination.mkdir()
    shutil.copyfile(dll, destination / "_pilot.pyd")
    check_contract(runtime / "python.exe", destination / "_pilot.pyd")
    sysroot = Path(subprocess.check_output(["rustc", "--print", "sysroot"], text=True).strip())
    std = sysroot / "share/doc/rust"
    compiler = subprocess.check_output(["rustc", "--version"], text=True).strip()
    notices = [
        compiler,
        *[(std / "licenses" / f"{name}.txt").read_text("utf-8") for name in ("MIT", "Apache-2.0")],
        license_text(packages),
    ]
    (runtime / "RUST-NOTICES.txt").write_text("\n\n".join(notices), encoding="utf-8", newline="\n")
    shutil.copyfile(std / "COPYRIGHT-library.html", destination / "COPYRIGHT-library.html")


if __name__ == "__main__":
    native, _ = compile_native()
    check_contract(Path(sys.executable), native)
    shutil.copyfile(native, ROOT / EXTENSION)
    print("本地 Rust 推荐内核已构建并通过隔离测试。")
