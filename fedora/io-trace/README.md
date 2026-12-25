# Storage tracing for a Fedora build host

Run `~/work/dev-machine-setup/fedora/io-trace/setup` as the desktop user.
The script builds first if necessary, prompts once for sudo, installs a
root-owned executable and a system service for the disk under the home
partition, waits for 25 attachments (33 with XFS), then enables it at boot. It
generates a private test file, runs fsync and fdatasync and deletes that temporary file.
Use only a reviewed checkout and trusted local build artifacts. The service
uses a dynamic user with CAP_BPF and CAP_PERFMON. No runtime container,
package layering, kernel setting change or pinned kernel object is needed.
Stop and disable with `sudo systemctl disable --now io-trace@DISK.service`
after substituting the disk name. Closing the process releases the probes.

Build with `./build` using rootless Podman, the pinned Go builder and an
existing Clang image with BPF support. Override CLANG_IMAGE with a trusted
local image ID if needed. The code uses cilium/ebpf headers and loader
from the same checked Go module. A matching x86-64 kernel BTF and built-in Btrfs
are required. Kernel updates can change hook availability. Check unit health
after upgrades. A failed attachment must be investigated before relying on data.

## A second disk with XFS

Setup detects a writable XFS partition containing the path
`$HOME/git` (including a bind mount). Set `IO_TRACE_XFS_DIR` to another
writable directory on that filesystem for setup and verification if needed.
The two partitions must be on distinct local disks. The installer writes
the secondary disk name to the installed unit. Check the disk mapping
after hardware changes or device renumbering and rerun setup if needed.
The XFS module and its BTF must be available when the service starts.

Use only the home disk's service. A single collector attaches the shared
thread and completion probes once. Each disk gets 16 per-CPU buckets.
The primary emits `block` and the secondary emits `block_DISK` each second.
Thread loss is shared and recorded once on the primary. The reader carries
this loss over to the secondary and rejects unpaired secondary windows.
Run `./correlate --disk DISK` with a whole disk name, optionally with
`--clock`. This selects device statistics. Thread timings still cover
all selected threads, so temporal overlap alone cannot associate a disk
request with a particular syscall.

Four pairs of perf kprobes time xfs_create, xfs_file_buffered_write,
xfs_file_fsync and xfs_log_force_seq inside selected operations. Log
forcing can be nested in sync. A zero duration can mean a path was skipped
or a probe missed a call. No extra capabilities are required. The reader
accepts the old shorter records as well.

Run `./verify-load --xfs` and `./verify-load` separately. Each writes
4 GiB. The XFS control checks for nonzero create and log-force samples,
a matching XFS phase for each buffered write and sync, and paired device
windows. The Btrfs control rejects unexpected XFS phases. The fixture
uses a shared test thread name, so avoid running two copies simultaneously.

## For agents

[Unattended WAL and development tracing](wal/AGENT-USAGE.md) covers the optional installed
profiles. See the [design](agent-access.md) for the privilege boundary.

Run `./correlate` here after several minutes. Use `--minutes 60` for a
longer same-boot interval. Check for a ready line, advancing block samples,
observed syncs and loss counters. For a quiet gateway, `.build/io-trace smoke`
creates two explicitly synthetic samples. Exclude that time from diagnosis.
Never trigger a real message send or replay an OAuth request to create load.
Use aggregate numbers in reports. Treat missing records as unknown.

The journal receives monotonic sync spans for threads named `gateway-store`,
including nested Btrfs and I/O sleep durations, plus per-second device
completion counts and maxima. Thread names can collide. No file contents,
paths, query text, stacks, user identities or per-sector addresses are emitted.
The block counters aggregate all workloads on the disk. Queue and service
are estimates from kernel allocation, dispatch and completion timestamps.
A request can complete in parts or be requeued. Missing timestamps and dropped
sync samples have separate counters. The journal can also suppress entries.
Phase timings can overlap. Do not add them or assume device maxima belong
to the gateway. The fixed-size kernel maps expire with the process. Retention
and rate limits follow the system journal and the unit settings.

The Python 3 reader uses only the standard library and journalctl. It
joins current-boot kernel monotonic time with slow, committed gateway
caller records, subtracting reported resume time. Only syncs overlapping
the estimated commit interval are included. A delayed journal entry can
miss a span or match its neighbor. Each line reports all overlapping
device buckets. sync_ms counts the union of sync intervals clipped to the
estimated commit. Nested phase sums cover only fully contained spans.
Matching thread names in other processes can contaminate attribution.
Missing buckets,
zero matches and clock gaps cannot establish absence of I/O. Look for
repeated matches with consistent duration and compare quiet intervals.
Check the system journal as an authorized reader and the gateway user
journal under the user running the gateway. Run the fixture tests with
`python3 -B -m unittest test_correlation`.

For an explicit end-to-end control run `./verify-sqlite` after the first
five seconds. It commits five disposable single-row SQLite updates under
the home directory with FULL durability, reports the synthetic monotonic
interval and verifies syncs and device samples. Exclude this interval from
production attribution. It never opens the gateway database.

In a network-disabled KVM guest using the build host kernel and a scratch
Btrfs volume, the initial vfs_fsync_range hook missed the control despite
successful attachment. The do_fsync hook captured both sync variants.
With just the two service capabilities in the guest, 15 SQLite commits
matched 45 sync calls. The longest took 2,184 ms with 2,181 ms inside
Btrfs log sync. A virtual disk flush reached 1,662 ms in the overlapping
windows. This validates the method only. Compare the actual host separately.

## Retention clock tracing

Re-run `./setup` to upgrade. The installer saves the prior executable and
unit until startup succeeds. It checks synthetic create, positional write,
sync and scheduler samples. It requires the same two capabilities.
The thread filter matches gateway-store in a prehend-remote- process
(Linux comm limit). io-trace-test controls use a separate test_ prefix.
The tracer times O_CREAT opens, nested Btrfs creates, pwrite64, buffered
writes and balance_dirty_pages. The open flags identify creation attempts.
No filenames are captured, so identification as journal work is inferred
from operation order. Scheduler switch and wake events split off-CPU
spans of at least one millisecond into blocked and runnable intervals.
A missing wake timestamp leaves the split unknown. Shorter waits may
accumulate. A busy journal can drop records. Use same-boot evidence only.

Run `./correlate --clock --minutes 30` to isolate the current service
invocation. The reader estimates the clock update start by subtracting
the resume, commit and transaction body times from journal ingress. It
uses clock_write_ms for the update duration. The preceding single-row
clock read and scheduling or logging jitter make the boundaries approximate.
For sub-millisecond updates the rounded duration is zero. An empty overlap
does not imply zero activity.

The candidate journal interval requires one unique O_CREAT attempt near
the estimated start followed by four positional writes before the estimated
end plus rounding tolerance. This signature was exercised with DELETE and
FULL. It cannot identify a file or prove that an open succeeded. All phase
measurements overlap. A sleeping task resumes after a blocked interval and
then a runnable interval. Unknown wakeups are reported separately. Nested
timings include only whole calls. Use the block coverage warning to exclude
incomplete intervals and check journald suppression independently. Rate
limits can discard entries even if the kernel ring buffer reports no loss.
Avoid bursts of synthetic updates on a shared collector.

Test locally with `python3 -B -m unittest test_correlation`. The clock
fixtures cover boundaries, test isolation, scheduler waits and missing data.

### Verification on the build host

The 25-probe release passed the same-kernel guest test and live service
smoke test, including both sync variants, create, positional writes and
scheduler events. A fast replay caused journal suppression and 58 missing
device seconds. Its incomplete observations were excluded. A paced
30-update control captured every create and write sequence with a median
0.128 ms update and maximum 1.182 ms. The latter included 1.059 ms in
Btrfs create. No sync overlapped these updates. The slower five-update
verify-sqlite control also passed.

The first three observed slow cleanup commits took 279, 253 and 198 ms.
The corresponding clock writes all rounded down to zero milliseconds,
with likely journal sequences lasting 0.133, 0.198 and 0.101 ms. Blocked
times during commit were 275, 249 and 193 ms. Each runnable wait totaled
under 0.05 ms. The earlier 1,426 ms clock update predates these hooks.
Its cause remains open pending a new sample.

### Checking coverage under write load

The tracer alone uses a journal burst of 65,536 records per second. Setup
checks the effective systemd properties. Both correlation modes report
`journal_suppressed` for the unit across restarts in the requested interval
and `missing_seconds` between observed device windows. A zero kernel loss
counter alone cannot establish completeness. Fixed hash maps hold up to
1,024 concurrent records each for I/O and scheduler spans. Failed insertions
increment the loss counter. Exiting tasks skip scheduler insertion.

Run `./verify-load` as the desktop user during a planned load test, with
other synthetic probes stopped. Allow about 40 seconds, 1 GiB free on the
home volume and space for roughly 70,000 journal entries. The test writes
4 GiB through a temporary 128 MiB file. It checks the same service invocation,
32 opens with O_CREAT, 65,536 positional writes, 256 fdatasyncs, individual
off-CPU matches for 2,048 deliberate pauses, consecutive device seconds,
kernel loss, collector gaps and journal suppression. Exclude this interval
from production latency analysis. A pass covers the measured workload.
Device windows aggregate the whole disk and cannot prove attribution or
timestamp availability for every block request.

In a disposable guest with the build host kernel, 96 concurrent one-second
sleeps yielded 3 spans over 900 ms with the old LRU maps and 96 with the
fixed hashes. Repeating 96 short-lived threads in 13 waves yielded 1,248
of 1,248 spans over 190 ms for 200 ms sleeps, with zero reported loss.

### Block timing and flush completion

The last field appended to each `block` record counts successful zero-byte
REQ_OP_WRITE completions. Linux can complete a logical write after issuing
a separate flush. That final bookkeeping step may have no dispatch time
or retain an earlier data timestamp. Including it can inflate both the
write count and the maximum service time. See the kernel's
[flush sequencing](https://codebrowser.dev/linux/linux/block/blk-flush.c.html)
and [request dispatch](https://codebrowser.dev/linux/linux/block/blk-mq.c.html).

Keep actual REQ_OP_FLUSH completions in the flush latency measurement,
even when they carry no bytes. Errors and nonempty writes still undergo
timestamp checks. The separate counter describes size and status only.
Do not assume one zero-byte write per flush. Older records retain their
original totals. Correlation returns null for `zero_byte_writes` when
older windows contribute. Missing timing fields are distinct from dropped
events. Inspect both counters in `./verify-load`.

A same-kernel guest trace of the SQLite and smoke fixtures showed 336
data writes, 112 flushes and 112 successful zero-byte write completions.
The old probe counted 448 writes and 56 missing timestamps. The revised
probe counted the three categories separately with zero missing timestamps.

### Dual-disk verification

In a two-disk guest, writes on the scratch Btrfs disk left the idle XFS
disk at zero and the converse held during XFS smoke tests. The build host
then passed separate paced 4 GiB tests on both NVMe disks. Each matched
65,536 positional writes, 256 syncs, 32 opens and 2,048 pauses with no
missing windows, timestamp gaps, reported event loss or suppression.
XFS recorded one actual creation, all buffered writes and syncs, and nine
log forces. The Btrfs run recorded no XFS phases. Five additional Btrfs
SQLite controls each matched three syncs. These are coverage tests under
background activity. Their throughputs are unsuitable for ranking disks.

## SQLite WAL timing

The optional [WAL observer](wal/README.md) has its own disposable VM test.
The permanent storage service does not load SQLite probes.
