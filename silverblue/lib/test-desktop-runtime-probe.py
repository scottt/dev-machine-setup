#!/usr/bin/env python3
"""Regression cases for the desktop-user probe. Run with system Python."""

import importlib.util
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


SOURCE = Path(__file__).with_name("desktop-runtime-probe.py")
spec = importlib.util.spec_from_file_location("probe", SOURCE)
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class RuntimeProbeTest(unittest.TestCase):
    def test_streamed_probe_contract_and_redaction(self):
        env = {**os.environ, "SSH_AUTH_SOCK": "/path/that/does/not/exist",
               "MY_FAKE_SECRET": "do-not-print-this", "https_proxy": "also-do-not-print"}
        args = [sys.executable, "-", "--app", "antigravity", "--timezone-offsets", "0", "0"]
        with tempfile.TemporaryDirectory() as tmp:
            output = subprocess.check_output(args, input=SOURCE.read_bytes(), env={**env, "HOME": tmp})
        for secret in (b"MY_FAKE_SECRET", b"do-not-print", b"/path/that/does/not/exist"):
            self.assertNotIn(secret, output)
        data = json.loads(output)
        self.assertEqual(set(data), {"checks", "observations"})
        self.assertEqual(set(data["checks"]), {"font_return", "font_bopomofo", "font_cjk", "timezone",
                         "ssh_agent", "gpu", "tpm", "shared_tmp", "session_bus", "wayland", "locale", "pid_limit", "ca_bundle", "machine_id"})
        self.assertIn("https_proxy", data["observations"]["env_present"])
        self.assertEqual(data["checks"]["ssh_agent"]["status"], "fail")

    def test_known_missing_and_invisible_glyphs(self):
        # A fallback rectangle paints pixels, while a space shapes without ink.
        samples = {"visible": "ABC", "missing": "\U0010ffff", "blank": " "}
        with patch.object(probe, "FONTS", samples):
            rendered = probe.font_checks()
        if rendered["visible"]["status"] == "unobserved":
            self.skipTest("system Pango and Cairo unavailable")
        self.assertEqual(rendered["visible"]["status"], "pass")
        self.assertIn("unknown glyph", rendered["missing"]["detail"])
        self.assertEqual(rendered["missing"]["status"], "fail")
        self.assertIn("without visible pixels", rendered["blank"]["detail"])
        self.assertEqual(rendered["blank"]["status"], "fail")

    def test_no_font_stack(self):
        with patch.object(probe.C, "CDLL", side_effect=OSError()):
            self.assertTrue(all(r["status"] == "unobserved" for r in probe.font_checks().values()))

    def test_timezone_summer_only_drift(self):
        self.assertEqual(probe.timezone_check([0, 0], None)["status"], "unobserved")
        self.assertEqual(probe.timezone_check([0, 3600], [0, 3600])["status"], "pass")
        self.assertEqual(probe.timezone_check([0, 0], [0, 3600])["status"], "fail")

    def test_locale_uses_original_environment(self):
        with patch.dict(os.environ, {"LC_CTYPE": "C.UTF-8", "LC_ALL": "C.UTF-8"}), \
             patch.object(probe.subprocess, "run") as run:
            run.return_value = SimpleNamespace(returncode=0, stdout=b"ANSI_X3.4-1968\n", stderr=b"")
            self.assertEqual(probe.exec_charmap({b"LANG": b"C"}), "ASCII")
            env = run.call_args.kwargs["env"]
            self.assertNotIn("LC_CTYPE", env)
            self.assertNotIn("LC_ALL", env)
            self.assertEqual(env["LANG"], "C")

    def test_locale_category_overrides_and_unavailable_locale(self):
        base = {b"LANG": b"en_US.UTF-8"}
        signature = probe.locale_signature(base, "UTF-8")
        override = {**base, b"LC_TIME": b"zh_TW.UTF-8"}
        self.assertEqual(probe.locale_check(probe.locale_signature(override, "UTF-8"), signature)["status"], "fail")
        override[b"LC_ALL"] = base[b"LANG"]
        self.assertEqual(probe.locale_check(probe.locale_signature(override, "UTF-8"), signature)["status"], "pass")
        with patch.object(probe.subprocess, "run", return_value=SimpleNamespace(returncode=0, stderr=b"invalid locale")):
            self.assertIsNone(probe.exec_charmap(base))
        self.assertEqual(probe.locale_check(None, signature)["status"], "fail")

    def test_ca_bundle_requires_known_host_roots(self):
        for actual, host, expected in (("a", "a", "pass"), ("b", "a", "fail"),
                                       (None, "a", "fail"), (None, None, "unobserved")):
            self.assertEqual(probe.ca_bundle_check(actual, host)["status"], expected)

    def test_container_pid_cap(self):
        for value, status in (("max", "pass"), ("2048", "fail"), (None, "unobserved")):
            self.assertEqual(probe.pid_limit_check(value)["status"], status)

    def test_ssh_empty_agent_and_error(self):
        with patch.dict(os.environ, {"SSH_AUTH_SOCK": "private-agent-path"}), \
             patch.object(probe.os, "stat", return_value=SimpleNamespace(st_mode=stat.S_IFSOCK)), \
             patch.object(probe.shutil, "which", return_value="/usr/bin/ssh-add"), \
             patch.object(probe.subprocess, "run") as run:
            for code, reply, expected in [
                (0, b"sensitive agent fingerprint", "pass"),
                (1, b"The agent has no identities.\n", "pass"),
                (1, b"agent refused operation", "fail"),
                (2, b"agent connection lost", "fail"),
            ]:
                with self.subTest(code=code, reply=reply):
                    run.return_value = SimpleNamespace(returncode=code, stdout=reply)
                    answer = probe.ssh_check()
                    self.assertEqual(answer["status"], expected)
                    self.assertNotIn(reply.decode().strip(), answer["detail"])
                    self.assertEqual(run.call_args.kwargs["env"]["LC_ALL"], "C")

    def test_session_bus_uses_method_outcome(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(probe.session_bus_check()["status"], "unobserved")
        with patch.dict(os.environ, {"DBUS_SESSION_BUS_ADDRESS": "private"}), \
             patch.object(probe.shutil, "which", return_value="gdbus"), \
             patch.object(probe.subprocess, "run") as run:
            for rc, status in [(0, "pass"), (1, "fail")]:
                run.return_value = SimpleNamespace(returncode=rc)
                self.assertEqual(probe.session_bus_check()["status"], status)
                self.assertIn("org.freedesktop.DBus.GetId", run.call_args.args[0])
                self.assertEqual(run.call_args.kwargs["stdout"], subprocess.DEVNULL)

    def test_wayland_service(self):
        self.assertEqual(probe.wayland_check({})["status"], "unobserved")
        self.assertEqual(probe.wayland_check({"WAYLAND_DISPLAY": "wayland-0"})["status"], "fail")
        with tempfile.TemporaryDirectory() as tmp:
            env = {"XDG_RUNTIME_DIR": tmp, "WAYLAND_DISPLAY": "display"}
            self.assertEqual(probe.wayland_check(env)["status"], "fail")
            with socket.socket(socket.AF_UNIX) as listener:
                listener.bind(str(Path(tmp) / "display"))
                listener.listen(1)
                self.assertEqual(probe.wayland_check(env)["status"], "pass")

    def test_shared_tmp_and_device_access(self):
        # Host root-owned /tmp maps to overflowuid (65534) under --userns=keep-id.
        tmp = SimpleNamespace(st_uid=65534, st_mode=0o41777)
        host = {"tmp_identity": [42, 1], "gpu": ["renderD129", "kfd"], "tpm": True}
        actual = {**host}
        checks = probe.resource_checks(tmp, True, actual, host)
        self.assertEqual({v["status"] for v in checks.values()}, {"pass"})
        for reason, info, mount, observed in [
            ("different device/inode", tmp, True, {**host, "tmp_identity": [43, 1]}),
            ("not mounted", tmp, False, actual),
            ("no sticky bit", SimpleNamespace(st_uid=65534, st_mode=0o40777), True, actual),
        ]:
            with self.subTest(reason=reason):
                self.assertEqual(probe.resource_checks(info, mount, observed, host)["shared_tmp"]["status"], "fail")
        missing = {**actual, "gpu": ["renderD129"], "tpm": False}
        checks = probe.resource_checks(tmp, True, missing, host)
        self.assertEqual(checks["gpu"]["status"], "fail")
        self.assertEqual(checks["tpm"]["status"], "fail")
        checks = probe.resource_checks(tmp, True, missing, {**host, "gpu": [], "tpm": False})
        self.assertEqual(checks["gpu"]["status"], "unobserved")
        self.assertEqual(checks["tpm"]["status"], "unobserved")


if __name__ == "__main__":
    unittest.main()
