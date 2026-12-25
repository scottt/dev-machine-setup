package main

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"syscall"
	"time"
)

const (
	work    = "/work"
	control = "/work/control"
)

func mount(target, filesystem string) error {
	if err := os.MkdirAll(target, 0o755); err != nil {
		return err
	}
	return syscall.Mount("none", target, filesystem, 0, "")
}

func run() error {
	for _, fs := range []struct{ target, name string }{
		{"/dev", "devtmpfs"}, {"/proc", "proc"}, {"/sys", "sysfs"},
		{"/sys/kernel/tracing", "tracefs"}, {"/sys/fs/bpf", "bpf"}, {work, "tmpfs"},
	} {
		if err := mount(fs.target, fs.name); err != nil {
			return fmt.Errorf("mount %s: %w", fs.name, err)
		}
	}
	if err := os.Mkdir(control, 0o700); err != nil {
		return err
	}
	rawID, err := os.ReadFile("/build-id")
	if err != nil {
		return err
	}
	id := strings.TrimSpace(string(rawID))
	ctx, cancel := context.WithTimeout(context.Background(), 40*time.Second)
	defer cancel()

	fixture := exec.CommandContext(ctx, "/wal-timing-fixture", control)
	if err := os.Chown(control, 1000, 1000); err != nil {
		return err
	}
	fixture.SysProcAttr = &syscall.SysProcAttr{Credential: &syscall.Credential{Uid: 1000, Gid: 1000}}
	fixture.Dir = work
	fixture.Stdout, fixture.Stderr = os.Stdout, os.Stderr
	if err := fixture.Start(); err != nil {
		return fmt.Errorf("start fixture: %w", err)
	}
	fixtureDone := wait(fixture)
	defer fixture.Process.Kill()
	if err := waitUntil(ctx, fixtureDone, 10*time.Second, func() bool {
		_, err := os.Stat(filepath.Join(control, "ready"))
		return err == nil
	}); err != nil {
		return fmt.Errorf("fixture ready: %w", err)
	}

	report, err := os.Create(filepath.Join(work, "report.json"))
	if err != nil {
		return err
	}
	defer report.Close()
	diagnostic, err := os.Create(filepath.Join(work, "observer.err"))
	if err != nil {
		return err
	}
	defer diagnostic.Close()
	defer emit("REPORT_JSON", report.Name())
	defer emit("OBSERVER_STDERR", diagnostic.Name())

	observer := exec.CommandContext(ctx, "/wal-timing", "-role", "fixture",
		"-pid", fmt.Sprint(fixture.Process.Pid), "-build-id", id, "-duration", "10s")
	observer.SysProcAttr = &syscall.SysProcAttr{Credential: &syscall.Credential{Uid: 1000, Gid: 1000}, AmbientCaps: []uintptr{38, 39}}
	observer.Dir = work
	observer.Stdout, observer.Stderr = report, diagnostic
	if err := observer.Start(); err != nil {
		return fmt.Errorf("start observer: %w", err)
	}
	observerDone := wait(observer)
	defer observer.Process.Kill()

	if err := waitUntil(ctx, observerDone, 10*time.Second, func() bool {
		data, err := os.ReadFile(diagnostic.Name())
		return err == nil && bytes.Contains(append([]byte{'\n'}, data...), []byte("\nwal-timing: capture enabled\n"))
	}); err != nil {
		return fmt.Errorf("observer capture: %w", err)
	}
	if err := os.WriteFile(filepath.Join(control, "go"), nil, 0o600); err != nil {
		return err
	}
	if err := <-fixtureDone; err != nil {
		return fmt.Errorf("fixture exit: %w", err)
	}
	if err := <-observerDone; err != nil {
		return fmt.Errorf("observer exit: %w", err)
	}
	return nil
}

func wait(cmd *exec.Cmd) <-chan error {
	done := make(chan error, 1)
	go func() { done <- cmd.Wait() }()
	return done
}

func waitUntil(ctx context.Context, child <-chan error, timeout time.Duration, ready func() bool) error {
	limit := time.NewTimer(timeout)
	defer limit.Stop()
	tick := time.NewTicker(25 * time.Millisecond)
	defer tick.Stop()
	for {
		if ready() {
			return nil
		}
		select {
		case err := <-child:
			if err == nil {
				return errors.New("child exited before ready")
			}
			return err
		case <-limit.C:
			return errors.New("readiness deadline")
		case <-ctx.Done():
			return ctx.Err()
		case <-tick.C:
		}
	}
}

func emit(label, path string) {
	raw, err := os.ReadFile(path)
	if err != nil || len(raw) > 256*1024 {
		fmt.Printf("WAL_VM_%s_UNAVAILABLE\n", label)
		return
	}
	fmt.Printf("WAL_VM_%s_BEGIN\n%s\nWAL_VM_%s_END\n", label, raw, label)
}

func main() {
	if err := run(); err != nil {
		fmt.Printf("WAL_VM_FAILED: %v\n", err)
	} else {
		fmt.Println("WAL_VM_COMPLETE")
	}
	syscall.Sync()
	if err := syscall.Reboot(syscall.LINUX_REBOOT_CMD_POWER_OFF); err != nil {
		fmt.Printf("WAL_VM_POWEROFF_FAILED: %v\n", err)
	}
}
