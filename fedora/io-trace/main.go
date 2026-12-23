package main

import (
	"bytes"
	_ "embed"
	"encoding/binary"
	"fmt"
	"github.com/cilium/ebpf"
	"github.com/cilium/ebpf/btf"
	"github.com/cilium/ebpf/link"
	"github.com/cilium/ebpf/ringbuf"
	"golang.org/x/sys/unix"
	"log"
	"os"
	"regexp"
	"runtime"
	"time"
	"unsafe"
)

//go:embed probe.o
var probe []byte

type counters struct{ Second, Writes, Flushes, Queue, Service, Flush, Missing, Lost, EmptyWrites uint64 }

func aggregate(all []counters, sec uint64) counters {
	out := counters{Second: sec}
	for _, v := range all {
		if v.Second != sec {
			continue
		}
		out.Writes += v.Writes
		out.Flushes += v.Flushes
		out.Queue = max(out.Queue, v.Queue)
		out.Service = max(out.Service, v.Service)
		out.Flush = max(out.Flush, v.Flush)
		out.Missing += v.Missing
		out.Lost += v.Lost
		out.EmptyWrites += v.EmptyWrites
	}
	return out
}

func now() uint64 {
	var ts unix.Timespec
	if err := unix.ClockGettime(unix.CLOCK_MONOTONIC, &ts); err != nil {
		log.Fatal(err)
	}
	return uint64(ts.Nano()) / 1e9
}

func spec() (*ebpf.CollectionSpec, error) {
	s, err := ebpf.LoadCollectionSpecFromReader(bytes.NewReader(probe))
	if err != nil {
		return nil, err
	}
	k, err := btf.LoadKernelSpec()
	if err != nil {
		return nil, err
	}
	for _, p := range s.Programs {
		name := p.AttachTo
		if p.AttachType == ebpf.AttachTraceRawTp {
			name = "btf_trace_" + name
		}
		if _, err := k.AnyTypeByName(name); err != nil {
			return nil, fmt.Errorf("missing %s: %w", name, err)
		}
	}
	return s, nil
}

func run(device string) error {
	if !regexp.MustCompile("^[a-zA-Z0-9_-]{1,64}$").MatchString(device) {
		return fmt.Errorf("invalid disk")
	}
	raw, err := os.ReadFile("/sys/block/" + device + "/dev")
	if err != nil {
		return err
	}
	var major, minor uint32
	if _, err = fmt.Sscanf(string(raw), "%d:%d", &major, &minor); err != nil {
		return err
	}
	s, err := spec()
	if err != nil {
		return err
	}
	if err = s.Variables["disk_major"].Set(major); err != nil {
		return err
	}
	if err = s.Variables["disk_minor"].Set(minor); err != nil {
		return err
	}
	c, err := ebpf.NewCollection(s)
	if err != nil {
		return fmt.Errorf("load: %+v", err)
	}
	defer c.Close()
	r, err := ringbuf.NewReader(c.Maps["events"])
	if err != nil {
		return err
	}
	defer r.Close()
	for name, p := range c.Programs {
		l, e := link.AttachTracing(link.TracingOptions{Program: p, AttachType: s.Programs[name].AttachType})
		if e != nil {
			return fmt.Errorf("attach %s: %w", name, e)
		}
		defer l.Close()
	}
	fmt.Printf("ready probes=%d disk=%d:%d\n", len(c.Programs), major, minor)
	go func() {
		sec := now() + 1
		for range time.Tick(time.Second) {
			end := now()
			if end > sec+14 {
				fmt.Println("gap collector_delayed")
				sec = end - 14
			}
			for ; sec+1 < end; sec++ {
				var all []counters
				if e := c.Maps["windows"].Lookup(uint32(sec%16), &all); e != nil {
					log.Fatal(e)
				}
				t := aggregate(all, sec)
				fmt.Printf("block %d %d %d %d %d %d %d %d %d\n", sec, t.Writes, t.Flushes, t.Queue, t.Service, t.Flush, t.Missing, t.Lost, t.EmptyWrites)
			}
		}
	}()
	for {
		item, e := r.Read()
		if e != nil {
			return e
		}
		line, err := decode(item.RawSample)
		if err != nil {
			return err
		}
		fmt.Println(line)
	}
}

func decode(raw []byte) (string, error) {
	if len(raw) == 32 {
		var v [4]uint64
		if err := binary.Read(bytes.NewReader(raw), binary.LittleEndian, &v); err != nil {
			return "", err
		}
		prefix := ""
		if v[3] != 0 {
			prefix = "test_"
		}
		return fmt.Sprintf("%soffcpu %d %d %d", prefix, v[0], v[1], v[2]), nil
	}
	if len(raw) != 88 {
		return "", fmt.Errorf("bad sample length")
	}
	var v [11]uint64
	if err := binary.Read(bytes.NewReader(raw), binary.LittleEndian, &v); err != nil {
		return "", err
	}
	prefix := ""
	if v[7] >= 3 && v[7] < 6 {
		prefix = "test_"
		v[7] -= 3
	}
	switch v[7] {
	case 0:
		return fmt.Sprintf(prefix+"sync %d %d %d %d %d %d %d", v[0], v[1], v[2], v[3], v[4], v[5], v[6]), nil
	case 1:
		return fmt.Sprintf(prefix+"create %d %d %d", v[0], v[1], v[8]), nil
	case 2:
		return fmt.Sprintf(prefix+"write %d %d %d %d", v[0], v[1], v[9], v[10]), nil
	default:
		return "", fmt.Errorf("bad sample kind")
	}
}

// Trigger a real data sync on a disposable file, with the worker thread
// name, from an unprivileged CLI process. Never open a live database.
func smoke() error {
	runtime.LockOSThread()
	name := []byte("io-trace-test\x00")
	if e := unix.Prctl(unix.PR_SET_NAME, uintptr(unsafe.Pointer(&name[0])), 0, 0, 0); e != nil {
		return e
	}
	time.Sleep(15 * time.Millisecond)
	f, e := os.CreateTemp(".", "io-trace-")
	if e != nil {
		return e
	}
	defer os.Remove(f.Name())
	defer f.Close()
	if _, e = f.WriteAt(make([]byte, 4096), 0); e != nil {
		return e
	}
	if e = f.Sync(); e != nil {
		return e
	}
	if _, e = f.WriteAt([]byte{1}, 4096); e != nil {
		return e
	}
	return unix.Fdatasync(int(f.Fd()))
}

func main() {
	log.SetFlags(0)
	var err error
	switch {
	case len(os.Args) == 2 && os.Args[1] == "check":
		var s *ebpf.CollectionSpec
		s, err = spec()
		if err == nil {
			fmt.Println("kernel BTF targets found:", len(s.Programs))
		}
	case len(os.Args) == 2 && os.Args[1] == "smoke":
		err = smoke()
	case len(os.Args) == 3 && os.Args[1] == "run":
		err = run(os.Args[2])
	default:
		log.Fatal("usage: io-trace check | smoke | run DISK")
	}
	if err != nil {
		log.Fatal(err)
	}
}
