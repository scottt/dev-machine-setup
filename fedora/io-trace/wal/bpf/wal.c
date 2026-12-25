// SPDX-License-Identifier: GPL-2.0
#include "common.h"
char LICENSE[] SEC("license") = "GPL";

// The supported attach ABI is Linux x86-64.
struct regs {
    u64 r15, r14, r13, r12, bp, bx, r11, r10, r9, r8, ax, cx, dx, si, di;
};

struct gate_state { u64 thread, deadline; };
struct event { u64 start, end; u32 kind, source, mode, result; };
struct state {
    u64 read_start, read_handle, sync_start, close_handle;
    u32 mode, source, auto_depth, close_depth;
};
struct counters {
    u64 map_loss, ring_loss, unmatched_returns, reader_ends_without_start, failed_begin, replaced, readers, close_orphan, pending;
};

#define ARRAY(name, value_type) \
struct { \
    __uint(type, BPF_MAP_TYPE_ARRAY); \
    __uint(max_entries, 1); \
    __type(key, u32); \
    __type(value, value_type); \
} name SEC(".maps")

ARRAY(gate, struct gate_state);
ARRAY(state, struct state);
ARRAY(counts, struct counters);
struct {
    __uint(type, BPF_MAP_TYPE_HASH);
    __uint(max_entries, 32);
    __type(key, u64);
    __type(value, u64);
} readers SEC(".maps");
struct {
    __uint(type, BPF_MAP_TYPE_RINGBUF);
    __uint(max_entries, 262144);
} events SEC(".maps");

static __always_inline struct state *selected(u64 now) {
    u32 zero = 0;
    struct gate_state *g = bpf_map_lookup_elem(&gate, &zero);
    if (!g || now >= g->deadline || bpf_get_current_pid_tgid() != g->thread)
        return 0;
    return bpf_map_lookup_elem(&state, &zero);
}

static __always_inline void emit(struct counters *c, u64 start, u64 now,
                                 u32 kind, u32 source, u32 mode, u32 result) {
    struct event event = {start, now, kind, source, mode, result};
    if (bpf_ringbuf_output(&events, &event, sizeof(event), 0))
        c->ring_loss++;
}

SEC("uprobe") int read_start(struct regs *ctx) {
    u64 now = bpf_ktime_get_ns();
    struct state *s = selected(now);
    u32 zero = 0;
    struct counters *c = bpf_map_lookup_elem(&counts, &zero);
    if (!c)
        return 0;
    if (s) {
        if (s->read_start)
            c->replaced++;
        s->read_start = now;
        c->pending |= 1;
        s->read_handle = ctx->di;
    }
    return 0;
}

SEC("uretprobe") int read_return(struct regs *ctx) {
    u64 now = bpf_ktime_get_ns();
    struct state *s = selected(now);
    u32 zero = 0;
    struct counters *c = bpf_map_lookup_elem(&counts, &zero);
    if (!c)
        return 0;
    if (!s)
        return 0;
    if (!s->read_start) {
        c->unmatched_returns++;
        return 0;
    }
    u64 handle = s->read_handle;
    s->read_start = 0;
    c->pending &= ~1ULL;
    s->read_handle = 0;
    if ((u32)ctx->ax != 0) {
        c->failed_begin++;
        return 0;
    }
    // Start at successful return. Time spent acquiring the snapshot is separate.
    int present = bpf_map_lookup_elem(&readers, &handle) != 0;
    if (bpf_map_update_elem(&readers, &handle, &now, BPF_ANY)) {
        c->map_loss++;
    } else if (present) {
        c->replaced++;
    } else {
        c->readers++;
    }
    return 0;
}

SEC("uprobe") int read_end(struct regs *ctx) {
    u64 now = bpf_ktime_get_ns();
    struct state *s = selected(now);
    u32 zero = 0;
    struct counters *c = bpf_map_lookup_elem(&counts, &zero);
    if (!c)
        return 0;
    if (!s)
        return 0;
    u64 handle = ctx->di;
    u64 *start = bpf_map_lookup_elem(&readers, &handle);
    if (start) {
        emit(c, *start, now, 1, 0, 0, 0);
        if (!bpf_map_delete_elem(&readers, &handle))
            c->readers--;
    } else {
        // SQLite also calls end when there is no acquired read slot.
        c->reader_ends_without_start++;
    }
    return 0;
}

SEC("uprobe") int ckpt_start(struct regs *ctx) {
    u64 now = bpf_ktime_get_ns();
    struct state *s = selected(now);
    u32 zero = 0;
    struct counters *c = bpf_map_lookup_elem(&counts, &zero);
    if (!c)
        return 0;
    if (s) {
        if (s->sync_start)
            c->replaced++;
        s->sync_start = now;
        c->pending |= 2;
        s->mode = ctx->dx;
        s->source = s->auto_depth ? 1 : (s->close_depth ? 2 : 0);
    }
    return 0;
}

SEC("uretprobe") int ckpt_return(struct regs *ctx) {
    u64 now = bpf_ktime_get_ns();
    struct state *s = selected(now);
    u32 zero = 0;
    struct counters *c = bpf_map_lookup_elem(&counts, &zero);
    if (!c)
        return 0;
    if (!s)
        return 0;
    if (s->sync_start) {
        u32 rc = ctx->ax & 255;
        u32 cls = (rc == 0) ? 0 : (rc == 5 ? 1 : (rc == 6 ? 2 : 3));
        emit(c, s->sync_start, now, 2, s->source, s->mode, cls);
        s->sync_start = 0;
        c->pending &= ~2ULL;
    } else {
        c->unmatched_returns++;
    }
    return 0;
}

SEC("uprobe") int auto_start(void *ctx) {
    struct state *s = selected(bpf_ktime_get_ns());
    if (s)
        s->auto_depth++;
    return 0;
}
SEC("uretprobe") int auto_end(void *ctx) {
    struct state *s = selected(bpf_ktime_get_ns());
    if (s && s->auto_depth)
        s->auto_depth--;
    return 0;
}
SEC("uprobe") int close_start(struct regs *ctx) {
    struct state *s = selected(bpf_ktime_get_ns());
    if (s) {
        s->close_depth++;
        s->close_handle = ctx->di;
    }
    return 0;
}
SEC("uretprobe") int close_end(void *ctx) {
    struct state *s = selected(bpf_ktime_get_ns());
    if (s && s->close_depth) {
        s->close_depth--;
        u64 handle = s->close_handle;
        s->close_handle = 0;
        u32 zero = 0;
        struct counters *c = bpf_map_lookup_elem(&counts, &zero);
        if (c && !bpf_map_delete_elem(&readers, &handle)) {
            c->readers--;
            c->close_orphan++;
        }
    }
    return 0;
}

// Development probes only emit main-thread function entry timestamps.
SEC("uprobe") int entry_only(void *ctx) {
    u64 now = bpf_ktime_get_ns();
    if (!selected(now))
        return 0;
    u32 zero = 0;
    struct counters *c = bpf_map_lookup_elem(&counts, &zero);
    if (c)
        emit(c, now, now, 3, 0, 0, 0);
    return 0;
}
