# Unattended tracing on a Fedora build host

Design proposal, not installed. The owner approves the installed profiles
once. Any process running as the designated development user can then
request those observations, including an agent operating unattended.
This is a user boundary. It cannot distinguish the human, individual
agents, or other programs sharing that UID. For different trust levels,
use different Unix accounts. A request never authorizes a new program.

## Operator and agent experience

Proposed one-time command from a reviewed release:

```sh
~/work/dev-machine-setup/fedora/io-trace/setup --agent-access
```

Build and test without privilege. Show the target identity, profiles,
data categories, limits and pinned digests before a single local sudo
installation. Install to a root-owned versioned directory under
/usr/local/libexec with no writable ancestors. Verify staged copies
against independently approved hashes before activation. Keep the last
known good set for rollback. Never run a writable checkout on an
unattended privileged path. Keep the existing disk collector running.

Proposed commands for agents:

```sh
trace-agent status
trace-agent capture gateway-wal
trace-agent report gateway-wal
trace-agent cancel gateway-wal
```

Capture returns a receipt immediately. The job continues if the agent
disconnects. Status and report identify the receipt so automation can
match the requested run. A caller can also wait for a particular
receipt. Never substitute an older success for an unavailable result.
No human should have to copy terminal output. Use ordinary unprivileged
tools to correlate the result with scheduler, disk and gateway logs.

## Split request handling from tracing

1. A system-level systemd socket listens at a fixed pathname under a
   root-owned /run directory. Use a mode-0600 socket owned by the
   designated UID, Accept=no and a bounded backlog. A small Go controller
   validates SO_PEERCRED against the installed numeric UID. Use a fixed
   versioned protocol with a 256-byte request cap, short read and write
   deadlines, bounded connections and strict field validation. No shell,
   command strings, ancillary descriptors, caller environment, raw BPF,
   paths, PIDs, unit names or arbitrary durations cross the interface.
2. The controller has no tracing capabilities. Run it under a dedicated
   service account. Its only privileged operation is requesting start or
   stop of one fixed system unit via the system manager. If using polkit,
   grant only that service account the exact unit and verbs. Reject
   missing details. Do not authorize the development UID to manage units,
   transient units, unit files or daemon reloads. If exact scoping cannot
   be demonstrated, use a private fixed trigger socket to the observer
   instead and keep the system manager inaccessible.
3. The transient work runs in a **preinstalled** service, not a
   caller-defined transient unit. Fix ExecStart, profile, duration,
   observer digest and target policy in the installed release. Use a
   foreground Type=exec service, RuntimeMaxSec=135s, TimeoutStopSec=3s,
   KillMode=control-group and Restart=no. Include setup and drain in
   that bound. No persistent BPF pins. Closing the collector releases
   attachments. Use CPU, task, locked-memory and output limits and a
   private runtime directory. Start with the existing collector's
   sandbox and CAP_BPF and CAP_PERFMON only. Verify the distinct gateway
   UID's procfs, executable and uprobe access on the target kernel and
   under SELinux. Do not assume disk collector permissions suffice.
   If access fails, keep WAL disabled until a separately reviewed narrow
   privileged resolver or alternative is qualified. Never lower system
   ptrace restrictions, disable SELinux or give the agent capabilities.
4. Use one outstanding job globally. Persist an atomic admission record
   before launch, including receipt, boot ID and monotonic start. Bind
   reports to that receipt and an observed service invocation. Reconcile
   on restart before accepting work. A missing or mismatched result is
   incomplete. Never rerun an ambiguous launch. A competing request
   returns busy. A duplicate request ID returns its existing receipt.
   Cancel only the matching active job, never a successor. Serialize
   cancellation and completion. Proposed initial budget is 120 seconds
   per capture, at least ten minutes between starts and six attempts
   per rolling hour including failures. Enforce the budget across
   controller restarts. After reboot or clock ambiguity use a conservative
   cooldown. Bound request history and fail closed on state errors.

## Initial profiles

- **Storage** uses the existing continuous dual-device collector.
  Read its aggregate counters without starting another collector.
  If journal access is unavailable, expose only the selected aggregate
  records through a bounded reader. No general journal grant is needed.
- **gateway-wal** uses the existing embedded [WAL observer](wal/README.md)
  for one 120-second run. An unprivileged gateway helper can report a
  candidate PID, but the privileged path must resolve and validate it
  independently. Prefer deriving the process from the exact configured
  user service cgroup. Require the expected UID, unique matching
  executable and single store thread. Pin the pidfd and executable,
  verify SHA-256 on that descriptor before ELF parsing, then verify the
  build ID. Require the exact cgroup hierarchy rather than a unit-name
  suffix. Retain the kernel thread filter, deadline and repeated identity
  checks. On target change detach, record the reason and stop. The
  fixture role and general CLI flags are inaccessible through the socket.
- Future profiles require separate installation approval. Agents can
  develop and test new probes in a disposable offline VM with synthetic
  workloads while live authorization stays unchanged.

A gateway update can change the executable. Initially preapprove the
current and rollback digests together. For unattended future releases
accept a manifest signed by an independent release authority already
trusted by the host. Bind it to the profile, allowed release, build ID,
digest and expiry with rollback protection. The signing key must remain
outside the agent account. Until that exists, unknown builds disable
only the affected profile and require one new approval. Never trust a
hash supplied by the requesting agent or auto-enroll the running file.

## Data and acceptance

The observer writes to a service-owned private directory, never a
caller-selected file. Publish a validated bounded report atomically,
including stop reason, elapsed time, coverage, losses, reader spans and
checkpoint timings. Retain at most 16 reports for at most 24 hours
with a 16 MiB per-report bound. Mark timeouts, malformed or missing
output, overflow, incomplete spans and lost records explicitly. Return
partial evidence separately from complete observations. No SQL, arguments,
paths, stacks, message bytes or credentials. Log admission, rejection,
start, stop and loss summaries with a receipt and profile only.

Before enabling on a real host, test these in a disposable same-kernel VM:

- Authorized request without sudo, unauthorized UID, malformed frames,
  conflicting requests, stale cancellation, cooldown and restart.
- Reject altered binary, wrong UID, spoofed cgroup suffix, replacement
  process or thread, changed release, writable installer input and
  attempts to control unrelated units. Verify service-account policy.
- Confirm actual reader and three checkpoint control spans, bounded
  output at peak load, forced losses, target exit, timed termination,
  client disconnect and controller crash. Check no lingering links.
- Verify the owner kill switch stops the socket, controller and active
  observer, prevents reactivation and leaves the disk collector and
  gateway undisturbed. Provide one administrator command for removal.
- On the build host run two sequential authorized trials separated by
  the cooldown, one refused overlap and one cancellation. Check receipt
  identity, loss counters, runtime and cleanup. No provider traffic
  should be generated for these tests.

[systemd socket activation](https://man7.org/linux/man-pages/man5/systemd.socket.5.html)
and [Unix peer credentials](https://man7.org/linux/man-pages/man7/unix.7.html)
describe the transport. [Linux capabilities](https://man7.org/linux/man-pages/man7/capabilities.7.html)
describe the privileged operations confined to the observer.
