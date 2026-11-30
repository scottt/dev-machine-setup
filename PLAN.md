# Desktop runtime compatibility

Antigravity, ChatGPT and Claude are running the qualified images from the build host.
Their installed shared launcher matches the repository, shares the host's system
fonts and Fontconfig indexes read-only, and writes cache misses privately.
Image builds, rollout, rollback records, the comparison tool and the fourteen
desktop-user capability checks are in place.

## Completed work

- [x] **Refresh the deployment baseline.** Capture twice through the graphical
  user manager. Compare against the committed pre-rollout snapshot and
  review every changed observation before updating the JSON and inventory.
  Record app image IDs, legacy observation availability and outstanding
  capability failures. Preserve the earlier evidence in Git. Two byte-identical captures show nine
  passing direct checks per app and the three remaining timezone failures.
  The inventory records all 32 changes, including five legacy font results.
- [x] **Resolve timezone, locale and PID limits.** Compare the graphical
  session with the three direct runtimes and retained Distrobox evidence.
  Exercise winter and summer offsets, locale availability and character
  encoding, and the effective cgroup PID limit. Implement host or Distrobox
  parity under the agreed defaults, test failure cases and qualify the changes
  in disposable containers before updating the live launchers or images.
  All three candidates passed on the desktop, including a Taiwanese time-category
  override. Claude candidate `4ea2050cc9eb` contains Ubuntu's locale data.
  The final Claude image includes those locales. The live audit passed in
  all three apps after one batched restart each.
- [x] **Resolve identity, lookup paths and desktop assets.** Compare passwd
  name, shell, numeric IDs, CWD, app-spawned commands and XDG lookup paths.
  Exercise a host theme, icon fallback and cursor through toolkit lookups.
  Record a rationale for each deliberate difference and fix regressions.
  Keep Claude's Git availability an observation. Qualified the account and
  GTK/Xcursor fixes on the desktop, including the packaged icons and an actual
  Electron-spawned shell in Antigravity. Claude candidate `29210fc0de29`
  includes both regional support and the Ubuntu SVG loader. The final
  live baseline records its activation and all three verified accounts.
- [x] **Exercise the remaining desktop integrations.** Verify an external
  workspace through a plugin or file picker, portal and host file opening,
  Traditional Chinese input through the desktop IME, and a clean-profile
  launch and upgrade. Compare proxy and certificate-trust behavior with
  controlled fixtures. Review the omitted machine identity, removable media,
  udev, libvirt, journal and systemd paths against concrete app use cases.
  Identify any decision or hardware dependency that needs user input.
  All three apps rendered their first-run screens on the build host's isolated GNOME
  display and reused their disposable profiles across an image replacement.
  Screenshots and persisted Electron profile markers verified the result.
  All three desktop app containers selected an external workspace file through GTK,
  wrote it and read it back via the host. The headless host viewer opened
  all three relative file paths with the revised opener. A real OpenFile
  portal request displayed its chooser and opened the selected image.
  On the build host, all three real candidate apps committed `奧` through native
  Wayland and the desktop Hsu Bopomofo engine. The desktop has the Chewing
  input source configured. Qualified host udev metadata, the media mount,
  syslog and native journal delivery, and user-manager queries on the desktop.
  It has no mounted removable disk or system libvirt service. Machine-ID
  selection for the paired apps is the host's stable identity, per the
  desktop user. All three candidates also passed loopback proxy/bypass and
  negative/positive TLS controls. Activated the shared launcher and all three
  pins. The post-restart logs confirm Antigravity SSH to the build host, authenticated
  Claude, and an active ChatGPT SSH session. When the desktop user
  opened an existing remote conversation, ChatGPT connected through its
  existing Remote Control pairing and logged a thread resume. The user
  confirmed the conversation loaded.
- [x] **Verify the Antigravity Submit glyph in the app.** The desktop user
  visually confirmed the glyph in the updated app on the desktop. For repeatable
  visual regressions, use `~/work/gnome-wayland-headless` to reproduce the
  screen with a test profile, capture a screenshot and inspect the affected
  region. Use a separate session bus from the user's active GNOME session.
- [x] **Inventory Antigravity's upstream desktop entry points.** Inspect
  same-release macOS bundle and Windows installer metadata and compare it
  with the Linux tarball and installed desktop entries. Record URI schemes,
  file associations, actions and launch arguments with source evidence.
  The x64 2.36.0 artifacts shared the same Electron main code. The existing
  URI handler covers the discovered Linux integration; no new association
  or action was proposed. See the inventory for artifact links and findings.
- [x] **Close out the inventory.** On 2026-11-30 all 52 offline tests
  passed. A fresh capture from the desktop's graphical user manager passed all
  14 checks for each of the three apps and matched the reviewed baseline
  with zero observation drift or incomplete checks. The inventory records
  the final Remote Control reconnect and the hardware available for testing.

## Evidence and scope

Use the [runtime inventory](silverblue/lib/desktop-runtime-compatibility.md)
for observations and decisions, the [desktop baseline](silverblue/lib/desktop-runtime-baselines/desktop.json)
for repeatable comparisons, and the [migration record](silverblue/lib/desktop-app-podman-migration-plan.md)
for prior app-level acceptance. Fresh sign-in, TPM-backed pairing, bundled
Chrome extension use and Antigravity sidecar handoff already passed. Repeat
an affected workflow when a change touches it. Preserve real profiles when
testing clean starts and upgrades. The separate headless CLI/app-server design
track is outside this desktop compatibility goal.
