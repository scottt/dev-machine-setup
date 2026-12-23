import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import go_tool as go


class GoToolTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.module = self.root / "go.mod"
        self.module.write_text("module demo\n\ngo 1.24.0 // minimum\n")
        self.subdir = self.root / "cmd"
        self.subdir.mkdir()

    def test_selection(self):
        self.assertEqual(go.select_version(None, ""), "1.26")
        self.assertEqual(go.select_version(self.module, ""), "1.24")
        self.module.write_text("go 1.24\ntoolchain go1.26.5\n")
        self.assertEqual(go.select_version(self.module, ""), "1.26")
        self.assertEqual(go.select_version(self.module, "1.24"), "1.24")
        self.module.write_text("go 1.24\ntoolchain default\n")
        self.assertEqual(go.select_version(self.module, ""), "1.24")

    def test_home_boundary(self):
        (self.root / ".git").mkdir()
        config = self.subdir / "go.mod"
        config.write_text("go 1.24")
        with patch.object(go, "HOME", self.root), patch.dict(os.environ, GOWORK="off"):
            self.assertEqual(go.project(self.subdir), (self.subdir, config, None))

    def test_no_compiler_fallback(self):
        for value in ("1.26.999", "1.99", "1.27rc1"):
            with self.subTest(value=value), self.assertRaises(SystemExit):
                self.module.write_text("go " + value)
                go.select_version(self.module, "")

    def test_workspace_and_git(self):
        work = self.root / "go.work"
        work.write_text("go 1.26\n")
        (self.subdir / ".git").mkdir()
        (self.subdir / "go.mod").write_text("go 1.24")
        with patch.dict(os.environ, GOWORK="auto"):
            self.assertEqual(go.project(self.subdir), (self.root, work, self.subdir))
        with patch.dict(os.environ, GOWORK="off"):
            self.assertEqual(go.project(self.subdir),
                             (self.subdir, self.subdir / "go.mod", self.subdir))

    def test_playbook_precedence_and_changed_launcher(self):
        (self.root / ".git").mkdir()
        tools = self.root / "pb-tools"
        tools.mkdir()
        for tool in ("go", "tool-timing"):
            (tools / tool).write_text("#!/bin/sh\nexit 1\n")
            (tools / tool).chmod(0o755)
        with patch.object(go, "DATA", self.subdir), patch.object(go, "desktop", return_value=False), \
                patch.object(Path, "cwd", return_value=self.subdir), patch.dict(os.environ, GOWORK="off"):
            with self.assertRaises(SystemExit):
                go.run("go", ["version"])
            record = go.trust_record(self.root)
            record.parent.mkdir()
            record.touch()
            with patch("os.execv", side_effect=SystemExit) as execute, self.assertRaises(SystemExit):
                go.run("go", ["--help"])
            launch = str(tools / "go")
            execute.assert_called_once_with(launch, [launch, "--", "--help"])
            (tools / "tool-timing").write_text("changed")
            with self.assertRaises(SystemExit):
                go.run("go", ["version"])


if __name__ == "__main__":
    unittest.main()
