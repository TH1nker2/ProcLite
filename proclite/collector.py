#!/usr/bin/env python3
"""ProcLite collector: reads Linux /proc and keeps an in-memory snapshot.

Only the Python standard library is used. Page size and clock ticks are
queried dynamically so the module works on ARM64 kernels with 4K/16K/64K
pages as well as on x86_64.
"""

import os
import threading
import time

PROC_ROOT = "/proc"
PAGE_SIZE = os.sysconf("SC_PAGESIZE")
CLK_TCK = os.sysconf("SC_CLK_TCK")
CPU_CORES = os.cpu_count() or 1

# Errors that simply mean "this process vanished or is not readable".
SKIP_ERRORS = (FileNotFoundError, ProcessLookupError, PermissionError, OSError)


def _read_text(path):
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        return fh.read()


def parse_stat_line(line):
    """Parse one /proc/<pid>/stat line safely.

    The comm field is wrapped in parentheses and may itself contain spaces
    or parentheses, so it is located with find('(') / rfind(')') and only
    the remainder is split.
    """
    left = line.find('(')
    right = line.rfind(')')
    if left < 0 or right < left:
        raise ValueError("malformed stat line")
    pid = int(line[:left].strip())
    name = line[left + 1:right]
    rest = line[right + 1:].split()
    # rest[0] is field 3 (state); field N maps to rest[N - 3].
    return {
        "pid": pid,
        "name": name,
        "state": rest[0],
        "ppid": int(rest[1]),
        "utime": int(rest[11]),
        "stime": int(rest[12]),
        "threads": int(rest[17]),
        "starttime": int(rest[19]),
        "vsize": int(rest[20]),
        "rss_pages": int(rest[21]),
    }


def read_cpu_times():
    """Return (busy, total) jiffies from the aggregate cpu line of /proc/stat."""
    with open(os.path.join(PROC_ROOT, "stat"), "r") as fh:
        for line in fh:
            if line.startswith("cpu "):
                values = [int(v) for v in line.split()[1:]]
                idle = values[3] + (values[4] if len(values) > 4 else 0)
                # guest/guest_nice are already included in user/nice.
                total = sum(values[:8]) if len(values) >= 8 else sum(values)
                return total - idle, total
    raise OSError("cpu line not found in /proc/stat")


def read_meminfo():
    """Return (total_kb, available_kb)."""
    info = {}
    with open(os.path.join(PROC_ROOT, "meminfo"), "r") as fh:
        for line in fh:
            key, _, value = line.partition(":")
            parts = value.split()
            if parts:
                info[key.strip()] = int(parts[0])
    total = info.get("MemTotal", 0)
    available = info.get("MemAvailable")
    if available is None:
        available = info.get("MemFree", 0) + info.get("Buffers", 0) + info.get("Cached", 0)
    return total, available


def read_loadavg():
    parts = _read_text(os.path.join(PROC_ROOT, "loadavg")).split()
    return [float(parts[0]), float(parts[1]), float(parts[2])]


def read_cmdline(pid):
    try:
        with open(os.path.join(PROC_ROOT, str(pid), "cmdline"), "rb") as fh:
            raw = fh.read()
    except SKIP_ERRORS:
        return ""
    return raw.replace(b"\x00", b" ").decode("utf-8", "replace").strip()


def read_io(pid):
    """Return (read_bytes, write_bytes) or (None, None) when unreadable."""
    try:
        text = _read_text(os.path.join(PROC_ROOT, str(pid), "io"))
    except SKIP_ERRORS:
        return None, None
    values = {}
    for line in text.splitlines():
        key, _, value = line.partition(":")
        try:
            values[key.strip()] = int(value.strip())
        except ValueError:
            continue
    return values.get("read_bytes"), values.get("write_bytes")


def read_statm(pid):
    """Return (vsize_bytes, rss_bytes, shared_bytes) from /proc/<pid>/statm.

    top reports RES from the same resident-page count (statm field 2 /
    VmRSS), whereas /proc/<pid>/stat's rss field can lag behind by a few
    pages.  Using statm keeps memory numbers consistent with top.
    Field 3 is shared pages; RSS - shared matches the memory column of
    Kylin/UKUI system monitor (glibtop resident - share).
    """
    try:
        parts = _read_text(os.path.join(PROC_ROOT, str(pid), "statm")).split()
    except SKIP_ERRORS:
        return None, None, None
    if len(parts) < 2:
        return None, None, None
    try:
        vsize = int(parts[0]) * PAGE_SIZE
        rss = int(parts[1]) * PAGE_SIZE
        shared = int(parts[2]) * PAGE_SIZE if len(parts) > 2 else 0
        return vsize, rss, shared
    except ValueError:
        return None, None, None


def read_fd_count(pid):
    try:
        return len(os.listdir(os.path.join(PROC_ROOT, str(pid), "fd")))
    except SKIP_ERRORS:
        return None


def read_cwd(pid):
    try:
        return os.readlink(os.path.join(PROC_ROOT, str(pid), "cwd"))
    except SKIP_ERRORS:
        return None


def read_uid(pid):
    try:
        text = _read_text(os.path.join(PROC_ROOT, str(pid), "status"))
    except SKIP_ERRORS:
        return None
    for line in text.splitlines():
        if line.startswith("Uid:"):
            parts = line.split()
            if len(parts) > 1:
                return int(parts[1])
    return None


class Collector(object):
    """Background sampler holding the latest system/process snapshot."""

    def __init__(self, interval=1.0):
        self.interval = interval
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._prev_cpu = None          # (busy, total) of previous round
        self._prev_proc = {}           # (pid, starttime) -> (ticks, wall_ts)
        self._io_cache = {}            # (pid, starttime) -> (ts, read, write)
        self._summary = None
        self._processes = []
        self._by_pid = {}
        self._timestamp = 0.0

    # ----- lifecycle -------------------------------------------------
    def start(self):
        self.sample()
        self._thread = threading.Thread(target=self._run, name="collector", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _run(self):
        while not self._stop.wait(self.interval):
            try:
                self.sample()
            except Exception:  # keep the sampler alive no matter what
                pass

    # ----- sampling --------------------------------------------------
    def sample(self):
        now = time.time()
        mono = time.monotonic()
        try:
            busy, total = read_cpu_times()
        except SKIP_ERRORS:
            busy, total = 0, 0
        cpu_percent = 0.0
        if self._prev_cpu is not None:
            d_total = total - self._prev_cpu[1]
            d_busy = busy - self._prev_cpu[0]
            if d_total > 0:
                cpu_percent = max(0.0, min(100.0, d_busy * 100.0 / d_total))
        self._prev_cpu = (busy, total)

        try:
            mem_total_kb, mem_avail_kb = read_meminfo()
        except SKIP_ERRORS:
            mem_total_kb, mem_avail_kb = 0, 0
        try:
            load_avg = read_loadavg()
        except SKIP_ERRORS:
            load_avg = [0.0, 0.0, 0.0]

        mem_total_bytes = mem_total_kb * 1024
        processes = []
        new_prev = {}
        try:
            entries = os.listdir(PROC_ROOT)
        except SKIP_ERRORS:
            entries = []
        for entry in entries:
            if not entry.isdigit():
                continue
            pid = int(entry)
            try:
                stat = parse_stat_line(_read_text(os.path.join(PROC_ROOT, entry, "stat")))
            except (ValueError, IndexError):
                continue
            except SKIP_ERRORS:
                continue
            key = (pid, stat["starttime"])
            ticks = stat["utime"] + stat["stime"]
            proc_cpu = 0.0
            prev = self._prev_proc.get(key)
            if prev is not None:
                d_wall = mono - prev[1]
                if d_wall > 0:
                    proc_cpu = max(0.0, ((ticks - prev[0]) / float(CLK_TCK)) / d_wall * 100.0)
            new_prev[key] = (ticks, mono)
            vsize_bytes, rss_bytes, shared_bytes = read_statm(pid)
            if rss_bytes is None:
                rss_bytes = stat["rss_pages"] * PAGE_SIZE
            if vsize_bytes is None:
                vsize_bytes = stat["vsize"]
            if shared_bytes is None:
                shared_bytes = 0
            private_bytes = max(0, rss_bytes - shared_bytes)
            io_read, io_write = read_io(pid)
            io_read_rate = None
            io_write_rate = None
            if io_read is not None and io_write is not None:
                prev_io = self._io_cache.get(key)
                if prev_io is not None:
                    d_io = mono - prev_io[0]
                    if d_io > 0:
                        io_read_rate = round(max(0, io_read - prev_io[1]) / d_io, 1)
                        io_write_rate = round(max(0, io_write - prev_io[2]) / d_io, 1)
                self._io_cache[key] = (mono, io_read, io_write)
            else:
                self._io_cache.pop(key, None)
            cmdline = read_cmdline(pid)
            processes.append({
                "pid": pid,
                "ppid": stat["ppid"],
                "name": stat["name"],
                "state": stat["state"],
                "cpu_percent": round(proc_cpu, 2),
                "rss_mb": round(rss_bytes / 1048576.0, 2),
                "shared_mb": round(shared_bytes / 1048576.0, 2),
                "private_mb": round(private_bytes / 1048576.0, 2),
                "mem_percent": round(rss_bytes * 100.0 / mem_total_bytes, 2) if mem_total_bytes else 0.0,
                "threads": stat["threads"],
                "cmdline": cmdline,
                "vms_mb": round(vsize_bytes / 1048576.0, 2),
                "io_read_bytes": io_read,
                "io_write_bytes": io_write,
                "io_read_rate": io_read_rate,
                "io_write_rate": io_write_rate,
                "net_recv_rate": None,
                "net_send_rate": None,
                "starttime": stat["starttime"],
            })
        self._prev_proc = new_prev
        alive = set(new_prev)
        self._io_cache = {k: v for k, v in self._io_cache.items() if k in alive}

        mem_used_kb = mem_total_kb - mem_avail_kb
        summary = {
            "cpu_percent": round(cpu_percent, 2),
            "cpu_cores": CPU_CORES,
            "mem_total_mb": round(mem_total_kb / 1024.0, 1),
            "mem_used_mb": round(mem_used_kb / 1024.0, 1),
            "mem_percent": round(mem_used_kb * 100.0 / mem_total_kb, 2) if mem_total_kb else 0.0,
            "load_avg": load_avg,
            "process_count": len(processes),
            "timestamp": now,
        }
        with self._lock:
            self._summary = summary
            self._processes = processes
            self._by_pid = {p["pid"]: p for p in processes}
            self._timestamp = now

    # ----- read API (snapshot only) ----------------------------------
    def get_summary(self):
        with self._lock:
            return dict(self._summary) if self._summary else None

    def get_processes(self):
        with self._lock:
            return list(self._processes), self._timestamp

    def get_process(self, pid):
        with self._lock:
            proc = self._by_pid.get(pid)
            return dict(proc) if proc else None

    def get_process_detail(self, pid):
        """Snapshot entry enriched with uid/cwd/fd/io/children; None if not found."""
        with self._lock:
            raw = self._by_pid.get(pid)
            if raw is None:
                return None
            proc = dict(raw)
            children = [
                {
                    "pid": p["pid"],
                    "name": p["name"],
                    "state": p["state"],
                    "cpu_percent": p["cpu_percent"],
                    "rss_mb": p["rss_mb"],
                }
                for p in self._processes
                if p["ppid"] == pid
            ]
            # BFS over the snapshot to compute subtree totals (guard against cycles).
            by_ppid = {}
            for p in self._processes:
                by_ppid.setdefault(p["ppid"], []).append(p)
            seen = {pid}
            queue = list(by_ppid.get(pid, []))
            descendants = 0
            total_cpu = raw["cpu_percent"]
            total_rss = raw["rss_mb"]
            total_private = raw["private_mb"] if raw.get("private_mb") is not None else raw["rss_mb"]
            total_mem = raw["mem_percent"]
            while queue:
                cur = queue.pop(0)
                if cur["pid"] in seen:
                    continue
                seen.add(cur["pid"])
                descendants += 1
                total_cpu += cur["cpu_percent"]
                total_rss += cur["rss_mb"]
                total_private += cur["private_mb"] if cur.get("private_mb") is not None else cur["rss_mb"]
                total_mem += cur["mem_percent"]
                queue.extend(by_ppid.get(cur["pid"], []))
        children.sort(key=lambda c: c["pid"])
        proc["children"] = children
        proc["subtree"] = {
            "descendant_count": descendants,
            "total_cpu_percent": round(total_cpu, 2),
            "total_rss_mb": round(total_rss, 2),
            "total_private_mb": round(total_private, 2),
            "total_mem_percent": round(total_mem, 2),
        }
        proc["uid"] = read_uid(pid)
        proc["cwd"] = read_cwd(pid)
        proc["fd_count"] = read_fd_count(pid)
        proc["cpu_note"] = "single core full load = 100% (top style)"
        return proc


if __name__ == "__main__":
    collector = Collector()
    collector.sample()
    time.sleep(1.0)
    collector.sample()
    print("page_size=%d clk_tck=%d cores=%d" % (PAGE_SIZE, CLK_TCK, CPU_CORES))
    print("summary:", collector.get_summary())
    procs, _ = collector.get_processes()
    print("top5 by cpu:")
    for p in sorted(procs, key=lambda x: x["cpu_percent"], reverse=True)[:5]:
        print("  %(pid)6d %(name)-20s cpu=%(cpu_percent)6.2f rss=%(rss_mb)8.2fMB" % p)
    print("self:", collector.get_process_detail(os.getpid()))
