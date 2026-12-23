// SPDX-License-Identifier: GPL-2.0
#include "common.h"
char LICENSE[] SEC("license") = "GPL";

// Times are CLOCK_MONOTONIC ns. Only the selected thread's syncs produce
// individual events. No paths, addresses, payloads or IDs leave the kernel.
struct span {
    u64 start, end, log_ns, commit_ns, ordered_ns, wait_ns, sleep_ns;
    u64 enter[5];
};
struct {
    __uint(type, BPF_MAP_TYPE_LRU_HASH);
    __uint(max_entries, 64);
    __type(key, u64);
    __type(value, struct span);
} active SEC(".maps");
struct {
    __uint(type, BPF_MAP_TYPE_RINGBUF);
    __uint(max_entries, 262144);
} events SEC(".maps");
struct totals {
    u64 second, writes, flushes, max_queue, max_service, max_flush, missing, lost;
};
struct {
    __uint(type, BPF_MAP_TYPE_PERCPU_ARRAY);
    __uint(max_entries, 16);
    __type(key, u32);
    __type(value, struct totals);
} windows SEC(".maps");

static __always_inline struct totals *bucket(u64 now) {
    u64 second = now / 1000000000;
    u32 index = second & 15;
    struct totals *t = bpf_map_lookup_elem(&windows, &index);
    if (t && t->second != second) {
        __builtin_memset(t, 0, sizeof(*t));
        t->second = second;
    }
    return t;
}

SEC("fentry/vfs_fsync_range")
int sync_begin(void *ctx) {
    char comm[16] = {};
    if (bpf_get_current_comm(comm, sizeof(comm)) ||
        __builtin_memcmp(comm, "gateway-store", sizeof("gateway-store"))) return 0;
    u64 key = bpf_get_current_pid_tgid();
    struct span s = {.start=bpf_ktime_get_ns()};
    if (bpf_map_update_elem(&active, &key, &s, 0)) {
        struct totals *t = bucket(s.start);
        if (t) t->lost++;
    }
    return 0;
}
SEC("fexit/vfs_fsync_range")
int sync_end(void *ctx) {
    u64 key = bpf_get_current_pid_tgid();
    struct span *s = bpf_map_lookup_elem(&active, &key);
    if (!s) return 0;
    u64 now = bpf_ktime_get_ns();
    s->end = now;
    if (bpf_ringbuf_output(&events, s, 7 * sizeof(u64), 0)) {
        struct totals *t = bucket(now);
        if (t) t->lost++;
    }
    bpf_map_delete_elem(&active, &key);
    return 0;
}
#define PHASE(fn, name, i) \
SEC("fentry/" #fn) int name##_begin(void *ctx) { \
    u64 key = bpf_get_current_pid_tgid(); \
    struct span *s = bpf_map_lookup_elem(&active, &key); \
    if (s) s->enter[i] = bpf_ktime_get_ns(); \
    return 0; \
} \
SEC("fexit/" #fn) int name##_end(void *ctx) { \
    u64 key = bpf_get_current_pid_tgid(); \
    struct span *s = bpf_map_lookup_elem(&active, &key); \
    if (s && s->enter[i]) { \
        s->name##_ns += bpf_ktime_get_ns() - s->enter[i]; \
        s->enter[i] = 0; \
    } \
    return 0; \
}
PHASE(btrfs_sync_log, log, 0)
PHASE(btrfs_commit_transaction, commit, 1)
PHASE(btrfs_wait_ordered_range, ordered, 2)
PHASE(btrfs_wait_for_commit, wait, 3)
PHASE(io_schedule, sleep, 4)

struct gendisk { int major, first_minor; } __attribute__((preserve_access_index));
struct request_queue { struct gendisk *disk; } __attribute__((preserve_access_index));
struct request {
    struct request_queue *q;
    u32 cmd_flags;
    u64 start_time_ns, io_start_time_ns;
} __attribute__((preserve_access_index));
const volatile u32 disk_major = 0, disk_minor = 0;
SEC("tp_btf/block_rq_complete")
int completed(u64 *ctx) {
    struct request *r = (void *)ctx[0];
    u32 op = r->cmd_flags & 255;
    if (op != 1 && op != 2) return 0; // REQ_OP_WRITE and REQ_OP_FLUSH
    struct gendisk *d = r->q->disk;
    if (!d || d->major != disk_major || d->first_minor != disk_minor) return 0;
    u64 now = bpf_ktime_get_ns(), start = r->start_time_ns, issue = r->io_start_time_ns;
    struct totals *t = bucket(now);
    if (!t) return 0;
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
