#!/usr/bin/env python3
"""Tests for claude-host-trial with stub podman and xdg-mime commands."""

import io
import os
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().with_name("claude-host-trial")
ACTIVE, LATEST = "a" * 64, "b" * 64
PODMAN = f"""#!/bin/bash
echo "$*" >> "$STUB/podman.log"
if [[ $1 == image ]]; then
    case ${{@: -1}} in
        {ACTIVE}) echo {ACTIVE} ;;
        localhost/claude-desktop:latest) echo {LATEST} ;;
        *) exit 125 ;;
    esac
else
    [[ ! -e $STUB/fail ]] || exit 1
    cat "$STUB/app.tar"
fi
"""
XDG_MIME = """#!/bin/bash
if [[ $1 == query ]]; then cat "$STUB/handler" 2>/dev/null; exit 0; fi
printf %s "$2" > "$STUB/handler"
"""
SYSTEMCTL = """#!/bin/bash
cat "$STUB/session" 2>/dev/null
"""
SYSTEMD_RUN = """#!/bin/bash
echo "service: $*"
"""


class HostTrial(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        stub = self.dir / "bin"
        stub.mkdir()
        for name, text in (
            ("podman", PODMAN),
            ("xdg-mime", XDG_MIME),
            ("systemctl", SYSTEMCTL),
            ("systemd-run", SYSTEMD_RUN),
        ):
            (stub / name).write_text(text)
            (stub / name).chmod(0o755)
        self.env = {
            "PATH": f"{stub}:/usr/bin:/usr/sbin",
            "HOME": str(self.dir),
            "STUB": str(self.dir),
            "WAYLAND_DISPLAY": "wayland-0",
            "CONTAINERENV": str(self.dir / "containerenv"),
        }
        self.state = self.dir / ".local/state/dev-machine-setup"
        self.root = self.state / "claude-host-trial"
        self.python = Path(os.path.realpath("/usr/bin/python3")).read_bytes()
        self.image(b'#!/bin/bash\nprintf "%s\\n" "$@"\necho "config=${XDG_CONFIG_HOME-unset}"\n')

    def image(self, main, library=None):
        files = {
            "claude-desktop": main,
            "chrome-sandbox": b"helper",
            "resources/tool": library or self.python,
        }
        with tarfile.open(self.dir / "app.tar", "w") as tar:
            for name, data in files.items():
                info = tarfile.TarInfo(f"./{name}")
                info.size = len(data)
                info.mode = 0o4755 if name == "chrome-sandbox" else 0o755
                tar.addfile(info, io.BytesIO(data))

    def call(self, *args, **options):
        return subprocess.run(
            [SCRIPT, *args], env=self.env, text=True, capture_output=True, timeout=20, **options
        )

    def start_trial(self):
        self.image(self.python)
        self.assertEqual(self.call("check").returncode, 0)
        app = self.root / "apps" / LATEST / "claude-desktop-host"
        process = subprocess.Popen(
            [app, "-c", "import time; print(flush=True); time.sleep(60)"], stdout=subprocess.PIPE
        )
        self.addCleanup(lambda: (process.kill(), process.wait(), process.stdout.close()))
        process.stdout.readline()
        return process

    def test_run_uses_separate_profile_and_clean_environment(self):
        result = self.call("run", "--extra")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.splitlines(),
            [f"--user-data-dir={self.root}/profile", "--extra", "config=unset"],
        )
        app = self.root / "apps" / LATEST
        self.assertFalse((app / "claude-desktop").exists())
        self.assertEqual((app / "chrome-sandbox").stat().st_mode & 0o7000, 0)

    def test_run_over_ssh_uses_the_desktop_session(self):
        del self.env["WAYLAND_DISPLAY"]
        result = self.call("run")
        self.assertEqual(result.returncode, 1)
        self.assertIn("log in to GNOME", result.stderr)
        self.assertEqual(result.stdout, "")
        (self.dir / "session").write_text("LANG=C\nWAYLAND_DISPLAY=wayland-0\n")
        result = self.call("run", "--extra")
        self.assertEqual(result.returncode, 0, result.stderr)
        app = self.root / "apps" / LATEST / "claude-desktop-host"
        self.assertEqual(
            result.stdout.strip(),
            "service: --user --collect --quiet -- "
            f"{app} --user-data-dir={self.root}/profile --extra",
        )

    def test_prefers_deployed_image_and_copies_once(self):
        (self.state / "claude-desktop").mkdir(parents=True)
        (self.state / "claude-desktop/images").write_text(f"{ACTIVE} {LATEST} -\n")
        for _ in range(2):
            self.assertEqual(self.call("check").returncode, 0)
        self.assertEqual([p.name for p in (self.root / "apps").iterdir()], [ACTIVE])
        log = (self.dir / "podman.log").read_text().splitlines()
        self.assertEqual(sum(line.startswith("run ") for line in log), 1)

    def test_failed_copy_leaves_nothing(self):
        (self.dir / "fail").touch()
        self.assertNotEqual(self.call("check").returncode, 0)
        self.assertEqual(list((self.root / "apps").iterdir()), [])

    def test_missing_library_stops_the_run(self):
        broken = self.python.replace(b"libc.so.6\0", b"libq.so.6\0")
        self.assertNotEqual(broken, self.python)
        self.image(b"#!/bin/bash\necho started\n", broken)
        result = self.call("run")
        self.assertEqual(result.returncode, 1)
        self.assertIn("libq.so.6", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_refuses_container_shell(self):
        (self.dir / "containerenv").touch()
        result = self.call("run")
        self.assertEqual(result.returncode, 1)
        self.assertIn("container shell", result.stderr)

    def test_sign_in_restores_previous_handler(self):
        self.assertIn("start the trial first", self.call("sign-in").stderr)
        self.start_trial()
        current = self.dir / "handler"
        current.write_text("claude.desktop")
        entry = self.dir / ".local/share/applications/claude-host-trial.desktop"
        for interrupt in (False, True):
            with self.subTest(interrupt=interrupt), subprocess.Popen(
                [SCRIPT, "sign-in"], env=self.env, text=True,
                stdin=subprocess.PIPE, stderr=subprocess.PIPE,
            ) as process:
                self.assertIn("press Enter", process.stderr.readline())
                self.assertEqual(current.read_text(), "claude-host-trial.desktop")
                self.assertIn(f"Exec={SCRIPT} open-link %u", entry.read_text())
                if interrupt:
                    process.terminate()
                    process.wait(timeout=10)
                else:
                    process.communicate("\n", timeout=10)
                self.assertEqual(current.read_text(), "claude.desktop")
                self.assertFalse(entry.exists())

    def test_sign_in_without_previous_handler(self):
        self.start_trial()
        config = self.dir / ".config/mimeapps.list"
        config.parent.mkdir()
        kept = "[Default Applications]\nx-scheme-handler/other=o.desktop\n"
        config.write_text(kept + "x-scheme-handler/claude=claude-host-trial.desktop\n")
        self.assertEqual(self.call("sign-in", input="\n").returncode, 0)
        self.assertEqual(config.read_text(), kept)

    def test_finds_the_app_through_a_symlinked_home(self):
        process = self.start_trial()
        alias = self.dir / "alias"
        alias.symlink_to(self.dir)
        self.env["HOME"] = str(alias)
        self.assertEqual(self.call("sign-in", input="\n").returncode, 0)
        self.assertEqual(self.call("remove").returncode, 1)
        process.kill()
        process.wait()
        self.assertEqual(self.call("remove").returncode, 0)
        self.assertFalse(self.root.exists())

    def test_open_link_rejects_other_arguments(self):
        for link in ("--no-sandbox", "https://example.com"):
            self.assertEqual(self.call("open-link", link).returncode, 1)

    def test_remove_waits_for_the_app(self):
        process = self.start_trial()
        self.assertEqual(self.call("remove").returncode, 1)
        self.assertTrue(self.root.exists())
        process.kill()
        process.wait()
        self.assertEqual(self.call("remove").returncode, 0)
        self.assertFalse(self.root.exists())


if __name__ == "__main__":
    unittest.main()
