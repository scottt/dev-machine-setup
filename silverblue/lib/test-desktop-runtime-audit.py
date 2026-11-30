#!/usr/bin/env python3
"""Offline tests for desktop runtime observation and inventory review."""

from contextlib import redirect_stdout
from copy import deepcopy
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch


path = Path(__file__).with_name("desktop-runtime-audit")
loader = SourceFileLoader("desktop_runtime_audit", str(path))
audit = module_from_spec(spec_from_loader(loader.name, loader))
loader.exec_module(audit)


def probe():
    return {
        "observations": {"timezone_offsets": [0, 0], "host_resources": {"tmp_identity": [1, 13]}},
        "checks": {name: {"status": "pass", "detail": "verified"} for name in audit.CHECKS},
    }


def snapshot():
    direct = {"state": "running", "image_id": "new", "checks": probe()["checks"],
              "observations": {key: {"matches": True} for key in audit.SCOPES}}
    old = deepcopy(direct)
    old["observations"]["configured"]["matches"] = False
    return {"schema": audit.SCHEMA, "versions": {"podman": "1"}, "host": probe(),
            "apps": {"claude": {"legacy": old, "direct": direct}}}


def inspection(status):
    return {
        "Id": "container-id", "Image": "image-id", "State": {"Status": status, "Pid": 21, "StartedAt": "start"},
        "HostConfig": {"PidMode": "host", "IpcMode": "host", "NetworkMode": "host", "UTSMode": "private",
                       "CgroupMode": "private", "PidsLimit": 2048, "ReadonlyRootfs": False, "Privileged": True},
        "Config": {"WorkingDir": "/private/project", "Hostname": "private-host", "Env": ["TOKEN=secret", "LANG=en"],
                   "Labels": {"dev-machine-setup.versions": "CLAUDE_VERSION=2.1 SOME_TOKEN=secret"}},
        "Mounts": [{"Destination": "/usr/local/share/fonts/host-system", "Source": "/usr/share/fonts",
                    "RW": False, "Type": "bind"},
                   {"Destination": "/mnt/private-project", "Source": "/private/source", "Type": "bind", "RW": True}],
    }


def completed(code=0, stdout=""):
    return subprocess.CompletedProcess([], code, stdout, "")


class Capture(unittest.TestCase):
    def capture_one(self):
        return audit.container_snapshot("claude", "claude", "probe source", [0, 0], {}, ["LANG"])

    def test_absent_is_distinct_from_inspect_failure(self):
        with patch.object(audit, "run", return_value=completed(1)) as run:
            self.assertEqual(self.capture_one(), {"state": "absent"})
            self.assertEqual(run.call_count, 1)
        with patch.object(audit, "run", return_value=completed(125)), self.assertRaises(ValueError):
            self.capture_one()

    def test_stopped_container_inspected_without_exec_or_start(self):
        with patch.object(audit, "run", side_effect=[completed(), completed(stdout=json.dumps([inspection("exited")]))]) as run:
            data = self.capture_one()
        self.assertEqual(run.call_count, 2)
        self.assertEqual(data["state"], "exited")
        self.assertEqual(data["app_version"], "2.1")
        self.assertEqual(set(data["observations"]), {"configured"})
        for private in ("private-project", "private/source", "private-host", "private/project", "secret", "TOKEN"):
            self.assertNotIn(private, json.dumps(data))
        self.assertEqual(data["observations"]["configured"]["env_present"], ["LANG"])

    def test_overwritten_app_environment_is_unobserved(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            proc = root / "123"
            proc.mkdir()
            env = proc / "environ"
            for contents in (b"", b"\0" * 80, b"Electron Main\0"):
                env.write_bytes(contents)
                observed = audit.process_observations(123, ["DISPLAY"], root)
                self.assertIn("env_unobserved", observed)
                self.assertNotIn("env_present", observed)
            for contents, expected in ((b"A=B\0", []), (b"DISPLAY=:0\0", ["DISPLAY"])):
                env.write_bytes(contents)
                self.assertEqual(audit.process_observations(123, ["DISPLAY"], root)["env_present"], expected)

    def test_known_mount_source_drift_is_visible(self):
        info = inspection("running")
        old = audit.configured(info, [])
        info["Mounts"][0]["Source"] = "/usr/local/share/fonts"
        self.assertTrue(list(audit.differences(old, audit.configured(info, []))))

    def test_main_process_selected_only_from_the_matching_mount_namespace(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for pid, name, namespace, arguments in (
                (100, "init", 1, b"/entrypoint"),
                (101, "ChatGPT", 2, b"/bin/chatgpt"),  # other backend
                (102, "ChatGPT", 1, b"/bin/chatgpt\0--type=renderer"),
                (103, "ChatGPT", 1, b"/bin/chatgpt"),
            ):
                proc = root / str(pid)
                (proc / "ns").mkdir(parents=True)
                (proc / "ns/mnt").symlink_to(f"mnt:[{namespace}]")
                (proc / "comm").write_text(name)
                (proc / "cmdline").write_bytes(arguments)
            with patch.object(audit, "process_observations", return_value={}) as observe:
                self.assertEqual(audit.app_process(100, "chatgpt", [], root)["state"], "observed")
                observe.assert_called_once_with(103, [])
            (root / "103/comm").write_text("another-app")
            self.assertEqual(audit.app_process(100, "chatgpt", [], root)["state"], "no_matching_process")

    def test_running_uses_desktop_uid_and_container_id_and_rejects_restart(self):
        info = inspection("running")
        records = []
        def run(args, stdin=None):
            records.append((args, stdin))
            if args[1] == "exec":
                return completed(stdout=json.dumps(probe()))
            if args[2] == "inspect":
                return completed(stdout=json.dumps([info]))
            return completed()
        with patch.object(audit, "run", side_effect=run), patch.object(audit, "app_process", return_value={}), \
             patch.object(audit, "process_observations", return_value={}):
            data = self.capture_one()
            command, source = next((args, stdin) for args, stdin in records if args[1] == "exec")
            self.assertEqual(command[:7], ["podman", "exec", "-i", "--user",
                             f"{audit.os.getuid()}:{audit.os.getgid()}", "container-id", "python3"])
            self.assertEqual(source, "probe source")
            self.assertNotIn("tmp_identity", json.dumps(data))
        second = deepcopy(info)
        second["Id"] = "replacement"
        with patch.object(audit, "run", side_effect=[completed(), completed(stdout=json.dumps([info])),
                          completed(stdout=json.dumps(probe())), completed(stdout=json.dumps([second]))]), \
             patch.object(audit, "app_process", return_value={}), patch.object(audit, "process_observations", return_value={}), \
             self.assertRaisesRegex(ValueError, "changed during capture"):
            self.capture_one()


class Review(unittest.TestCase):
    def review(self, base, current):
        with redirect_stdout(io.StringIO()) as stream:
            code = audit.compare(base, current)
        return code, stream.getvalue()

    def test_metadata_and_retired_legacy_do_not_cause_behavioral_drift(self):
        before = snapshot()
        after = deepcopy(before)
        after["versions"]["podman"] = "2"
        after["apps"]["claude"]["direct"]["image_id"] = "replacement"
        after["apps"]["claude"]["legacy"] = {"state": "absent"}
        code, text = self.review(before, after)
        self.assertEqual(code, 0)
        self.assertIn("historical reference", text)

    def test_host_account_label_preserves_lookup_differences(self):
        before = snapshot()
        after = deepcopy(before)
        for data, account in ((before, "first-user"), (after, "second-user")):
            data["host"]["observations"]["user"] = account
            for side in data["apps"]["claude"].values():
                side["observations"]["desktop_user_exec"]["user"] = account
        audit.label_host_account(before)
        audit.label_host_account(after)
        self.assertEqual(self.review(before, after)[0], 0)
        self.assertEqual(before["host"]["observations"]["user"], "$HOST_USER")
        obs = after["apps"]["claude"]["direct"]["observations"]["desktop_user_exec"]
        obs["user"] = "image-user"
        audit.label_host_account(after)
        self.assertEqual(self.review(before, after)[0], 3)
        self.assertEqual(obs["user"], "image-user")
        obs["user"] = None
        self.assertEqual(self.review(before, after)[0], 3)

    def test_only_changed_observations_report_sorted_drift(self):
        before = snapshot()
        after = deepcopy(before)
        obs = after["apps"]["claude"]["direct"]["observations"]["configured"]
        del obs["matches"]
        obs["added_key"] = True
        code, text = self.review(before, after)
        self.assertEqual(code, 3)
        self.assertLess(text.index("added_key"), text.index("matches:"))
        self.assertIn("<absent>", text)

    def test_required_failure_independent_of_review_and_prior_failure(self):
        before = snapshot()
        before["apps"]["claude"]["direct"]["checks"]["font_return"] = {"status": "fail", "detail": "missing glyph"}
        after = deepcopy(before)
        after["apps"]["claude"]["direct"]["observations"]["configured"]["matches"] = False
        code, text = self.review(before, after)
        self.assertEqual(code, 1)
        self.assertIn("missing glyph", text)
        self.assertIn("Observation drift (1)", text)
        with redirect_stdout(io.StringIO()) as stream:
            audit.pair_report(after)
        self.assertIn('checks.font_return: "pass" -> "fail"', stream.getvalue())

    def test_missing_direct_runtime_and_unobserved_checks_are_incomplete(self):
        for direct in ({"state": "absent"}, {"state": "exited", "observations": {"configured": {"matches": True}}}):
            with self.subTest(direct=direct):
                before = snapshot()
                after = deepcopy(before)
                after["apps"]["claude"]["direct"] = direct
                self.assertEqual(self.review(before, after)[0], 4)
        before = snapshot()
        after = deepcopy(before)
        direct = after["apps"]["claude"]["direct"]
        del direct["observations"]["entrypoint_process"]
        self.assertEqual(self.review(before, after)[0], 4)
        direct["checks"]["ssh_agent"] = {"status": "unobserved", "detail": "missing client"}
        self.assertIn("missing client", self.review(before, after)[1])


if __name__ == "__main__":
    unittest.main()
