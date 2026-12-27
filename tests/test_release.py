"""Release-boundary tests use only the Python standard library, no app process."""

import hashlib
import json
import re
import shutil
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import package_windows as package
from tools import windows_host


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.root = package.ROOT
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.temp = Path(tmp.name)

    def test_reviewed_sources_and_terms(self):
        package.check_defaults(self.root)
        names = {f.relative_to(self.root).as_posix() for f in package.project_files()}
        required = {
            "LICENSE",
            "THIRD_PARTY.md",
            "PRIVACY.md",
            "CODE_SIGNING.md",
            "web/TAILWIND-LICENSE.txt",
            "tools/windows/DataSetup.cs",
            "tools/windows/DesktopUpdate.cs",
            "tools/windows/MiniExpand.cs",
            "tools/windows/MiniLayoutEditor.cs",
            "tools/windows/CardScores.cs",
            "backend/vision_matcher/score_overlay.py",
            "backend/death_recap.py",
            "backend/vision_matcher/recap_reader.py",
            "tests/test_death_recap.py",
            "tests/windows/CardScoresTest.cs",
            "tests/windows/MiniExpandTest.cs",
            "backend/upgrade.py",
            "backend/upgrade_worker.py",
            "tools/source-files.txt",
            "backend/prepare_data.py",
            ".env.example",
            ".github/workflows/windows.yml",
            "rust/engine/Cargo.toml",
            "rust/engine/Cargo.lock",
            "rust/engine/src/lib.rs",
            "rust/engine/src/port.rs",
        }
        self.assertLessEqual(required, names)
        for directory, extensions in [
            ("backend", {".py"}),
            ("tools", {".py", ".cs", ".manifest", ".txt"}),
            ("web", {".html", ".css", ".js", ".svg", ".txt"}),
            ("tests", {".py", ".json", ".cs"}),
            ("docs", {".md"}),
            ("rust/engine/src", {".rs"}),
        ]:
            for source in (self.root / directory).rglob("*"):
                if source.is_file() and source.suffix in extensions:
                    self.assertIn(source.relative_to(self.root).as_posix(), names)
        for name in names:
            self.assertFalse(name.lower().startswith(("data/", "dist/", "records/", ".build/")))
        self.assertEqual(
            {n for n in names if n.startswith("config/")},
            {"config/roi_profile.json", "config/rules_tags.json", "config/settings.json"},
        )
        for file in ("README.md", "CODE_SIGNING.md"):
            text = (self.root / file).read_text("utf-8")
            for label in ("Code signing policy", "PRIVACY.md", "未签名", "SignPath Foundation"):
                self.assertIn(label, text)
        self.assertIn("CC BY-NC 4.0", (self.root / "THIRD_PARTY.md").read_text("utf-8"))

    def test_project_license_and_third_party_notices(self):
        terms = self.root / "LICENSE"
        text = terms.read_text("utf-8")
        # the-shop/mitnc@8dea1970 (v1.1), with only the project copyright line substituted.
        self.assertEqual(
            hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "f52f1918dfb5c071be568ef60d69f01af487f906a0ecbae38a5a38a59967f1b7",
        )
        project = tomllib.loads((self.root / "pyproject.toml").read_text("utf-8"))["project"]
        self.assertEqual(project["license"], "LicenseRef-MITNC-1.1")
        self.assertIn(f"SPDX-License-Identifier: {project['license']}", text)
        self.assertIn("LICENSE", project["license-files"])
        manifest = self.root / "rust/engine/Cargo.toml"
        crate = tomllib.loads(manifest.read_text("utf-8"))["package"]
        self.assertNotIn("license", crate)
        self.assertEqual((manifest.parent / crate["license-file"]).resolve(), terms)
        for file in ("README.md", "CONTRIBUTING.md", "CODE_SIGNING.md", "THIRD_PARTY.md"):
            with self.subTest(file=file):
                doc = (self.root / file).read_text("utf-8")
                self.assertIn("MITNC-1.1", doc)
                self.assertIn("](LICENSE)", doc)
                self.assertNotIn("Free code signing provided by", doc)
        tailwind = (self.root / "web/TAILWIND-LICENSE.txt").read_text("utf-8")
        self.assertTrue(tailwind.startswith("MIT License"))
        self.assertIn("Tailwind Labs", tailwind)

    def test_desktop_license_access(self):
        url = "https://github.com/xejxivtelr9633/AramMayhem-Pilot/blob/main/LICENSE"
        page = (self.root / "web/index.html").read_text("utf-8")
        panel = (self.root / "tools/windows/Panel.cs").read_text("utf-8")
        setup = (self.root / "tools/windows/DataSetup.cs").read_text("utf-8")
        self.assertIn(f'href="{url}"', page)
        self.assertIn(f'args.Uri == "{url}"', panel)
        self.assertIn('Path.Combine(RuntimeFiles.Root, "LICENSE")', setup)
        for source in (page, setup):
            self.assertIn("MITNC-1.1", source)
            self.assertNotIn("MITNC-1.0", source)
            self.assertNotIn("NO CLAUDE", source.upper())

    def test_no_wildcard_and_no_path_escape(self):
        (self.temp / "tools").mkdir()
        manifest = self.temp / "tools/source-files.txt"
        for bad in (
            ".env",
            "config/.env.test",
            "docs/game.png",
            "data/app.json",
            "records/augments.json",
            "temp.npz",
            "local.pfx",
            "token.key",
            ".build/a.py",
            "backend/engine/_pilot.pyd",
            "rust/engine/target/artifact",
            "rust/engine/cases.jsonl",
            "rust/.rust-anything/last-diff.json",
        ):
            path = self.temp / bad
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("never publish")
            manifest.write_text(bad)
            with self.subTest(name=bad), self.assertRaises(ValueError):
                list(package.project_files(self.temp))
        for bad in ("../README.md", "web/../README.md", "README.md\nREADME.md"):
            manifest.write_text(bad)
            with self.assertRaises(ValueError):
                list(package.project_files(self.temp))
        manifest.write_text("tools/source-files.txt\n")
        # GitHub's Windows runner sets TEMP to an 8.3 alias such as RUNNER~1.
        self.assertEqual(list(package.project_files(self.temp)), [manifest.resolve()])

    def test_reject_personal_settings(self):
        shutil.copytree(self.root / "config", self.temp / "config")
        env = self.temp / ".env.example"
        env.write_text("OPENAI_API_KEY=example-not-empty\n")
        with self.assertRaises(ValueError):
            package.check_defaults(self.temp)
        env.write_text("OPENAI_API_KEY=\n")
        for file, key, value in [
            ("settings", "enable_ai", True),
            ("settings", "enable_death_recap", True),
            ("settings", "show_card_scores", False),
            ("settings", "lcu_lockfile", "private"),
            ("settings", "api_key", "must-never-leak"),
            ("roi_profile", "calibrated", True),
        ]:
            target = self.temp / "config" / (file + ".json")
            original = target.read_bytes()
            target.write_text(json.dumps({**json.loads(original), key: value}))
            with self.assertRaises(ValueError):
                package.check_defaults(self.temp)
            target.write_bytes(original)

    def test_source_archive_without_cache(self):
        with patch.object(package, "DIST", self.temp):
            package.package(None)
            from tools.verify_release import verify_zip

            verify_zip(next(self.temp.glob("*.zip")), True)

    def test_rust_artifact_requires_x64_and_python_stable_abi(self):
        from tools import build_native

        data = bytearray(128)
        data[:2] = b"MZ"
        data[60] = 64
        data[64:70] = b"PE\0\0\x64\x86"
        valid = data + b"PyInit__pilot\0python3.dll\0"
        build_native.check_binary(bytes(valid))
        for broken in (
            b"",
            data,
            valid[:59],
            valid.replace(b"python3.dll", b"python314.dll"),
            valid.replace(b"PyInit__pilot", b"PyInit__other"),
            valid.replace(b"\x64\x86", b"\x4c\x01"),
        ):
            with self.subTest(length=len(broken)), self.assertRaises(ValueError):
                build_native.check_binary(bytes(broken))

    def test_build_inputs(self):
        requirements = (self.root / "tools/windows-requirements.txt").read_text("utf-8")
        wheels = [s for s in requirements.splitlines() if s and not s.startswith("#")]
        self.assertGreater(len(wheels), 25)
        for row in wheels:
            self.assertRegex(row, r"^[\w.-]+==[\w.!+-]+ --hash=sha256:[a-f0-9]{64}$")
        self.assertIn("LICENSE.txt", windows_host.FILES)
        self.assertIn("NOTICE.txt", windows_host.FILES)
        workflow = (self.root / ".github/workflows/windows.yml").read_text("utf-8")
        actions = re.findall(r"uses: (\S+)", workflow)
        self.assertGreaterEqual(len(actions), 2)
        for action in actions:
            self.assertRegex(action, r"^actions/[\w-]+@[a-f0-9]{40}$")
        self.assertIn("contents: read", workflow)
        self.assertNotIn("secrets.", workflow)
        self.assertNotIn("backend.main", workflow)


if __name__ == "__main__":
    unittest.main()
