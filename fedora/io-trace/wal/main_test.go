package main

import (
	"encoding/binary"
	"encoding/json"
	"strings"
	"testing"
)

func TestExactGatewayUnitScope(t *testing.T) {
	if !gatewayScope([]byte("0::/user.slice/user@1000.service/app.slice/prehend-remote-mcp-gateway.service\n")) {
		t.Fatal("canonical unit rejected")
	}
	for _, body := range []string{
		"0::/user.slice/other.service\n",
		"0::/user.slice/prehend-remote-mcp-gateway.service/child\n",
		"0::/user.slice/fake-prehend-remote-mcp-gateway.service\n",
		"0::/user.slice/prehend-remote-mcp-gateway.service-old\n",
		"7:cpuset:/user.slice/prehend-remote-mcp-gateway.service\n",
	} {
		if gatewayScope([]byte(body)) {
			t.Fatalf("wrong scope accepted: %q", body)
		}
	}
}

func TestSpanClassificationAndRedaction(t *testing.T) {
	reader, ok := parseEvent(rawEvent{Start: 10, End: 15, Kind: 1}, 10, 20)
	if !ok || reader != (event{Kind: "reader", Start: 10, End: 15}) {
		t.Fatal(reader, ok)
	}
	checkpoint, ok := parseEvent(rawEvent{Start: 10, End: 19, Kind: 2, Source: 1, Mode: 3, Result: 1}, 10, 20)
	if !ok || checkpoint.Mode != "truncate" || checkpoint.Source != "auto" || checkpoint.Result != "busy" {
		t.Fatal(checkpoint, ok)
	}
	data, err := json.Marshal(checkpoint)
	if err != nil || strings.Contains(string(data), "pid") || strings.Contains(string(data), "handle") {
		t.Fatalf("unexpected report: %s %v", data, err)
	}
	for _, invalid := range []rawEvent{
		{Start: 9, End: 15, Kind: 1},
		{Start: 10, End: 20, Kind: 1},
		{Start: 10, End: 10, Kind: 1},
		{Start: 10, End: 11, Kind: 1, Mode: 2},
		{Start: 10, End: 11, Kind: 2, Source: 4},
		{Start: 10, End: 11, Kind: 2, Result: 4},
		{Start: 10, End: 11, Kind: 3},
	} {
		if _, ok := parseEvent(invalid, 10, 20); ok {
			t.Fatalf("accepted %+v", invalid)
		}
	}
}

func TestBoundedSpanBuffer(t *testing.T) {
	var b eventBuffer
	data, err := binary.Append(nil, binary.LittleEndian, rawEvent{Start: 5, End: 6, Kind: 1})
	if err != nil {
		t.Fatal(err)
	}
	for range maxEvents + 1 {
		b.add(data, 5, 10)
	}
	b.add(data[:len(data)-1], 5, 10)
	if len(b.events) != maxEvents || b.dropped != 1 || b.invalid != 1 {
		t.Fatal("buffer lost a coverage count")
	}
}
