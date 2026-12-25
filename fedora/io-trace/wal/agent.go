package main

import (
	"bufio"
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"os"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"

	"golang.org/x/sys/unix"
)

const (
	control   = "/run/devsetup-trace.sock"
	trigger   = "/run/devsetup-wal.sock"
	maxReport = 16 << 20
	interval  = 10 * time.Minute
	duration  = 120 * time.Second
)

var idRE = regexp.MustCompile("^[a-f0-9]{32}$")

type profile struct {
	uid           int
	digest, build string
	selector      string
}

var devRE = regexp.MustCompile("^dev:([a-z][a-z0-9-]{0,31}):([a-zA-Z_][a-zA-Z0-9_.$]{0,95})$")

func allowed(s string) bool { return s == "gateway-wal" || devRE.MatchString(s) }
func (p profile) scope() string {
	if m := devRE.FindStringSubmatch(p.selector); m != nil {
		return fmt.Sprintf("/user.slice/user-%d.slice/user@%d.service/app.slice/devsetup-lab-%s.service", p.uid, p.uid, m[1])
	}
	return fmt.Sprintf("/user.slice/user-%d.slice/user@%d.service/app.slice/prehend-remote-mcp-gateway.service", p.uid, p.uid)
}
func (p profile) matches(t *target) bool {
	for _, path := range []string{"", fmt.Sprintf("task/%d/", t.tid)} {
		cg, err := readBounded(t.proc(path + "cgroup"))
		if err != nil || string(cg) != "0::"+p.scope()+"\n" {
			return false
		}
		b, err := readBounded(t.proc(path + "status"))
		if err != nil || !strings.Contains(string(b), "\nCapPrm:\t0000000000000000\n") || !strings.Contains(string(b), fmt.Sprintf("\nUid:\t%d\t%d\t%d\t%d\n", p.uid, p.uid, p.uid, p.uid)) {
			return false
		}
	}
	return true
}
func (p profile) observe(ctx context.Context) (report, error) {
	b, err := readBounded("/sys/fs/cgroup" + p.scope() + "/cgroup.procs")
	if err != nil {
		return report{}, errors.New("scope")
	}
	pid, err := strconv.Atoi(strings.TrimSpace(string(b)))
	if err != nil {
		return report{}, errors.New("ambiguous process")
	}
	role := "gateway"
	if devRE.MatchString(p.selector) {
		role = "development"
	}
	t, err := openTarget(pid, role, p.build, &p)
	if err != nil {
		return report{}, err
	}
	defer t.close()
	return capture(ctx, t, duration)
}
func observer(p profile) error {
	if os.Getuid() != p.uid || p.uid <= 0 || unix.Prctl(unix.PR_SET_DUMPABLE, 0, 0, 0, 0) != nil {
		return errors.New("observer identity")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 132*time.Second)
	defer cancel()
	var frame [160]byte
	if _, err := io.ReadFull(os.Stdin, frame[:]); err != nil {
		return errors.New("request frame")
	}
	p.selector = strings.TrimRight(string(frame[:]), "\x00")
	if !allowed(p.selector) {
		return errors.New("request profile")
	}
	// Only a live controller connection keeps the observation running.
	go func() { var b [1]byte; os.Stdin.Read(b[:]); cancel() }()
	r, err := p.observe(ctx)
	if err != nil {
		return err
	}
	return json.NewEncoder(os.Stdout).Encode(r)
}

type job struct {
	Profile string `json:"profile,omitempty"`
	ID      string `json:"id"`
	State   string `json:"state"`
	Created int64  `json:"created"`
	Boot    string `json:"boot"`
	Start   uint64 `json:"start_ns"`
}
type response struct {
	Job   job     `json:"job"`
	Error string  `json:"error,omitempty"`
	Data  *report `json:"report,omitempty"`
}
type broker struct {
	sync.Mutex
	uid    int
	boot   string
	dir    string
	jobs   []job
	cancel context.CancelFunc
	run    func(context.Context, string) (report, error)
}

func atomic(dir, name string, v any) error {
	f, err := os.CreateTemp(dir, ".writing-")
	if err != nil {
		return err
	}
	defer os.Remove(f.Name())
	err = json.NewEncoder(f).Encode(v)
	if err == nil {
		err = f.Sync()
	}
	if e := f.Close(); err == nil {
		err = e
	}
	if err != nil {
		return err
	}
	if err = os.Rename(f.Name(), dir+"/"+name); err != nil {
		return err
	}
	d, err := os.Open(dir)
	if err != nil {
		return err
	}
	defer d.Close()
	return d.Sync()
}
func readJSON(path string, v any) error {
	f, err := os.Open(path)
	if err != nil {
		return err
	}
	defer f.Close()
	return decode(f, v)
}
func decode(r io.Reader, v any) error {
	data, err := io.ReadAll(io.LimitReader(r, maxReport+1))
	if err != nil || len(data) > maxReport {
		return errors.New("invalid size")
	}
	return json.Unmarshal(data, v)
}
func (b *broker) save() error { return atomic(b.dir, "jobs", b.jobs) }
func (b *broker) restore() error {
	err := readJSON(b.dir+"/jobs", &b.jobs)
	if os.IsNotExist(err) {
		return b.save()
	}
	if err != nil || len(b.jobs) > 16 {
		return errors.New("invalid state")
	}
	for i, j := range b.jobs {
		if !idRE.MatchString(j.ID) || j.Created <= 0 {
			return errors.New("invalid receipt")
		}
		if j.State == "running" {
			b.jobs[i].State = "interrupted"
		}
	}
	return b.prune(time.Now().Unix())
}
func (b *broker) prune(now int64) error {
	keep := map[string]bool{}
	for _, j := range b.jobs {
		if now-j.Created < 86400 {
			keep[j.ID] = true
		}
	}
	files, err := os.ReadDir(b.dir)
	if err != nil {
		return err
	}
	for _, f := range files {
		n := f.Name()
		if strings.HasPrefix(n, ".writing-") || idRE.MatchString(n) && !keep[n] {
			if err := os.Remove(b.dir + "/" + n); err != nil {
				return err
			}
		}
	}
	return b.save()
}
func (b *broker) admit(id string, now int64, ns uint64, selector string) response {
	for _, j := range b.jobs {
		if j.ID == id {
			if j.Profile != selector {
				return response{Error: "conflict"}
			}
			return response{Job: j}
		}
	}
	if len(b.jobs) > 0 {
		last := b.jobs[len(b.jobs)-1]
		if last.State == "running" {
			return response{Error: "busy"}
		}
		since := last.Start
		if last.Boot != b.boot {
			since = 0
		}
		if ns < since || ns-since < uint64(interval) || now < last.Created {
			return response{Error: "cooldown"}
		}
	}
	j := job{selector, id, "running", now, b.boot, ns}
	b.jobs = append(b.jobs, j)
	if len(b.jobs) > 16 {
		b.jobs = b.jobs[1:]
	}
	if err := b.prune(now); err != nil {
		b.jobs[len(b.jobs)-1].State = "failed"
		return response{Error: "storage"}
	}
	ctx, cancel := context.WithTimeout(context.Background(), 138*time.Second)
	b.cancel = cancel
	fmt.Fprintln(os.Stderr, "gateway-wal start", id)
	go func() {
		defer cancel()
		r, err := b.run(ctx, selector)
		b.Lock()
		defer b.Unlock()
		state := "failed"
		if ctx.Err() != nil {
			state = "cancelled"
		} else if err == nil && ((r.Role == "gateway" && selector == "gateway-wal") || (r.Role == "development" && devRE.MatchString(selector))) && r.EndNS > r.StartNS && len(r.Events) <= maxEvents && atomic(b.dir, id, r) == nil {
			state = "partial"
			if complete(r) {
				state = "complete"
			}
		}
		b.jobs[len(b.jobs)-1].State = state
		b.cancel = nil
		if b.save() != nil {
			b.jobs[len(b.jobs)-1].State = "failed"
		}
		fmt.Fprintln(os.Stderr, "gateway-wal end", id, state, r.Stop, r.Reason, len(r.Events), r.OutputDropped)
	}()
	return response{Job: j}
}
func complete(r report) bool {
	return r.Stop == "duration" && r.EndNS-r.StartNS == uint64(duration) && r.Events != nil && r.MapLoss == 0 && r.RingLoss == 0 && r.OutputDropped == 0 && r.InvalidRecords == 0 && r.UnmatchedReturns == 0 && r.Replaced == 0 && !r.PendingBegin && !r.PendingCheckpoint && r.ActiveReaders == 0 && r.ClosedReaders == 0
}
func (b *broker) handle(uid int, line string) response {
	if uid != b.uid {
		return response{Error: "denied"}
	}
	parts := strings.Split(line, " ")
	if len(parts) != 3 || !allowed(parts[1]) || !(idRE.MatchString(parts[2]) || parts[2] == "-") {
		return response{Error: "invalid"}
	}
	op, id := parts[0], parts[2]
	b.Lock()
	defer b.Unlock()
	if op == "capture" && id != "-" {
		ns, err := clockNS()
		if err != nil {
			return response{Error: "clock"}
		}
		return b.admit(id, time.Now().Unix(), ns, parts[1])
	}
	if op != "status" && op != "report" && op != "cancel" || op == "cancel" && id == "-" {
		return response{Error: "invalid"}
	}
	for i := len(b.jobs) - 1; i >= 0; i-- {
		j := b.jobs[i]
		if id != "-" && id != j.ID || j.Profile != "" && parts[1] != j.Profile && !(op == "status" && id == "-") {
			continue
		}
		result := response{Job: j}
		switch op {
		case "cancel":
			if j.State != "running" || b.cancel == nil {
				return response{Error: "inactive"}
			}
			b.cancel()
		case "report":
			var r report
			if (j.State != "complete" && j.State != "partial") || time.Now().Unix()-j.Created >= 86400 || readJSON(b.dir+"/"+j.ID, &r) != nil {
				return response{Job: j, Error: "unavailable"}
			}
			result.Data = &r
		}
		return result
	}
	if op == "status" && id == "-" {
		return response{Job: job{State: "idle"}}
	}
	return response{Error: "unknown"}
}

func launch(ctx context.Context, selector string) (report, error) {
	var r report
	c, err := new(net.Dialer).DialContext(ctx, "unix", trigger)
	if err != nil {
		return r, err
	}
	defer c.Close()
	stop := context.AfterFunc(ctx, func() { c.Close() })
	defer stop()
	var frame [160]byte
	copy(frame[:], selector)
	if _, err = c.Write(frame[:]); err != nil {
		return r, err
	}
	err = decode(c, &r)
	return r, err
}
func (b *broker) serve(c *net.UnixConn) {
	defer c.Close()
	c.SetDeadline(time.Now().Add(5 * time.Second))
	raw, err := c.SyscallConn()
	if err != nil {
		return
	}
	var peer *unix.Ucred
	if raw.Control(func(fd uintptr) { peer, _ = unix.GetsockoptUcred(int(fd), unix.SOL_SOCKET, unix.SO_PEERCRED) }) != nil || peer == nil || int(peer.Uid) != b.uid {
		return
	}
	line, err := bufio.NewReaderSize(c, 256).ReadSlice('\n')
	if err != nil {
		return
	}
	result := b.handle(int(peer.Uid), string(line[:len(line)-1]))
	if result.Error != "" {
		fmt.Fprintln(os.Stderr, "gateway-wal refused", result.Error)
	}
	json.NewEncoder(c).Encode(result)
}
func controller(uid int) error {
	if uid <= 0 || os.Getuid() == 0 || uid == os.Getuid() {
		return errors.New("controller identity")
	}
	boot, err := readBounded("/proc/sys/kernel/random/boot_id")
	if err != nil {
		return err
	}
	b := broker{uid: uid, boot: strings.TrimSpace(string(boot)), dir: "/var/lib/devsetup-trace", run: launch}
	if err = b.restore(); err != nil {
		return err
	}
	f := os.NewFile(3, "activation")
	if f == nil {
		return errors.New("no socket")
	}
	l, err := net.FileListener(f)
	f.Close()
	if err != nil {
		return err
	}
	defer l.Close()
	go func() {
		for now := range time.Tick(time.Minute) {
			b.Lock()
			if b.pruneExpired(now.Unix()) != nil {
				fmt.Fprintln(os.Stderr, "expiry failed")
			}
			b.Unlock()
		}
	}()
	sem := make(chan struct{}, 4)
	for {
		c, err := l.(*net.UnixListener).AcceptUnix()
		if err != nil {
			return err
		}
		select {
		case sem <- struct{}{}:
			go func() { defer func() { <-sem }(); b.serve(c) }()
		default:
			c.Close()
		}
	}
}
func (b *broker) pruneExpired(now int64) error {
	for _, j := range b.jobs {
		if now-j.Created >= 86400 {
			if err := os.Remove(b.dir + "/" + j.ID); err != nil && !os.IsNotExist(err) {
				return err
			}
		}
	}
	return nil
}
func client(args []string) error {
	if len(args) == 1 && args[0] == "status" {
		args = append(args, "gateway-wal")
	}
	if len(args) < 2 || len(args) > 3 || !allowed(args[1]) {
		return errors.New("usage: trace-agent status | capture gateway-wal | report gateway-wal [ID] | cancel gateway-wal ID")
	}
	id := "-"
	if len(args) == 3 {
		id = args[2]
		if !idRE.MatchString(id) {
			return errors.New("invalid receipt")
		}
	} else if args[0] == "capture" {
		var buf [16]byte
		rand.Read(buf[:])
		id = hex.EncodeToString(buf[:])
	}
	switch args[0] {
	case "capture", "report", "status", "cancel":
	default:
		return errors.New("invalid operation")
	}
	c, err := net.DialTimeout("unix", control, 2*time.Second)
	if err != nil {
		return err
	}
	defer c.Close()
	c.SetDeadline(time.Now().Add(8 * time.Second))
	if _, err = fmt.Fprintln(c, args[0], args[1], id); err != nil {
		return err
	}
	var res response
	if err = decode(c, &res); err != nil {
		return err
	}
	if err = json.NewEncoder(os.Stdout).Encode(res); err != nil {
		return err
	}
	if res.Error != "" {
		return errors.New(res.Error)
	}
	return nil
}
func agentMode() bool {
	args := os.Args[1:]
	var err error
	switch {
	case len(args) == 2 && args[0] == "controller":
		uid, _ := strconv.Atoi(args[1])
		err = controller(uid)
	case len(args) == 2 && args[0] == "observe":
		uid, _ := strconv.Atoi(args[1])
		err = observer(profile{uid: uid})
	case strings.HasSuffix(os.Args[0], "/trace-agent") || os.Args[0] == "trace-agent":
		err = client(args)
	default:
		return false
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, "trace-agent:", err)
		os.Exit(1)
	}
	return true
}
