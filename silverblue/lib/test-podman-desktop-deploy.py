"""Direct Podman activation, launch routing, and rollback tests."""

import os
from pathlib import Path
import re
import socket
import subprocess
import tempfile
import unittest


LIB = Path(__file__).resolve().parent
HARNESS = r'''
set -euo pipefail
source "$LIB/desktop-app.sh"
source "$LIB/podman-desktop-deploy.sh"
app_id=test-desktop
app_name=Test
app_entry=/usr/local/bin/test-gui
app_running() { return 1; }
image_id() { printf '%s\n' "${CANDIDATE:-}"; }
container_image_id() { return 0; }
desktop_running_id() { printf '%s\n' "${RUNNING:-}"; }
desktop_podman_options() {
    desktop_options=(--pull=never)
    desktop_runtime_dir="$XDG_STATE_HOME"
}
desktop_install_launcher() { [[ "${INVALID:-}" != "$1" ]]; }
desktop_try_tray_quit() { return 1; }
desktop_schedule_relaunch() { printf '%s\n' "relaunch:${DESKTOP_RELAUNCH_DELAY:-5}" >> "$XDG_STATE_HOME/relaunch.log"; }
command() {
    if [[ "$*" == "-v distrobox" ]]; then
        [[ "${WITHOUT_DISTROBOX:-}" != yes ]]
        return
    fi
    builtin command "$@"
}
podman() {
    printf '%s\n' "$*" >> "$XDG_STATE_HOME/podman.log"
    case "$1" in
        container)
            [[ "$2" == inspect && "${!#}" == test-desktop-gui ]] || return 99
            printf '%s\n' "${STALE:-}"
            ;;
        rm) [[ -n "${STALE:-}" ]] && unset STALE ;;
        run)
            [[ -z "${STALE:-}" ]] || return 125
            mkdir -p "$desktop_temp/cache/pkg"
            touch "$desktop_temp/cache/pkg/file"
            chmod 0555 "$desktop_temp/cache/pkg"
            ;;
        image|tag|exec|wait|stop) return 0 ;;
        *) return 99 ;;
    esac
}
buildah() {
    local pins="$XDG_STATE_HOME/buildah-pins"
    mkdir -p "$pins"
    case "$1" in
        inspect)
            local name="${!#}"
            [ -f "$pins/$name" ] || return 1
            cat "$pins/$name"
            ;;
        rm)
            rm -f "$pins/$2"
            ;;
        from)
            printf '%s\n' "$*" >> "$XDG_STATE_HOME/buildah.log"
            # buildah from --pull=never --name NAME TARGET
            printf '%s\n' "$5" > "$pins/$4"
            ;;
        *) return 99 ;;
    esac
}
desktop_app_main "$@"
'''


class DirectDeploymentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state = Path(self.temp.name)
        self.record = self.state / "dev-machine-setup/test-desktop/images"
        self.log = self.state / "podman.log"

    def run_mode(self, *args, expected_code=0, **env):
        result = subprocess.run(
            ["bash", "-c", HARNESS, "test", *args],
            env={**os.environ, "LIB": str(LIB), "XDG_STATE_HOME": str(self.state), **env},
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, expected_code, result.stderr)

    def test_activate_and_rollback_keep_both_immutable_ids(self):
        self.run_mode("--podman", "--deploy", CANDIDATE="first")
        self.assertEqual(self.record.read_text(), "first - -\n")
        self.assertEqual((self.state / "buildah-pins/test-desktop-active-pin").read_text().strip(), "first")
        self.assertFalse((self.state / "buildah-pins/test-desktop-previous-pin").exists())
        self.run_mode("--deploy", CANDIDATE="second")
        self.assertEqual(self.record.read_text(), "second first -\n")
        self.assertEqual((self.state / "buildah-pins/test-desktop-active-pin").read_text().strip(), "second")
        self.assertEqual((self.state / "buildah-pins/test-desktop-previous-pin").read_text().strip(), "first")
        self.run_mode("--rollback")
        self.assertEqual(self.record.read_text(), "first second second\n")
        self.assertEqual((self.state / "buildah-pins/test-desktop-active-pin").read_text().strip(), "first")
        self.assertEqual((self.state / "buildah-pins/test-desktop-previous-pin").read_text().strip(), "second")
        self.assertFalse((self.state / "relaunch.log").exists())

    def test_forced_deploy_schedules_relaunch_only_when_app_was_running(self):
        self.run_mode("--podman", "--deploy", CANDIDATE="first")
        self.assertFalse((self.state / "relaunch.log").exists())
        self.run_mode("--deploy", "--force", CANDIDATE="second", RUNNING="first")
        self.assertEqual((self.state / "relaunch.log").read_text().splitlines(), ["relaunch:5"])

    def test_antigravity_launcher_points_to_exported_icon_after_update_and_rollback(self):
        installer = LIB.parent / "antigravity-desktop/antigravity-desktop-install"
        data = self.state / "desktop data"
        # Use the real installer and launcher writer with two local image stand-ins.
        tools = self.state / "bin"
        tools.mkdir()
        podman = tools / "podman"
        podman.write_text("""#!/bin/sh
case "$1 $2" in
    'image inspect') echo "$CANDIDATE" ;;
    'image exists'|'container inspect'|tag*) ;;
    run*)
        while [ "$1" != "--entrypoint" ]; do shift; done
        printf '%s' "$3" ;;  # podman run ... --entrypoint /bin/sh IMAGE ...
    *) exit 99 ;;
esac
""")
        podman.chmod(0o755)
        pgrep = tools / "pgrep"
        pgrep.write_text("#!/bin/sh\nexit 1\n")
        pgrep.chmod(0o755)
        buildah = tools / "buildah"
        buildah.write_text("#!/bin/sh\nexit 0\n")
        buildah.chmod(0o755)
        icon = data / "icons/hicolor/512x512/apps/antigravity.png"
        entry = data / "applications/antigravity-antigravity-gui.desktop"
        for mode, candidate, expected in (("--deploy", "first", "first"),
                                          ("--deploy", "second", "second"),
                                          ("--rollback", "second", "first")):
            subprocess.run([installer, "--podman", "--container", mode], check=True, capture_output=True,
                           env={**os.environ, "HOME": str(self.state), "XDG_STATE_HOME": str(self.state),
                                "XDG_DATA_HOME": str(data), "PATH": f"{tools}:{os.environ['PATH']}",
                                "CANDIDATE": candidate})
            lines = entry.read_text().splitlines()
            self.assertIn(f"Icon={icon}", lines)
            self.assertIn("StartupWMClass=antigravity-app", lines)
            self.assertEqual(icon.read_text(), expected)

    def test_invalid_candidate_keeps_active_image(self):
        self.run_mode("--podman", "--deploy", CANDIDATE="first")
        self.run_mode("--deploy", CANDIDATE="bad", INVALID="bad", expected_code=1)
        self.assertEqual(self.record.read_text(), "first - -\n")

    def test_running_container_prevents_activation(self):
        self.run_mode("--podman", "--deploy", CANDIDATE="first")
        self.run_mode("--deploy", CANDIDATE="second", RUNNING="first", expected_code=1)
        self.assertEqual(self.record.read_text(), "first - -\n")

    def test_force_deploy_stops_running_container_with_grace_period(self):
        self.run_mode("--podman", "--deploy", CANDIDATE="first")
        self.run_mode("--deploy", "--force", CANDIDATE="second", RUNNING="first")
        self.assertEqual(self.record.read_text(), "second first -\n")
        self.assertIn("stop -t 30 test-desktop-gui", self.log.read_text().splitlines())

    def test_first_deploy_defaults_to_podman_without_distrobox(self):
        self.run_mode("--deploy", CANDIDATE="first", WITHOUT_DISTROBOX="yes")
        self.assertEqual(self.record.read_text(), "first - -\n")

    def test_first_deploy_defaults_to_podman_with_distrobox_installed(self):
        self.run_mode("--deploy", CANDIDATE="first")
        self.assertEqual(self.record.read_text(), "first - -\n")

    def test_launch_and_callback_use_the_active_container(self):
        self.run_mode("--podman", "--deploy", CANDIDATE="first")
        self.run_mode("--launch", CANDIDATE="second")
        self.assertRegex(
            self.log.read_text(),
            r"run -d --rm --name test-desktop-gui --pull=never --env TMPDIR="
            + re.escape(str(self.state))
            + r"/test-desktop\.\S+ --entrypoint /usr/local/bin/test-gui first",
        )
        self.assertIn("wait test-desktop-gui", self.log.read_text().splitlines())
        self.assertEqual(list(self.state.glob("test-desktop.*")), [])
        self.run_mode("--launch", "example://callback", CANDIDATE="second", RUNNING="first")
        self.assertIn(
            "exec -d test-desktop-gui /usr/local/bin/test-gui example://callback",
            self.log.read_text().splitlines(),
        )

    def test_relaunch_removes_stopped_disposable_container_by_id(self):
        self.run_mode("--deploy", CANDIDATE="first")
        self.run_mode("--launch", STALE="old-id")
        lines = self.log.read_text().splitlines()
        self.assertIn("rm --force --filter id=old-id --filter status=stopped --filter status=exited", lines)
        self.assertIn("wait test-desktop-gui", lines)
        self.assertEqual(list(self.state.glob("test-desktop.*")), [])

    def test_chrome_action_starts_app_once_and_reuses_container(self):
        self.run_mode("--deploy", CANDIDATE="first")
        self.run_mode("--launch-chrome", app_bundled_chrome="yes")
        chrome = "exec -d test-desktop-gui google-chrome-stable --no-default-browser-check"
        lines = self.log.read_text().splitlines()
        self.assertIn("--entrypoint /usr/local/bin/test-gui first", lines[-3])
        self.assertEqual(lines[-2:], [chrome, "wait test-desktop-gui"])
        self.run_mode("--launch-chrome", app_bundled_chrome="yes", RUNNING="first")
        self.assertEqual(self.log.read_text().splitlines(), lines + [chrome])

    def test_command_runs_in_active_container_with_stdin(self):
        self.run_mode("--exec", "tool", "--flag", RUNNING="first")
        self.assertIn("exec -i test-desktop-gui tool --flag", self.log.read_text().splitlines())

    def test_command_requires_running_container(self):
        self.run_mode("--exec", "tool", expected_code=1)
        self.assertFalse(self.log.exists())


class RuntimeOptionsTests(unittest.TestCase):
    def test_host_fontconfig_cache_selection(self):
        with tempfile.TemporaryDirectory() as directory:
            primary = Path(directory) / "fedora"
            alternate = Path(directory) / "ubuntu"
            primary.mkdir()
            alternate.mkdir()
            for source in (None, alternate, primary):
                if source is not None:
                    (source / "example-le64.cache-9").touch()
                result = subprocess.check_output(
                    ["bash", "-ec", 'source "$1"; desktop_options=(); desktop_fontconfig_cache_options "$2" "$3"; '
                     'printf "%s\\n" "${desktop_options[@]}"', "runtime-test",
                     str(LIB / "podman-desktop-runtime.sh"), str(primary), str(alternate)], text=True)
                expected = []
                for destination in ("/usr/lib/fontconfig/cache", "/var/cache/fontconfig"):
                    if source is None:
                        expected.extend(("--tmpfs", f"{destination}:ro,notmpcopyup"))
                    else:
                        expected.extend(("--volume", f"{source}:{destination}:ro"))
                self.assertEqual(result.splitlines(), expected)

    def test_rootless_desktop_defaults_share_host_namespaces_and_devices(self):
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run(
                [
                    "bash",
                    "-c",
                    '''
set -euo pipefail
source "$1"
systemctl() { return 1; }
desktop_podman_options "" example
printf '%s\\n' "${desktop_options[@]}"
''',
                    "runtime-test",
                    str(LIB / "podman-desktop-runtime.sh"),
                ],
                env={**os.environ, "HOME": directory, "XDG_RUNTIME_DIR": directory, "SSH_AUTH_SOCK": "", "DISPLAY": ":0"},
                check=True,
                capture_output=True,
                text=True,
            )
        options = result.stdout.splitlines()
        for option in ("--userns=keep-id", "--pid=host", "--ipc=host", "--privileged", "--pids-limit=-1", "--tz=local"):
            self.assertIn(option, options)
        pairs = list(zip(options, options[1:]))
        for key in ("TZ", "LANG", "LANGUAGE", "LC_ALL", "LC_TIME", "LC_CTYPE", "LC_MESSAGES"):
            self.assertIn(("--env", key), pairs)
        resolved = str(Path(directory).resolve())
        for path in (resolved, "/tmp"):
            self.assertIn(("--mount", f"type=bind,src={path},dst={path},bind-propagation=rslave"), pairs)
        self.assertFalse(any(flag == "--tmpfs" and value.startswith("/tmp:") for flag, value in pairs))
        self.assertFalse(any("/tmp/.X11-unix" in value for value in options))
        expected_media = set()
        for mount in ("/media", "/run/media", "/mnt"):
            if Path(mount).is_dir():
                canonical = str(Path(mount).resolve())
                expected_media.add(("--volume", f"{canonical}:{mount}:rslave"))
                if canonical != mount:
                    expected_media.add(("--volume", f"{canonical}:{canonical}:rslave"))
        for expected in expected_media:
            self.assertIn(expected, pairs)
        self.assertEqual(options[options.index("--volume") + 1], "/dev:/dev:rslave")
        self.assertEqual(options[options.index("--group-add") + 1], "keep-groups")
        self.assertFalse(any(option.startswith("--shm-size") for option in options))
        for directory in ("/usr/share/fonts", "/usr/local/share/fonts"):
            if Path(directory).is_dir():
                expected = ("--volume", f"{directory}:{directory}:ro")
            else:
                expected = ("--tmpfs", f"{directory}:ro,notmpcopyup,mode=0555")
            self.assertIn(expected, list(zip(options, options[1:])))


class MachineIdTests(unittest.TestCase):
    def test_deployment_host_supplies_both_machine_id_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "machine-id"
            for value in ("", "uninitialized", "0" * 32, "abc123ef" * 4):
                source.write_text(value + "\n")
                result = subprocess.run(["bash", "-c", 'source "$1"; desktop_options=(); '
                                         'desktop_machine_id_options "$2/missing" "$2/machine-id"; '
                                         'for arg in "${desktop_options[@]}"; do echo "$arg"; done',
                                         "machine-id-test", str(LIB / "podman-desktop-runtime.sh"), directory],
                                        check=True, capture_output=True, text=True)
                expected = ["--volume", f"{source}:/etc/machine-id:ro",
                            "--volume", f"{source}:/var/lib/dbus/machine-id:ro"] if value == "abc123ef" * 4 else []
                self.assertEqual(result.stdout.splitlines(), expected)


class AgentSocketTests(unittest.TestCase):
    def test_session_agent_is_forwarded_even_when_launcher_has_no_agent(self):
        with tempfile.TemporaryDirectory() as directory, socket.socket(socket.AF_UNIX) as agent:
            path = Path(directory) / "agent.sock"
            agent.bind(str(path))
            result = self.agent_options(directory, path, session=True)
            self.assertEqual(result, ["--env", f"SSH_AUTH_SOCK={path.resolve()}"])

    def test_agent_outside_runtime_mounts_only_the_socket(self):
        with tempfile.TemporaryDirectory() as directory, socket.socket(socket.AF_UNIX) as agent:
            path = Path(directory) / "agent.sock"
            agent.bind(str(path))
            result = self.agent_options(f"{directory}/runtime", path)
            self.assertEqual(
                result,
                [
                    "--mount",
                    f"type=bind,src={path.resolve()},dst=/run/devsetup-ssh-agent",
                    "--env",
                    "SSH_AUTH_SOCK=/run/devsetup-ssh-agent",
                ],
            )

    def agent_options(self, runtime, path, session=False):
        result = subprocess.run(
            [
                "bash",
                "-c",
                '''
set -euo pipefail
source "$1"
systemctl() { printf 'SSH_AUTH_SOCK=%s\n' "$SESSION_AGENT"; }
desktop_options=()
desktop_ssh_agent_options "$2"
printf '%s\n' "${desktop_options[@]}"
''',
                "agent-test",
                str(LIB / "podman-desktop-runtime.sh"),
                runtime,
            ],
            env={
                **os.environ,
                "SSH_AUTH_SOCK": "" if session else str(path),
                "SESSION_AGENT": str(path) if session else "",
            },
            check=True,
            capture_output=True,
            text=True,
        )
        return result.stdout.splitlines()


class BrowserOpenerTests(unittest.TestCase):
    def test_store_url_opens_in_bundled_chrome(self):
        url = "https://chromewebstore.google.com/detail/chatgpt/example"
        self.assertEqual(self.open_url(url), ["chrome", url])

    def test_other_urls_and_images_without_chrome_use_host_browser(self):
        for url, chrome in [
            ("https://example.com", True),
            ("https://chromewebstore.google.com.example.com/", True),
            ("https://chromewebstore.google.com/detail/chatgpt/example", False),
        ]:
            with self.subTest(url=url, chrome=chrome):
                args = ["host", "--host", "--directory=/usr", "/usr/bin/xdg-open", url]
                self.assertEqual(self.open_url(url, chrome), args)

    def test_shared_relative_file_uses_guest_workdir_and_graphical_session(self):
        with tempfile.TemporaryDirectory() as work:
            name = "fixture with spaces.txt"
            (Path(work) / name).touch()
            args = self.open_url(name, cwd=work, session={"XDG_CURRENT_DESKTOP": "GNOME", "WAYLAND_DISPLAY": "wayland-7"})
            self.assertEqual(args, ["host", "--host", "--directory=/usr", "--env=WAYLAND_DISPLAY=wayland-7",
                                    "--env=XDG_CURRENT_DESKTOP=GNOME", "/usr/bin/xdg-open", str(Path(work) / name)])

    def open_url(self, url, chrome=True, cwd=None, session=None):
        with tempfile.TemporaryDirectory() as directory:
            helpers = [("flatpak-spawn", "host")]
            if chrome:
                helpers.append(("google-chrome-stable", "chrome"))
            for executable, name in helpers:
                path = Path(directory) / executable
                path.write_text(f'#!/bin/sh\nprintf "%s\\n" {name} "$@"\n')
                path.chmod(0o755)
            result = subprocess.run(
                [str(LIB / "podman-desktop-xdg-open"), url],
                env={"PATH": directory, **(session or {})},
                cwd=cwd,
                check=True,
                capture_output=True,
                text=True,
            )
        return result.stdout.splitlines()


if __name__ == "__main__":
    unittest.main()
