package main

import (
	"bytes"
	"github.com/cilium/ebpf"
	"testing"
)

func TestProbe(t *testing.T) {
	s, e := ebpf.LoadCollectionSpecFromReader(bytes.NewReader(probe))
	if e != nil {
		t.Fatal(e)
	}
	if len(s.Programs) != 13 || s.Maps["windows"].ValueSize != 64 || s.Maps["active"].ValueSize != 96 || s.Variables["disk_major"] == nil || s.Variables["disk_minor"] == nil {
		t.Fatal("unexpected ABI")
	}
	for _, p := range s.Programs {
		if p.Type != ebpf.Tracing || p.AttachTo == "" {
			t.Fatal(p.Name)
		}
	}
}
func TestWindow(t *testing.T) {
	got := aggregate([]counters{{2, 10, 2, 4, 5, 8, 3, 2}, {18, 100, 0, 7, 7, 7, 0, 0}, {2, 5, 1, 3, 7, 4, 0, 1}}, 2)
	if got != (counters{2, 15, 3, 4, 7, 8, 3, 3}) {
		t.Fatal(got)
	}
}
