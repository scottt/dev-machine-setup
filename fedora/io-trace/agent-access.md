# Unattended tracing on a Fedora build host

See [agent usage](wal/AGENT-USAGE.md) for commands. Approval covers
the installed observer and two classes of observations. It applies to
all software running as the enrolled user. Use separate Unix accounts
to distinguish different trust levels.

## Authority and upgrades

- The gateway profile follows compatible builds in the exact gateway
  user service. Each capture selects one store thread. The nine fixed
  WAL probes depend on the documented SQLite ABI. Check that ABI before
  using results from a different SQLite release.
- Development profiles select a named function on the main thread of a
  single-process devsetup-lab-* user service. Changing service, symbol
  or build is unattended. Function entry times are the only output from
  that probe. A service name is an opt-in convention within one UID.
- Both profiles require the expected UID, zero permitted capabilities,
  correct cgroup and a user-owned executable without set-ID or group
  or world write bits. The observer holds a pidfd and open executable,
  computes its SHA-256 for attribution and checks identity during
  observation. The digest identifies a build. It confers no privilege.
- The two root-owned programs are installed together. A private systemd
  socket starts the observer with CAP_BPF and CAP_PERFMON. Its only input
  is a bounded profile selector. The controller holds no capabilities.
  Clients cannot specify PIDs, paths, offsets, BPF programs, commands
  or raw memory reads. A new host probe implementation or broader target
  class still requires reviewed installation. Test custom code in the VM.

## Lifecycle and verification

The public socket checks peer UID in addition to file mode 0600. The
controller persists the receipt before launch and binds the report to
one private connection. It records interrupted jobs on restart. Ten
minutes separate starts, including failed and cancelled jobs. The
observer stops sampling after 120 seconds and systemd bounds its life
to 135 seconds. No probes remain pinned. Reports expire after 24 hours,
with at most 16 receipts and 16 MiB per report.

Use the offline build tests for admission, invalid requests, cancellation,
recovery and loss handling. Run the same-kernel VM for the SQLite spans
and entry timestamps with the observer under a non-root UID and only
the two tracing capabilities effective. Verify the installed service
by matching an exact receipt, report duration, image digest, events,
loss counters and service health. A successful install alone proves
neither attachment nor coverage. No live test should force a checkpoint.
