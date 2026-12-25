# Local WAL timing for agents

For a single command run `fedora/io-trace/wal/run-agent`. It prints the
receipt, waits up to 150 seconds, checks the running image and summarizes
coverage. A nonzero exit requires inspection before starting another job.

The operator installs with `fedora/io-trace/setup --agent-access` from a
reviewed build. No further sudo is needed for compatible gateway upgrades or changing development probes.
The existing disk tracer is separate. Check `trace-agent status` before
starting a job. All programs under the configured development UID have
the same right. No other UID is enrolled.

```sh
trace-agent status
trace-agent capture gateway-wal
```

Save the returned job.id. The controller owns the job after the client
disconnects. Check the exact receipt with the following commands,
substituting the returned ID in the shell variable.

```sh
trace-agent status gateway-wal "$id"
trace-agent report gateway-wal "$id" | jq '{job, coverage:(.report | del(.events))}'
```

Use `trace-agent cancel gateway-wal "$id"` to stop that capture. A
cancel response acknowledges the request. Check status until terminal.
If capture transport fails, inspect status before retrying. Repeating
`trace-agent capture gateway-wal "$id"` with a known ID in the retained
history returns its receipt. Do not retry an expired request. One job
can run at a time and starts are at least ten minutes apart, including
failures and cancellations. A recent reboot can require a cooldown.

A complete result spans 120 seconds. Partial results include coverage
counters. Interpret reader ends without starts as documented in the
[WAL guide](README.md). A quiet interval need not include a checkpoint.
Never generate live traffic for this test. Join monotonic timestamps to
the same boot only. Do not publish raw records, IDs or system paths.
If failed, inspect the observer unit journal for the reason. Each run pins
the current service process and executable and records its SHA-256.
Check that digest against the build being investigated. A new gateway
needs the same store thread, SQLite symbols, ABI and GNU build ID format.
A changed image ends a running capture. Start a new job after cooldown.

## Development targets

Run `fedora/io-trace/wal/verify-development` after building the fixture.
This consumes a capture slot. Expect exactly three checkpoint function
entries. The synthetic service exits early, so the receipt must be
partial. A missing event fails the check.

Launch a single-process development program as an ordinary user service.
For example, substitute a real unstripped ELF and main-thread symbol.

```sh
systemd-run --user --collect --slice=app.slice --unit=devsetup-lab-store "$PWD/my-store"
profile=dev:store:main.tick
id=$(trace-agent capture "$profile" | jq -er .job.id)
trace-agent status "$profile" "$id"
trace-agent report "$profile" "$id" | jq '.report.events | length'
```

Use a lowercase letter followed by up to 31 lowercase letters, digits
or hyphens for the service suffix. Use a named function, never an offset.
Entry events are timestamps with start equal to end. Only calls on the
main thread count. An empty report cannot prove the function never ran
on other threads. No arguments or return values are read. Use a disposable
VM to develop different kernel programs. The host accepts no probe code.
Only the fixed gateway profile measures WAL durations.

The approved release is installed under /usr/local/libexec/devsetup-trace.
The controller runs without capabilities as a dedicated service account.
Its private socket triggers one observer service instance per connection,
under the gateway UID with CAP_BPF and CAP_PERFMON confined to that unit.
The observer revalidates the fixed-size profile selector. Closing it cancels
the capture. The controller binds the response to that one connection.
No agent receives a privileged descriptor or sudo rule. The previous
release directory is retained. Reinstall only from reviewed sources.

To stop both sockets and their services use
`sudo systemctl stop devsetup-trace.socket devsetup-wal.socket`.
To disable and remove the entry points use
`fedora/io-trace/setup --remove-agent-access`. This keeps the private
controller state, service account and installed releases. Report files
expire after 24 hours while running and are pruned at startup. The
last 16 receipt identifiers and timestamps may persist longer.

## Capturing a natural checkpoint

For the standard gateway state layout, pass an absolute path to the
gateway repository's read-only verification/wal-observe executable to
`./near-checkpoint`. It watches sidecar header counters for up to one day.
At 975–999 committed frames with a free slot it attempts one capture.
Standard output contains header samples and standard error has the
receipt and summary. It opens no database and creates no traffic.
The range can be skipped or the workload can stall before 1,000 frames.
Inspect the report for actual checkpoint spans. A change in sequence
alone cannot establish their duration. Run as a bounded user service
when waiting unattended. Allow 24 hours plus three minutes for completion.
