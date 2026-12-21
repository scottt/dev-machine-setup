"""Check the Electron desktop identity and extract the icon at image build time."""

from configparser import ConfigParser
import json
from pathlib import Path
import struct
import sys


archive, launcher, output = map(Path, sys.argv[1:])
entry = ConfigParser(interpolation=None)
entry.optionxform = str
entry.read_string(launcher.read_text(encoding="utf-8"))
wm_class = entry.get("Desktop Entry", "StartupWMClass", fallback=None)

with archive.open("rb") as source:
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
            f"Antigravity package.json desktopName={desktop_name!r} does not match "
            f"{launcher.name} StartupWMClass={wm_class!r}. Check the upstream desktop ID."
        )
    output.write_bytes(read_member("icon.png"))
