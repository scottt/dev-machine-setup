package main

import (
	"context"
	"encoding/json"
	"io"
	"net"
	"os"
	"strconv"
	"strings"
	"testing"
	"time"
)

const aID = "11111111111111111111111111111111"
const bID = "22222222222222222222222222222222"

func TestAccess(t *testing.T) {
	b := broker{uid: 42, dir: t.TempDir(), boot: "boot", run: func(ctx context.Context, _ string) (report, error) { <-ctx.Done(); return report{}, ctx.Err() }}
	if b.restore() != nil {
		t.Fatal("restore")
	}
	req := "capture gateway-wal " + aID
	if b.handle(43, req).Error != "denied" {
		t.Fatal("uid")
	}
	for _, bad := range []string{"capture gateway-wal -", "capture other " + aID, req + " 123", "cancel gateway-wal -", "capture gateway-wal /etc", "capture gateway-wal " + aID + "\x00"} {
		if b.handle(42, bad).Error == "" {
			t.Fatal("accepted invalid")
		}
	}
	if b.handle(42, req).Job.State != "running" || b.handle(42, req).Job.ID != aID || b.handle(42, "capture gateway-wal "+bID).Error != "busy" {
		t.Fatal("admission")
	}
	if b.handle(42, "cancel gateway-wal "+bID).Error == "" {
		t.Fatal("stale cancellation")
	}
	if b.handle(42, "cancel gateway-wal "+aID).Error != "" {
		t.Fatal("cancel")
	}
	for i := 0; i < 100 && b.handle(42, "status gateway-wal -").Job.State == "running"; i++ {
		time.Sleep(time.Millisecond)
	}
	if b.handle(42, req).Job.State != "cancelled" {
		t.Fatal("cancel state")
	}
	retry := broker{uid: 42, dir: b.dir, boot: b.boot}
	if retry.restore() != nil || retry.handle(42, "capture gateway-wal "+bID).Error != "cooldown" {
		t.Fatal("restart bypass")
	}
	retry.jobs[0].State = "running"
	if retry.save() != nil || retry.restore() != nil || retry.jobs[0].State != "interrupted" {
		t.Fatal("ambiguous recovery")
	}
}
func TestReceipt(t *testing.T) {
	b := broker{uid: os.Getuid(), dir: t.TempDir(), boot: "test", run: func(context.Context, string) (report, error) {
		return report{Role: "gateway", Stop: "duration", StartNS: 1, EndNS: 1 + uint64(duration), Events: []event{}}, nil
	}}
	path := b.dir + "/control"
	l, err := net.ListenUnix("unix", &net.UnixAddr{Name: path, Net: "unix"})
	if err != nil {
		t.Fatal(err)
	}
	defer l.Close()
	ask := func(line string) response {
		go func() {
			c, e := l.AcceptUnix()
			if e == nil {
				b.serve(c)
			}
		}()
		c, e := net.Dial("unix", path)
		if e != nil {
			t.Fatal(e)
		}
		defer c.Close()
		io.WriteString(c, line+"\n")
		var r response
		if json.NewDecoder(c).Decode(&r) != nil {
			return response{Error: "closed"}
		}
		return r
	}
	if ask(strings.Repeat("x", 300)).Error != "closed" {
		t.Fatal("size")
	}
	if ask("capture gateway-wal "+aID).Job.ID != aID {
		t.Fatal("capture")
	}
	for i := 0; i < 100 && ask("status gateway-wal -").Job.State == "running"; i++ {
		time.Sleep(time.Millisecond)
	}
	r := ask("report gateway-wal " + aID)
	if r.Data == nil || !complete(*r.Data) {
		t.Fatal("report")
	}
	r.Data.OutputDropped++
	if complete(*r.Data) {
		t.Fatal("loss")
	}
	if b.pruneExpired(time.Now().Unix()+86401) != nil || ask("report gateway-wal -").Error == "" {
		t.Fatal("expiry")
	}
}

func TestExactScopeAndClock(t *testing.T) {
	p := profile{uid: 42}
	if p.scope() != "/user.slice/user-42.slice/user@42.service/app.slice/prehend-remote-mcp-gateway.service" {
		t.Fatal("scope")
	}
	b := broker{boot: "new", dir: t.TempDir(), jobs: []job{{ID: aID, State: "failed", Boot: "old", Created: 600, Start: 1}}}
	if b.admit(bID, 1000, 99, "gateway-wal").Error != "cooldown" || b.admit(bID, 500, uint64(interval)+1, "gateway-wal").Error != "cooldown" {
		t.Fatal("clock reset")
	}
}
func TestGatewayPin(t *testing.T) {
	if os.Getenv("CHECK_GATEWAY_PIN") != "yes" {
		t.Skip("requires installed gateway")
	}
	p := profile{uid: os.Getuid(), digest: os.Getenv("GATEWAY_DIGEST"), build: os.Getenv("GATEWAY_BUILD")}
	pid, err := strconv.Atoi(os.Getenv("GATEWAY_PID"))
	if err != nil {
		t.Fatal(err)
	}
	target, err := openTarget(pid, "gateway", p.build, &p)
	if err != nil {
		t.Fatal(err)
	}
	defer target.close()
	if !target.stillValid() {
		t.Fatal("scope")
	}
	p.uid++
	if target.stillValid() {
		t.Fatal("wrong UID passed")
	}
	p.uid--
	p.digest = strings.Repeat("0", 64)
	if other, err := openTarget(pid, "gateway", p.build, &p); err == nil {
		other.close()
		t.Fatal("wrong digest passed")
	}
}

func TestDevelopmentProfile(t *testing.T) {
	p := profile{uid: 42, selector: "dev:store-2:main.loop"}
	if !allowed(p.selector) || p.scope() != "/user.slice/user-42.slice/user@42.service/app.slice/devsetup-lab-store-2.service" {
		t.Fatal("scope")
	}
	for _, s := range []string{"dev:a:", "dev:a:123", "dev:../:main", "dev:bad.service:main", "dev:a:main+1", "dev:a:main:foo", "dev:a:" + strings.Repeat("f", 97)} {
		if allowed(s) {
			t.Fatal("invalid development selection")
		}
	}
	b := broker{uid: 42, boot: "test", dir: t.TempDir(), run: func(context.Context, string) (report, error) {
		return report{Role: "development", StartNS: 1, EndNS: uint64(duration) + 1, Events: []event{}, Stop: "duration"}, nil
	}}
	if b.handle(42, "capture "+p.selector+" "+aID).Job.Profile != p.selector {
		t.Fatal("profile")
	}
	if b.handle(42, "capture gateway-wal "+aID).Error != "conflict" {
		t.Fatal("receipt reuse")
	}
	for i := 0; i < 200 && b.handle(42, "status "+p.selector+" "+aID).Job.State == "running"; i++ {
		time.Sleep(time.Millisecond)
	}
	if b.handle(42, "report "+p.selector+" "+aID).Job.State != "complete" || b.handle(42, "report gateway-wal "+aID).Error != "unknown" {
		t.Fatal("profile report")
	}
}
