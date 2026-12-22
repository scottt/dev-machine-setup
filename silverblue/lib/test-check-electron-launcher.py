"""Exercise the image build check with a small packed Electron archive."""

import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest


HERE = Path(__file__).resolve().parent


class LauncherTests(unittest.TestCase):
    def run_check(self, package, launcher=None):
        archive = self.root / "app.asar"
        metadata = json.dumps(package).encode()
        header = json.dumps({"files": {
            "package.json": {"offset": "0", "size": len(metadata)},
            "icon.png": {"offset": str(len(metadata)), "size": 4},
        }}).encode()
        padded = header + bytes(-len(header) % 4)
        prefix = struct.pack("<4I", 4, len(padded) + 8, len(padded) + 4, len(header))
        archive.write_bytes(prefix + padded + metadata + b"icon")
        command = [sys.executable, "-I", HERE / "check-electron-launcher.py", archive]
        if launcher is None:
            command.extend([self.launcher, "--extract-icon", self.icon])
        else:
            command.append(launcher)
        return subprocess.run(
            command,
            capture_output=True, text=True,
        )

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.icon = self.root / "icon.png"
        self.launcher = self.root / "app.desktop"
        self.launcher.write_text("[Desktop Entry]\nExec=app %u\nStartupWMClass=app\n")

    def test_packaged_launchers_without_icon_extraction(self):
        for app, identity in (("chatgpt", "chatgpt"), ("claude", "com.anthropic.Claude")):
            launcher = HERE.parent / f"{app}-desktop" / f"{app}-gui.desktop"
            with self.subTest(app=app):
                result = self.run_check({"desktopName": identity + ".desktop"}, launcher)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertFalse(self.icon.exists())
                result = self.run_check({"desktopName": identity.swapcase() + ".desktop"}, launcher)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(f"StartupWMClass={identity!r}", result.stderr)

    def test_matching_id_exports_icon(self):
        result = self.run_check({"desktopName": "app.desktop"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.icon.read_bytes(), b"icon")

    def test_renamed_or_missing_id_fails_before_export(self):
        for package in ({"desktopName": "renamed.desktop"}, {}):
            with self.subTest(package=package):
                result = self.run_check(package)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(f"desktopName={package.get('desktopName')!r}", result.stderr)
                self.assertIn("StartupWMClass='app'", result.stderr)
                self.assertFalse(self.icon.exists())

    def test_missing_window_class_fails(self):
        self.launcher.write_text("[Desktop Entry]\n")
        result = self.run_check({"desktopName": "app.desktop"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("StartupWMClass=None", result.stderr)


if __name__ == "__main__":
    unittest.main()
