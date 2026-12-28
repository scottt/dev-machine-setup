#!/usr/bin/env python3
"""Fail-closed auto-stop readiness checks for containerized desktop apps.

Exits 0 only when:
  1. The GNOME desktop session is screen-locked OR idle for at least
     --idle-seconds (default 1800s / 30 min), AND
  2. The app-specific local session check confirms stopping the container
     will not interrupt local work.

Any query failure or ambiguous state fails closed (exits 1) with a reason
written to stderr.
"""

from __future__ import annotations

import argparse
import base64
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import struct
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request


DEFAULT_IDLE_SECONDS = 30 * 60
ANTIGRAVITY_RECENT_WINDOW = timedelta(hours=24)
MAX_PAGES = 50
MAX_CHILD_DEPTH = 3

CRASHPAD_NAMES = frozenset(
    {"chrome_crashpad_handler", "browser_crashpad_handler", "crashpad_handler"}
)
CHROME_NAMES = frozenset({"chrome", "google-chrome", "google-chrome-stable"})
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


@dataclass(frozen=True)
class ProcessInfo:
    pid: int
    ppid: int
    state: str
    comm: str
    exe: str | None
    cmdline: tuple[str, ...]


def busctl_call(service: str, obj_path: str, interface: str, method: str) -> list:
    result = subprocess.run(
        [
            "busctl",
            "--user",
            "--json=short",
            "call",
            service,
            obj_path,
            interface,
            method,
        ],
        capture_output=True,
        text=True,
        timeout=5,
        check=True,
    )
    payload = json.loads(result.stdout)
    data = payload.get("data")
    if not isinstance(data, list):
        raise ValueError(f"unexpected busctl response for {interface}.{method}")
    return data


def check_desktop_idle(
    idle_seconds: int = DEFAULT_IDLE_SECONDS,
    call_fn=busctl_call,
) -> tuple[bool, str]:
    errors = []
    try:
        locked_data = call_fn(
            "org.gnome.ScreenSaver",
            "/org/gnome/ScreenSaver",
            "org.gnome.ScreenSaver",
            "GetActive",
        )
        if len(locked_data) == 1 and isinstance(locked_data[0], bool):
            if locked_data[0]:
                return True, "desktop screen is locked"
        else:
            errors.append("unexpected ScreenSaver.GetActive response")
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, KeyError) as exc:
        errors.append(f"ScreenSaver.GetActive failed: {exc}")

    try:
        idle_data = call_fn(
            "org.gnome.Mutter.IdleMonitor",
            "/org/gnome/Mutter/IdleMonitor/Core",
            "org.gnome.Mutter.IdleMonitor",
            "GetIdletime",
        )
        if (
            len(idle_data) == 1
            and isinstance(idle_data[0], int)
            and not isinstance(idle_data[0], bool)
            and idle_data[0] >= 0
        ):
            idle_ms = idle_data[0]
            if idle_ms >= idle_seconds * 1000:
                return True, f"desktop idle for {idle_ms // 1000}s"
            return (
                False,
                f"desktop active (idle {idle_ms // 1000}s < {idle_seconds}s, screen unlocked)",
            )
        errors.append("unexpected Mutter.IdleMonitor.GetIdletime response")
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, KeyError) as exc:
        errors.append(f"Mutter.IdleMonitor.GetIdletime failed: {exc}")

    return False, "cannot verify desktop idle/lock state (" + "; ".join(errors) + ")"


def inspect_container_main_pid(container_name: str) -> int:
    result = subprocess.run(
        [
            "podman",
            "container",
            "inspect",
            "--format",
            "{{.State.Running}} {{.State.Pid}}",
            container_name,
        ],
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    parts = result.stdout.strip().split()
    if len(parts) != 2 or parts[0] != "true":
        raise RuntimeError(f"container {container_name} is not running")
    pid = int(parts[1])
    if pid <= 0:
        raise RuntimeError(f"container {container_name} has invalid PID {pid}")
    return pid


def parse_proc_stat(text: str) -> tuple[str, str, int]:
    start = text.find("(")
    end = text.rfind(")")
    if start < 0 or end <= start:
        raise ValueError("malformed /proc/stat")
    comm = text[start + 1 : end]
    fields = text[end + 2 :].split()
    if len(fields) < 2:
        raise ValueError("truncated /proc/stat")
    return comm, fields[0], int(fields[1])


def read_process_info(pid: int, proc_root: Path = Path("/proc")) -> ProcessInfo | None:
    pdir = proc_root / str(pid)
    try:
        comm, state, ppid = parse_proc_stat((pdir / "stat").read_text())
    except (FileNotFoundError, ProcessLookupError):
        return None
    if state == "Z":
        return None

    try:
        comm_text = (pdir / "comm").read_text().strip()
        if comm_text:
            comm = comm_text
    except OSError:
        pass

    exe: str | None = None
    try:
        target = os.readlink(pdir / "exe")
        if target.endswith(" (deleted)"):
            target = target[: -len(" (deleted)")]
        exe = target
    except (FileNotFoundError, ProcessLookupError):
        return None
    except OSError:
        exe = None

    cmdline: tuple[str, ...] = ()
    try:
        raw = (pdir / "cmdline").read_bytes()
        if raw:
            parts = raw.decode("utf-8", errors="replace").split("\0")
            if parts and parts[-1] == "":
                parts.pop()
            cmdline = tuple(parts)
    except OSError:
        pass

    return ProcessInfo(
        pid=pid,
        ppid=ppid,
        state=state,
        comm=comm,
        exe=exe,
        cmdline=cmdline,
    )


def collect_container_processes(
    main_pid: int,
    proc_root: Path = Path("/proc"),
    cgroup_root: Path = Path("/sys/fs/cgroup"),
) -> dict[int, ProcessInfo]:
    cgroup_text = (proc_root / str(main_pid) / "cgroup").read_text()
    rel_path = None
    for line in cgroup_text.splitlines():
        if line.startswith("0::"):
            rel_path = line[3:].strip()
            break
    if not rel_path:
        raise RuntimeError(f"no unified cgroup v2 path for PID {main_pid}")

    cg_dir = cgroup_root / rel_path.lstrip("/")
    if not cg_dir.is_dir():
        raise RuntimeError(f"container cgroup directory missing: {cg_dir}")

    pids: set[int] = set()
    for root, _, files in os.walk(cg_dir):
        if "cgroup.procs" not in files:
            continue
        procs_file = Path(root) / "cgroup.procs"
        try:
            for line in procs_file.read_text().splitlines():
                line = line.strip()
                if line:
                    pids.add(int(line))
        except OSError:
            continue

    pids.add(main_pid)
    procs: dict[int, ProcessInfo] = {}
    for pid in sorted(pids):
        info = read_process_info(pid, proc_root=proc_root)
        if info is not None:
            procs[pid] = info

    if main_pid not in procs:
        raise RuntimeError(f"container main PID {main_pid} is not alive")
    return procs


def collect_host_processes(
    main_pid: int,
    root: str,
    proc_root: Path = Path("/proc"),
    cgroup_root: Path = Path("/sys/fs/cgroup"),
) -> dict[int, ProcessInfo]:
    """Return the processes of an app running on the host from ROOT.

    There's no container to enumerate, so combine three sources: the main
    process's descendants, its cgroup (which keeps daemonized children), and
    everything running from the app's own directory, such as its Chrome. The
    cgroup can hold other programs if the app was started from a terminal;
    counting those can only postpone an update.
    """
    procs = collect_container_processes(main_pid, proc_root, cgroup_root)
    everything: dict[int, ProcessInfo] = {}
    children: dict[int, list[int]] = {}
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            info = read_process_info(int(entry.name), proc_root=proc_root)
        except (OSError, ValueError):
            continue
        if info is not None:
            everything[info.pid] = info
            children.setdefault(info.ppid, []).append(info.pid)
    pending = [main_pid] + [
        pid for pid, info in everything.items() if info.exe and info.exe.startswith(f"{root}/")
    ]
    seen: set[int] = set()
    while pending:
        pid = pending.pop()
        if pid in seen:
            continue
        seen.add(pid)
        if pid in everything:
            procs[pid] = everything[pid]
        pending.extend(children.get(pid, ()))
    return procs


def _exe_name(proc: ProcessInfo) -> str:
    if proc.exe:
        return Path(proc.exe).name
    if proc.cmdline:
        return Path(proc.cmdline[0]).name
    return proc.comm


# --- Claude Desktop ---


def check_claude(main_pid: int, procs: dict[int, ProcessInfo]) -> tuple[bool, str]:
    main = procs.get(main_pid)
    if main is None or not main.exe:
        return False, "cannot resolve Claude Desktop main executable"
    main_exe = main.exe

    blockers: list[str] = []
    for pid, proc in sorted(procs.items()):
        if pid == main_pid:
            continue
        if proc.exe is None:
            blockers.append(f"{proc.comm}({pid})")
            continue
        if proc.exe == main_exe:
            continue
        exe_name = Path(proc.exe).name
        if proc.comm in CRASHPAD_NAMES or exe_name in CRASHPAD_NAMES:
            continue
        if exe_name == "ssh" and proc.comm == "ssh":
            continue
        blockers.append(f"{proc.comm}({pid})")

    if blockers:
        preview = ", ".join(blockers[:5])
        if len(blockers) > 5:
            preview += f" (+{len(blockers) - 5} more)"
        return False, f"Claude has local child process(es): {preview}"
    return True, "no local Claude child processes running"


# --- Antigravity Desktop ---


def _parse_rfc3339(value: str | None) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    match = re.fullmatch(
        r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d+))?(Z|[+-]\d{2}:\d{2})",
        value,
    )
    if not match:
        return None
    base, frac, tz = match.groups()
    if frac:
        frac = "." + frac[:6].ljust(6, "0")
    else:
        frac = ""
    if tz == "Z":
        tz = "+00:00"
    try:
        return datetime.fromisoformat(base + frac + tz)
    except ValueError:
        return None


def _is_antigravity_ls(proc: ProcessInfo) -> bool:
    return (
        proc.comm.startswith("language_server")
        or _exe_name(proc).startswith("language_server")
    )


def _antigravity_list_conversations(
    opener: urllib.request.OpenerDirector,
    port: int,
    token: str,
    body: dict,
) -> list[dict]:
    conversations: list[dict] = []
    page_token = None
    seen_tokens: set[str] = set()
    for _ in range(MAX_PAGES):
        payload = dict(body)
        if page_token:
            payload["pageToken"] = page_token
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/product.v1.ConversationService/ListConversations",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Connect-Protocol-Version": "1",
                "x-antigravity-csrf-token": token,
            },
            method="POST",
        )
        with opener.open(req, timeout=5) as resp:
            data = json.load(resp)
        batch = data.get("conversations", [])
        if not isinstance(batch, list):
            raise ValueError("unexpected conversations field in ListConversations response")
        conversations.extend(batch)
        next_token = data.get("nextPageToken")
        if not next_token:
            return conversations
        if next_token in seen_tokens:
            raise RuntimeError("repeated nextPageToken from ConversationService")
        seen_tokens.add(next_token)
        page_token = next_token
    raise RuntimeError("ConversationService pagination exceeded limit")


def check_antigravity(
    main_pid: int,
    procs: dict[int, ProcessInfo],
    daemon_dir: Path | None = None,
    now: datetime | None = None,
) -> tuple[bool, str]:
    del main_pid
    ls_pids = {pid for pid, proc in procs.items() if _is_antigravity_ls(proc)}
    if not ls_pids:
        return True, "no local Antigravity language server running"

    if daemon_dir is None:
        override = os.environ.get("ANTIGRAVITY_DAEMON_DIR")
        daemon_dir = Path(override) if override else Path.home() / ".gemini/antigravity/daemon"

    if not daemon_dir.is_dir():
        return False, f"Antigravity daemon directory missing: {daemon_dir}"

    matched: dict[int, dict] = {}
    for path in sorted(daemon_dir.glob("*.json")):
        try:
            entry = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(entry, dict):
            continue
        pid = entry.get("pid")
        if isinstance(pid, int) and pid in ls_pids:
            matched[pid] = entry

    missing = sorted(ls_pids - set(matched))
    if missing:
        return False, f"missing Antigravity daemon metadata for PID(s): {', '.join(map(str, missing))}"

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    cutoff = (now or datetime.now(timezone.utc)) - ANTIGRAVITY_RECENT_WINDOW
    total_checked = 0

    for pid in sorted(matched):
        entry = matched[pid]
        port = entry.get("httpPort")
        token = entry.get("csrfToken")
        if not isinstance(port, int) or isinstance(port, bool) or port <= 0 or not isinstance(token, str) or not token:
            return False, f"invalid Antigravity daemon metadata for PID {pid}"

        try:
            top_level = _antigravity_list_conversations(
                opener,
                port,
                token,
                {"pageSize": 100, "includeArchived": True},
            )
            visited: set[str] = set()
            queue: list[tuple[dict, int]] = [(conv, 0) for conv in top_level]
            while queue:
                conv, depth = queue.pop(0)
                conv_id = conv.get("id")
                if isinstance(conv_id, str) and conv_id in visited:
                    continue
                if isinstance(conv_id, str):
                    visited.add(conv_id)
                total_checked += 1
                state = conv.get("state") or {}
                run_state = state.get("runState")
                if run_state != "RUN_STATE_IDLE":
                    label = conv_id[:8] if isinstance(conv_id, str) and conv_id else "?"
                    return False, f"Antigravity conversation {label} is {run_state or 'unknown'}"

                if depth < MAX_CHILD_DEPTH and isinstance(conv_id, str) and conv_id:
                    updated = _parse_rfc3339(state.get("updateTime"))
                    if updated is None or updated >= cutoff:
                        children = _antigravity_list_conversations(
                            opener,
                            port,
                            token,
                            {
                                "pageSize": 100,
                                "includeArchived": True,
                                "parentConversationId": conv_id,
                            },
                        )
                        for child in children:
                            queue.append((child, depth + 1))
        except (OSError, ValueError, RuntimeError, urllib.error.URLError) as exc:
            return False, f"failed to query Antigravity language server (PID {pid}): {exc}"

    return True, f"all {total_checked} local Antigravity conversation(s) are idle"


# --- ChatGPT / Codex Desktop ---


class CodexWsClient:
    """Minimal RFC 6455 WebSocket JSON-RPC client for codex app-server."""

    def __init__(self, sock: socket.socket, host_header: str = "localhost", path: str = "/"):
        self.sock = sock
        self.sock.settimeout(10)
        self.buffer = b""
        self.seq = 0
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        self.sock.sendall(
            (
                f"GET {path} HTTP/1.1\r\n"
                f"Host: {host_header}\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                "Sec-WebSocket-Version: 13\r\n"
                f"Sec-WebSocket-Key: {key}\r\n\r\n"
            ).encode("ascii")
        )
        while b"\r\n\r\n" not in self.buffer:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise RuntimeError("WebSocket handshake closed")
            self.buffer += chunk
        headers, self.buffer = self.buffer.split(b"\r\n\r\n", 1)
        if b"101 " not in headers.split(b"\r\n", 1)[0]:
            raise RuntimeError("WebSocket upgrade rejected")
        expected = base64.b64encode(
            hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()
        )
        if expected.lower() not in headers.lower():
            raise RuntimeError("invalid Sec-WebSocket-Accept")

        self.call(
            "initialize",
            {
                "clientInfo": {"name": "desktop-app-idle", "version": "1.0"},
                "capabilities": {"experimentalApi": True},
            },
        )
        self.send({"method": "initialized", "params": {}})

    def _frame(self, opcode: int, payload: bytes) -> None:
        size = len(payload)
        header = bytes([0x80 | opcode])
        if size < 126:
            header += bytes([0x80 | size])
        elif size < 65536:
            header += bytes([0x80 | 126]) + struct.pack("!H", size)
        else:
            header += bytes([0x80 | 127]) + struct.pack("!Q", size)
        mask = os.urandom(4)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(header + mask + masked)

    def send(self, message: dict) -> None:
        self._frame(1, json.dumps(message).encode("utf-8"))

    def _need(self, length: int) -> None:
        while len(self.buffer) < length:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise RuntimeError("WebSocket disconnected")
            self.buffer += chunk

    def read(self) -> dict:
        fragments: list[bytes] = []
        while True:
            self._need(2)
            b0, b1 = self.buffer[0], self.buffer[1]
            fin = bool(b0 & 0x80)
            opcode = b0 & 0x0F
            masked = bool(b1 & 0x80)
            size = b1 & 0x7F
            offset = 2
            if size == 126:
                self._need(offset + 2)
                size = struct.unpack("!H", self.buffer[offset : offset + 2])[0]
                offset += 2
            elif size == 127:
                self._need(offset + 8)
                size = struct.unpack("!Q", self.buffer[offset : offset + 8])[0]
                offset += 8
            mask_key = b""
            if masked:
                self._need(offset + 4)
                mask_key = self.buffer[offset : offset + 4]
                offset += 4
            self._need(offset + size)
            payload = self.buffer[offset : offset + size]
            self.buffer = self.buffer[offset + size :]
            if masked:
                payload = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))

            if opcode == 9:  # Ping
                self._frame(10, payload)
                continue
            if opcode == 10:  # Pong
                continue
            if opcode == 8:  # Close
                raise RuntimeError("WebSocket closed by server")
            if opcode in (0, 1):
                fragments.append(payload)
                if fin:
                    return json.loads(b"".join(fragments).decode("utf-8"))
                continue
            raise RuntimeError(f"unexpected WebSocket opcode {opcode}")

    def call(self, method: str, params: dict) -> dict:
        self.seq += 1
        req_id = self.seq
        self.send({"id": req_id, "method": method, "params": params})
        while True:
            msg = self.read()
            if msg.get("id") == req_id:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg["result"]

    def close(self) -> None:
        try:
            self._frame(8, struct.pack("!H", 1000))
        except OSError:
            pass
        finally:
            self.sock.close()


def _unix_socket_peer_cred(sock: socket.socket) -> tuple[int, int]:
    raw = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    peer_pid, uid, _ = struct.unpack("3i", raw)
    return peer_pid, uid


def _query_codex_idle(kind: str, target: str, allowed_peer_pids: set[int] | None) -> tuple[bool, str]:
    sock: socket.socket | None = None
    client: CodexWsClient | None = None
    try:
        if kind == "unix":
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.settimeout(5)
            sock.connect(target)
            peer_pid, uid = _unix_socket_peer_cred(sock)
            if uid != os.getuid():
                return False, f"Codex socket {target} belongs to unexpected UID {uid}"
            if allowed_peer_pids is not None and peer_pid not in allowed_peer_pids:
                return False, f"Codex socket {target} peer PID {peer_pid} is outside container"
            client = CodexWsClient(sock, host_header="localhost", path="/")
        elif kind == "ws":
            parsed = urllib.parse.urlparse(target)
            if parsed.scheme != "ws" or parsed.hostname not in LOOPBACK_HOSTS or not parsed.port:
                return False, f"unsupported Codex WebSocket URL: {target}"
            sock = socket.create_connection((parsed.hostname, parsed.port), timeout=5)
            path = parsed.path or "/"
            if parsed.query:
                path += "?" + parsed.query
            client = CodexWsClient(sock, host_header=parsed.netloc, path=path)
        else:
            return False, f"unknown Codex endpoint kind: {kind}"

        cursor = None
        seen_cursors: set[str] = set()
        total = 0
        for _ in range(MAX_PAGES):
            page = client.call("thread/loaded/list", {"limit": 100, "cursor": cursor})
            for thread_id in page["data"]:
                record = client.call("thread/read", {"threadId": thread_id, "includeTurns": False})
                status = record["thread"]["status"]["type"]
                total += 1
                if status != "idle":
                    return False, f"Codex thread {thread_id} is {status}"
            cursor = page.get("nextCursor")
            if cursor is None:
                return True, f"all {total} loaded Codex thread(s) are idle"
            if cursor in seen_cursors:
                return False, "repeated cursor while checking Codex threads"
            seen_cursors.add(cursor)
        return False, "Codex thread listing exceeded pagination limit"
    except (OSError, ValueError, KeyError, RuntimeError, json.JSONDecodeError) as exc:
        return False, f"failed to query Codex app-server ({target}): {exc}"
    finally:
        if client is not None:
            client.close()
        elif sock is not None:
            sock.close()


def _extract_listen_arg(args: tuple[str, ...]) -> str | None:
    for idx, arg in enumerate(args):
        if arg == "--listen" and idx + 1 < len(args):
            return args[idx + 1]
        if arg.startswith("--listen="):
            return arg.split("=", 1)[1]
    return None


def _is_bundled_chrome(proc: ProcessInfo, main_exe: str | None) -> bool:
    if main_exe and proc.exe == main_exe:
        return False
    exe_name = _exe_name(proc)
    if proc.comm in CRASHPAD_NAMES or exe_name in CRASHPAD_NAMES:
        return False
    if proc.exe and "/chrome/chrome" in proc.exe:
        return True
    return exe_name in CHROME_NAMES or proc.comm in CHROME_NAMES


def check_chatgpt(
    main_pid: int,
    procs: dict[int, ProcessInfo],
    default_codex_socket: Path | None = None,
) -> tuple[bool, str]:
    main = procs.get(main_pid)
    main_exe = main.exe if main else None
    container_pids = set(procs)

    if default_codex_socket is None:
        codex_home = Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex")))
        default_codex_socket = codex_home / "app-server-control/app-server-control.sock"

    for pid, proc in sorted(procs.items()):
        if pid != main_pid and _is_bundled_chrome(proc, main_exe):
            return False, f"bundled Chrome is running ({proc.comm} PID {pid})"

    endpoints: list[tuple[str, str, set[int] | None]] = []
    has_code_mode_host = False

    for pid, proc in sorted(procs.items()):
        name = _exe_name(proc)
        if name == "codex-code-mode-host" or proc.comm == "codex-code-mode-host":
            has_code_mode_host = True
            continue
        if name != "codex" and proc.comm != "codex":
            continue

        args = proc.cmdline[1:]
        if "app-server" not in args:
            return False, f"local codex process (PID {pid}) is running"

        subargs = args[args.index("app-server") + 1 :]
        if "proxy" in subargs:
            endpoints.append(("unix", str(default_codex_socket), None))
            continue

        listen = _extract_listen_arg(subargs)
        if listen == "unix://":
            endpoints.append(("unix", str(default_codex_socket), container_pids))
        elif listen and listen.startswith("unix://"):
            endpoints.append(("unix", listen[len("unix://") :], container_pids))
        elif listen and listen.startswith("ws://"):
            endpoints.append(("ws", listen, None))
        else:
            return (
                False,
                f"local codex app-server (PID {pid}) uses non-queryable transport ({listen or 'stdio://'})",
            )

    if not endpoints and has_code_mode_host:
        return False, "local codex-code-mode-host is running without a queryable app-server"

    if not endpoints and default_codex_socket.exists():
        # Check whether the default control socket belongs to a process inside this container.
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
                probe.settimeout(2)
                probe.connect(str(default_codex_socket))
                peer_pid, uid = _unix_socket_peer_cred(probe)
                if uid == os.getuid() and peer_pid in container_pids:
                    endpoints.append(("unix", str(default_codex_socket), container_pids))
        except OSError:
            pass

    if not endpoints:
        return True, "no local Codex app-server or bundled Chrome running"

    seen: set[tuple[str, str]] = set()
    summaries: list[str] = []
    for kind, target, peer_pids in endpoints:
        key = (kind, target)
        if key in seen:
            continue
        seen.add(key)
        ok, reason = _query_codex_idle(kind, target, peer_pids)
        if not ok:
            return False, reason
        summaries.append(reason)

    return True, "; ".join(summaries)


def check_app(
    app_id: str,
    container_name: str | None,
    idle_seconds: int = DEFAULT_IDLE_SECONDS,
    skip_desktop_idle: bool = False,
    host_pid: int | None = None,
    host_root: str | None = None,
) -> tuple[bool, str]:
    if not skip_desktop_idle:
        desktop_ok, desktop_reason = check_desktop_idle(idle_seconds=idle_seconds)
        if not desktop_ok:
            return False, desktop_reason
    else:
        desktop_reason = "desktop idle check skipped"

    try:
        if host_pid is not None:
            main_pid = host_pid
            procs = collect_host_processes(main_pid, host_root)
        else:
            main_pid = inspect_container_main_pid(container_name)
            procs = collect_container_processes(main_pid)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        return False, f"failed to inspect {container_name or f'PID {host_pid}'}: {exc}"

    if app_id == "claude-desktop":
        app_ok, app_reason = check_claude(main_pid, procs)
    elif app_id == "antigravity-desktop":
        app_ok, app_reason = check_antigravity(main_pid, procs)
    elif app_id == "chatgpt-desktop":
        app_ok, app_reason = check_chatgpt(main_pid, procs)
    else:
        return False, f"auto-stop is not configured for {app_id}"

    if not app_ok:
        return False, app_reason
    return True, f"{desktop_reason}; {app_reason}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--idle-seconds",
        type=int,
        default=DEFAULT_IDLE_SECONDS,
        help=f"minimum GNOME idle time in seconds when unlocked (default: {DEFAULT_IDLE_SECONDS})",
    )
    parser.add_argument(
        "--skip-desktop-idle",
        action="store_true",
        help="skip the GNOME screen-lock/idle gate (for testing)",
    )
    parser.add_argument("app_id", choices=("claude-desktop", "chatgpt-desktop", "antigravity-desktop"))
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("container_name", nargs="?")
    target.add_argument("--host-pid", type=int, help="main process of an app running on the host")
    parser.add_argument("--host-root", help="directory the host app runs from (with --host-pid)")
    args = parser.parse_args(argv)
    if (args.host_pid is None) != (args.host_root is None):
        parser.error("--host-pid and --host-root go together")
    if args.idle_seconds < 0:
        parser.error("--idle-seconds must be non-negative")

    ok, reason = check_app(
        args.app_id,
        args.container_name,
        idle_seconds=args.idle_seconds,
        skip_desktop_idle=args.skip_desktop_idle,
        host_pid=args.host_pid,
        host_root=args.host_root,
    )
    if ok:
        print(f"{args.app_id}: auto-stop allowed: {reason}", file=sys.stderr)
        return 0
    print(f"{args.app_id}: auto-stop deferred: {reason}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
