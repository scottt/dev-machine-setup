# Storage tracing for a Fedora build host

Run `~/work/dev-machine-setup/fedora/io-trace/setup` as the desktop user.
The script builds first if necessary, prompts once for sudo, installs a
root-owned executable and a system service for the disk under the home
partition, waits for all 25 attachments, then enables it at boot. It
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

## For agents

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
