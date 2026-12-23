#!/usr/bin/python3 -I
"""Run pinned Go tools using the desktop host's rootless Podman store."""
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys

# Official golang:<patch>-bookworm Linux amd64 manifests, selected by digest.
PINS = {
    "1.24": ("1.24.13", "98d673f18a1aac43da744209873cb79323e11706f909251bcfb131828b95559d"),
    "1.26": ("1.26.12", "a446c5af8caa4baa7ca94c57ed5c790ad749df3e5795c2fbf429c54c6488655a"),
}
DEFAULT = "1.26"
HOME = Path.home()
DATA = HOME / ".local/share/go-toolchains"
BIN = HOME / ".local/bin"
FORWARD = ("GOOS", "GOARCH", "CGO_ENABLED", "GOFLAGS", "GOWORK", "GOMAXPROCS")


def image(version):
    return "docker.io/library/golang@sha256:" + PINS[version][1]


def desktop():
    marker = Path("/run/.containerenv")
    return marker.exists() and 'name="chatgpt-desktop-gui"' in marker.read_text().splitlines()


def bridge(command, args):
    opts = ["flatpak-spawn", "--host", "--watch-bus", f"--directory={Path.cwd()}"]
    opts.extend(f"--env={key}={os.environ[key]}" for key in FORWARD if key in os.environ)
    os.execvp(opts[0], [*opts, str(command), *args])


def nearest(cwd, filename):
    return next((p / filename for p in (cwd, *cwd.parents) if (p / filename).exists()), None)


def project(cwd):
    git = nearest(cwd, ".git")
    # Some desktop setups place an empty .git marker at the home boundary.
    if git and (git.parent == HOME or git.parent in HOME.parents):
        git = None
    module = nearest(cwd, "go.mod")
    work = os.getenv("GOWORK", "auto") or "auto"
    workspace = None
    if work == "auto":
        workspace = nearest(cwd, "go.work")
    elif work != "off":
        workspace = Path(work)
        if not workspace.is_absolute() or not workspace.is_file():
            raise SystemExit("GOWORK must name an existing absolute file or be off")
    config = workspace or module
    root = git.parent if git else (config.parent if config else cwd)
    if config and not config.is_relative_to(root):
        if not root.is_relative_to(config.parent):
            raise SystemExit("Go workspace is outside the mounted project")
        root = config.parent
    return root, config, git.parent if git else None


def select_version(config, override):
    if override:
        return override
    if not config:
        return DEFAULT
    requested = []
    for line in config.read_text().splitlines():
        fields = line.partition("//")[0].split()
        if len(fields) != 2 or fields[0] not in ("go", "toolchain"):
            continue
        if fields == ["toolchain", "default"]:
            continue
        value = fields[1].removeprefix("go")
        if not re.fullmatch(r"1\.\d+(?:\.\d+)?", value):
            raise SystemExit(f"Unsupported Go version in {config}: {value}")
        requested.append(tuple(map(int, value.split("."))))
    if not requested:
        return DEFAULT
    required = max(requested)
    minor = ".".join(map(str, required[:2]))
    if minor not in PINS or tuple(map(int, PINS[minor][0].split("."))) < required:
        raise SystemExit(f"{config} requests Go {'.'.join(map(str, required))}. "
                         "Add a compatible pin in silverblue/go-toolchains and rerun ./install.")
    return minor


def trust_record(repo):
    # A checkout must not gain host execution just because an editor ran go version.
    digest = hashlib.sha256(os.fsencode(repo))
    for name in ("go", "tool-timing"):
        file = repo / "pb-tools" / name
        if not file.is_file() or not os.access(file, os.X_OK):
            raise SystemExit(f"Missing executable {file}. Check the playbook adoption.")
        digest.update(hashlib.sha256(file.read_bytes()).digest())
    return DATA / "trusted" / digest.hexdigest()


def run(name, args):
    if desktop():
        bridge(BIN / name, args)
    if name.startswith("go") and not name.startswith("gofmt") and args:
        # Apply Go's leading -C before looking for a workspace or adopted tool.
        if args[0] == "-C" and len(args) >= 2:
            os.chdir(args[1])
            args = args[2:]
        elif args[0].startswith("-C="):
            os.chdir(args[0][3:])
            args = args[1:]
    cwd = Path.cwd()
    root, config, repo = project(cwd)
    if name == "go" and repo and (repo / "pb-tools/go").is_file():
        if not trust_record(repo).is_file():
            raise SystemExit("Review pb-tools/go and pb-tools/tool-timing, then run "
                             f"silverblue/go-toolchains/install --trust-playbook {repo}")
        launcher = str(repo / "pb-tools/go")
        os.execv(launcher, [launcher, "--", *args])

    tool = "gofmt" if name.startswith("gofmt") else "go"
    version = select_version(config, name.removeprefix(tool))
    if version not in PINS:
        raise SystemExit(f"Unknown Go selector {name}")
    ref = image(version)
    if subprocess.run(["podman", "image", "exists", ref]).returncode:
        raise SystemExit(f"Missing {ref}. Run silverblue/go-toolchains/install.")
    cmd = ["podman", "run", "--rm", "--pull=never", "-i"]
    if sys.stdin.isatty() and sys.stdout.isatty() and sys.stderr.isatty():
        cmd.append("-t")
    # Avoid sharing the whole home or filesystem, including for go version.
    standalone = not config and not repo and tool == "go" and (
        args in (["version"], []) or args[:1] in (["help"], ["env"])
    )
    if standalone or root == HOME or root in HOME.parents or root in (Path("/tmp"), Path("/var/tmp")):
        if config or repo:
            raise SystemExit("Refusing to mount the entire home or a parent as a project")
        if not standalone and tool != "gofmt" and args[0] != "env":
            raise SystemExit("Run in a project directory or use go -C DIR")
        cmd.extend(["-w", "/tmp"])
    else:
        if ":" in str(root):
            raise SystemExit("Colons in the project mount path are unsupported")
        cmd.extend(["-v", f"{root}:{root}:z", "-w", str(cwd)])
    key = hashlib.sha256(os.fsencode(root)).hexdigest()[:24]
    cache = HOME / ".cache/go-toolchains" / key
    mounts = [("modules", "/go/pkg/mod"), ("build-" + PINS[version][0], "/go-cache"),
              ("bin", "/go/bin")]
    for subdir, dest in mounts:
        folder = cache / subdir
        folder.mkdir(parents=True, exist_ok=True)
        cmd.extend(["-v", f"{folder}:{dest}:z"])
    for key in FORWARD:
        if key in os.environ:
            cmd.extend(["-e", key])
    cmd.extend(["-e", "GOTOOLCHAIN=local", "-e", "GOCACHE=/go-cache", ref, tool, *args])
    os.execvp(cmd[0], cmd)


if __name__ == "__main__":
    try:
        run(Path(sys.argv[0]).name, sys.argv[1:])
    except OSError as exc:
        raise SystemExit(str(exc))
