"""Check the Electron desktop identity and optionally extract the icon at image build time."""

from configparser import ConfigParser
import argparse
import json
from pathlib import Path
import struct
import sys


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("archive", type=Path)
parser.add_argument("launcher", type=Path)
parser.add_argument("--extract-icon", type=Path, help="write the packed icon.png after validation")
args = parser.parse_args()
launcher = args.launcher
entry = ConfigParser(interpolation=None)
entry.optionxform = str
entry.read_string(launcher.read_text(encoding="utf-8"))
wm_class = entry.get("Desktop Entry", "StartupWMClass", fallback=None)

with args.archive.open("rb") as source:
    # ASAR stores a Chromium Pickle header followed by the packed file data.
    _, header_size, _, json_size = struct.unpack("<IIII", source.read(16))
    files = json.loads(source.read(json_size))["files"]

    def read_member(name):
        member = files[name]
        source.seek(8 + header_size + int(member["offset"]))
        return source.read(member["size"])

    desktop_name = json.loads(read_member("package.json")).get("desktopName")
    if not wm_class or desktop_name != f"{wm_class}.desktop":
        sys.exit(
            f"{args.archive} package.json desktopName={desktop_name!r} does not match "
            f"{launcher.name} StartupWMClass={wm_class!r}. Check the upstream desktop ID."
        )
    if args.extract_icon:
        args.extract_icon.write_bytes(read_member("icon.png"))
