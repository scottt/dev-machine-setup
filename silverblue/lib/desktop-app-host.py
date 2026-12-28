#!/usr/bin/env python3
"""Inspect desktop apps that run from a directory on the host.

  running ROOT BINARY   print "app PID" and "chrome PID" for the main processes
                        started from ROOT/app/BINARY and ROOT/chrome/chrome
  check DIR...          check that this host has the libraries the ELF files
                        under each DIR need; exit 3 if not
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys

INCOMPATIBLE = 3
# Chromium opens these only to match a Qt desktop, and works without them.
OPTIONAL_FILES = ("libqt5_shim.so", "libqt6_shim.so")
# Opened on demand, so ldd can't see them.
RUNTIME_LIBRARIES = ("libpulse.so.0", "libnotify.so.4", "libsecret-1.so.0", "libEGL.so.1")


def main_processes(root, binary, proc=Path("/proc"), uid=None):
    """Map "app" and "chrome" to the PID of the main process, if running."""
    uid = os.getuid() if uid is None else uid
    executables = {f"{root}/app/{binary}": "app", f"{root}/chrome/chrome": "chrome"}
    found = {}
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if entry.stat().st_uid != uid:
                continue
            kind = executables.get(os.readlink(entry / "exe").removesuffix(" (deleted)"))
            # Chromium's helpers run the same executable with --type=.
            if kind is None or b"--type=" in (entry / "cmdline").read_bytes():
                continue
            # Apps also use their executable as Node.js for tools and servers.
            if any(item.startswith(b"ELECTRON_RUN_AS_NODE=")
                   for item in (entry / "environ").read_bytes().split(b"\0")):
                continue
            started = int((entry / "stat").read_text().rpartition(")")[2].split()[19])
        except (OSError, ValueError, IndexError):
            continue
        # A second launch lives briefly while it hands over to the first.
        found[kind] = min(found.get(kind, (started, int(entry.name))), (started, int(entry.name)))
    return {kind: pid for kind, (_, pid) in found.items()}


def missing_libraries(path):
    result = subprocess.run(["ldd", str(path)], capture_output=True, text=True,
                            env={**os.environ, "LC_ALL": "C"}, check=False)
    lines = [line.strip() for line in (result.stdout + result.stderr).splitlines()
             if "not found" in line or "error while loading shared libraries" in line]
    # Node packages ship a musl build next to the glibc one that gets used.
    if any(line.startswith("libc.musl-") for line in lines):
        return []
    return lines


def elf_files(directories):
    for directory in directories:
        for path in sorted(Path(directory).rglob("*")):
            if path.is_symlink() or not path.is_file() or path.name in OPTIONAL_FILES:
                continue
            with path.open("rb") as stream:
                if stream.read(4) == b"\x7fELF":
                    yield path


def check(directories):
    files = list(elf_files(directories))
    if not files:
        print("no executables found in the copied app", file=sys.stderr)
        return 1
    with ThreadPoolExecutor(8) as pool:
        results = list(zip(files, pool.map(missing_libraries, files)))
    failed = False
    for path, lines in results:
        for line in lines:
            failed = True
            print(f"{path.name}: {line}", file=sys.stderr)
    cache = subprocess.run(["ldconfig", "-p"], capture_output=True, text=True, check=False).stdout.split()
    for library in RUNTIME_LIBRARIES:
        if library not in cache:
            print(f"warning: optional library {library} is missing", file=sys.stderr)
    if Path("/proc/sys/user/max_user_namespaces").read_text().strip() == "0":
        failed = True
        print("user namespaces are disabled, and Chromium's sandbox needs them", file=sys.stderr)
    return INCOMPATIBLE if failed else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    running = commands.add_parser("running")
    running.add_argument("root")
    running.add_argument("binary")
    commands.add_parser("check").add_argument("directories", nargs="+")
    args = parser.parse_args()
    if args.command == "check":
        return check(args.directories)
    for kind, pid in sorted(main_processes(args.root, args.binary).items()):
        print(kind, pid)
    return 0


if __name__ == "__main__":
    sys.exit(main())
