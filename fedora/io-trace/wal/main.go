// wal-timing is a bounded Linux x86-64 observer for one WAL store thread.
package main

import (
	"bytes"
	"context"
	_ "embed"
	"encoding/binary"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"os"
	"os/signal"
	"time"

	"github.com/cilium/ebpf"
	"github.com/cilium/ebpf/link"
	"github.com/cilium/ebpf/ringbuf"
	"golang.org/x/sys/unix"
)

//go:embed probe.o
var probe []byte

const maxEvents = 65536

type gateState struct{ Thread, Deadline uint64 }
type counterState struct{ MapLoss, RingLoss, UnmatchedReturns, ReaderEndsWithoutStart, FailedBegin, Replaced, Readers, CloseOrphan, Pending uint64 }

type probeSpec struct {
	symbol, program string
	ret             bool
}

var hooks = [...]probeSpec{
	{"sqlite3WalBeginReadTransaction", "read_start", false},
	{"sqlite3WalBeginReadTransaction", "read_return", true},
	{"sqlite3WalEndReadTransaction", "read_end", false},
	{"sqlite3WalCheckpoint", "ckpt_start", false},
	{"sqlite3WalCheckpoint", "ckpt_return", true},
	{"sqlite3WalDefaultHook", "auto_start", false},
	{"sqlite3WalDefaultHook", "auto_end", true},
	{"sqlite3WalClose", "close_start", false},
	{"sqlite3WalClose", "close_end", true},
}

type rawEvent struct {
	Start, End                 uint64
	Kind, Source, Mode, Result uint32
}

type event struct {
	Kind   string `json:"kind"`
	Start  uint64 `json:"start_ns"`
	End    uint64 `json:"end_ns"`
	Source string `json:"source,omitempty"`
	Mode   string `json:"mode,omitempty"`
	Result string `json:"result,omitempty"`
}

type eventBuffer struct {
	events           []event
	dropped, invalid int
}

func (b *eventBuffer) add(data []byte, start, deadline uint64) {
	var raw rawEvent
	_, err := binary.Decode(data, binary.LittleEndian, &raw)
	if len(data) != binary.Size(raw) || err != nil {
		b.invalid++
		return
	}
	e, ok := parseEvent(raw, start, deadline)
	if !ok {
		b.invalid++
	} else if len(b.events) == maxEvents {
		b.dropped++
	} else {
		b.events = append(b.events, e)
	}
}

func parseEvent(raw rawEvent, start, deadline uint64) (event, bool) {
	if raw.Start < start || raw.Start > raw.End || raw.Start == raw.End && raw.Kind != 3 || raw.End >= deadline {
		return event{}, false
	}
	e := event{Start: raw.Start, End: raw.End}
	switch raw.Kind {
	case 3:
		e.Kind = "entry"
		if raw.Source|raw.Mode|raw.Result != 0 || raw.Start != raw.End {
			return event{}, false
		}
	case 1:
		e.Kind = "reader"
		if raw.Source != 0 || raw.Mode != 0 || raw.Result != 0 {
			return event{}, false
		}
	case 2:
		e.Kind = "checkpoint"
		sources := [...]string{"unattributed", "auto", "close"}
		results := [...]string{"ok", "busy", "locked", "error"}
		if raw.Source >= uint32(len(sources)) || raw.Result >= uint32(len(results)) {
			return event{}, false
		}
		e.Source, e.Result = sources[raw.Source], results[raw.Result]
		switch int32(raw.Mode) {
		case -1:
			e.Mode = "noop"
		case 0:
			e.Mode = "passive"
		case 1:
			e.Mode = "full"
		case 2:
			e.Mode = "restart"
		case 3:
			e.Mode = "truncate"
		default:
			e.Mode = "unknown"
		}
	default:
		return event{}, false
	}
	return e, true
}

type report struct {
	Digest                 string  `json:"image_sha256,omitempty"`
	Role                   string  `json:"role"`
	Stop                   string  `json:"stop"`
	Reason                 string  `json:"reason,omitempty"`
	StartNS                uint64  `json:"start_ns"`
	EndNS                  uint64  `json:"end_ns"`
	Events                 []event `json:"events"`
	MapLoss                uint64  `json:"map_loss"`
	RingLoss               uint64  `json:"ring_loss"`
	UnmatchedReturns       uint64  `json:"unmatched_returns"`
	ReaderEndsWithoutStart uint64  `json:"reader_ends_without_start"`
	FailedBegin            uint64  `json:"failed_reader_begins"`
	Replaced               uint64  `json:"replaced_starts"`
	ActiveReaders          uint64  `json:"readers_without_end"`
	ClosedReaders          uint64  `json:"readers_discarded_at_close"`
	PendingBegin           bool    `json:"read_begin_without_return"`
	PendingCheckpoint      bool    `json:"checkpoint_without_return"`
	OutputDropped          int     `json:"output_dropped"`
	InvalidRecords         int     `json:"invalid_records"`
}

func clockNS() (uint64, error) {
	var ts unix.Timespec
	if unix.ClockGettime(unix.CLOCK_MONOTONIC, &ts) != nil {
		return 0, errors.New("cannot read monotonic clock")
	}
	return uint64(ts.Nano()), nil
}

func capture(ctx context.Context, t *target, dur time.Duration) (report, error) {
	if !t.stillValid() {
		return report{}, errors.New("target identity changed")
	}
	spec, err := ebpf.LoadCollectionSpecFromReader(bytes.NewReader(probe))
	if err != nil {
		return report{}, errors.New("cannot parse probe object")
	}
	// A non-dumpable observer cannot open /proc/self/mem for the library's
	// vDSO version lookup. Supply Linux KERNEL_VERSION from uname instead.
	var uts unix.Utsname
	var major, minor, patch uint32
	if unix.Uname(&uts) != nil {
		return report{}, errors.New("kernel release unavailable")
	}
	if _, err := fmt.Sscanf(unix.ByteSliceToString(uts.Release[:]), "%d.%d.%d", &major, &minor, &patch); err != nil || major == 0 || major > 65535 || minor > 255 {
		return report{}, errors.New("unsupported kernel release")
	}
	for _, prog := range spec.Programs {
		prog.KernelVersion = major<<16 | minor<<8 | min(patch, 255)
		prog.AttachType = ebpf.AttachTraceUprobeMulti
	}
	c, err := ebpf.NewCollection(spec)
	if err != nil {
		return report{}, fmt.Errorf("cannot load probe object: %.250s", err.Error())
	}
	defer c.Close()
	x, err := link.OpenExecutable(t.exeFDPath())
	if err != nil {
		return report{}, errors.New("cannot open pinned ELF for attachment")
	}
	reader, err := ringbuf.NewReader(c.Maps["events"])
	if err != nil {
		return report{}, errors.New("cannot open span stream")
	}
	defer reader.Close()

	var links []link.Link
	detach := func() {
		for _, attached := range links {
			attached.Close()
		}
		links = nil
	}
	defer detach()
	sites := hooks[:]
	if t.role == "fixture" {
		sites = append(sites, probeSpec{"sqlite3WalCheckpoint", "entry_only", false})
	}
	if t.role == "development" {
		sites = []probeSpec{{devRE.FindStringSubmatch(t.policy.selector)[2], "entry_only", false}}
	}
	for _, h := range sites {
		if ctx.Err() != nil || !t.stillValid() {
			return report{}, errors.New("attachment interrupted or target changed")
		}
		var l link.Link
		options := &link.UprobeMultiOptions{PID: uint32(t.pid)}
		if h.ret {
			l, err = x.UretprobeMulti([]string{h.symbol}, c.Programs[h.program], options)
		} else {
			l, err = x.UprobeMulti([]string{h.symbol}, c.Programs[h.program], options)
		}
		if err != nil {
			return report{}, fmt.Errorf("cannot attach qualified SQLite site %s: %.180s", h.program, err.Error())
		}
		links = append(links, l)
	}
	if !t.stillValid() {
		return report{}, errors.New("target identity changed")
	}
	base, err := clockNS()
	if err != nil {
		return report{}, err
	}
	deadline := base + uint64(dur)
	key := uint32(0)
	if err := c.Maps["gate"].Update(key, gateState{Thread: uint64(t.pid)<<32 | uint64(t.tid), Deadline: deadline}, ebpf.UpdateAny); err != nil {
		return report{}, errors.New("cannot enable bounded capture")
	}
	fmt.Fprintln(os.Stderr, "wal-timing: capture enabled")
	buffer := eventBuffer{events: make([]event, 0, maxEvents)}
	stop := "duration"
	reason := ""
	var record ringbuf.Record
	for next := time.Now(); ; {
		now, err := clockNS()
		if err != nil {
			return report{}, err
		}
		if now >= deadline {
			break
		}
		if ctx.Err() != nil {
			stop = "interrupted"
			break
		}
		if !time.Now().Before(next) {
			if reason = t.invalidReason(); reason != "" {
				stop = "target_changed"
				break
			}
			next = time.Now().Add(250 * time.Millisecond)
		}
		reader.SetDeadline(time.Now().Add(min(250*time.Millisecond, time.Duration(deadline-now))))
		err = reader.ReadInto(&record)
		if errors.Is(err, os.ErrDeadlineExceeded) {
			continue
		}
		if err != nil {
			return report{}, errors.New("span stream failed")
		}
		buffer.add(record.RawSample, base, deadline)
	}
	// Cut off production before draining; stdout is written after all links close.
	if c.Maps["gate"].Update(key, gateState{}, ebpf.UpdateAny) != nil {
		return report{}, errors.New("cannot disable capture")
	}
	detach()
	end, err := clockNS()
	if err != nil {
		return report{}, err
	}
	end = min(end, deadline)
	if reader.Flush() != nil {
		return report{}, errors.New("cannot flush span stream")
	}
	reader.SetDeadline(time.Now().Add(time.Second))
	for {
		err = reader.ReadInto(&record)
		if errors.Is(err, ringbuf.ErrFlushed) {
			break
		}
		if err != nil {
			return report{}, errors.New("cannot drain span stream")
		}
		buffer.add(record.RawSample, base, deadline)
	}
	var counts counterState
	if c.Maps["counts"].Lookup(key, &counts) != nil {
		return report{}, errors.New("cannot read coverage counters")
	}
	return report{
		Digest: t.digest, Role: t.role, Stop: stop, Reason: reason, StartNS: base, EndNS: end, Events: buffer.events,
		MapLoss: counts.MapLoss, RingLoss: counts.RingLoss, UnmatchedReturns: counts.UnmatchedReturns, ReaderEndsWithoutStart: counts.ReaderEndsWithoutStart,
		FailedBegin: counts.FailedBegin, Replaced: counts.Replaced, ActiveReaders: counts.Readers,
		ClosedReaders: counts.CloseOrphan, PendingBegin: counts.Pending&1 != 0, PendingCheckpoint: counts.Pending&2 != 0,
		OutputDropped: buffer.dropped, InvalidRecords: buffer.invalid,
	}, nil
}

func run(ctx context.Context, pid int, role, build string, duration time.Duration) error {
	if role == "fixture" && unix.Prctl(unix.PR_SET_DUMPABLE, 0, 0, 0, 0) != nil {
		return errors.New("fixture isolation")
	}
	t, err := openTarget(pid, role, build, nil)
	if err != nil {
		return err
	}
	defer t.close()
	out, err := capture(ctx, t, duration)
	if err != nil {
		return err
	}
	if json.NewEncoder(os.Stdout).Encode(out) != nil {
		return errors.New("cannot write capture report")
	}
	return nil
}

func main() {
	if agentMode() {
		return
	}
	pid := flag.Int("pid", 0, "host process ID")
	role := flag.String("role", "", "gateway or fixture")
	build := flag.String("build-id", "", "expected lowercase SHA-1 ELF build ID")
	dur := flag.Duration("duration", 30*time.Second, "maximum capture time (1s to 120s)")
	flag.Parse()
	if *dur < time.Second || *dur > 2*time.Minute || flag.NArg() != 0 {
		flag.Usage()
		os.Exit(2)
	}
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, unix.SIGTERM)
	defer cancel()
	if err := run(ctx, *pid, *role, *build, *dur); err != nil {
		fmt.Fprintln(os.Stderr, "wal-timing:", err)
		os.Exit(1)
	}
}
