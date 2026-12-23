# Storage tracing for a Fedora build host

Run `~/work/dev-machine-setup/fedora/io-trace/setup` as the desktop user.
The script builds first if necessary, prompts once for sudo, installs a
root-owned executable and a system service for the disk under the home
partition, waits for all 13 attachments, then enables it at boot. It
generates a private 4 KiB test sync and deletes that temporary file.
Use only a reviewed checkout and trusted local build artifacts. The service
uses a dynamic user with CAP_BPF and CAP_PERFMON. No runtime container,
package layering, kernel setting change or pinned kernel object is needed.
Stop and disable with `sudo systemctl disable --now io-trace@DISK.service`
after substituting the disk name. Closing the process releases the probes.

Build with `./build` using rootless Podman, the pinned Go builder and an
existing Clang image with BPF support. Override CLANG_IMAGE with a trusted
local image ID if needed. The code uses cilium/ebpf headers and loader
from the same checked Go module. A matching kernel BTF and built-in Btrfs
are required. Kernel updates can change hook availability. Check unit health
after upgrades. A failed attachment must be investigated before relying on data.

## For agents

Run `./correlate` here after several minutes. Use `--minutes 60` for a
longer same-boot interval. Check for a ready line, advancing block samples,
observed syncs and loss counters. For a quiet gateway, `.build/io-trace smoke`
creates one explicitly synthetic sample. Exclude that time from diagnosis.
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
