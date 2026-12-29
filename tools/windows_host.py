"""Compile a windowed WebView2 desktop host with the built-in Windows C# compiler."""

from __future__ import annotations

import hashlib
import os
import subprocess
import tomllib
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "tools" / "windows"
STAGE = ROOT / ".build" / "host"
SDK = STAGE / "desktop"
WEBVIEW = "1.0.4402.50"
WEBVIEW_DIGEST = "ce932a5fc2e49a050839434eec3d31f8ff0b7cb8e2ffcc79cb541b256f4b1f2b"
BUILD = tomllib.loads((ROOT / "pyproject.toml").read_bytes().decode())["project"]["version"]
VERSION, _, PREVIEW = BUILD.partition("b")
FILE_VERSION = f"{VERSION}.{PREVIEW or '0'}"
PUBLIC_VERSION = f"{VERSION}-beta.{PREVIEW}" if PREVIEW else VERSION
NAMES = ("AramMayhem-Pilot.exe", "AramMayhem-Pilot-Demo.exe")
FILES = (
    "lib/net462/Microsoft.Web.WebView2.Core.dll",
    "lib/net462/Microsoft.Web.WebView2.WinForms.dll",
    "runtimes/win-x64/native/WebView2Loader.dll",
    "LICENSE.txt",
    "NOTICE.txt",
)


def digest(file: Path) -> str:
    with file.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def compiler(*options):
    exe = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    subprocess.run(
        [exe, "/nologo", "/optimize+", "/platform:x64", "/codepage:65001", *options],
        check=True,
        cwd=STAGE,
    )


def prepare(webview: Path | None = None):
    SDK.mkdir(exist_ok=True, parents=True)
    pkg = webview or ROOT / ".build/webview.nupkg"
    if webview is None and not pkg.exists():
        url = (
            f"https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/{WEBVIEW}/"
            f"microsoft.web.webview2.{WEBVIEW}.nupkg"
        )
        with urllib.request.urlopen(url, timeout=60) as source:
            data = source.read()
        if hashlib.sha256(data).hexdigest() != WEBVIEW_DIGEST:
            raise ValueError("窗口组件下载校验失败")
        pkg.write_bytes(data)
    if digest(pkg) != WEBVIEW_DIGEST:
        raise ValueError("窗口组件与锁定的 SDK 版本不符")
    with zipfile.ZipFile(pkg) as archive:
        for name in FILES:
            (SDK / Path(name).name).write_bytes(archive.read(name))
    compiler(
        "/target:exe",
        "/r:System.Drawing.dll",
        "/out:BuildIcon.exe",
        SOURCES / "BuildIcon.cs",
    )
    for demo in (False, True):
        subprocess.run(
            [STAGE / "BuildIcon.exe", STAGE / f"{int(demo)}.ico", *(["demo"] if demo else [])],
            check=True,
            cwd=STAGE,
        )


def compile_launchers(output: Path, payload: Path | None = None) -> list[Path]:
    sha = digest(payload) if payload else ""
    output.mkdir(parents=True, exist_ok=True)
    stamp = STAGE / "BuildStamp.cs"
    stamp.write_text(
        "using System.Reflection;\n"
        '[assembly: AssemblyTitle("海克斯大乱斗战术助手")]\n'
        '[assembly: AssemblyProduct("AramMayhem-Pilot")]\n'
        f'[assembly: AssemblyVersion("{FILE_VERSION}")]\n'
        f'[assembly: AssemblyFileVersion("{FILE_VERSION}")]\n'
        f'[assembly: AssemblyInformationalVersion("{PUBLIC_VERSION}")]\n'
        f'internal static class BuildStamp {{ public const string ArchiveHash = "{sha}"; }}\n',
        encoding="utf-8-sig",
    )
    targets = []
    for demo, name in enumerate(NAMES):
        target = output / name
        compiler(
            "/target:winexe",
            "/r:System.Drawing.dll",
            "/r:System.Windows.Forms.dll",
            "/r:System.IO.Compression.dll",
            f"/r:{SDK / 'Microsoft.Web.WebView2.Core.dll'}",
            f"/r:{SDK / 'Microsoft.Web.WebView2.WinForms.dll'}",
            f"/win32manifest:{SOURCES / 'app.manifest'}",
            f"/win32icon:{STAGE / (str(demo) + '.ico')}",
            f"/out:{target}",
            *(["/define:DEMO"] if demo else []),
            *([f"/resource:{payload},Pilot.Payload"] if payload else []),
            stamp,
            SOURCES / "Program.cs",
            SOURCES / "Panel.cs",
            SOURCES / "WindowLayout.cs",
            SOURCES / "MiniExpand.cs",
            SOURCES / "MiniLayoutEditor.cs",
            SOURCES / "CardScores.cs",
            SOURCES / "MousePass.cs",
            SOURCES / "WindowOpacity.cs",
            SOURCES / "RuntimeFiles.cs",
            SOURCES / "DataSetup.cs",
            SOURCES / "DesktopUpdate.cs",
            SOURCES / "PilotServer.cs",
        )
        targets.append(target)
    return targets
