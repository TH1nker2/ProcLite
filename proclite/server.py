#!/usr/bin/env python3
"""ProcLite HTTP server: JSON API + static file hosting (stdlib only)."""

import argparse
import json
import mimetypes
import os
import platform
import re
import signal
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from . import __version__, exporter
from .collector import Collector
from .recorder import Recorder, RecorderError, build_summary

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC_DIR = os.path.realpath(os.path.join(BASE_DIR, "static"))
DB_PATH = os.path.join(BASE_DIR, "data", "proclite.db")
MAX_BODY = 64 * 1024

SORT_KEYS = {"cpu": "cpu_percent", "rss": "rss_mb", "private": "private_mb",
             "mem": "mem_percent", "pid": "pid"}
LIST_FIELDS = ("pid", "ppid", "name", "state", "cpu_percent", "rss_mb", "shared_mb",
               "private_mb", "mem_percent", "threads", "cmdline", "io_read_bytes", "io_write_bytes",
               "io_read_rate", "io_write_rate", "net_recv_rate", "net_send_rate")

RE_PROCESS = re.compile(r"^/api/processes/(\d+)$")
RE_RECORDING = re.compile(r"^/api/recordings/(\d+)$")
RE_RECORDING_STOP = re.compile(r"^/api/recordings/(\d+)/stop$")
RE_RECORDING_EXPORT = re.compile(r"^/api/recordings/(\d+)/export$")


class ApiError(Exception):
    def __init__(self, status, message):
        Exception.__init__(self, message)
        self.status = status
        self.message = message


def filter_processes(processes, q=None, sort="cpu", order="desc", ppid=None):
    do_sort = sort not in (None, "", "none") and order not in (None, "", "none")
    if do_sort:
        if sort not in SORT_KEYS:
            raise ApiError(400, "sort must be one of: cpu, rss, private, mem, pid, none")
        if order not in ("asc", "desc"):
            raise ApiError(400, "order must be asc, desc, or none")
    ppid_val = None
    if ppid not in (None, ""):
        try:
            ppid_val = int(ppid)
        except (TypeError, ValueError):
            raise ApiError(400, "ppid must be an integer")
    q = (q or "").strip().lower()
    result = []
    for p in processes:
        if ppid_val is not None and p["ppid"] != ppid_val:
            continue
        if q and not (q == str(p["pid"]) or q in p["name"].lower() or q in p["cmdline"].lower()):
            continue
        result.append({k: p[k] for k in LIST_FIELDS})
    if do_sort:
        key = SORT_KEYS[sort]
        result.sort(key=lambda p: (p[key], -p["pid"] if order == "desc" else p["pid"]),
                    reverse=(order == "desc"))
    return result


class Handler(BaseHTTPRequestHandler):
    server_version = "ProcLite/" + __version__
    protocol_version = "HTTP/1.1"

    # quiet access log goes to stderr (redirected to logs/server.log by start.sh)
    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    # ----- helpers ----------------------------------------------------
    def _send(self, status, body, ctype, extra_headers=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status, data):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _error(self, status, message):
        self._json(status, {"error": message})

    def _read_json(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise ApiError(400, "invalid Content-Length")
        if length > MAX_BODY:
            raise ApiError(413, "request body too large")
        raw = self.rfile.read(length) if length > 0 else b""
        if not raw.strip():
            return {}
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise ApiError(400, "request body is not valid JSON")

    def _dispatch(self, method):
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        try:
            if path.startswith("/api/"):
                self._route_api(method, path, query)
            elif method in ("GET", "HEAD"):
                self._serve_static(path)
            else:
                raise ApiError(405, "method not allowed")
        except ApiError as exc:
            self._error(exc.status, exc.message)
        except RecorderError as exc:
            self._error(exc.status, str(exc))
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:  # last-resort guard, never leak a traceback page
            self.log_message("internal error: %r", exc)
            try:
                self._error(500, "internal error: %s" % exc.__class__.__name__)
            except Exception:
                pass

    def do_GET(self):
        self._dispatch("GET")

    def do_HEAD(self):
        self._dispatch("HEAD")

    def do_POST(self):
        self._dispatch("POST")

    def do_DELETE(self):
        self._dispatch("DELETE")

    def do_PUT(self):
        self._dispatch("PUT")

    def do_PATCH(self):
        self._dispatch("PATCH")

    # ----- API --------------------------------------------------------
    def _route_api(self, method, path, query):
        app = self.server.app
        q1 = lambda name, default=None: (query.get(name) or [default])[0]

        if path == "/api/system/summary":
            self._require(method, "GET")
            summary = app.collector.get_summary()
            if summary is None:
                raise ApiError(503, "collector not ready")
            summary = dict(summary)
            summary["version"] = __version__
            summary["python_version"] = platform.python_version()
            return self._json(200, summary)

        if path == "/api/processes":
            self._require(method, "GET")
            procs, ts = app.collector.get_processes()
            items = filter_processes(procs, q1("q", ""), q1("sort", "cpu"), q1("order", "desc"),
                                     q1("ppid", None))
            return self._json(200, {"timestamp": ts, "total": len(items), "processes": items})

        m = RE_PROCESS.match(path)
        if m:
            self._require(method, "GET")
            detail = app.collector.get_process_detail(int(m.group(1)))
            if detail is None:
                raise ApiError(404, "process not found")
            return self._json(200, detail)

        if path == "/api/recordings":
            if method == "GET":
                return self._json(200, app.recorder.list_tasks())
            self._require(method, "POST")
            task = app.recorder.create_task(self._read_json())
            return self._json(201, task)

        m = RE_RECORDING_STOP.match(path)
        if m:
            self._require(method, "POST")
            return self._json(200, app.recorder.stop_task(int(m.group(1))))

        m = RE_RECORDING_EXPORT.match(path)
        if m:
            self._require(method, "GET")
            task_id = int(m.group(1))
            task = app.recorder.get_task(task_id)
            if task is None:
                raise ApiError(404, "recording not found")
            fmt = q1("format", "")
            if fmt not in exporter.EXPORTERS:
                raise ApiError(400, "format must be one of: csv, xls, html")
            if task["status"] == "RECORDING":
                raise ApiError(409, "recording is still running; stop it before exporting")
            body, ctype, filename = exporter.export(task, app.recorder.get_samples(task_id), fmt)
            return self._send(200, body, ctype, {
                "Content-Disposition": 'attachment; filename="%s"' % filename})

        m = RE_RECORDING.match(path)
        if m:
            task_id = int(m.group(1))
            if method == "DELETE":
                app.recorder.delete_task(task_id)
                return self._json(200, {"deleted": task_id})
            self._require(method, "GET")
            task = app.recorder.get_task(task_id)
            if task is None:
                raise ApiError(404, "recording not found")
            samples = app.recorder.get_samples(task_id)
            return self._json(200, {"task": task, "summary": build_summary(task, samples),
                                    "samples": samples})

        raise ApiError(404, "API not found")

    @staticmethod
    def _require(method, expected):
        if method != expected and not (expected == "GET" and method == "HEAD"):
            raise ApiError(405, "method not allowed")

    # ----- static -----------------------------------------------------
    def _serve_static(self, path):
        rel = unquote(path).lstrip("/") or "index.html"
        full = os.path.realpath(os.path.join(STATIC_DIR, rel))
        if not (full == STATIC_DIR or full.startswith(STATIC_DIR + os.sep)):
            raise ApiError(403, "forbidden")
        if not os.path.isfile(full):
            raise ApiError(404, "not found")
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript",):
            ctype += "; charset=utf-8"
        with open(full, "rb") as fh:
            body = fh.read()
        self._send(200, body, ctype)


class App(object):
    def __init__(self, db_path=DB_PATH):
        self.collector = Collector()
        self.collector.start()
        self.recorder = Recorder(db_path, self.collector)

    def close(self):
        self.recorder.shutdown()
        self.collector.stop()


class ProcLiteServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, app):
        ThreadingHTTPServer.__init__(self, address, Handler)
        self.app = app


def main(argv=None):
    parser = argparse.ArgumentParser(description="ProcLite process monitor")
    parser.add_argument("--host", default=os.environ.get("HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "19090")))
    parser.add_argument("--db", default=DB_PATH)
    args = parser.parse_args(argv)

    mimetypes.add_type("application/javascript", ".js")
    mimetypes.add_type("text/css", ".css")
    app = App(args.db)
    httpd = ProcLiteServer((args.host, args.port), app)

    def handle_signal(signum, _frame):
        sys.stderr.write("received signal %d, shutting down\n" % signum)
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)
    sys.stderr.write("ProcLite %s listening on %s:%d (pid %d)\n"
                     % (__version__, args.host, args.port, os.getpid()))
    sys.stderr.flush()
    try:
        httpd.serve_forever(poll_interval=0.5)
    finally:
        httpd.server_close()
        app.close()
        sys.stderr.write("ProcLite stopped\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
