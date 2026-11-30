#!/usr/bin/env python3
"""Read desktop-user observations and exercise local desktop capabilities."""

import argparse
import ctypes as C
import hashlib
import json
import os
from pathlib import Path
import pwd
import resource
import shutil
import socket
import stat
import ssl
import subprocess
import time


# Dates on opposite sides of most DST transitions, always in the same year.
TIME_SAMPLES = (1705320000, 1721044800)
FONTS = {
    "font_return": "↵⏎↩",
    "font_bopomofo": "ㄅㄆㄇㄈ",
    "font_cjk": "臺灣繁體字",
}
MOUNT_POINTS = (
    "/tmp", "/dev", "/dev/shm", "/run/host", "/tmp/.X11-unix",
    "/run/dbus/system_bus_socket", "/usr/local/share/fonts",
    "/usr/local/share/fonts/host-system", "/usr/local/share/fonts/host-local",
    "/usr/local/share/themes", "/usr/local/share/icons", "/etc/localtime",
    "/usr/share/fonts", "/usr/share/themes", "/usr/share/icons",
    "/run/udev/data", "/run/media", "/run/libvirt", "/etc/machine-id", "/var/lib/dbus/machine-id",
    "/run/systemd/journal/socket", "/run/systemd/journal/dev-log",
    "/etc/pki/ca-trust/extracted", "/etc/pki/tls/certs", "/etc/ssl/certs",
)
ENV_NAMES = (
    "LANG LANGUAGE LC_ALL LC_CTYPE LC_NUMERIC LC_TIME LC_COLLATE LC_MONETARY LC_MESSAGES LC_PAPER "
    "LC_NAME LC_ADDRESS LC_TELEPHONE LC_MEASUREMENT LC_IDENTIFICATION TZ DISPLAY WAYLAND_DISPLAY XAUTHORITY "
    "USER LOGNAME SHELL XDG_DATA_HOME XDG_CONFIG_HOME GTK_THEME XCURSOR_THEME XCURSOR_PATH XCURSOR_SIZE "
    "DBUS_SESSION_BUS_ADDRESS SSH_AUTH_SOCK XDG_CURRENT_DESKTOP XDG_DATA_DIRS XDG_CONFIG_DIRS "
    "XDG_SESSION_TYPE XDG_RUNTIME_DIR XDG_CACHE_HOME GTK_IM_MODULE QT_IM_MODULE XMODIFIERS "
    "http_proxy https_proxy no_proxy HTTP_PROXY HTTPS_PROXY NO_PROXY ALL_PROXY all_proxy SSL_CERT_FILE CURL_CA_BUNDLE REQUESTS_CA_BUNDLE NODE_EXTRA_CA_CERTS"
).split()


def result(status, detail):
    return {"status": status, "detail": detail}


def font_checks():
    # Ask the Linux text stack to shape AND draw the samples. A missing-glyph
    # box also produces ink, so both Pango's unknown count and pixels matter.
    try:
        cairo = C.CDLL("libcairo.so.2")
        pango = C.CDLL("libpango-1.0.so.0")
        pc = C.CDLL("libpangocairo-1.0.so.0")
        gobject = C.CDLL("libgobject-2.0.so.0")
    except OSError:
        return {name: result("unobserved", "Pango/Cairo unavailable") for name in FONTS}

    def function(lib, name, returns, *arguments):
        fn = getattr(lib, name)
        fn.argtypes = arguments
        fn.restype = returns
        return fn

    ptr, integer = C.c_void_p, C.c_int
    surface_create = function(cairo, "cairo_image_surface_create", ptr, integer, integer, integer)
    create = function(cairo, "cairo_create", ptr, ptr)
    flush = function(cairo, "cairo_surface_flush", None, ptr)
    pixels = function(cairo, "cairo_image_surface_get_data", ptr, ptr)
    stride = function(cairo, "cairo_image_surface_get_stride", integer, ptr)
    set_source = function(cairo, "cairo_set_source_rgb", None, ptr, C.c_double, C.c_double, C.c_double)
    create_layout = function(pc, "pango_cairo_create_layout", ptr, ptr)
    set_text = function(pango, "pango_layout_set_text", None, ptr, C.c_char_p, integer)
    unknown_glyphs = function(pango, "pango_layout_get_unknown_glyphs_count", integer, ptr)
    draw = function(pc, "pango_cairo_show_layout", None, ptr, ptr)
    unref = function(gobject, "g_object_unref", None, ptr)
    destroy_context = function(cairo, "cairo_destroy", None, ptr)
    destroy_surface = function(cairo, "cairo_surface_destroy", None, ptr)
    checks = {}
    for name, sample in FONTS.items():
        height = 64
        surface = surface_create(2, 512, height)  # CAIRO_FORMAT_A8
        context = create(surface)
        layout = create_layout(context)
        try:
            set_text(layout, sample.encode("utf-8"), -1)
            set_source(context, 1, 1, 1)
            draw(context, layout)
            flush(surface)
            missing = unknown_glyphs(layout)
            data = pixels(surface)
            if missing:
                checks[name] = result("fail", f"{missing} unknown glyph(s) in sample")
            elif data and any(C.string_at(data, stride(surface) * height)):
                checks[name] = result("pass", "sample rendered with zero unknown glyphs")
            else:
                checks[name] = result("fail", "sample rendered without visible pixels")
        finally:
            unref(layout)
            destroy_context(context)
            destroy_surface(surface)
    return checks


def ssh_check():
    sock = os.environ.get("SSH_AUTH_SOCK")
    if not sock:
        return result("fail", "SSH_AUTH_SOCK unset")
    try:
        if not stat.S_ISSOCK(os.stat(sock).st_mode):
            return result("fail", "SSH_AUTH_SOCK is not a socket")
    except OSError:
        return result("fail", "SSH_AUTH_SOCK inaccessible")
    if not shutil.which("ssh-add"):
        return result("unobserved", "ssh-add unavailable")
    try:
        proc = subprocess.run(
            ["ssh-add", "-l"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, env={**os.environ, "LC_ALL": "C"}, timeout=5, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return result("fail", "agent identity query could not complete")
    # OpenSSH returns 1 both for an empty agent and for other failures. Only
    # recognize its exact empty reply and never include fingerprints in output.
    if proc.returncode == 0 or (proc.returncode == 1 and proc.stdout.strip() == b"The agent has no identities."):
        return result("pass", "agent answered identity query")
    return result("fail", f"agent identity query returned status {proc.returncode}")


def timezone_check(observed, host_offsets):
    if host_offsets is None:
        return result("unobserved", "host offset reference not supplied")
    if list(observed) == list(host_offsets):
        return result("pass", "offsets match host at both fixed instants")
    return result("fail", "offset differs from host at a fixed instant")


def wayland_check(env):
    display = env.get("WAYLAND_DISPLAY")
    if not display:
        return result("unobserved", "no Wayland display advertised")
    path = Path(display)
    if not path.is_absolute():
        if not env.get("XDG_RUNTIME_DIR"):
            return result("fail", "relative display without XDG_RUNTIME_DIR")
        path = Path(env["XDG_RUNTIME_DIR"]) / path
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(3)
            client.connect(str(path))
    except OSError:
        return result("fail", "advertised Wayland socket rejected connection")
    return result("pass", "connected to advertised Wayland socket")


def session_bus_check():
    if not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        return result("unobserved", "no session bus advertised")
    if shutil.which("gdbus"):
        args = ["gdbus", "call", "--session", "--dest", "org.freedesktop.DBus",
                "--object-path", "/org/freedesktop/DBus", "--method", "org.freedesktop.DBus.GetId"]
    elif shutil.which("dbus-send"):
        args = ["dbus-send", "--session", "--print-reply", "--dest=org.freedesktop.DBus",
                "/org/freedesktop/DBus", "org.freedesktop.DBus.GetId"]
    else:
        return result("unobserved", "no D-Bus client available")
    try:
        proc = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return result("fail", "session bus GetId could not complete")
    if proc.returncode:
        return result("fail", "session bus GetId unsuccessful")
    return result("pass", "session bus answered GetId")


def opens_device(path):
    # Open only standard character devices, without issuing any device command.
    try:
        if not stat.S_ISCHR(path.stat().st_mode):
            return False
        fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
        os.close(fd)
    except OSError:
        return False
    return True


def resource_observations(tmp):
    nodes = [Path("/dev/kfd"), *sorted(Path("/dev/dri").glob("renderD[0-9]*"))]
    return {
        "tmp_identity": [tmp.st_dev, tmp.st_ino],
        "gpu": [p.name for p in nodes if opens_device(p)],
        "tpm": opens_device(Path("/dev/tpmrm0")),
    }


def resource_checks(tmp, mounted_tmp, resources, host):
    if host is None:
        return {key: result("unobserved", "host resource reference not supplied")
                for key in ("private_tmp", "gpu", "tpm")}
    private = (mounted_tmp and tmp.st_uid == 0 and stat.S_IMODE(tmp.st_mode) == 0o1777
               and resources["tmp_identity"] != host["tmp_identity"])
    checks = {"private_tmp": result("pass", "separate root-owned sticky /tmp mount")
              if private else result("fail", "private root-owned mode 1777 /tmp mount required")}
    if not host["gpu"]:
        checks["gpu"] = result("unobserved", "host has no accessible render or compute node")
    elif set(host["gpu"]).issubset(resources["gpu"]):
        checks["gpu"] = result("pass", "opened host-accessible GPU nodes read/write")
    else:
        checks["gpu"] = result("fail", "a host-accessible GPU node could not be opened")
    if not host["tpm"]:
        checks["tpm"] = result("unobserved", "host has no accessible TPM resource manager")
    elif resources["tpm"]:
        checks["tpm"] = result("pass", "opened TPM resource manager read/write")
    else:
        checks["tpm"] = result("fail", "host-accessible TPM resource manager could not be opened")
    return checks


def exec_charmap(initial_env):
    # Check the original exec locale, including LC category overrides, before
    # Python's C-locale coercion. glibc can report invalid locales on stderr
    # and still exit zero using the C fallback.
    env = {os.fsdecode(k): os.fsdecode(v) for k, v in initial_env.items()}
    try:
        proc = subprocess.run(["locale", "charmap"], env=env, capture_output=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode or proc.stderr:
        return None
    # Return a bounded label even if the locale utility or its input varies.
    return {b"UTF-8": "UTF-8", b"ANSI_X3.4-1968": "ASCII", b"US-ASCII": "ASCII"}.get(
        proc.stdout.strip().upper(), "other")


def locale_signature(env, charmap):
    # Only the digest travels between host and guest. Never store raw values.
    if charmap is None:
        return None
    categories = b"CTYPE NUMERIC TIME COLLATE MONETARY MESSAGES PAPER NAME ADDRESS TELEPHONE MEASUREMENT IDENTIFICATION".split()
    values = [env.get(b"LC_ALL") or env.get(b"LC_" + key) or env.get(b"LANG") or b"C" for key in categories]
    values.extend((env.get(b"LANGUAGE", b""), charmap.encode()))
    return hashlib.sha256(b"\0".join(values)).hexdigest()


def locale_check(signature, reference):
    if reference is None:
        return result("unobserved", "host locale reference unavailable")
    if signature == reference:
        return result("pass", "host locale categories and character map available")
    return result("fail", "locale unavailable or differs from host")


def machine_id_reference():
    for name in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
        try:
            path = Path(name)
            value = path.read_bytes().rstrip(b"\n")
            if len(value) == 32 and value != b"0" * 32 and all(c in b"0123456789abcdef" for c in value):
                info = path.stat()
                return [info.st_dev, info.st_ino]
        except OSError:
            continue
    return None


def machine_id_check(reference):
    if reference is None:
        return result("unobserved", "deployment host has no initialized machine ID")
    for name in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
        try:
            info = os.stat(name)
        except OSError:
            return result("fail", "missing machine-ID lookup path")
        if [info.st_dev, info.st_ino] != reference:
            return result("fail", "guest lookup does not resolve to host machine-ID file")
    return result("pass", "both guest lookups use the deployment host's machine-ID file")


def ca_bundle_signature():
    try:
        ctx = ssl.create_default_context(cafile="/etc/ssl/certs/ca-certificates.crt")
        roots = sorted(ctx.get_ca_certs(binary_form=True))
    except (OSError, ssl.SSLError):
        return None
    return hashlib.sha256(b"".join(roots)).hexdigest() if roots else None


def ca_bundle_check(actual, reference):
    if reference is None:
        return result("unobserved", "host public TLS bundle unavailable")
    if actual == reference:
        return result("pass", "OpenSSL loaded the host bundle's CA certificates")
    return result("fail", "OpenSSL CA bundle unavailable or different from host")


def pid_limit_check(value):
    if value is None:
        return result("unobserved", "container cgroup pids.max unavailable")
    if value == "max":
        return result("pass", "no container-level PID cap")
    return result("fail", "container cgroup has a PID cap")


def probe(app, host_offsets, host_resources):
    uid = os.getuid()
    try:
        entry = pwd.getpwuid(uid)
    except KeyError:
        entry = None
    mounts = {line.split()[4] for line in Path("/proc/self/mountinfo").read_text().splitlines()}
    # Use the exec environment before Python's optional C-locale coercion.
    # Expose only known environment variable names.
    initial_env = dict(part.split(b"=", 1) for part in Path("/proc/self/environ").read_bytes().split(b"\0")
                       if b"=" in part)
    offsets = [time.localtime(instant).tm_gmtoff for instant in TIME_SAMPLES]
    tmp = os.stat("/tmp")
    resources = resource_observations(tmp)
    resources["machine_id_inode"] = machine_id_reference()
    resources["ca_signature"] = ca_bundle_signature()
    charmap = exec_charmap(initial_env)
    resources["locale_signature"] = locale_signature(initial_env, charmap)
    # Our direct containers have private cgroup v2 namespaces.
    try:
        pid_limit = Path("/sys/fs/cgroup/pids.max").read_text().strip()
    except OSError:
        pid_limit = None
    observations = {
        "cgroup_root_pids_max": pid_limit,
        "uid": uid, "gid": os.getgid(), "groups": sorted(os.getgroups()),
        "user": entry.pw_name if entry else None, "login_shell": entry.pw_shell if entry else None,
        "cwd_is_home": Path.cwd() == Path.home().resolve(),
        "tools": {name: bool(shutil.which(name)) for name in ("git", "ssh", "flatpak-spawn", "xdg-open")},
        "env_present": sorted(name for name in ENV_NAMES if name.encode() in initial_env),
        "locale_charmap": charmap,
        "mountpoints": {name: name in mounts for name in MOUNT_POINTS},
        "tmp_uid": tmp.st_uid, "tmp_mode": oct(stat.S_IMODE(tmp.st_mode)),
        "nofile": list(resource.getrlimit(resource.RLIMIT_NOFILE)),
        "nproc": list(resource.getrlimit(resource.RLIMIT_NPROC)),
        "timezone_offsets": offsets,
        "host_resources": resources,
    }
    if app:
        # The three shipped GUI entrypoints explicitly select this cache.
        # Match it for rendering, after observing the unmodified exec env.
        os.environ["XDG_CACHE_HOME"] = str(Path.home() / ".local/share" / f"{app}-gui-container-cache")
    checks = font_checks()
    checks["machine_id"] = machine_id_check((host_resources or {}).get("machine_id_inode"))
    checks["ca_bundle"] = ca_bundle_check(resources["ca_signature"], (host_resources or {}).get("ca_signature"))
    checks["locale"] = locale_check(resources["locale_signature"], (host_resources or {}).get("locale_signature"))
    checks["pid_limit"] = pid_limit_check(pid_limit) if app else result("unobserved", "host reference")
    checks["timezone"] = timezone_check(offsets, host_offsets)
    checks["ssh_agent"] = ssh_check()
    checks["session_bus"] = session_bus_check()
    checks["wayland"] = wayland_check(os.environ)
    checks.update(resource_checks(tmp, "/tmp" in mounts, resources, host_resources))
    return {"observations": observations, "checks": checks}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", choices=("antigravity", "chatgpt", "claude"))
    parser.add_argument("--timezone-offsets", metavar=("WINTER", "SUMMER"), type=int, nargs=2)
    parser.add_argument("--host-resources", type=json.loads)
    args = parser.parse_args()
    print(json.dumps(probe(args.app, args.timezone_offsets, args.host_resources), sort_keys=True))
