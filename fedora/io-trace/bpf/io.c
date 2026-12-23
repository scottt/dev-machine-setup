// SPDX-License-Identifier: GPL-2.0
#include "common.h"
char LICENSE[] SEC("license") = "GPL";

// Times are CLOCK_MONOTONIC ns. Only the selected thread's operations produce
// individual events. No paths, addresses, payloads or IDs leave the kernel.
// In-flight records must never be silently evicted. A full fixed hash
// returns an insertion error which is counted in the device window.
struct span {
    u64 start, end, log_ns, commit_ns, ordered_ns, wait_ns, sleep_ns;
    u64 kind, create_ns, buffered_ns, throttle_ns;
    u64 xfs_sync_ns, xfs_force_ns, xfs_create_ns, xfs_buffered_ns;
    u64 enter[12];
};
struct {
    __uint(type, BPF_MAP_TYPE_HASH);
    __uint(max_entries, 1024);
    __type(key, u64);
    __type(value, struct span);
} active SEC(".maps");
struct {
    __uint(type, BPF_MAP_TYPE_RINGBUF);
    __uint(max_entries, 262144);
} events SEC(".maps");
struct totals {
    u64 second, writes, flushes, max_queue, max_service, max_flush, missing, lost, empty_writes;
};
struct {
    __uint(type, BPF_MAP_TYPE_PERCPU_ARRAY);
    __uint(max_entries, 32);
    __type(key, u32);
    __type(value, struct totals);
} windows SEC(".maps");

static __always_inline struct totals *disk_bucket(u64 now, u32 slot) {
    u64 second = now / 1000000000;
    u32 index = (second & 15) + slot * 16;
    struct totals *t = bpf_map_lookup_elem(&windows, &index);
    if (t && t->second != second) {
        __builtin_memset(t, 0, sizeof(*t));
        t->second = second;
    }
    return t;
}

// Thread/ring loss belongs to the collector and is reported once.
static __always_inline struct totals *bucket(u64 now) {
    return disk_bucket(now, 0);
}

struct task_struct {
    unsigned int flags;
    int pid;
    char comm[16];
    struct task_struct *group_leader;
} __attribute__((preserve_access_index));

// Only classify fixed names. Keep test traffic separate in the journal.
static __always_inline int selected(struct task_struct *p) {
    if (p->comm[0]=='i' && !__builtin_memcmp(p->comm,"io-trace-test",14)) return 2;
    if (p->comm[0]!='g' || __builtin_memcmp(p->comm,"gateway-store",14)) return 0;
    return !__builtin_memcmp(p->group_leader->comm,"prehend-remote-",16);
}

static __always_inline int begin(u64 kind) {
    int scope = selected((void *)bpf_get_current_task_btf());
    if (!scope) return 0;
    if (scope == 2) kind += 3;
    u64 key = bpf_get_current_pid_tgid();
    struct span s = {.start=bpf_ktime_get_ns(), .kind=kind};
    if (bpf_map_update_elem(&active, &key, &s, 0)) {
        struct totals *t = bucket(s.start);
        if (t) t->lost++;
    }
    return 0;
}
static __always_inline int finish(u64 kind) {
    u64 key = bpf_get_current_pid_tgid();
    struct span *s = bpf_map_lookup_elem(&active, &key);
    if (!s || s->kind % 3 != kind) return 0;
    u64 now = bpf_ktime_get_ns();
    s->end = now;
    if (bpf_ringbuf_output(&events, s, 15 * sizeof(u64), 0)) {
        struct totals *t = bucket(now);
        if (t) t->lost++;
    }
    bpf_map_delete_elem(&active, &key);
    return 0;
}
struct open_how { u64 flags; } __attribute__((preserve_access_index));
SEC("fentry/do_sys_openat2")
int open_begin(u64 *ctx) {
    struct open_how *how = (void *)ctx[2];
    return (how->flags & 64) ? begin(1) : 0; // O_CREAT
}
SEC("fexit/do_sys_openat2")
int open_end(void *ctx) { return finish(1); }
SEC("fentry/__x64_sys_pwrite64")
int write_begin(void *ctx) { return begin(2); }
SEC("fexit/__x64_sys_pwrite64")
int write_end(void *ctx) { return finish(2); }
SEC("fentry/do_fsync")
int sync_begin(void *ctx) { return begin(0); }
SEC("fexit/do_fsync")
int sync_end(void *ctx) { return finish(0); }

#define HOOK(fn, name, i, entry, leave) \
SEC(entry #fn) int name##_begin(void *ctx) { \
    u64 key = bpf_get_current_pid_tgid(); \
    struct span *s = bpf_map_lookup_elem(&active, &key); \
    if (s) s->enter[i] = bpf_ktime_get_ns(); \
    return 0; \
} \
SEC(leave #fn) int name##_end(void *ctx) { \
    u64 key = bpf_get_current_pid_tgid(); \
    struct span *s = bpf_map_lookup_elem(&active, &key); \
    if (s && s->enter[i]) { \
        s->name##_ns += bpf_ktime_get_ns() - s->enter[i]; \
        s->enter[i] = 0; \
    } \
    return 0; \
}
#define PHASE(fn, name, i) HOOK(fn, name, i, "fentry/", "fexit/")
// Perf kprobes avoid privileged enumeration of kernel module BTF handles.
#define XPHASE(fn, name, i) HOOK(fn, name, i, "kprobe/", "kretprobe/")
PHASE(btrfs_sync_log, log, 0)
PHASE(btrfs_commit_transaction, commit, 1)
PHASE(btrfs_wait_ordered_range, ordered, 2)
PHASE(btrfs_wait_for_commit, wait, 3)
PHASE(io_schedule, sleep, 4)

PHASE(btrfs_create, create, 5)
PHASE(btrfs_buffered_write, buffered, 6)
PHASE(balance_dirty_pages, throttle, 7)
XPHASE(xfs_file_fsync, xfs_sync, 8)
XPHASE(xfs_log_force_seq, xfs_force, 9)
XPHASE(xfs_create, xfs_create, 10)
XPHASE(xfs_file_buffered_write, xfs_buffered, 11)

// Capture sleep and runnable delay even when outside an I/O syscall.
// Tasks are keyed internally by TID. No identity is copied to userspace.
struct offcpu { u64 start, wake, end, fixture; };
struct {
    __uint(type, BPF_MAP_TYPE_HASH);
    __uint(max_entries, 1024);
    __type(key, u32);
    __type(value, struct offcpu);
} sleeping SEC(".maps");

SEC("tp_btf/sched_switch")
int switching(u64 *ctx) {
    struct task_struct *prev = (void *)ctx[1], *next = (void *)ctx[2];
    int scope = selected(prev);
    // PF_EXITING tasks may never switch back in. Do not retain their TIDs.
    if (scope && !(prev->flags & 0x4)) {
        u32 key = prev->pid;
        u64 now = bpf_ktime_get_ns();
        struct offcpu v = {.start=now, .fixture=scope==2, .wake=(ctx[0] || !ctx[3]) ? now : 0};
        if (bpf_map_update_elem(&sleeping, &key, &v, 0)) {
            struct totals *t = bucket(now);
            if (t) t->lost++;
        }
    }
    if (selected(next)) {
        u32 key = next->pid;
        struct offcpu *v = bpf_map_lookup_elem(&sleeping, &key);
        if (!v) return 0;
        u64 now = bpf_ktime_get_ns();
        v->end = now;
        if (now - v->start >= 1000000 &&
            bpf_ringbuf_output(&events, v, sizeof(*v), 0)) {
            struct totals *t = bucket(now);
            if (t) t->lost++;
        }
        bpf_map_delete_elem(&sleeping, &key);
    }
    return 0;
}
SEC("tp_btf/sched_wakeup")
int woke(u64 *ctx) {
    struct task_struct *p = (void *)ctx[0];
    if (!selected(p)) return 0;
    u32 key = p->pid;
    struct offcpu *v = bpf_map_lookup_elem(&sleeping, &key);
    if (v && !v->wake) v->wake = bpf_ktime_get_ns();
    return 0;
}

struct gendisk { int major, first_minor; } __attribute__((preserve_access_index));
struct request_queue { struct gendisk *disk; } __attribute__((preserve_access_index));
struct request {
    struct request_queue *q;
    u32 cmd_flags;
    u64 start_time_ns, io_start_time_ns;
} __attribute__((preserve_access_index));
const volatile u32 disk_major = 0, disk_minor = 0;
const volatile u32 xfs_major = 0, xfs_minor = 0;
SEC("tp_btf/block_rq_complete")
int completed(u64 *ctx) {
    struct request *r = (void *)ctx[0];
    u32 op = r->cmd_flags & 255;
    if (op != 1 && op != 2) return 0; // REQ_OP_WRITE and REQ_OP_FLUSH
    struct gendisk *d = r->q->disk;
    if (!d) return 0;
    u32 slot = 0;
    if (d->major != disk_major || d->first_minor != disk_minor) {
        if (!xfs_major || d->major != xfs_major || d->first_minor != xfs_minor) return 0;
        slot = 1;
    }
    u64 now = bpf_ktime_get_ns(), start = r->start_time_ns, issue = r->io_start_time_ns;
    struct totals *t = disk_bucket(now, slot);
    if (!t) return 0;
    // block_rq_complete(rq, error, nr_bytes) also fires for the logical
    // write closing a flush sequence. It may never have been dispatched,
    // or may reuse the earlier data dispatch. Keep real REQ_OP_FLUSH,
    // errors and partial data completions on the normal timing path.
    if (op == 1 && !(u8)ctx[1] && !(u32)ctx[2]) {
        t->empty_writes++;
        return 0;
    }
    if (op == 1) t->writes++; else t->flushes++;
    if (!issue || issue > now) { t->missing++; return 0; }
    if (op == 2) {
        if (now - issue > t->max_flush) t->max_flush = now - issue;
    } else {
        if (now - issue > t->max_service) t->max_service = now - issue;
        if (start && start <= issue) {
            if (issue - start > t->max_queue) t->max_queue = issue - start;
        } else t->missing++;
    }
    return 0;
}
