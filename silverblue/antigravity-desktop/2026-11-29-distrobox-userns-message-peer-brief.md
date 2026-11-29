# Brief: Rootless Distrobox UID Mapping vs. `message-peer` Trusted-Path Checks on Silverblue (`evox1`)

- **Date:** `2026-11-29`
- **Host / Environment:** `evox1` (Fedora Silverblue `7.3.6-300.fc45.x86_64`), Antigravity Desktop `2.35.2` running inside rootless Podman / Distrobox container `antigravity` (`--userns=keep-id`, `HOME=/var/home/scottt`, `uid=1000`).
- **Affected Components:** Any security-hardened local binary spawned by Antigravity inside the container — specifically `message-peer agy-dispatch` (Antigravity plugin sidecar at `~/.gemini/config/plugins/messaging-agy-dispatch/sidecars/agy-dispatch/sidecar.json`) and `message-peer live-mcp` (MCP server in `~/.gemini/config/mcp_config.json`).

---

## 1. Observed Failure

After packaging `messaging-agy-dispatch` as an Antigravity plugin on `evox1`, `language_server` (`2.35.2`, `--enable_sidecars`) hot-loaded and launched the sidecar immediately, but it exited with status `1` on every attempt:

```text
=== sidecar "messaging-agy-dispatch/agy-dispatch" started at 2026-11-29T13:22:45+08:00 ===
=== sidecar "messaging-agy-dispatch/agy-dispatch" runs unsandboxed ===
message-peer: system temp root must be root-owned with sticky bit
```

*(Captured from `~/.gemini/antigravity/sidecar_data/messaging-agy-dispatch/agy-dispatch/logs/sidecar.log`.)*

---

## 2. Root Cause Analysis

This is **not** a kernel permission (`EACCES`) error — the Antigravity container already has OS read/write permission to `/var/home/scottt` and `/tmp`. The rejection comes from **`message-peer`'s own defense-in-depth ownership checks** colliding with how Linux rootless `--userns=keep-id` user namespaces expose host `root`-owned bind mounts.

### 2.1 What `message-peer` enforces (`broker/src/ipc.rs`, `MB-D19` / `MB-D28`)

1. **Sticky root-owned `/tmp` check (`verified_system_temp_root()` / `my_euid()`):**
   - To derive its own effective UID without `unsafe { libc::geteuid() }`, `my_euid()` creates a private `0600` tempfile in `/tmp` and `fstat`s it.
   - Before touching `/tmp`, `verified_system_temp_root()` requires `/tmp` to be a real directory (not a symlink) with `meta.uid() == 0` and sticky bit `01000`.
2. **Full trusted-ancestor walk (`verify_trusted_dir_walk()` / `check_trusted_ancestor_component()`):**
   - To prevent a local attacker from `rename()`-swapping a parent directory to spoof `edge/endpoint.json` or a Unix domain socket even when `edge/` is `0700`, every `message-peer` command walks from `/` down to `state_dir` (`/var/home/scottt/.../edge`) and the daemon socket path (`/run/user/1000/cmm-<hash>/box.sock`), requiring every ancestor component to satisfy:
     - `uid == euid || uid == 0`, and
     - not group/world-writable unless `uid == 0` with sticky bit `01000`.

### 2.2 Why rootless Distrobox (`--userns=keep-id`) breaks `uid == 0`

- On the `evox1` host, `/tmp`, `/var/home`, and `/run` are owned by **host `uid 0` (`root`)**.
- Under rootless Podman `--userns=keep-id`:
  - `scottt` (`uid 1000`) is mapped 1-to-1 into the container,
  - container internal `uid 0` is mapped to a subordinate host UID from `/etc/subuid` (e.g., `100000`), and
  - **host `uid 0` is unmapped inside the container's user namespace.**
- Whenever a process inside the container calls `stat()` on a host bind mount owned by an unmapped host UID, the Linux kernel reports `overflowuid` — **`65534` (`nobody`)**.
- Therefore, inside Distrobox:
  - `stat("/tmp").uid == 65534` (`!= 0`) → immediately fails `verified_system_temp_root()`.
  - Host-mounted `/var/home` and `/run` also report `uid == 65534` → would fail `verify_trusted_dir_walk()` even if `my_euid()` read `/proc/self` instead of `/tmp`.

### 2.3 Why two tempting shortcuts do NOT work

1. **Cannot map host `uid 0` into a rootless user namespace:**
   The Linux kernel and `newuidmap(1)` strictly forbid unprivileged users from mapping host `uid 0` into a user namespace (doing so would undermine host isolation).
2. **Cannot safely relax `broker/src/ipc.rs` to trust `uid 65534`:**
   Inside a `--userns=keep-id` container, **all** unmapped host UIDs — both host `root` (`0`) *and* other local host users (`1001`, `1002`, ...) — collapse identically to `65534`. A process inside the container cannot distinguish a host-root-owned directory from an untrusted user's directory via `stat()`.

---

## 3. Packaging & Configuration Options

### Option 1 (Recommended — stays 100% rootless): Narrow host bind mounts
Distrobox triggers `uid 65534` specifically because it bind-mounts host-root-owned parent directories (`/tmp`, `/var/home`, `/run`) wholesale.

Instead, configure the rootless `--userns=keep-id` container so parent directories come from the container filesystem (owned by **container `uid 0`**) and **only `uid 1000`-owned mountpoints** are bind-mounted from the host:

| Path in container | Source | Owner seen in container | Result in `message-peer` |
|---|---|---|---|
| `/tmp` | Container `tmpfs` (`mode=1777`) | `uid 0` (`1777`) | Passes `verified_system_temp_root()` |
| `/`, `/var`, `/var/home` | Container overlay dirs (`0755`) | `uid 0` | Passes ancestor walk |
| `/var/home/scottt` | Bind mount from host `/var/home/scottt` | `uid 1000 == euid` | Passes ancestor + `0700` leaf checks |
| `/run`, `/run/user` | Container dirs (`0755`) | `uid 0` | Passes ancestor walk |
| `/run/user/1000` | Bind mount from host `/run/user/1000` | `uid 1000 == euid` | Passes checks **and** reaches host `agent-messaging-v2-daemon.service` socket (`/run/user/1000/cmm-.../box.sock`) |

- **Desktop integration notes:**
  - Wayland (`wayland-0`), D-Bus (`bus`), and PipeWire already live inside `/run/user/1000` and work automatically.
  - If anything inside the container needs XWayland/X11, bind-mount only `/tmp/.X11-unix:/tmp/.X11-unix` on top of the container `tmpfs /tmp` instead of bind-mounting all of host `/tmp`.
  - Keep `--net=host` (or shared loopback) so `agentapi` and local services share `127.0.0.1` cleanly.

### Option 2: Rootful Podman (`--userns=host`, `--user 1000:1000`)
Run the Antigravity container under rootful Podman with `--userns=host` while running the application process unprivileged as `--user 1000:1000`.
- **Pros:** Zero UID remapping; host `uid 0` is literally `uid 0` on every bind mount.
- **Cons:** Gives up rootless user-namespace isolation for the container.

### Option 3: Keep existing Distrobox mounts + wrap `message-peer` with `distrobox-host-exec`
Invoke `distrobox-host-exec /var/home/scottt/work/chatgpt-cross-machine-messaging/.runtime/messaging-v2/message-peer ...` in `evox1`'s `sidecar.json` and `mcp_config.json`.
- **Pros:** Zero container repackaging; `message-peer` runs on the host namespace immediately.
- **Cons:** Extra `distrobox-host-exec` indirection for every MCP/sidecar launch, and requires verifying `ANTIGRAVITY_LS_ADDRESS` and `ANTIGRAVITY_CSRF_TOKEN` are forwarded through `host-spawn`.

---

## 4. Verification Checklist (After Applying Option 1)

Run inside the updated `antigravity` container on `evox1`:

```bash
# 1. Confirm zero uid=65534 (nobody) components along /tmp, $HOME, and XDG_RUNTIME_DIR:
stat -c '%u %a %n' /tmp /var /var/home /var/home/scottt /run /run/user /run/user/1000
# Expected: uid 0 on /tmp (1777), /var, /var/home, /run, /run/user; uid 1000 on /var/home/scottt and /run/user/1000.

# 2. Confirm host messaging-v2 daemon socket is visible under /run/user/1000:
ls -la /run/user/1000/cmm-*/box.sock

# 3. Confirm message-peer passes ipc.rs checks inside the container:
/var/home/scottt/work/chatgpt-cross-machine-messaging/.runtime/messaging-v2/message-peer \
  agy-dispatch /var/home/scottt/work/chatgpt-cross-machine-messaging/.runtime/messaging-v2/edge \
  --config /var/home/scottt/work/chatgpt-cross-machine-messaging/.runtime/messaging-v2/agy-targets.json --once
```

Then verify from `tt0` in one call:

```bash
.runtime/worktrees/agy-adapter-v2/scripts/edge-status evox1
```

Expected: `messaging-agy-dispatch/agy-dispatch` stays running in `ps`, `sidecar.log` shows no temp-root/ancestor errors, and `handoffs` advances from `0`.
