#!/usr/bin/env python3
"""ProcLite recorder: SQLite persistence and background recording tasks."""

import json
import os
import sqlite3
import threading
import time
from datetime import datetime

from . import collector as collector_mod

STATUS_RECORDING = "RECORDING"
STATUS_COMPLETED = "COMPLETED"
STATUS_STOPPED = "STOPPED"
STATUS_INTERRUPTED = "INTERRUPTED"

VALID_MODES = ("pids", "name_filter", "top_n")
VALID_INTERVALS = (1, 2, 5, 10)
MAX_RUNNING = 3
MAX_ROUNDS = 86400
MAX_PIDS = 20
MAX_TOP_N = 50

SCHEMA = """
CREATE TABLE IF NOT EXISTS recording_tasks (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL,
    target_mode     TEXT NOT NULL,
    target_value    TEXT NOT NULL,
    interval_sec    INTEGER NOT NULL DEFAULT 1,
    duration_sec    INTEGER,
    t0_ts           REAL NOT NULL,
    t1_ts           REAL,
    status          TEXT NOT NULL,
    sample_count    INTEGER NOT NULL DEFAULT 0,
    stop_on_all_exited INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS recording_samples (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id         INTEGER NOT NULL,
    ts              REAL NOT NULL,
    pid             INTEGER NOT NULL,
    name            TEXT NOT NULL,
    state           TEXT NOT NULL,
    cpu_percent     REAL NOT NULL,
    rss_mb          REAL NOT NULL,
    shared_mb       REAL,
    private_mb      REAL,
    mem_percent     REAL NOT NULL,
    threads         INTEGER NOT NULL DEFAULT 0,
    io_read_bytes   INTEGER,
    io_write_bytes  INTEGER,
    FOREIGN KEY (task_id) REFERENCES recording_tasks(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_samples_task_ts ON recording_samples(task_id, ts);
"""

TASK_COLUMNS = ("id", "name", "target_mode", "target_value", "interval_sec", "duration_sec",
                "t0_ts", "t1_ts", "status", "sample_count", "stop_on_all_exited", "created_at")
SAMPLE_COLUMNS = ("ts", "pid", "name", "state", "cpu_percent", "rss_mb", "shared_mb",
                  "private_mb", "mem_percent", "threads", "io_read_bytes", "io_write_bytes")


class RecorderError(Exception):
    """Validation or state error; carries an HTTP-ish status code."""

    def __init__(self, message, status=400):
        Exception.__init__(self, message)
        self.status = status


def _bad(message):
    raise RecorderError(message, 400)


def validate_request(body):
    """Validate a POST /api/recordings body; return normalized fields."""
    if not isinstance(body, dict):
        _bad("request body must be a JSON object")
    mode = body.get("target_mode")
    if mode not in VALID_MODES:
        _bad("target_mode must be one of: pids, name_filter, top_n")
    value = body.get("target_value")
    if isinstance(value, str) and mode != "name_filter":
        try:
            value = json.loads(value)
        except ValueError:
            _bad("target_value is not valid JSON")
    if mode == "pids":
        if not isinstance(value, list) or not value:
            _bad("target_value must be a non-empty PID array")
        try:
            pids = sorted(set(int(v) for v in value))
        except (TypeError, ValueError):
            _bad("target_value must contain integer PIDs")
        if len(pids) > MAX_PIDS:
            _bad("at most %d PIDs are allowed" % MAX_PIDS)
        if any(p <= 0 for p in pids):
            _bad("PIDs must be positive integers")
        normalized = pids
    elif mode == "name_filter":
        if isinstance(value, str):
            try:
                parsed = json.loads(value)
                if isinstance(parsed, dict):
                    value = parsed
            except ValueError:
                pass
        keyword = value.get("keyword") if isinstance(value, dict) else value
        if not isinstance(keyword, str) or not keyword.strip():
            _bad("name_filter requires a non-empty keyword")
        normalized = {"keyword": keyword.strip()}
    else:
        if value is None:
            value = {}
        if not isinstance(value, dict):
            _bad("top_n target_value must be an object")
        try:
            top_n = int(value.get("top_n", 10))
        except (TypeError, ValueError):
            _bad("top_n must be an integer")
        if top_n < 1 or top_n > MAX_TOP_N:
            _bad("top_n must be between 1 and %d" % MAX_TOP_N)
        sort = value.get("sort", "cpu")
        if sort not in ("cpu", "mem"):
            _bad("sort must be cpu or mem")
        normalized = {"top_n": top_n, "sort": sort}

    try:
        interval = int(body.get("interval_sec", 1))
    except (TypeError, ValueError):
        _bad("interval_sec must be an integer")
    if interval not in VALID_INTERVALS:
        _bad("interval_sec must be one of 1, 2, 5, 10")

    duration = body.get("duration_sec")
    if duration in (None, "", 0):
        duration = None
    else:
        try:
            duration = int(duration)
        except (TypeError, ValueError):
            _bad("duration_sec must be an integer or null")
        if duration <= 0:
            _bad("duration_sec must be positive")
        if duration // interval > MAX_ROUNDS:
            _bad("duration exceeds the %d sampling round limit" % MAX_ROUNDS)

    stop_on_all_exited = body.get("stop_on_all_exited", False)
    if not isinstance(stop_on_all_exited, bool):
        _bad("stop_on_all_exited must be a boolean")

    name = body.get("name")
    if name is not None and not isinstance(name, str):
        _bad("name must be a string")
    name = (name or "").strip()[:100]
    return {
        "name": name,
        "target_mode": mode,
        "target_value": json.dumps(normalized, ensure_ascii=False),
        "interval_sec": interval,
        "duration_sec": duration,
        "stop_on_all_exited": stop_on_all_exited,
    }


class _Task(object):
    def __init__(self, task_id, mode, target, interval, duration, t0, stop_on_all_exited=False):
        self.id = task_id
        self.mode = mode
        self.target = target
        self.interval = interval
        self.duration = duration
        self.t0 = t0
        self.stop_on_all_exited = stop_on_all_exited
        self.stop_event = threading.Event()
        self.thread = None
        self.sample_count = 0
        self.tracked = {}  # pid -> last known name (pids / name_filter)


class Recorder(object):
    def __init__(self, db_path, collector):
        self.db_path = db_path
        self.collector = collector
        self._db_lock = threading.Lock()
        self._tasks_lock = threading.Lock()
        self._running = {}
        directory = os.path.dirname(os.path.abspath(db_path))
        if not os.path.isdir(directory):
            os.makedirs(directory)
        self._conn = sqlite3.connect(db_path, check_same_thread=False, timeout=30)
        self._conn.row_factory = sqlite3.Row
        with self._db_lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA foreign_keys=ON;")
            self._conn.executescript(SCHEMA)
            cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(recording_tasks)")}
            if "stop_on_all_exited" not in cols:
                self._conn.execute(
                    "ALTER TABLE recording_tasks ADD COLUMN stop_on_all_exited INTEGER NOT NULL DEFAULT 0")
            sample_cols = {r["name"] for r in self._conn.execute(
                "PRAGMA table_info(recording_samples)")}
            for col in ("shared_mb", "private_mb"):
                if col not in sample_cols:
                    self._conn.execute(
                        "ALTER TABLE recording_samples ADD COLUMN %s REAL" % col)
            self._conn.execute(
                "UPDATE recording_tasks SET status=?, "
                "t1_ts=COALESCE(t1_ts, (SELECT MAX(ts) FROM recording_samples s "
                "WHERE s.task_id=recording_tasks.id), t0_ts) WHERE status=?",
                (STATUS_INTERRUPTED, STATUS_RECORDING))
            self._conn.commit()

    # ----- queries ----------------------------------------------------
    @staticmethod
    def _row_to_task(row):
        d = {k: row[k] for k in TASK_COLUMNS}
        d["stop_on_all_exited"] = bool(d["stop_on_all_exited"])
        return d

    def list_tasks(self):
        with self._db_lock:
            rows = self._conn.execute(
                "SELECT * FROM recording_tasks ORDER BY created_at DESC, id DESC").fetchall()
        return [self._row_to_task(r) for r in rows]

    def get_task(self, task_id):
        with self._db_lock:
            row = self._conn.execute("SELECT * FROM recording_tasks WHERE id=?",
                                     (task_id,)).fetchone()
        return self._row_to_task(row) if row else None

    def get_samples(self, task_id):
        with self._db_lock:
            rows = self._conn.execute(
                "SELECT ts, pid, name, state, cpu_percent, rss_mb, shared_mb, private_mb, "
                "mem_percent, threads, io_read_bytes, io_write_bytes FROM recording_samples "
                "WHERE task_id=? ORDER BY ts, pid", (task_id,)).fetchall()
        return [{k: r[k] for k in SAMPLE_COLUMNS} for r in rows]

    def running_count(self):
        with self._tasks_lock:
            return len(self._running)

    # ----- lifecycle --------------------------------------------------
    def create_task(self, body):
        fields = validate_request(body)
        with self._tasks_lock:
            if len(self._running) >= MAX_RUNNING:
                raise RecorderError("at most %d recordings may run concurrently" % MAX_RUNNING, 409)
            t0 = time.time()
            name = fields["name"] or datetime.fromtimestamp(t0).strftime("rec_%Y%m%d_%H%M%S")
            created_at = datetime.fromtimestamp(t0).strftime("%Y-%m-%d %H:%M:%S.%f")
            with self._db_lock:
                cur = self._conn.execute(
                    "INSERT INTO recording_tasks (name, target_mode, target_value, interval_sec, "
                    "duration_sec, t0_ts, t1_ts, status, sample_count, stop_on_all_exited, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, NULL, ?, 0, ?, ?)",
                    (name, fields["target_mode"], fields["target_value"], fields["interval_sec"],
                     fields["duration_sec"], t0, STATUS_RECORDING,
                     int(fields["stop_on_all_exited"]), created_at))
                self._conn.commit()
                task_id = cur.lastrowid
            task = _Task(task_id, fields["target_mode"], json.loads(fields["target_value"]),
                         fields["interval_sec"], fields["duration_sec"], t0,
                         fields["stop_on_all_exited"])
            task.thread = threading.Thread(target=self._run_task, args=(task,),
                                           name="recording-%d" % task_id, daemon=True)
            self._running[task_id] = task
            task.thread.start()
        return self.get_task(task_id)

    def stop_task(self, task_id):
        with self._tasks_lock:
            task = self._running.get(task_id)
        if task is None:
            existing = self.get_task(task_id)
            if existing is None:
                raise RecorderError("recording not found", 404)
            return existing
        task.stop_event.set()
        task.thread.join(timeout=15)
        return self.get_task(task_id)

    def delete_task(self, task_id):
        if self.get_task(task_id) is None:
            raise RecorderError("recording not found", 404)
        with self._tasks_lock:
            running = task_id in self._running
        if running:
            self.stop_task(task_id)
        with self._db_lock:
            self._conn.execute("DELETE FROM recording_samples WHERE task_id=?", (task_id,))
            self._conn.execute("DELETE FROM recording_tasks WHERE id=?", (task_id,))
            self._conn.commit()

    def shutdown(self):
        with self._tasks_lock:
            tasks = list(self._running.values())
        for task in tasks:
            task.stop_event.set()
        for task in tasks:
            task.thread.join(timeout=15)
        with self._db_lock:
            self._conn.close()

    # ----- sampling ---------------------------------------------------
    def _select_rows(self, task, ts):
        procs, _ = self.collector.get_processes()
        by_pid = {p["pid"]: p for p in procs}
        chosen = []
        if task.mode == "pids":
            for pid in task.target:
                chosen.append((pid, by_pid.get(pid)))
        elif task.mode == "name_filter":
            keyword = task.target["keyword"].lower()
            for p in procs:
                if len(task.tracked) >= MAX_PIDS:
                    break
                if p["pid"] not in task.tracked and (
                        keyword in p["name"].lower() or keyword in p["cmdline"].lower()):
                    task.tracked[p["pid"]] = p["name"]
            for pid in sorted(task.tracked):
                chosen.append((pid, by_pid.get(pid)))
        else:
            key = "cpu_percent" if task.target["sort"] == "cpu" else "rss_mb"
            ranked = sorted(procs, key=lambda p: p[key], reverse=True)[:task.target["top_n"]]
            chosen = [(p["pid"], p) for p in ranked]

        rows = []
        for pid, proc in chosen:
            if proc is None:
                name = task.tracked.get(pid, "")
                rows.append((task.id, ts, pid, name, "EXITED", 0.0, 0.0, 0.0, 0.0, 0.0,
                             0, None, None))
                continue
            task.tracked[pid] = proc["name"]
            read_bytes, write_bytes = collector_mod.read_io(pid)
            rows.append((task.id, ts, pid, proc["name"], proc["state"], proc["cpu_percent"],
                         proc["rss_mb"], proc.get("shared_mb", 0.0),
                         proc.get("private_mb", 0.0), proc["mem_percent"], proc["threads"],
                         read_bytes, write_bytes))
        if task.mode == "pids":
            for pid in task.target:
                if pid not in task.tracked:
                    task.tracked[pid] = ""
        return rows

    def _write_rows(self, task, rows):
        with self._db_lock:
            if rows:
                self._conn.executemany(
                    "INSERT INTO recording_samples (task_id, ts, pid, name, state, cpu_percent, "
                    "rss_mb, shared_mb, private_mb, mem_percent, threads, io_read_bytes, "
                    "io_write_bytes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
            task.sample_count += 1
            self._conn.execute("UPDATE recording_tasks SET sample_count=? WHERE id=?",
                               (task.sample_count, task.id))
            self._conn.commit()

    def _finish(self, task, status):
        with self._db_lock:
            self._conn.execute("UPDATE recording_tasks SET status=?, t1_ts=? WHERE id=?",
                               (status, time.time(), task.id))
            self._conn.commit()
        with self._tasks_lock:
            self._running.pop(task.id, None)

    def _run_task(self, task):
        status = STATUS_STOPPED
        try:
            start_mono = time.monotonic()
            rounds = 0
            while True:
                if task.stop_event.is_set():
                    status = STATUS_STOPPED
                    break
                rows = self._select_rows(task, time.time())
                self._write_rows(task, rows)
                rounds += 1
                if task.stop_on_all_exited and task.mode in ("pids", "name_filter"):
                    if rows and all(r[4] == "EXITED" for r in rows):
                        status = STATUS_COMPLETED
                        break
                if rounds >= MAX_ROUNDS:
                    status = STATUS_COMPLETED
                    break
                next_offset = rounds * task.interval
                if task.duration is not None and next_offset > task.duration:
                    status = STATUS_COMPLETED
                    break
                delay = start_mono + next_offset - time.monotonic()
                if delay > 0 and task.stop_event.wait(delay):
                    status = STATUS_STOPPED
                    break
        except Exception:
            status = STATUS_INTERRUPTED
        finally:
            try:
                self._finish(task, status)
            except Exception:
                with self._tasks_lock:
                    self._running.pop(task.id, None)


def build_summary(task, samples):
    """Per-PID aggregates plus task-level metadata (used by API and exporters)."""
    stats = {}
    for s in samples:
        entry = stats.setdefault(s["pid"], {"pid": s["pid"], "name": s["name"], "n": 0,
                                            "cpu_sum": 0.0, "cpu_peak": 0.0,
                                            "rss_sum": 0.0, "rss_peak": 0.0, "points": 0,
                                            "priv_sum": 0.0, "priv_peak": 0.0, "priv_n": 0,
                                            "rd_first": None, "rd_last": None,
                                            "wr_first": None, "wr_last": None})
        entry["points"] += 1
        if s["state"] == "EXITED":
            continue
        if s["name"]:
            entry["name"] = s["name"]
        entry["n"] += 1
        entry["cpu_sum"] += s["cpu_percent"]
        entry["rss_sum"] += s["rss_mb"]
        entry["cpu_peak"] = max(entry["cpu_peak"], s["cpu_percent"])
        entry["rss_peak"] = max(entry["rss_peak"], s["rss_mb"])
        priv = s.get("private_mb")
        if priv is not None:
            entry["priv_sum"] += priv
            entry["priv_n"] += 1
            entry["priv_peak"] = max(entry["priv_peak"], priv)
        rd = s.get("io_read_bytes")
        if rd is not None:
            if entry["rd_first"] is None:
                entry["rd_first"] = rd
            entry["rd_last"] = rd
        wr = s.get("io_write_bytes")
        if wr is not None:
            if entry["wr_first"] is None:
                entry["wr_first"] = wr
            entry["wr_last"] = wr
    processes = []
    for pid in sorted(stats):
        e = stats[pid]
        n = e["n"]
        processes.append({
            "pid": pid,
            "name": e["name"],
            "points": e["points"],
            "avg_cpu_percent": round(e["cpu_sum"] / n, 2) if n else 0.0,
            "peak_cpu_percent": round(e["cpu_peak"], 2),
            "avg_rss_mb": round(e["rss_sum"] / n, 2) if n else 0.0,
            "peak_rss_mb": round(e["rss_peak"], 2),
            "avg_private_mb": round(e["priv_sum"] / e["priv_n"], 2) if e["priv_n"] else None,
            "peak_private_mb": round(e["priv_peak"], 2) if e["priv_n"] else None,
            "io_read_total_bytes": (max(0, e["rd_last"] - e["rd_first"])
                                    if e["rd_first"] is not None else None),
            "io_write_total_bytes": (max(0, e["wr_last"] - e["wr_first"])
                                     if e["wr_first"] is not None else None),
        })
    t1 = task["t1_ts"]
    end = t1 if t1 is not None else time.time()
    return {
        "t0_ts": task["t0_ts"],
        "t1_ts": t1,
        "duration_sec": round(end - task["t0_ts"], 3),
        "interval_sec": task["interval_sec"],
        "sample_count": task["sample_count"],
        "row_count": len(samples),
        "processes": processes,
    }
