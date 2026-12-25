package main

import (
	"bytes"
	"crypto/sha256"
	"debug/elf"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"runtime"
	"strconv"
	"strings"

	"golang.org/x/sys/unix"
)

const maxProcBytes = 16 * 1024

type target struct {
	pid, tid, pidfd int
	exe             *os.File
	info            os.FileInfo
	role            string
	policy          *profile
	digest          string
}

func readBounded(path string) ([]byte, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	b, err := io.ReadAll(io.LimitReader(f, maxProcBytes+1))
	if err != nil || len(b) > maxProcBytes {
		return nil, errors.New("unexpected metadata size")
	}
	return b, nil
}

func gatewayScope(body []byte) bool {
	for _, line := range strings.Split(string(body), "\n") {
		path, ok := strings.CutPrefix(line, "0::")
		if ok && strings.HasSuffix(path, "/prehend-remote-mcp-gateway.service") {
			return true
		}
	}
	return false
}

func gatewayThread(base string) (int, error) {
	tasks, err := os.Open(filepath.Join(base, "task"))
	if err != nil {
		return 0, err
	}
	defer tasks.Close()
	names, err := tasks.Readdirnames(257)
	if err != nil && !errors.Is(err, io.EOF) {
		return 0, err
	}
	if len(names) > 256 {
		return 0, errors.New("thread list exceeds limit")
	}
	found := 0
	for _, name := range names {
		body, err := readBounded(filepath.Join(base, "task", name, "comm"))
		if err != nil {
			continue
		}
		if string(body) == "gateway-store\n" {
			tid, err := strconv.Atoi(name)
			if err != nil || tid < 1 || found != 0 {
				return 0, errors.New("ambiguous store thread")
			}
			found = tid
		}
	}
	if found == 0 {
		return 0, errors.New("store thread unavailable")
	}
	return found, nil
}

func openTarget(pid int, role, id string, policy *profile) (*target, error) {
	if runtime.GOARCH != "amd64" || pid < 2 || pid > 1<<22 || !(policy != nil && id == "") && !buildIDPattern.MatchString(id) {
		return nil, errors.New("unsupported architecture, process or build ID")
	}
	fd, err := unix.PidfdOpen(pid, 0)
	if err != nil {
		return nil, errors.New("cannot pin process identity")
	}
	t := &target{pid: pid, tid: pid, pidfd: fd, role: role, policy: policy}
	var keep bool
	defer func() {
		if !keep {
			t.close()
		}
	}()
	t.exe, err = os.Open(t.proc("exe"))
	if err != nil {
		return nil, errors.New("cannot pin process executable")
	}
	t.info, err = t.exe.Stat()
	if err != nil || !t.info.Mode().IsRegular() {
		return nil, errors.New("invalid process executable")
	}
	switch role {
	case "gateway":
		scope, err := readBounded(t.proc("cgroup"))
		if err != nil || !gatewayScope(scope) {
			return nil, errors.New("gateway unit scope mismatch")
		}
		t.tid, err = gatewayThread(t.proc(""))
		if err != nil {
			return nil, errors.New("cannot select one gateway store thread")
		}
	case "development":
		if policy == nil || !devRE.MatchString(policy.selector) {
			return nil, errors.New("lab policy required")
		}
	case "fixture":
		self, err := os.Executable()
		if err != nil {
			return nil, errors.New("cannot identify fixture directory")
		}
		expected, err := os.Stat(filepath.Join(filepath.Dir(self), "wal-timing-fixture"))
		if err != nil || !os.SameFile(expected, t.info) {
			return nil, errors.New("fixture executable identity mismatch")
		}
	default:
		return nil, errors.New("unsupported observer role")
	}
	if policy != nil {
		var stat unix.Stat_t
		if err = unix.Fstat(int(t.exe.Fd()), &stat); err != nil || int(stat.Uid) != policy.uid || stat.Mode&06022 != 0 || stat.Size > 512<<20 || !policy.matches(t) {
			return nil, errors.New("identity")
		}
		sum := sha256.New()
		if n, err := io.Copy(sum, io.LimitReader(t.exe, 512<<20+1)); err != nil || n > 512<<20 || policy.digest != "" && hex.EncodeToString(sum.Sum(nil)) != policy.digest {
			return nil, errors.New("digest")
		}
		t.digest = hex.EncodeToString(sum.Sum(nil))
		if _, err = t.exe.Seek(0, 0); err != nil {
			return nil, err
		}
	}
	if role == "development" {
		f, err := elf.NewFile(t.exe)
		if err != nil || f.Machine != elf.EM_X86_64 || f.Class != elf.ELFCLASS64 || (f.Type != elf.ET_DYN && f.Type != elf.ET_EXEC) {
			return nil, errors.New("invalid development ELF")
		}
		f.Close()
	} else {
		actual, err := buildID(t.exe)
		if err != nil || id != "" && actual != id {
			return nil, errors.New("ELF build ID mismatch")
		}
	}
	if !t.stillValid() {
		return nil, errors.New("target identity changed")
	}
	keep = true
	return t, nil
}

func (t *target) proc(name string) string { return filepath.Join("/proc", strconv.Itoa(t.pid), name) }
func (t *target) exeFDPath() string       { return fmt.Sprintf("/proc/self/fd/%d", t.exe.Fd()) }

func (t *target) close() {
	if t.exe != nil {
		t.exe.Close()
	}
	unix.Close(t.pidfd)
}

var buildIDPattern = regexp.MustCompile("^[0-9a-f]{40}$")

func buildID(file *os.File) (string, error) {
	exe, err := elf.NewFile(file)
	if err != nil {
		return "", err
	}
	defer exe.Close()
	if exe.Machine != elf.EM_X86_64 || exe.Class != elf.ELFCLASS64 ||
		(exe.Type != elf.ET_DYN && exe.Type != elf.ET_EXEC) {
		return "", errors.New("invalid executable ELF")
	}
	note := exe.Section(".note.gnu.build-id")
	if note == nil || note.Size > 256 {
		return "", errors.New("missing build ID note")
	}
	data, err := note.Data()
	if err != nil || len(data) != 36 || exe.ByteOrder.Uint32(data[:4]) != 4 ||
		exe.ByteOrder.Uint32(data[4:8]) != 20 || exe.ByteOrder.Uint32(data[8:12]) != 3 ||
		!bytes.Equal(data[12:16], []byte("GNU\x00")) {
		return "", errors.New("invalid build ID note")
	}
	return hex.EncodeToString(data[16:]), nil
}
func pidfdStatus(fd int, poll func([]unix.PollFd, int) (int, error)) string {
	fds := []unix.PollFd{{Fd: int32(fd), Events: unix.POLLIN}}
	for attempt := 0; attempt < 4; attempt++ {
		n, err := poll(fds, 0)
		if errors.Is(err, unix.EINTR) {
			continue
		}
		if err != nil {
			return "pidfd_error"
		}
		if n != 0 {
			return "process_event"
		}
		return ""
	}
	return "pidfd_interrupted"
}

func (t *target) stillValid() bool { return t.invalidReason() == "" }

func (t *target) invalidReason() string {
	if t.policy != nil && !t.policy.matches(t) {
		return "identity_changed"
	}
	if reason := pidfdStatus(t.pidfd, unix.Poll); reason != "" {
		return reason
	}
	info, err := os.Stat(t.proc("exe"))
	if err != nil {
		return "image_unavailable"
	}
	if !os.SameFile(info, t.info) {
		return "image_changed"
	}
	if t.role == "gateway" {
		body, err := readBounded(t.proc("cgroup"))
		if err != nil {
			return "scope_unavailable"
		}
		if !gatewayScope(body) {
			return "scope_changed"
		}
		comm, err := readBounded(t.proc(fmt.Sprintf("task/%d/comm", t.tid)))
		if err != nil {
			return "thread_unavailable"
		}
		if string(comm) != "gateway-store\n" {
			return "thread_changed"
		}
	}
	return ""
}
