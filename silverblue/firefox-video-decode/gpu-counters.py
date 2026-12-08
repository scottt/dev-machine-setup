#!/usr/bin/env python3
"""Sample DRM engine times for a specified Firefox RDD process during playback."""
import argparse
from pathlib import Path
import re
import time

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("pid", type=int, help="host PID of the decoder process")
parser.add_argument("--seconds", type=float, default=6)
args = parser.parse_args()
fdinfo = Path(f"/proc/{args.pid}/fdinfo")
previous = {}
increases = {}
until = time.monotonic() + args.seconds
while time.monotonic() < until and fdinfo.exists():
    for entry in fdinfo.iterdir():
        try:
            info = entry.read_text()
        except FileNotFoundError:
            continue
        client = re.search(r"^drm-client-id:\s+(\d+)", info, re.M)
        if not client:
            continue
        for engine, value in re.findall(r"^(drm-engine-\S+):\s+(\d+) ns", info, re.M):
            key = (client[1], engine)
            current = int(value)
            delta = current - previous.get(key, current)
            if delta > 0:
                increases[key] = increases.get(key, 0) + delta
            previous[key] = current
    time.sleep(0.12)

for (client, engine), delta in sorted(increases.items()):
    print(f"client {client} {engine} increased by {delta} ns")
if not increases:
    print("No increase observed in readable DRM engine counters.")
