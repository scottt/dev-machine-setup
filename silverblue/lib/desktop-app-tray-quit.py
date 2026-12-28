#!/usr/bin/env python3
"""Best-effort graceful quit for containerized desktop apps via StatusNotifierItem.

Discovers the app's tray icon dynamically through org.kde.StatusNotifierWatcher
and com.canonical.dbusmenu without hardcoding app-specific icon IDs, menu paths,
or menu item IDs. Matches tray items to the target container by host PID.

Exits 0 when a Quit menu item was clicked and the container stopped.
Exits 1 (with a diagnostic on stderr) whenever the tray protocol is unavailable,
changed, ambiguous, or the container does not stop within --timeout, so the
caller can fall back to `podman stop`.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Any


WATCHER_SERVICE = "org.kde.StatusNotifierWatcher"
WATCHER_PATH = "/StatusNotifierWatcher"
WATCHER_IFACE = "org.kde.StatusNotifierWatcher"
SNI_IFACE = "org.kde.StatusNotifierItem"
SNI_DEFAULT_PATH = "/StatusNotifierItem"
DBUSMENU_IFACE = "com.canonical.dbusmenu"

DEFAULT_TIMEOUT_SECONDS = 15.0
POLL_INTERVAL_SECONDS = 0.25


def busctl_json(*args: str, timeout: float = 5.0) -> Any:
    result = subprocess.run(
        ["busctl", "--user", "--json=short", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=True,
    )
    return json.loads(result.stdout)


def busctl_get_property(service: str, path: str, iface: str, prop: str) -> Any:
    payload = busctl_json("get-property", service, path, iface, prop)
    if not isinstance(payload, dict) or "data" not in payload:
        raise ValueError(f"unexpected get-property response for {iface}.{prop}")
    return payload["data"]


def busctl_call(service: str, path: str, iface: str, method: str, *args: str) -> list[Any]:
    payload = busctl_json("call", "--", service, path, iface, method, *args)
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        raise ValueError(f"unexpected call response for {iface}.{method}")
    return data


def busctl_click_menu_item(service: str, menu_path: str, item_id: int) -> None:
    subprocess.run(
        [
            "busctl",
            "--user",
            "call",
            service,
            menu_path,
            DBUSMENU_IFACE,
            "Event",
            "isvu",
            str(item_id),
            "clicked",
            "s",
            "",
            "0",
        ],
        capture_output=True,
        text=True,
        timeout=5.0,
        check=True,
    )


def parse_sni_item(entry: str) -> tuple[str, str]:
    """Parse a RegisteredStatusNotifierItems entry into (bus_name, object_path)."""
    if "/" in entry:
        service, rest = entry.split("/", 1)
        return service, "/" + rest
    return entry, SNI_DEFAULT_PATH


def normalize_label(label: str) -> str:
    cleaned = label.replace("_", "").replace("&", "")
    return re.sub(r"\s+", " ", cleaned).strip().lower()


def _unwrap_variant(value: Any) -> Any:
    if isinstance(value, dict) and "data" in value and "type" in value:
        return value["data"]
    return value


def find_quit_menu_items(layout_node: Any) -> list[tuple[int, str]]:
    """Recursively find enabled, visible Quit/Exit menu items in a DBusMenu layout.

    Returns a list of (item_id, normalized_label) tuples.
    """
    matches: list[tuple[int, str]] = []

    def walk(node: Any) -> None:
        node = _unwrap_variant(node)
        if not isinstance(node, (list, tuple)) or len(node) < 3:
            return
        item_id, raw_props, children = node[0], node[1], node[2]
        if isinstance(raw_props, dict):
            props = {k: _unwrap_variant(v) for k, v in raw_props.items()}
        else:
            props = {}

        if props.get("visible", True) is False:
            return

        enabled = props.get("enabled", True) is not False
        item_type = props.get("type", "standard")
        label = props.get("label")
        if (
            isinstance(item_id, int)
            and not isinstance(item_id, bool)
            and item_id > 0
            and enabled
            and item_type != "separator"
            and isinstance(label, str)
        ):
            norm = normalize_label(label)
            if norm in {"quit", "exit"} or norm.startswith("quit "):
                matches.append((item_id, norm))

        if isinstance(children, (list, tuple)):
            for child in children:
                walk(child)

    walk(layout_node)
    return matches


def select_quit_item(matches: list[tuple[int, str]]) -> int | None:
    """Choose a single unambiguous Quit item ID, or None if missing/ambiguous."""
    if not matches:
        return None
    exact = [item_id for item_id, norm in matches if norm in {"quit", "exit"}]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        return None
    if len(matches) == 1:
        return matches[0][0]
    return None


def container_host_pids(container: str) -> set[int]:
    """Return host PIDs running inside the given Podman container."""
    result = subprocess.run(
        ["podman", "top", container, "-eo", "hpid"],
        capture_output=True,
        text=True,
        timeout=5.0,
        check=False,
    )
    pids: set[int] = set()
    if result.returncode == 0:
        for line in result.stdout.splitlines():
            token = line.strip()
            if token.isdigit():
                pids.add(int(token))
    if pids:
        return pids

    inspect = subprocess.run(
        ["podman", "container", "inspect", "--format", "{{.State.Pid}}", container],
        capture_output=True,
        text=True,
        timeout=5.0,
        check=False,
    )
    if inspect.returncode == 0:
        token = inspect.stdout.strip()
        if token.isdigit() and int(token) > 0:
            pids.add(int(token))
    return pids


def container_is_running(container: str) -> bool:
    result = subprocess.run(
        ["podman", "container", "inspect", "--format", "{{.State.Running}}", container],
        capture_output=True,
        text=True,
        timeout=5.0,
        check=False,
    )
    return result.returncode == 0 and result.stdout.strip() == "true"


def host_process_is_running(pid: int) -> bool:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return False
    return stat.rpartition(")")[2].split()[0] != "Z"


def try_tray_quit(
    container: str,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    *,
    get_pids_fn=container_host_pids,
    is_running_fn=container_is_running,
    get_prop_fn=busctl_get_property,
    call_fn=busctl_call,
    click_fn=busctl_click_menu_item,
    sleep_fn=time.sleep,
    monotonic_fn=time.monotonic,
) -> tuple[bool, str]:
    pids = get_pids_fn(container)
    if not pids:
        return False, f"no host PIDs found for {container}"

    try:
        items = get_prop_fn(
            WATCHER_SERVICE,
            WATCHER_PATH,
            WATCHER_IFACE,
            "RegisteredStatusNotifierItems",
        )
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return False, f"StatusNotifierWatcher unavailable: {exc}"

    if not isinstance(items, list) or not items:
        return False, "no RegisteredStatusNotifierItems available"

    matched: list[tuple[str, str]] = []
    for entry in items:
        if not isinstance(entry, str) or not entry:
            continue
        service, obj_path = parse_sni_item(entry)
        try:
            pid_data = call_fn(
                "org.freedesktop.DBus",
                "/org/freedesktop/DBus",
                "org.freedesktop.DBus",
                "GetConnectionUnixProcessID",
                "s",
                service,
            )
        except (OSError, ValueError, subprocess.SubprocessError):
            continue
        if (
            len(pid_data) == 1
            and isinstance(pid_data[0], int)
            and not isinstance(pid_data[0], bool)
            and pid_data[0] in pids
        ):
            matched.append((service, obj_path))

    if not matched:
        return False, f"no tray icon owned by {container}"
    if len(matched) > 1:
        return False, f"multiple tray icons ({len(matched)}) owned by {container}"

    service, obj_path = matched[0]
    try:
        menu_path = get_prop_fn(service, obj_path, SNI_IFACE, "Menu")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return False, f"tray item {service}{obj_path} has no readable Menu property: {exc}"

    if not isinstance(menu_path, str) or not menu_path.startswith("/"):
        return False, f"tray item {service}{obj_path} returned invalid Menu path"

    try:
        layout = call_fn(
            service,
            menu_path,
            DBUSMENU_IFACE,
            "GetLayout",
            "iias",
            "0",
            "-1",
            "3",
            "label",
            "enabled",
            "visible",
        )
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return False, f"DBusMenu.GetLayout failed for {service}{menu_path}: {exc}"

    if len(layout) < 2:
        return False, f"unexpected DBusMenu.GetLayout response for {service}{menu_path}"

    matches = find_quit_menu_items(layout[1])
    quit_id = select_quit_item(matches)
    if quit_id is None:
        return False, f"no unambiguous Quit item in tray menu for {container}"

    try:
        click_fn(service, menu_path, quit_id)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return False, f"DBusMenu.Event(clicked) failed for {service}{menu_path}: {exc}"

    deadline = monotonic_fn() + max(timeout, 0.0)
    while is_running_fn(container):
        if monotonic_fn() >= deadline:
            return False, f"{container} still running after tray Quit ({timeout:g}s)"
        sleep_fn(POLL_INTERVAL_SECONDS)

    return True, f"quit {container} via tray icon"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("container", nargs="?", help="Podman container name (e.g. antigravity-desktop-gui)")
    target.add_argument("--host-pid", type=int, help="main process of an app running on the host")
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_SECONDS,
        help="Seconds to wait for the app to exit after clicking Quit",
    )
    args = parser.parse_args(argv)

    if args.host_pid is not None:
        ok, reason = try_tray_quit(
            f"PID {args.host_pid}",
            timeout=args.timeout,
            get_pids_fn=lambda _: {args.host_pid},
            is_running_fn=lambda _: host_process_is_running(args.host_pid),
        )
    else:
        ok, reason = try_tray_quit(args.container, timeout=args.timeout)
    print(f"tray quit: {reason}", file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
