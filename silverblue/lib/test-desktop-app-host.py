"""Tests for apps copied out of their image and run on the host."""

import importlib.util
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import time
import unittest

LIB = Path(__file__).resolve().parent


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), LIB / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    __import__("sys").modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


host = load("desktop-app-host")
idle = load("desktop-app-idle")
tray = load("desktop-app-tray-quit")

# Runs the real installer code. Only podman, the tray and notifications are
# replaced; the "app" is a copy of sleep, so its processes are real.
HARNESS = r'''
set -euo pipefail
source "$LIB/desktop-app.sh"
source "$LIB/podman-desktop-deploy.sh"
app_id=test-desktop
app_name=Test
app_entry=/usr/local/bin/test-gui
app_runtime=host
app_host_tree=/opt/test
app_host_binary=test-app
app_wayland_flags=(--wayland)
app_auto_stop=yes
image=localhost/test:latest
container=test
resolve_latest() { latest=new; }
up_to_date() { return 0; }
pin_image_container() { :; }
app_running() { return 1; }
container_image_id() { return 0; }
desktop_running_id() { printf '%s\n' "${RUNNING:-}"; }
desktop_podman_options() { desktop_options=(); desktop_runtime_dir="$XDG_STATE_HOME"; }
desktop_install_launcher() { :; }
desktop_schedule_relaunch() { echo relaunch >> "$XDG_STATE_HOME/log"; }
desktop_can_auto_stop() { [[ "${IDLE:-}" == yes ]]; }
notify() { printf 'notify %s\n' "$1" >> "$XDG_STATE_HOME/log"; }
python3() {
    if [[ "$*" == *tray-quit* ]]; then return 1; fi
    if [[ "$*" == *" check "* && "${INCOMPATIBLE:-}" == yes ]]; then return 3; fi
    command python3 "$@"
}
podman() {
    printf 'podman %s\n' "$*" >> "$XDG_STATE_HOME/log"
    case "$1 $2" in
        "image inspect") printf '%s\n' "$CANDIDATE" ;;
        "image exists"|"container inspect") ;;
        "tag "*|"untag "*|"wait "*|"stop "*) ;;
        "run -d") ;;
        run*)
            local tool="" tree="" arg last="" id=""
            for arg in "$@"; do
                case "$last" in --entrypoint) tool="$arg" ;; -C) tree="$arg" ;; esac
                if [[ "$last" == "$tool" && -n "$tool" && -z "$id" ]]; then id="$arg"; fi
                last="$arg"
            done
            if [[ "$tool" == du ]]; then echo "${SIZE:-1}	x"; return; fi
            command tar -C "$IMAGES/$id$tree" -cf - .
            ;;
        *) return 99 ;;
    esac
}
desktop_app_main "$@"
'''


class HostDeploymentTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name).resolve()
        self.state = self.base / "state"
        self.state.mkdir()
        self.app = self.state / "dev-machine-setup/test-desktop"
        self.log = self.state / "log"
        for image in ("one", "two"):
            for tree, binary in (("opt/test", "test-app"), ("opt/google/chrome", "chrome")):
                path = self.base / "images" / image / tree
                path.mkdir(parents=True)
                shutil.copy(shutil.which("sleep", path="/usr/bin"), path / binary)
                (path / "version").write_text(image)
            script = self.base / "images" / image / "opt/google/chrome/google-chrome"
            script.write_text('#!/bin/sh\necho "chrome $*"\n')
            script.chmod(0o755)
            helper = self.base / "images" / image / "opt/test/chrome-sandbox"
            helper.write_text("helper")
            helper.chmod(0o4755)

    def run_mode(self, *args, code=0, candidate="one", state=None, **env):
        clean = {k: v for k, v in os.environ.items() if k not in ("WAYLAND_DISPLAY", "ELECTRON_RUN_AS_NODE")}
        result = subprocess.run(
            ["bash", "-c", HARNESS, "test-desktop-install", *args], text=True, capture_output=True,
            env={**clean, "LIB": str(LIB), "XDG_STATE_HOME": str(state or self.state),
                 "IMAGES": str(self.base / "images"), "CANDIDATE": candidate, **env})
        self.assertEqual(result.returncode, code, result.stderr)
        return result

    def start(self, *args):
        process = subprocess.Popen([self.app / "host/app/test-app", *(args or ("60",))])
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return process

    def deployed(self):
        return ((self.app / "images").read_text(), (self.app / "runtime").read_text().strip(),
                (self.app / "host/app/version").read_text())

    def test_deploy_update_and_rollback_replace_the_copy_in_place(self):
        self.run_mode("--deploy")
        self.assertEqual(self.deployed(), ("one - -\n", "host", "one"))
        copies = [line for line in self.log.read_text().splitlines() if line.startswith("podman run --rm")]
        self.assertTrue(copies)
        for line in copies:
            self.assertIn("--log-driver=none", line)
        self.assertEqual((self.app / "host/app/chrome-sandbox").stat().st_mode & 0o6000, 0)
        self.run_mode("--deploy", candidate="two")
        self.assertEqual(self.deployed(), ("two one -\n", "host", "two"))
        self.run_mode("--rollback", candidate="two")
        self.assertEqual(self.deployed(), ("one two two\n", "host", "one"))
        self.assertEqual([p.name for p in self.app.glob("host*")], ["host"])
        # The timer leaves a rolled-back release alone.
        self.run_mode("--if-newer", candidate="two")
        self.assertEqual(self.deployed(), ("one two two\n", "host", "one"))

    def test_symlinked_home_still_finds_the_running_app(self):
        self.run_mode("--deploy")
        alias = self.base / "alias"
        alias.symlink_to(self.state)
        self.start()
        result = self.run_mode("--deploy", candidate="two", code=1, state=alias)
        self.assertIn("is running", result.stderr)
        self.assertEqual(self.deployed(), ("one - -\n", "host", "one"))

    def test_force_asks_the_app_to_exit_and_relaunches_it(self):
        self.run_mode("--deploy")
        process = self.start()
        self.run_mode("--deploy", "--force", candidate="two")
        self.assertEqual(process.wait(5), -signal.SIGTERM)
        self.assertEqual(self.deployed(), ("two one -\n", "host", "two"))
        self.assertIn("relaunch", self.log.read_text())

    def test_timer_waits_for_an_idle_app(self):
        self.run_mode("--deploy")
        process = self.start()
        self.run_mode("--if-newer", candidate="two")
        self.assertIsNone(process.poll())
        self.assertEqual(self.deployed()[2], "one")
        self.run_mode("--if-newer", candidate="two", IDLE="yes")
        self.assertEqual(process.wait(5), -signal.SIGTERM)
        self.assertEqual(self.deployed()[2], "two")

    def test_incompatible_release_leaves_the_running_app_alone_and_is_not_retried(self):
        self.run_mode("--deploy")
        process = self.start()
        self.run_mode("--if-newer", candidate="two", IDLE="yes", INCOMPATIBLE="yes", code=1)
        self.assertIsNone(process.poll())
        self.assertEqual(self.deployed(), ("one - two\n", "host", "one"))
        self.assertIn("notify Test update not installed", self.log.read_text())
        self.run_mode("--if-newer", candidate="two", IDLE="yes", INCOMPATIBLE="yes")
        self.assertEqual([p.name for p in self.app.glob("host*")], ["host"])

    def test_deploy_needs_free_disk_space(self):
        result = self.run_mode("--deploy", code=1, SIZE=str(10**12))
        self.assertIn("not enough disk space", result.stderr)
        self.assertFalse((self.app / "images").exists())

    def test_container_deployment_moves_to_the_host_with_the_timer(self):
        self.app.mkdir(parents=True)
        (self.app / "images").write_text("one - -\n")
        # Until then, the launcher keeps using the container.
        self.run_mode("--launch")
        self.assertIn("podman run -d --rm --name test-desktop-gui", self.log.read_text())
        self.run_mode("--if-newer", RUNNING="one")
        self.assertFalse((self.app / "runtime").exists())
        self.run_mode("--if-newer")
        self.assertEqual(self.deployed(), ("one - -\n", "host", "one"))

    def test_container_choice_survives_updates_until_the_next_plain_deploy(self):
        self.run_mode("--deploy")
        self.run_mode("--deploy", "--container")
        self.assertEqual((self.app / "runtime").read_text(), "container\n")
        self.assertFalse((self.app / "host").exists())
        self.run_mode("--if-newer", candidate="two")
        self.assertEqual((self.app / "images").read_text(), "two one -\n")
        self.assertEqual((self.app / "runtime").read_text(), "container\n")
        self.run_mode("--deploy", candidate="two")
        self.assertEqual(self.deployed(), ("two one -\n", "host", "two"))
        self.run_mode("--if-newer", "--container", code=2)

    def replace_app(self, text):
        for image in ("one", "two"):
            path = self.base / "images" / image / "opt/test/test-app"
            path.write_text(text)
            path.chmod(0o755)

    def test_launch_adds_wayland_arguments_and_restores_a_missing_copy(self):
        self.replace_app('#!/bin/sh\necho "app $* node=${ELECTRON_RUN_AS_NODE-unset}"\n')
        # A script isn't an ELF file, so skip the library check's file scan.
        with (self.base / "images/one/opt/test/tool").open("wb") as stream:
            stream.write(Path("/usr/bin/true").read_bytes())
        self.run_mode("--deploy")
        result = self.run_mode("--launch", "test://link", WAYLAND_DISPLAY="wayland-0", ELECTRON_RUN_AS_NODE="1")
        self.assertEqual(result.stdout, "app --wayland test://link node=unset\n")
        shutil.rmtree(self.app / "host")
        self.assertEqual(self.run_mode("--launch", candidate="two").stdout, "app  node=unset\n")
        self.assertEqual((self.app / "host/image-id").read_text(), "one\n")

    def test_bundled_chrome_is_copied_launched_and_blocks_deployment(self):
        self.run_mode("--deploy", app_bundled_chrome="yes")
        self.assertEqual(self.run_mode("--exec", "google-chrome", "url", app_bundled_chrome="yes").stdout, "chrome url\n")
        self.start()
        result = self.run_mode("--launch-chrome", app_bundled_chrome="yes")
        self.assertEqual(result.stdout, "chrome --no-default-browser-check\n")
        url = "https://chromewebstore.google.com/detail/x"
        opened = subprocess.run([self.app / "host/bin/xdg-open", url], text=True, capture_output=True)
        self.assertEqual(opened.stdout, f"chrome {url}\n")

        chrome = subprocess.Popen([self.app / "host/chrome/chrome", "60"])
        self.addCleanup(chrome.wait)
        self.addCleanup(chrome.kill)
        self.run_mode("--deploy", candidate="two", code=1, app_bundled_chrome="yes")
        self.run_mode("--deploy", "--force", candidate="two", app_bundled_chrome="yes")
        self.assertEqual(chrome.wait(5), -signal.SIGTERM)

    def test_main_process_excludes_helpers_and_node_children(self):
        self.run_mode("--deploy")
        root, binary = str(self.app / "host"), "test-app"
        node = subprocess.Popen([f"{root}/app/{binary}", "60"], env={"ELECTRON_RUN_AS_NODE": "1"})
        renderer = subprocess.Popen(["test-app --type=renderer", "60"], executable=f"{root}/app/{binary}")
        for process in (node, renderer):
            self.addCleanup(process.wait)
            self.addCleanup(process.kill)
        time.sleep(0.2)
        self.assertEqual(host.main_processes(root, binary), {})
        main = self.start()
        time.sleep(0.2)
        self.assertEqual(host.main_processes(root, binary), {"app": main.pid})


class LibraryCheckTests(unittest.TestCase):
    def test_reports_missing_libraries_except_optional_ones(self):
        with tempfile.TemporaryDirectory() as directory:
            tree = Path(directory)
            # An executable that names a C library this host doesn't have.
            broken = Path("/usr/bin/true").read_bytes().replace(b"libc.so.6\0", b"libq.so.6\0")
            for name in ("addon.node", "libqt5_shim.so"):
                (tree / name).write_bytes(broken)
                (tree / name).chmod(0o755)
            command = [LIB / "desktop-app-host.py", "check", tree]
            result = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(result.returncode, host.INCOMPATIBLE, result.stderr)
            self.assertIn("addon.node: libq.so.6 => not found", result.stderr)
            self.assertNotIn("libqt5_shim", result.stderr)
            (tree / "addon.node").unlink()
            shutil.copy("/usr/bin/true", tree / "app")
            self.assertEqual(subprocess.run(command, capture_output=True).returncode, 0)


class HostIdleTests(unittest.TestCase):
    def test_collects_descendants_cgroup_and_own_programs(self):
        with tempfile.TemporaryDirectory() as directory:
            proc, cgroup = Path(directory) / "proc", Path(directory) / "cgroup"
            (cgroup / "app").mkdir(parents=True)
            (cgroup / "app/cgroup.procs").write_text("10\n40\n")
            for pid, ppid, exe in ((10, 1, "/r/host/app/ChatGPT"), (20, 10, "/usr/bin/bash"),
                                   (30, 20, "/usr/bin/git"), (40, 1, "/usr/bin/daemon"),
                                   (50, 1, "/r/host/chrome/chrome"), (60, 1, "/usr/bin/other"),
                                   (70, 1, "/r/hostile")):
                entry = proc / str(pid)
                entry.mkdir(parents=True)
                (entry / "stat").write_text(f"{pid} (x) S {ppid} 0")
                (entry / "cgroup").write_text("0::/app\n")
                (entry / "cmdline").write_bytes(b"x\0")
                (entry / "exe").symlink_to(exe)
            procs = idle.collect_host_processes(10, "/r/host", proc, cgroup)
            self.assertEqual(sorted(procs), [10, 20, 30, 40, 50])
            self.assertEqual(idle.check_chatgpt(10, procs, Path(directory) / "none")[1],
                             "bundled Chrome is running (x PID 50)")


class HostTrayTests(unittest.TestCase):
    def test_exited_but_unreaped_process_is_not_running(self):
        process = subprocess.Popen(["sleep", "60"])
        self.assertTrue(tray.host_process_is_running(process.pid))
        process.kill()
        time.sleep(0.2)
        self.assertFalse(tray.host_process_is_running(process.pid))
        process.wait()
        self.assertFalse(tray.host_process_is_running(process.pid))


if __name__ == "__main__":
    unittest.main()
