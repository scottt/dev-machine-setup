"""Unit tests for silverblue/lib/desktop-app-idle.py."""

from __future__ import annotations

import base64
from datetime import datetime, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import socket
import struct
import tempfile
import threading
import unittest


LIB = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location("desktop_app_idle", LIB / "desktop-app-idle.py")
assert SPEC is not None and SPEC.loader is not None
idle = importlib.util.module_from_spec(SPEC)
import sys

sys.modules[SPEC.name] = idle
SPEC.loader.exec_module(idle)


def make_proc(
    pid: int,
    comm: str,
    exe: str | None,
    cmdline: tuple[str, ...] = (),
    ppid: int = 1,
    state: str = "S",
) -> idle.ProcessInfo:
    return idle.ProcessInfo(pid=pid, ppid=ppid, state=state, comm=comm, exe=exe, cmdline=cmdline)


class DesktopIdleGateTests(unittest.TestCase):
    def test_screen_locked_passes_even_if_idle_monitor_fails(self):
        def fake_call(service, obj, iface, method):
            if iface == "org.gnome.ScreenSaver":
                return [True]
            raise RuntimeError("idle monitor unavailable")

        ok, reason = idle.check_desktop_idle(1800, call_fn=fake_call)
        self.assertTrue(ok)
        self.assertIn("locked", reason)

    def test_unlocked_idle_above_threshold_passes(self):
        def fake_call(service, obj, iface, method):
            if iface == "org.gnome.ScreenSaver":
                return [False]
            return [1800 * 1000]

        ok, reason = idle.check_desktop_idle(1800, call_fn=fake_call)
        self.assertTrue(ok)
        self.assertIn("1800s", reason)

    def test_unlocked_idle_below_threshold_defers(self):
        def fake_call(service, obj, iface, method):
            if iface == "org.gnome.ScreenSaver":
                return [False]
            return [1799 * 1000]

        ok, reason = idle.check_desktop_idle(1800, call_fn=fake_call)
        self.assertFalse(ok)
        self.assertIn("desktop active", reason)

    def test_dbus_failure_fails_closed(self):
        def fake_call(service, obj, iface, method):
            raise RuntimeError("no session bus")

        ok, reason = idle.check_desktop_idle(1800, call_fn=fake_call)
        self.assertFalse(ok)
        self.assertIn("cannot verify", reason)

    def test_malformed_dbus_response_fails_closed(self):
        def fake_call(service, obj, iface, method):
            return ["not-a-bool-or-int"]

        ok, _ = idle.check_desktop_idle(1800, call_fn=fake_call)
        self.assertFalse(ok)


class ProcAndCgroupTests(unittest.TestCase):
    def test_collect_container_processes_parses_stat_and_skips_zombies(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proc_root = root / "proc"
            cg_root = root / "cgroup"
            cg_dir = cg_root / "user.slice/libpod-abc.scope/container"
            (cg_dir / "child").mkdir(parents=True)
            (cg_dir / "cgroup.procs").write_text("100\n101\n")
            (cg_dir / "child/cgroup.procs").write_text("102\n")

            def add_proc(pid, comm, state, ppid, exe_target, cmdline, cgroup=None):
                p = proc_root / str(pid)
                p.mkdir(parents=True)
                (p / "stat").write_text(f"{pid} ({comm}) {state} {ppid} 1 1 0 0\n")
                (p / "comm").write_text(comm + "\n")
                if exe_target is not None:
                    os.symlink(exe_target, p / "exe")
                (p / "cmdline").write_bytes(b"\0".join(a.encode() for a in cmdline) + b"\0")
                if cgroup is not None:
                    (p / "cgroup").write_text(cgroup)

            add_proc(
                100,
                "claude-desktop",
                "S",
                1,
                "/usr/lib/claude-desktop/claude-desktop (deleted)",
                ["/usr/lib/claude-desktop/claude-desktop"],
                "0::/user.slice/libpod-abc.scope/container\n",
            )
            add_proc(
                101,
                "worker (1)",
                "S",
                100,
                "/usr/bin/node",
                ["node", "worker.js"],
            )
            add_proc(102, "defunct", "Z", 100, None, [])

            procs = idle.collect_container_processes(100, proc_root=proc_root, cgroup_root=cg_root)
            self.assertEqual(set(procs), {100, 101})
            self.assertEqual(procs[100].exe, "/usr/lib/claude-desktop/claude-desktop")
            self.assertEqual(procs[101].comm, "worker (1)")
            self.assertEqual(procs[101].cmdline, ("node", "worker.js"))


class ClaudeIdleTests(unittest.TestCase):
    def test_allows_electron_helpers_crashpad_and_ssh(self):
        main_exe = "/usr/lib/claude-desktop/claude-desktop"
        procs = {
            10: make_proc(10, "claude-desktop", main_exe),
            11: make_proc(11, "claude-desktop", main_exe, ("claude-desktop", "--type=renderer")),
            12: make_proc(12, "chrome_crashpad", "/usr/lib/claude-desktop/chrome_crashpad_handler"),
            13: make_proc(13, "ssh", "/usr/bin/ssh", ("ssh", "remote-host")),
        }
        ok, _ = idle.check_claude(10, procs)
        self.assertTrue(ok)

    def test_blocks_on_local_claude_worker(self):
        main_exe = "/usr/lib/claude-desktop/claude-desktop"
        procs = {
            10: make_proc(10, "claude-desktop", main_exe),
            20: make_proc(20, "claude", "/usr/local/bin/claude"),
        }
        ok, reason = idle.check_claude(10, procs)
        self.assertFalse(ok)
        self.assertIn("claude(20)", reason)

    def test_blocks_on_unreadable_child_exe(self):
        main_exe = "/usr/lib/claude-desktop/claude-desktop"
        procs = {
            10: make_proc(10, "claude-desktop", main_exe),
            21: make_proc(21, "mystery", None),
        }
        ok, reason = idle.check_claude(10, procs)
        self.assertFalse(ok)
        self.assertIn("mystery(21)", reason)


class AntigravityIdleTests(unittest.TestCase):
    def _serve_conversations(self, pages, token="secret-token"):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                if self.path != "/product.v1.ConversationService/ListConversations":
                    self.send_error(404)
                    return
                if self.headers.get("x-antigravity-csrf-token") != token:
                    self.send_error(403)
                    return
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length))
                key = (body.get("parentConversationId"), body.get("pageToken"))
                resp = pages.get(key, {"conversations": []})
                raw = json.dumps(resp).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        return server.server_port

    def test_all_idle_across_pages_and_recent_children_passes(self):
        now = datetime(2026, 12, 6, 6, 0, 0, tzinfo=timezone.utc)
        port = self._serve_conversations(
            {
                (None, None): {
                    "conversations": [
                        {
                            "id": "conv-recent",
                            "state": {
                                "runState": "RUN_STATE_IDLE",
                                "updateTime": "2026-12-06T05:30:00.123456789Z",
                            },
                        }
                    ],
                    "nextPageToken": "p2",
                },
                (None, "p2"): {
                    "conversations": [
                        {
                            "id": "conv-old",
                            "state": {
                                "runState": "RUN_STATE_IDLE",
                                "updateTime": "2026-11-01T00:00:00Z",
                            },
                        }
                    ],
                },
                ("conv-recent", None): {
                    "conversations": [
                        {
                            "id": "child-1",
                            "state": {
                                "runState": "RUN_STATE_IDLE",
                                "updateTime": "2026-12-06T05:31:00Z",
                            },
                        }
                    ]
                },
                ("child-1", None): {"conversations": []},
            }
        )
        with tempfile.TemporaryDirectory() as tmp:
            daemon = Path(tmp)
            (daemon / f"hub_{port}.json").write_text(
                json.dumps({"pid": 500, "httpPort": port, "csrfToken": "secret-token"})
            )
            procs = {
                400: make_proc(400, "antigravity", "/opt/antigravity/antigravity"),
                500: make_proc(500, "language_server", "/opt/antigravity/language_server"),
            }
            ok, reason = idle.check_antigravity(400, procs, daemon_dir=daemon, now=now)
            self.assertTrue(ok, reason)
            self.assertIn("3 local Antigravity", reason)

    def test_running_child_conversation_blocks(self):
        now = datetime(2026, 12, 6, 6, 0, 0, tzinfo=timezone.utc)
        port = self._serve_conversations(
            {
                (None, None): {
                    "conversations": [
                        {
                            "id": "conv-parent",
                            "state": {
                                "runState": "RUN_STATE_IDLE",
                                "updateTime": "2026-12-06T05:59:00Z",
                            },
                        }
                    ]
                },
                ("conv-parent", None): {
                    "conversations": [
                        {
                            "id": "child-running",
                            "state": {
                                "runState": "RUN_STATE_RUNNING",
                                "updateTime": "2026-12-06T05:59:30Z",
                            },
                        }
                    ]
                },
            }
        )
        with tempfile.TemporaryDirectory() as tmp:
            daemon = Path(tmp)
            (daemon / f"hub_{port}.json").write_text(
                json.dumps({"pid": 500, "httpPort": port, "csrfToken": "secret-token"})
            )
            procs = {
                400: make_proc(400, "antigravity", "/opt/antigravity/antigravity"),
                500: make_proc(500, "language_server", "/opt/antigravity/language_server"),
            }
            ok, reason = idle.check_antigravity(400, procs, daemon_dir=daemon, now=now)
            self.assertFalse(ok)
            self.assertIn("RUN_STATE_RUNNING", reason)

    def test_missing_discovery_file_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            procs = {
                400: make_proc(400, "antigravity", "/opt/antigravity/antigravity"),
                500: make_proc(500, "language_server", "/opt/antigravity/language_server"),
            }
            ok, reason = idle.check_antigravity(400, procs, daemon_dir=Path(tmp))
            self.assertFalse(ok)
            self.assertIn("missing Antigravity daemon metadata", reason)

    def test_no_local_language_server_passes(self):
        procs = {400: make_proc(400, "antigravity", "/opt/antigravity/antigravity")}
        ok, _ = idle.check_antigravity(400, procs)
        self.assertTrue(ok)


class FakeCodexWsServer:
    """Minimal RFC 6455 WebSocket server over Unix or TCP loopback socket."""

    def __init__(self, sock: socket.socket, threads: dict[str, str]):
        self.sock = sock
        self.threads = threads
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def close(self):
        self.stop_event.set()
        self.sock.close()
        self.thread.join(timeout=2)

    @staticmethod
    def _recv_exact(conn: socket.socket, n: int) -> bytes:
        buf = b""
        while len(buf) < n:
            chunk = conn.recv(n - len(buf))
            if not chunk:
                raise EOFError
            buf += chunk
        return buf

    @classmethod
    def _read_frame(cls, conn: socket.socket):
        b0, b1 = cls._recv_exact(conn, 2)
        opcode = b0 & 0x0F
        masked = bool(b1 & 0x80)
        size = b1 & 0x7F
        if size == 126:
            size = struct.unpack("!H", cls._recv_exact(conn, 2))[0]
        elif size == 127:
            size = struct.unpack("!Q", cls._recv_exact(conn, 8))[0]
        mask = cls._recv_exact(conn, 4) if masked else b""
        payload = cls._recv_exact(conn, size)
        if masked:
            payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        return opcode, payload

    @staticmethod
    def _send_text(conn: socket.socket, obj: dict):
        payload = json.dumps(obj).encode("utf-8")
        size = len(payload)
        header = bytes([0x81])
        if size < 126:
            header += bytes([size])
        elif size < 65536:
            header += bytes([126]) + struct.pack("!H", size)
        else:
            header += bytes([127]) + struct.pack("!Q", size)
        conn.sendall(header + payload)

    def _handle(self, conn: socket.socket):
        try:
            data = b""
            while b"\r\n\r\n" not in data:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                data += chunk
            key = None
            for line in data.decode("ascii", errors="ignore").splitlines():
                if line.lower().startswith("sec-websocket-key:"):
                    key = line.split(":", 1)[1].strip()
                    break
            assert key is not None
            accept = base64.b64encode(
                hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()
            ).decode()
            conn.sendall(
                (
                    "HTTP/1.1 101 Switching Protocols\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
                ).encode()
            )
            tids = list(self.threads)
            while True:
                opcode, payload = self._read_frame(conn)
                if opcode == 8:
                    return
                if opcode != 1:
                    continue
                msg = json.loads(payload.decode("utf-8"))
                method = msg.get("method")
                rid = msg.get("id")
                if method == "initialize":
                    self._send_text(conn, {"id": rid, "result": {"serverInfo": {"name": "fake"}}})
                elif method == "thread/loaded/list":
                    cursor = msg["params"].get("cursor")
                    if cursor is None and len(tids) > 1:
                        self._send_text(conn, {"id": rid, "result": {"data": tids[:1], "nextCursor": "c2"}})
                    elif cursor == "c2":
                        self._send_text(conn, {"id": rid, "result": {"data": tids[1:], "nextCursor": None}})
                    else:
                        self._send_text(conn, {"id": rid, "result": {"data": tids, "nextCursor": None}})
                elif method == "thread/read":
                    tid = msg["params"]["threadId"]
                    self._send_text(
                        conn,
                        {"id": rid, "result": {"thread": {"id": tid, "status": {"type": self.threads[tid]}}}},
                    )
        except (OSError, EOFError):
            pass
        finally:
            conn.close()

    def _run(self):
        self.sock.settimeout(0.5)
        while not self.stop_event.is_set():
            try:
                conn, _ = self.sock.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            self._handle(conn)


class ChatGptIdleTests(unittest.TestCase):
    def _start_unix_codex(self, path: Path, threads: dict[str, str]):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.bind(str(path))
        s.listen(5)
        srv = FakeCodexWsServer(s, threads)
        self.addCleanup(srv.close)
        return srv

    def _start_tcp_codex(self, threads: dict[str, str]) -> int:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", 0))
        s.listen(5)
        port = s.getsockname()[1]
        srv = FakeCodexWsServer(s, threads)
        self.addCleanup(srv.close)
        return port

    def test_bundled_chrome_blocks(self):
        procs = {
            10: make_proc(10, "ChatGPT", "/usr/lib/chatgpt/ChatGPT"),
            20: make_proc(20, "chrome", "/opt/google/chrome/chrome"),
        }
        ok, reason = idle.check_chatgpt(10, procs)
        self.assertFalse(ok)
        self.assertIn("bundled Chrome", reason)

    def test_stdio_codex_app_server_fails_closed(self):
        procs = {
            10: make_proc(10, "ChatGPT", "/usr/lib/chatgpt/ChatGPT"),
            20: make_proc(20, "codex", "/usr/lib/chatgpt/codex", ("codex", "app-server")),
        }
        ok, reason = idle.check_chatgpt(10, procs)
        self.assertFalse(ok)
        self.assertIn("stdio://", reason)

    def test_unix_codex_all_idle_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            sock_path = Path(tmp) / "codex.sock"
            self._start_unix_codex(sock_path, {"t1": "idle", "t2": "idle"})
            my_pid = os.getpid()
            procs = {
                10: make_proc(10, "ChatGPT", "/usr/lib/chatgpt/ChatGPT"),
                my_pid: make_proc(
                    my_pid,
                    "codex",
                    "/usr/lib/chatgpt/codex",
                    ("codex", "app-server", "--listen", f"unix://{sock_path}"),
                ),
            }
            ok, reason = idle.check_chatgpt(10, procs, default_codex_socket=sock_path)
            self.assertTrue(ok, reason)
            self.assertIn("2 loaded Codex thread(s) are idle", reason)

    def test_unix_codex_busy_thread_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            sock_path = Path(tmp) / "codex.sock"
            self._start_unix_codex(sock_path, {"t1": "idle", "t2": "active"})
            my_pid = os.getpid()
            procs = {
                10: make_proc(10, "ChatGPT", "/usr/lib/chatgpt/ChatGPT"),
                my_pid: make_proc(
                    my_pid,
                    "codex",
                    "/usr/lib/chatgpt/codex",
                    ("codex", "app-server", "--listen", f"unix://{sock_path}"),
                ),
            }
            ok, reason = idle.check_chatgpt(10, procs, default_codex_socket=sock_path)
            self.assertFalse(ok)
            self.assertIn("t2 is active", reason)

    def test_ws_loopback_codex_passes_when_idle(self):
        port = self._start_tcp_codex({"t1": "idle"})
        procs = {
            10: make_proc(10, "ChatGPT", "/usr/lib/chatgpt/ChatGPT"),
            20: make_proc(
                20,
                "codex",
                "/usr/lib/chatgpt/codex",
                ("codex", "app-server", f"--listen=ws://127.0.0.1:{port}"),
            ),
        }
        ok, reason = idle.check_chatgpt(10, procs, default_codex_socket=Path("/nonexistent.sock"))
        self.assertTrue(ok, reason)

    def test_no_local_codex_or_chrome_passes(self):
        procs = {
            10: make_proc(10, "ChatGPT", "/usr/lib/chatgpt/ChatGPT"),
            11: make_proc(11, "ChatGPT", "/usr/lib/chatgpt/ChatGPT", ("ChatGPT", "--type=renderer")),
            12: make_proc(12, "browser_crashpa", "/usr/lib/chatgpt/browser_crashpad_handler"),
        }
        ok, _ = idle.check_chatgpt(10, procs, default_codex_socket=Path("/nonexistent.sock"))
        self.assertTrue(ok)


if __name__ == "__main__":
    unittest.main()
