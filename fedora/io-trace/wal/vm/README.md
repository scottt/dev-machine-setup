# Disposable WAL tracing guest

Run from this directory or any working directory with two locally built
static Linux x86-64 binaries. The second binary must be the synthetic
SQLite fixture with a 40-character lowercase GNU build ID.

```sh
./run /path/to/wal-timing /path/to/wal-timing-fixture
```

The runner needs the matching bootable kernel in
`/usr/lib/modules/$(uname -r)/vmlinuz`, Podman, cpio, gzip, readelf,
jq and the usual Linux shell tools. The Go compiler uses the pinned
offline container image in the script. QEMU must already be available
in the local `localhost/line-stack-vm:local` image or the image named
by `VM_IMAGE`. Both containers run without networking or pulls. QEMU
uses KVM when accessible and TCG otherwise. The boot artifacts are
private copies shared read-only with QEMU under a private SELinux label.
There is no shared filesystem, network interface or persistent disk in
the guest.

Guest PID 1 mounts tracefs and bpffs and coordinates the fixture and
observer in guest tmpfs. The fixture waits for a start marker until
the observer confirms capture is enabled. The runner then validates a
single captured JSON report. Acceptance requires a reader held for at
least 300 ms spanning the automatic passive checkpoint. It also requires
the fixture's explicit passive call, reported as `unattributed`, after
that reader releases and before the close checkpoint. All three
checkpoints must succeed in that order. The development entry probe must
record exactly three calls. The fixture and observer run with a non-root
UID. Only the observer has CAP_BPF and CAP_PERFMON. The report must have no map or
ring loss, output drops, invalid records, unmatched returns or
incomplete spans. `reader_ends_without_start` is diagnostic because
SQLite may end a reader before beginning its next one.

On success the report is written to stdout. On failure, or when
`WAL_VM_KEEP=1` is set, the runner prints the private temporary evidence
directory to stderr and keeps its files for inspection. This qualifies
the guest fixture only. It does not observe host processes or establish
the cause of a live WAL delay.
