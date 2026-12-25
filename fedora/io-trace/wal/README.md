# Bounded SQLite WAL timing

This optional Linux x86-64 observer is separate from the permanent
collector. It measures monotonic elapsed time inside the selected SQLite
WAL functions. It opens no database, schedules no checkpoint, and leaves
the gateway's SQLite configuration alone.

## Build

Use the sibling io-trace module cache and Clang image. The fixture uses
the exact version of the SQLite amalgamation bundled by the gateway.
Use the `libsqlite3-sys` 0.40.0 amalgamation, SQLite 3.54.1,
with source SHA-256 `0c657666d819f261cc4007526ad57e1669de9949df7a8ea847aa284a2bf0ee52`.
Supply its local source directory containing `sqlite3.c` and `sqlite3.h`.
The fixture uses this source with simplified compiler options.
Run `SQLITE_SOURCE=/path/to/amalgamation ./build` after preparing the
parent io-trace module cache. The offline build checks the source digest,
compiles both binaries and runs Go test and vet. Set `CLANG_IMAGE` for a
trusted local image with the BPF target and `MODULE_CACHE` to override
the cache path. The output is in `.build`.

## Fixture verification

Use `vm/run .build/wal-timing .build/wal-timing-fixture` for an
[isolated, same-kernel test](vm/README.md). The following manual commands
are for use inside a disposable guest only.

Run with uprobe permissions only in a disposable environment. Place the
two executables in the same trusted directory and populate `FIXTURE_BUILD_ID`
from `readelf -n ./wal-timing-fixture`. This command is intended for a
fresh virtual machine with a writable temporary directory.

```sh
set -eu
umask 077
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
./wal-timing-fixture "$work" &
fixture=$!
timeout 20s ./wal-timing -role fixture -pid "$fixture" -build-id "$FIXTURE_BUILD_ID" \
  -duration 10s > "$work/report.json" 2> "$work/observer.log" &
observer=$!
for _ in $(seq 1 100); do
  if test -f "$work/ready" && grep -qx 'wal-timing: capture enabled' "$work/observer.log"; then
    touch "$work/go"
    break
  fi
  kill -0 "$observer"
  sleep 0.1
done
test -f "$work/go"
wait "$fixture"
wait "$observer"
cat "$work/report.json"
```

Expect a reader span of at least 300 ms, an automatic PASSIVE checkpoint
while the reader is held, and an unattributed PASSIVE checkpoint after
release. The fixture creates a private disposable database. It begins with
autocheckpoint disabled, then enables a threshold of one frame before the
synthetic write. The test performs no work against an existing database.
The observer can report `target_changed` at normal fixture exit.

## Gateway capture

For unattended tracing use the [agent service](AGENT-USAGE.md).
The following describes the standalone observer.

Use a separately provisioned privileged entry point for a live capture.
Install the reviewed observer at a root-owned absolute path with root-owned,
non-writable ancestors. The entry point should accept no caller arguments
or environment overrides, fix the gateway role, expected build ID and
duration, obtain the PID from the designated user service, and write only
to a private root-owned output location. Verify the reviewed gateway ELF
digest as well as its build ID before trusting its symbol metadata. Keep
the fixture and lab build executables in the disposable test workflow.

The trusted launcher supplies the host process ID and exact expected build ID. The observer verifies the PID with a pidfd, checks
the executable inode through procfs, requires the gateway service cgroup
and selects exactly one `gateway-store` thread. The multi-uprobe links are
restricted to that process and the BPF program checks the host PID/TID
pair. The fixture role is restricted to the adjacent fixture executable.
The observer has no unrestricted PID, binary, symbol or file offset mode.

```sh
timeout 135s ./wal-timing -role gateway -pid "$GATEWAY_PID" \
  -build-id "$GATEWAY_BUILD_ID" -duration 60s > wal-timing.json
```

Attach all sites before enabling recording. A monotonic kernel deadline
stops collection even if the reader pauses. The observer detaches before
writing the report, on timeout, signal or target identity change. An
outer timeout bounds setup and output. Nothing is pinned or installed as a service.
A report contains at most 65,536 spans and reports any additional output
drops. Map capacity, ring-buffer losses, incomplete endpoints and active
readers at cutoff are reported separately. SQLite may call the reader end
routine with no active read lock. `reader_ends_without_start` includes
these ordinary calls as well as reader ends with incomplete observation.
`unmatched_returns` counts begin or checkpoint function returns whose
entries were not observed.

A reader span lasts from successful WAL begin return to WAL end entry.
A checkpoint span includes lock acquisition, work and time off CPU. A
PASSIVE checkpoint can succeed without completing backfill. The mode
reports the requested mode. The automatic or close labels apply only
inside a matched hook interval. Uprobe timestamps alone do not establish
what a reader prevented from being backfilled. Join to the independent
sidecar and scheduler series by the relevant clock, and treat capture
gaps and other unobserved connections as unknown.

If the observer stops with `target_changed`, inspect `reason` for the
failed identity check. A failed check does not prove a restart. Only
an interrupted zero-time pidfd poll is retried, at most three times.
All other errors and mismatches stop collection. Retain partial output
separately. Check output loss even when ring and map loss are zero.
