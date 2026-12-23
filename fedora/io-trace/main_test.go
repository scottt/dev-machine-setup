package main

import (
	"bytes"
	"encoding/binary"
	"github.com/cilium/ebpf"
	"strings"
	"testing"
)

func TestProbe(t *testing.T) {
	s, e := ebpf.LoadCollectionSpecFromReader(bytes.NewReader(probe))
	if e != nil {
		t.Fatal(e)
	}
	if len(s.Programs) != 33 || s.Maps["windows"].ValueSize != 72 || s.Maps["active"].ValueSize != 216 || s.Variables["disk_major"] == nil || s.Variables["disk_minor"] == nil {
		t.Fatal("unexpected ABI")
	}
	for _, name := range []string{"active", "sleeping"} {
		if m := s.Maps[name]; m == nil || m.Type != ebpf.Hash || m.MaxEntries != 1024 {
			t.Fatalf("%s must retain in-flight records or explicitly fail insertion", name)
		}
	}
	for _, p := range s.Programs {
		if (p.Type != ebpf.Tracing && p.Type != ebpf.Kprobe) || p.AttachTo == "" {
			t.Fatal(p.Name)
		}
	}
}
func TestWindow(t *testing.T) {
	got := aggregate([]counters{{2, 10, 2, 4, 5, 8, 3, 2, 7}, {18, 100, 0, 7, 7, 7, 0, 0, 90}, {2, 5, 1, 3, 7, 4, 0, 1, 2}}, 2)
	if got != (counters{2, 15, 3, 4, 7, 8, 3, 3, 9}) {
		t.Fatal(got)
	}
}

func TestDecode(t *testing.T) {
	for i, name := range []string{"sync", "create", "write", "test_sync", "test_create", "test_write"} {
		var v [15]uint64
		v[7] = uint64(i)
		var b bytes.Buffer
		binary.Write(&b, binary.LittleEndian, v)
		got, err := decode(b.Bytes())
		if err != nil || !strings.HasPrefix(got, name+" ") {
			t.Fatal(i, got, err)
		}
	}
	v := make([]byte, 32)
	v[24] = 1
	if got, e := decode(v); e != nil || got != "test_offcpu 0 0 0" {
		t.Fatal(got, e)
	}
	if _, e := decode(v[:20]); e == nil {
		t.Fatal("short sample accepted")
	}
}
