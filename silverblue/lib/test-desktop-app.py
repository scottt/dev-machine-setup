"""Lifecycle regression tests; all container/network operations are mocked.

Run: python3 lib/test-desktop-app.py
"""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest


LIB = Path(__file__).resolve().parent
HARNESS = r'''
set -euo pipefail
. "$LIB/desktop-app.sh"
app_name=Test
app_id=test-desktop
app_dir=/unused
image=localhost/test-desktop:latest
container=test
app_process=Test
app_icon=test
latest_versions() { echo VERSION=2; }
installed_versions() { echo VERSION=1; }
image_id() { echo "${LOCAL_IMAGE-new}"; }
container_image_id() { echo "${CONTAINER_IMAGE-old}"; }
app_running() { [ "${RUNNING-no}" = yes ]; }
build_image() { echo build; }
recreate_container() { echo deploy; }
install_timer() { echo timer; }
notify() { echo notify; }
remove_image() { echo cleanup; }
pin_image_container() { :; }
# Remote commands deliberately support images only, never containers.
ssh_source() {
    case "$*" in
    "podman image inspect $image")
        if [[ ${SSH_FAIL-no} == yes ]]; then
            echo 'ssh: Could not resolve image-source' >&2
            return 255
        fi
        echo '[{"Id":"remote","Size":'"${SIZE-0}"',"Labels":{"dev-machine-setup.versions":"VERSION=2"}}]' ;;
    "podman save remote")
        [[ ${DROP-no} == no ]] || return 255
        echo archive ;;
    *) echo "unexpected SSH: $*" >&2; return 99 ;;
    esac
}
podman() {
    case "$*" in
    "load --quiet") [ "$(cat)" = archive ] ;;
    "info --format {{.Store.GraphRoot}}") echo "$LIB" ;;
    "image exists remote") return 0 ;;
    "tag remote $image") echo copy ;;
    *) echo "unexpected podman: $*" >&2; return 99 ;;
    esac
}
desktop_app_main "$@"
'''


class RpmMetadataTests(unittest.TestCase):
    def test_compressed_primary_index(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "repodata").mkdir()
            for ext, encoder in (("gz", "gzip"), ("zst", "zstd")):
                with self.subTest(ext=ext):
                    name = f"primary.xml.{ext}"
                    (root / "repodata/repomd.xml").write_text(
                        '<repomd xmlns="http://linux.duke.edu/metadata/repo">'
                        f'<data type="primary"><location href="{name}"/></data></repomd>'
                    )
                    index = b'<metadata xmlns="http://linux.duke.edu/metadata/common">' + (
                        b'<package><name>app</name><version ver="10" rel="2"/></package>'
                        b'<package><name>app</name><version ver="9" rel="1"/></package>'
                        b'</metadata>'
                    )
                    (root / name).write_bytes(subprocess.check_output([encoder, "-c"], input=index))
                    version = subprocess.check_output(
                        ["bash", "-euo", "pipefail", "-c",
                         '. "$1"; rpm_repo_latest "$2" app', "test",
                         LIB / "desktop-app.sh", root.as_uri()], text=True,
                    )
                    self.assertEqual(version, "10-2\n")


class LifecycleTests(unittest.TestCase):
    def run_mode(self, *args, code=0, stderr=None, **env):
        result = subprocess.run(
            ["bash", "-c", HARNESS, "test", *args],
            env={**os.environ, "LIB": str(LIB), **env},
            text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, code, result.stderr)
        if stderr is not None:
            self.assertEqual(result.stderr.splitlines(), stderr)
        return result.stdout.splitlines()

    def test_build_leaves_running_app_and_timer_alone(self):
        self.assertEqual(self.run_mode("--build", RUNNING="yes"), ["build"])

    def test_build_without_container(self):
        self.assertEqual(self.run_mode("--build", CONTAINER_IMAGE=""), ["build"])

    def test_deploy_only_uses_local_image(self):
        self.assertEqual(self.run_mode("--deploy"), ["deploy"])

    def test_deploy_refuses_running_app(self):
        self.assertEqual(self.run_mode("--deploy", RUNNING="yes", code=1), [])

    def test_force_deploy_closes_running_app(self):
        self.assertEqual(self.run_mode("--deploy", "--force", RUNNING="yes"), ["deploy"])

    def test_deploy_requires_image_even_with_force(self):
        self.assertEqual(self.run_mode("--deploy", "--force", LOCAL_IMAGE="", code=1), [])

    def test_combined_install(self):
        self.assertEqual(self.run_mode(), ["build", "deploy", "timer"])

    def test_combined_install_does_not_close_app_implicitly(self):
        self.assertEqual(self.run_mode(RUNNING="yes", code=1), ["build"])

    def test_combined_force_and_no_timer(self):
        self.assertEqual(self.run_mode("--force", "--no-timer", RUNNING="yes"), ["build", "deploy"])

    def test_unattended_defers_deployment(self):
        self.assertEqual(self.run_mode("--if-newer", RUNNING="yes"), ["build", "notify"])

    def test_unattended_deploys_when_closed(self):
        self.assertEqual(self.run_mode("--if-newer"), ["build", "deploy"])

    def test_pin_image_container_creates_skips_unchanged_and_removes_empty(self):
        with tempfile.TemporaryDirectory() as directory:
            script = r'''
set -euo pipefail
. "$LIB/desktop-app.sh"
pins="$TMPDIR/pins"
mkdir -p "$pins"
podman() {
    case "$*" in
    "image exists img1"|"image exists img2") return 0 ;;
    *) return 1 ;;
    esac
}
buildah() {
    case "$1" in
    inspect)
        name="${!#}"
        [ -f "$pins/$name" ] || return 1
        cat "$pins/$name"
        ;;
    rm)
        echo "rm $2" >> "$TMPDIR/buildah.log"
        rm -f "$pins/$2"
        ;;
    from)
        echo "from $4 $5" >> "$TMPDIR/buildah.log"
        printf '%s\n' "$5" > "$pins/$4"
        ;;
    *) return 99 ;;
    esac
}
pin_image_container test-pin sha256:img1
pin_image_container test-pin img1
pin_image_container test-pin img2
pin_image_container test-pin -
cat "$TMPDIR/buildah.log"
'''
            result = subprocess.run(
                ["bash", "-c", script],
                env={**os.environ, "LIB": str(LIB), "TMPDIR": directory},
                text=True,
                capture_output=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                result.stdout.splitlines(),
                ["rm test-pin", "from test-pin img1", "rm test-pin", "from test-pin img2", "rm test-pin"],
            )

    def test_unattended_auto_stops_when_direct_container_is_idle(self):
        script = HARNESS.replace(
            "app_icon=test\n",
            """app_icon=test
app_entry=/usr/local/bin/test-gui
desktop_pending() { return 0; }
desktop_running_id() { echo "${DIRECT_RUNNING-}"; }
desktop_activate() { echo "deploy:$1"; }
app_can_auto_stop() { [ "${AUTO_STOP-no}" = yes ]; }
""",
        )
        for direct_running, auto_stop, expected in [
            ("old", "yes", ["build", "deploy:yes", "notify"]),
            ("old", "no", ["build", "notify"]),
            ("", "yes", ["build", "notify"]),
        ]:
            with self.subTest(direct_running=direct_running, auto_stop=auto_stop):
                result = subprocess.run(
                    ["bash", "-c", script, "test", "--if-newer"],
                    env={
                        **os.environ,
                        "LIB": str(LIB),
                        "RUNNING": "yes",
                        "DIRECT_RUNNING": direct_running,
                        "AUTO_STOP": auto_stop,
                    },
                    text=True,
                    capture_output=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.splitlines(), expected)

    def test_remote_build_without_any_remote_container_commands(self):
        self.assertEqual(
            self.run_mode("--build", "--from", "image-source", RUNNING="yes", CONTAINER_IMAGE=""),
            ["copy", "cleanup"],
        )

    def test_remote_install_without_any_remote_container_commands(self):
        self.assertEqual(
            self.run_mode("--from", "image-source"), ["copy", "cleanup", "deploy", "timer"]
        )

    def test_unattended_ssh_failure_reports_the_source_error(self):
        self.assertEqual(
            self.run_mode(
                "--if-newer", "--from", "image-source", code=75, SSH_FAIL="yes",
                stderr=[
                    "ssh: Could not resolve image-source",
                    "test-desktop: can't inspect localhost/test-desktop:latest on image-source",
                ],
            ),
            [],
        )

    def test_connection_lost_during_copy_is_retried_and_deploys_nothing(self):
        self.assertEqual(self.run_mode("--if-newer", "--from", "image-source", code=75, DROP="yes"), [])

    def test_copy_needs_free_disk_space(self):
        self.assertEqual(
            self.run_mode("--if-newer", "--from", "image-source", code=1, SIZE=str(10**16)), ["notify"])

    def test_update_service_retries_only_an_unreachable_source(self):
        with tempfile.TemporaryDirectory() as directory:
            script = '''
set -euo pipefail
. "$LIB/desktop-app.sh"
app_name=Test; app_id=test-desktop; app_dir=/unused; source_host=image-source
systemctl() { :; }
install_timer
'''
            subprocess.run(["bash", "-c", script], check=True,
                           env={**os.environ, "LIB": str(LIB), "XDG_CONFIG_HOME": directory})
            unit = (Path(directory) / "systemd/user/test-desktop-update.service").read_text()
        self.assertIn("RestartForceExitStatus=75\nRestartSec=10min\n", unit)
        self.assertNotIn("Restart=", unit)

    def test_invalid_combinations_have_no_side_effects(self):
        for args in [
            ["--build", "--deploy"], ["--deploy", "--from", "image-source"],
            ["--build", "--force"], ["--if-newer", "--force"],
            ["--build", "--no-timer"], ["--from"],
        ]:
            with self.subTest(args=args):
                self.assertEqual(self.run_mode(*args, code=2), [])

    def test_ssh_server_needs_only_built_images(self):
        with tempfile.TemporaryDirectory() as directory:
            podman = Path(directory) / "podman"
            podman.write_text('''#!/bin/bash
set -eu
case "$*" in
  "image inspect localhost/chatgpt-desktop:latest"|"image inspect localhost/claude-desktop:latest"|"image inspect localhost/antigravity-desktop:latest") echo image ;;
  "image inspect localhost/headless-codex:candidate"|"image inspect localhost/headless-claude:candidate"|"image inspect localhost/headless-agy:candidate") echo candidate ;;
  "image inspect --format {{.Id}} localhost/headless-codex:candidate") printf '%064d\\n' 2 ;;
  "image inspect --format {{.Id}} localhost/chatgpt-desktop:latest"|"image inspect --format {{.Id}} localhost/claude-desktop:latest") printf '%064d\\n' 1 ;;
  "save --format oci-archive "*) echo archive ;;
  *) exit 99 ;;
esac
''')
            podman.chmod(0o755)
            for command, expected in [
                ("podman image inspect localhost/chatgpt-desktop:latest", "image"),
                ("podman image inspect localhost/claude-desktop:latest", "image"),
                ("podman image inspect localhost/antigravity-desktop:latest", "image"),
                ("podman image inspect localhost/headless-codex:candidate", "candidate"),
                ("podman image inspect localhost/headless-agy:candidate", "candidate"),
                ("podman image inspect localhost/headless-claude:candidate", "candidate"),
                (f"podman save {1:064d}", "archive"),
                (f"podman save {2:064d}", "archive"),
            ]:
                with self.subTest(command=command):
                    result = subprocess.run(
                        ["bash", str(LIB / "desktop-app-serve")],
                        env={**os.environ, "PATH": directory + os.pathsep + os.environ["PATH"],
                             "SSH_ORIGINAL_COMMAND": command},
                        text=True, capture_output=True,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout.strip(), expected)
            for command in ("podman image inspect localhost/headless-codex:unqualified",
                            f"podman save {3:064d}"):
                result = subprocess.run(
                    ["bash", str(LIB / "desktop-app-serve")],
                    env={**os.environ, "PATH": directory + os.pathsep + os.environ["PATH"],
                         "SSH_ORIGINAL_COMMAND": command}, capture_output=True,
                )
                self.assertEqual(result.returncode, 1)


if __name__ == "__main__":
    unittest.main()
