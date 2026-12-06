"""Unit tests for resilient StatusNotifierItem tray-icon graceful quit."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import unittest


LIB = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location(
    "desktop_app_tray_quit", LIB / "desktop-app-tray-quit.py"
)
tray_quit = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(tray_quit)


def make_menu_node(item_id: int, props: dict, children: list | None = None) -> list:
    return [item_id, props, children or []]


class TrayQuitTests(unittest.TestCase):
    def test_parse_sni_item_handles_both_formats(self):
        self.assertEqual(
            tray_quit.parse_sni_item(":1.6007"),
            (":1.6007", "/StatusNotifierItem"),
        )
        self.assertEqual(
            tray_quit.parse_sni_item("org.example.Tray/Custom/Path"),
            ("org.example.Tray", "/Custom/Path"),
        )

    def test_find_and_select_quit_item_handles_mnemonics_and_variants(self):
        layout = make_menu_node(
            0,
            {"children-display": {"type": "s", "data": "submenu"}},
            [
                make_menu_node(1, {"label": {"type": "s", "data": "Open App"}}),
                make_menu_node(2, {"type": {"type": "s", "data": "separator"}}),
                make_menu_node(
                    3,
                    {
                        "label": {"type": "s", "data": "Quit"},
                        "enabled": {"type": "b", "data": False},
                    },
                ),
                make_menu_node(
                    4,
                    {
                        "label": {"type": "s", "data": "_Quit"},
                        "visible": {"type": "b", "data": True},
                    },
                ),
            ],
        )
        matches = tray_quit.find_quit_menu_items(layout)
        self.assertEqual(matches, [(4, "quit")])
        self.assertEqual(tray_quit.select_quit_item(matches), 4)

    def test_select_quit_item_rejects_ambiguous_matches(self):
        self.assertIsNone(tray_quit.select_quit_item([(1, "quit"), (2, "exit")]))
        self.assertIsNone(
            tray_quit.select_quit_item([(1, "quit app"), (2, "quit helper")])
        )
        self.assertEqual(
            tray_quit.select_quit_item([(1, "quit app"), (2, "quit")]),
            2,
        )

    def test_try_tray_quit_matches_by_pid_and_clicks_quit(self):
        clicked: list[tuple[str, str, int]] = []
        running_states = iter([True, False])

        def get_prop(service, path, iface, prop):
            if prop == "RegisteredStatusNotifierItems":
                return [":1.100", ":1.200/CustomItem"]
            if prop == "Menu" and service == ":1.200" and path == "/CustomItem":
                return "/org/example/FutureMenu"
            raise AssertionError(f"unexpected get_prop({service}, {path}, {iface}, {prop})")

        def call(service, path, iface, method, *args):
            if method == "GetConnectionUnixProcessID":
                return [1111 if args[-1] == ":1.100" else 2222]
            if method == "GetLayout" and service == ":1.200" and path == "/org/example/FutureMenu":
                return [
                    1,
                    make_menu_node(
                        0,
                        {},
                        [
                            make_menu_node(7, {"label": "Open"}),
                            make_menu_node(99, {"label": "Quit Example"}),
                        ],
                    ),
                ]
            raise AssertionError(f"unexpected call({service}, {path}, {iface}, {method}, {args})")

        ok, reason = tray_quit.try_tray_quit(
            "example-desktop-gui",
            timeout=5.0,
            get_pids_fn=lambda _: {2222, 2223},
            is_running_fn=lambda _: next(running_states),
            get_prop_fn=get_prop,
            call_fn=call,
            click_fn=lambda s, p, i: clicked.append((s, p, i)),
            sleep_fn=lambda _: None,
            monotonic_fn=lambda: 0.0,
        )
        self.assertTrue(ok, reason)
        self.assertEqual(clicked, [(":1.200", "/org/example/FutureMenu", 99)])

    def test_try_tray_quit_degrades_gracefully_when_watcher_or_quit_missing(self):
        ok, reason = tray_quit.try_tray_quit(
            "example-desktop-gui",
            get_pids_fn=lambda _: {2222},
            get_prop_fn=lambda *_: (_ for _ in ()).throw(OSError("no watcher")),
        )
        self.assertFalse(ok)
        self.assertIn("StatusNotifierWatcher unavailable", reason)

        ok, reason = tray_quit.try_tray_quit(
            "example-desktop-gui",
            get_pids_fn=lambda _: {2222},
            get_prop_fn=lambda s, p, i, prop: [":1.200"]
            if prop == "RegisteredStatusNotifierItems"
            else "/com/canonical/dbusmenu",
            call_fn=lambda s, p, i, m, *a: [2222]
            if m == "GetConnectionUnixProcessID"
            else [1, make_menu_node(0, {}, [make_menu_node(1, {"label": "Open"})])],
        )
        self.assertFalse(ok)
        self.assertIn("no unambiguous Quit item", reason)

    def test_try_tray_quit_times_out_if_container_stays_running(self):
        clock = iter([0.0, 0.5, 1.0, 2.0])
        ok, reason = tray_quit.try_tray_quit(
            "example-desktop-gui",
            timeout=1.5,
            get_pids_fn=lambda _: {2222},
            is_running_fn=lambda _: True,
            get_prop_fn=lambda s, p, i, prop: [":1.200"]
            if prop == "RegisteredStatusNotifierItems"
            else "/com/canonical/dbusmenu",
            call_fn=lambda s, p, i, m, *a: [2222]
            if m == "GetConnectionUnixProcessID"
            else [1, make_menu_node(0, {}, [make_menu_node(8, {"label": "Quit"})])],
            click_fn=lambda *_: None,
            sleep_fn=lambda _: None,
            monotonic_fn=lambda: next(clock),
        )
        self.assertFalse(ok)
        self.assertIn("still running after tray Quit", reason)


if __name__ == "__main__":
    unittest.main()
