"""Choose one Android transport and check the foreground editor."""
import os
from pathlib import Path
import re
import subprocess
import tomllib

CONFIG = Path(__file__).resolve().with_name("config.local.toml")


def add_device_argument(parser):
    group = parser.add_mutually_exclusive_group()
    group.add_argument("-s", "--serial", help="Exact identifier from adb devices -l")
    group.add_argument("-d", "--device", help="Alias in config.local.toml")


def resolve_serial(serial=None, device=None, config=CONFIG):
    if serial is not None:
        return serial
    if device is None and os.environ.get("ANDROID_SERIAL"):
        return os.environ["ANDROID_SERIAL"]
    try:
        with config.open("rb") as stream:
            settings = tomllib.load(stream)
    except FileNotFoundError:
        if device is None:
            return None
        raise SystemExit("Device alias requires config.local.toml.") from None
    except tomllib.TOMLDecodeError:
        raise SystemExit("Invalid config.local.toml.") from None
    try:
        if device is None:
            device = settings.get("defaults", {}).get("device")
            if device is None:
                return None
        value = settings["devices"][device]["serial"]
        if isinstance(value, str) and value and not re.search(r"\s", value):
            return value
    except (AttributeError, KeyError, TypeError):
        pass
    raise SystemExit("Check the device alias and serial in config.local.toml.")


def tablet_shell(serial=None, device=None):
    target = resolve_serial(serial, device)
    listing = subprocess.run(["adb", "devices", "-l"], check=True, capture_output=True,
                             text=True, timeout=8).stdout
    matches = []
    for line in listing.splitlines():
        fields = line.split()
        if len(fields) >= 2 and fields[1] == "device":
            if target is None or fields[0] == target:
                matches.append(fields)
    if not matches:
        raise SystemExit("No matching online device. Check adb devices -l.")
    if len(matches) != 1:
        raise SystemExit("Multiple connections. Choose a device with -s or -d.")
    # Pin the command to this connection, even if the device reconnects.
    for field in matches[0][2:]:
        key, _, value = field.partition(":")
        if key == "transport_id" and value.isdecimal():
            return ["adb", "-t", value, "shell", "-T"]
    raise SystemExit("Missing transport ID. Update Android platform-tools.")


def _check_focus(adb, package, variations, label):
    command = ("dumpsys window | grep mCurrentFocus; "
               "dumpsys input_method | grep -A6 -m1 curEditorInfo")
    info = subprocess.run(adb + [command], capture_output=True, timeout=8,
                          check=True, text=True).stdout
    windows = re.findall(r"mCurrentFocus=.*? ([\w.]+)/", info)
    editors = re.findall(r"\bpackageName=(\S+)", info)
    kinds = re.findall(r"\binputType=0x([0-9a-fA-F]+)\b", info)
    # Ignore keyboard flags but keep the input class and variation.
    if (windows != [package] or editors != windows or len(kinds) != 1
            or int(kinds[0], 16) & 0xfff not in variations
            or not re.search(r"\binitialSelStart=0\s+initialSelEnd=0\b", info)):
        raise SystemExit(f"Focus {label} at position zero in the selected app.")
    return windows[0], int(kinds[0], 16), tuple(re.findall(r"\bfieldId=(\S+)", info))


def check_email_focus(adb, package):
    return _check_focus(adb, package, (0x21, 0xd1), "an email field")


def check_password_focus(adb, package):
    return _check_focus(adb, package, (0x81, 0xe1), "a masked text password field")
