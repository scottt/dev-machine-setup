import os
from pathlib import Path
import runpy
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import tablet_adb as adb

LIST = """List of devices attached
EXAMPLE_TABLET device model:Example transport_id:7
EXAMPLE_PHONE device transport_id:11
"""
FOCUS = """mCurrentFocus=Window{abc u0 org.example.app/.Main}
curEditorInfo:
 inputType=0x800d1
 initialSelStart=0 initialSelEnd=0
 packageName=org.example.app fieldId=9
"""
CLI = runpy.run_path(str(Path(__file__).with_name("type-tablet-email")))


def output(text):
    return CompletedProcess([], 0, stdout=text)


class TabletTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "private"
        self.file.write_text('user+test@example.org\n')
        env = patch.dict(os.environ, {}, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def test_selection_priority(self):
        config = Path(__file__).with_name("config.example.toml")
        self.assertEqual(adb.resolve_serial(config=config), "EXAMPLE_TABLET")
        os.environ["ANDROID_SERIAL"] = "OTHER"
        self.assertEqual(adb.resolve_serial(config=config), "OTHER")
        self.assertEqual(adb.resolve_serial(device="phone", config=config), "EXAMPLE_PHONE")
        self.assertEqual(adb.resolve_serial(serial="USB"), "USB")
        with self.assertRaises(SystemExit):
            adb.resolve_serial(device="unknown", config=config)

    def test_missing_and_malformed_config(self):
        self.assertIsNone(adb.resolve_serial(config=self.file.parent / "missing"))
        for text in ["[", '[defaults]\ndevice="absent"', 'defaults=42']:
            self.file.write_text(text)
            with self.assertRaises(SystemExit):
                adb.resolve_serial(config=self.file)

    @patch("tablet_adb.subprocess.run")
    def test_transport(self, run):
        with patch("tablet_adb.resolve_serial", return_value=None):
            for text in [LIST, "", "USB unauthorized", "USB device", "USB offline"]:
                run.return_value = output(text)
                with self.assertRaises(SystemExit):
                    adb.tablet_shell()
            run.return_value = output("USB device transport_id:2")
            self.assertEqual(adb.tablet_shell(), ["adb", "-t", "2", "shell", "-T"])
        with self.assertRaises(SystemExit):
            adb.tablet_shell("MISSING")

    @patch("tablet_adb.subprocess.run")
    def test_wrong_focus(self, run):
        for bad in ["", FOCUS * 2, FOCUS.replace("800d1", "81"),
                    FOCUS.replace("Start=0", "Start=1"),
                    FOCUS.replace("org.example.app", "org.example.other", 1)]:
            run.return_value = output(bad)
            with self.assertRaises(SystemExit):
                adb.check_email_focus([], "org.example.app")

    def test_reject_invalid_input(self):
        for value in ["", "a@b", "a@b.org\nsecond@example.org", "a';@b.org",
                      "a"*65 + "@example.org"]:
            self.file.write_text(value)
            with self.assertRaises(SystemExit):
                CLI["read_email"](self.file)
        link = self.file.parent / "link"
        link.symlink_to(self.file)
        with self.assertRaises(OSError):
            CLI["read_email"](link)

    @patch("tablet_adb.subprocess.run")
    def test_email_only_on_selected_transport(self, run):
        run.side_effect = [output(LIST), output(FOCUS), output("")]
        with patch("sys.argv", ["tool", "-s", "EXAMPLE_PHONE", "--package",
                                "org.example.app", str(self.file)]), patch("builtins.print"):
            CLI["main"]()
        for call in run.call_args_list[1:]:
            self.assertEqual(call.args[0][:5], ["adb", "-t", "11", "shell", "-T"])
        self.assertEqual(run.call_args.kwargs["input"], "input text 'user+test@example.org'\n")
        self.assertEqual(len(run.call_args.args[0]), 5)
