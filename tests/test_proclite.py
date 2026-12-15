"""Unit tests for ProcLite (stdlib unittest only). Run: python3 -m unittest discover -s tests"""

import csv
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from proclite import collector, exporter, recorder, server  # noqa: E402


class FakeCollector(object):
    def __init__(self, procs):
        self.procs = procs

    def get_processes(self):
        return list(self.procs), time.time()


def proc(pid, name="p", cpu=1.0, rss=10.0, cmd=""):
    return {"pid": pid, "ppid": 1, "name": name, "state": "S", "cpu_percent": cpu, "rss_mb": rss,
            "shared_mb": 2.0, "private_mb": max(0.0, rss - 2.0),
            "mem_percent": 0.5, "threads": 2, "cmdline": cmd or name, "vms_mb": 20.0, "starttime": 1,
            "io_read_bytes": None, "io_write_bytes": None, "io_read_rate": None,
            "io_write_rate": None, "net_recv_rate": None, "net_send_rate": None}


class CollectorTests(unittest.TestCase):
    def test_parse_stat_with_spaces_and_parens(self):
        fields = ["S", "1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "111", "222",
                  "0", "0", "20", "0", "7", "0", "9999", "123456", "50"]
        line = "42 (my (weird) proc) " + " ".join(fields) + " 0 0\n"
        st = collector.parse_stat_line(line)
        self.assertEqual(st["pid"], 42)
        self.assertEqual(st["name"], "my (weird) proc")
        self.assertEqual(st["state"], "S")
        self.assertEqual(st["ppid"], 1)
        self.assertEqual(st["utime"], 111)
        self.assertEqual(st["stime"], 222)
        self.assertEqual(st["threads"], 7)
        self.assertEqual(st["starttime"], 9999)
        self.assertEqual(st["vsize"], 123456)
        self.assertEqual(st["rss_pages"], 50)

    def test_parse_stat_malformed(self):
        with self.assertRaises(ValueError):
            collector.parse_stat_line("garbage")

    def test_dynamic_sysconf(self):
        self.assertEqual(collector.PAGE_SIZE, os.sysconf("SC_PAGESIZE"))
        self.assertEqual(collector.CLK_TCK, os.sysconf("SC_CLK_TCK"))

    def test_snapshot_and_detail(self):
        c = collector.Collector(interval=0.2)
        c.start()
        try:
            time.sleep(0.5)
            s = c.get_summary()
            for key in ("cpu_percent", "cpu_cores", "mem_total_mb", "mem_used_mb", "mem_percent",
                        "load_avg", "process_count", "timestamp"):
                self.assertIn(key, s)
            procs, _ = c.get_processes()
            self.assertTrue(any(p["pid"] == os.getpid() for p in procs))
            d = c.get_process_detail(os.getpid())
            for key in ("uid", "cwd", "fd_count", "io_read_bytes", "io_write_bytes", "vms_mb"):
                self.assertIn(key, d)
            d2 = c.get_process_detail(os.getpid())
            self.assertIsNotNone(d2["io_read_rate"])
            self.assertIsNone(c.get_process_detail(2 ** 30))
        finally:
            c.stop()

    def test_subtree_summary_calculation(self):
        c = collector.Collector()
        p1 = proc(10, "parent", cpu=2.0, rss=10.0)
        p2 = proc(20, "child", cpu=3.5, rss=15.0)
        p2["ppid"] = 10
        p3 = proc(30, "grandchild", cpu=1.5, rss=5.0)
        p3["ppid"] = 20
        c._processes = [p1, p2, p3]
        c._by_pid = {p["pid"]: p for p in c._processes}
        d = c.get_process_detail(10)
        self.assertEqual([x["pid"] for x in d["children"]], [20])
        self.assertEqual(d["subtree"]["descendant_count"], 2)
        self.assertEqual(d["subtree"]["total_cpu_percent"], 7.0)
        self.assertEqual(d["subtree"]["total_rss_mb"], 30.0)
        self.assertEqual(d["subtree"]["total_private_mb"], 24.0)
        self.assertEqual(d["subtree"]["total_mem_percent"], 1.5)

    def test_unreadable_helpers_return_none(self):
        missing = 2 ** 30
        self.assertEqual(collector.read_io(missing), (None, None))
        self.assertEqual(collector.read_statm(missing), (None, None, None))
        self.assertIsNone(collector.read_fd_count(missing))
        self.assertIsNone(collector.read_cwd(missing))
        self.assertIsNone(collector.read_uid(missing))
        self.assertEqual(collector.read_cmdline(missing), "")

    def test_rss_matches_statm(self):
        c = collector.Collector()
        c.sample()
        p = c.get_process(os.getpid())
        parts = open("/proc/%d/statm" % os.getpid()).read().split()
        expected_mb = int(parts[1]) * collector.PAGE_SIZE / 1048576.0
        expected_private = (int(parts[1]) - int(parts[2])) * collector.PAGE_SIZE / 1048576.0
        self.assertAlmostEqual(p["rss_mb"], expected_mb, delta=0.05)
        self.assertAlmostEqual(p["private_mb"], expected_private, delta=0.05)
        self.assertAlmostEqual(p["rss_mb"] - p["shared_mb"], p["private_mb"], delta=0.05)
        for key in ("io_read_bytes", "io_write_bytes", "io_read_rate", "io_write_rate",
                    "net_recv_rate", "net_send_rate", "shared_mb", "private_mb"):
            self.assertIn(key, p)


class ValidationTests(unittest.TestCase):
    def test_valid_modes(self):
        v = recorder.validate_request({"target_mode": "pids", "target_value": [3, 1, 3]})
        self.assertEqual(json.loads(v["target_value"]), [1, 3])
        v = recorder.validate_request({"target_mode": "pids", "target_value": "[5]"})
        self.assertEqual(json.loads(v["target_value"]), [5])
        v = recorder.validate_request({"target_mode": "name_filter", "target_value": "nginx"})
        self.assertEqual(json.loads(v["target_value"]), {"keyword": "nginx"})
        v = recorder.validate_request({"target_mode": "name_filter",
                                       "target_value": '{"keyword": "py"}'})
        self.assertEqual(json.loads(v["target_value"]), {"keyword": "py"})
        v = recorder.validate_request({"target_mode": "top_n", "interval_sec": 5,
                                       "duration_sec": 60})
        self.assertEqual(json.loads(v["target_value"]), {"top_n": 10, "sort": "cpu"})
        self.assertEqual(v["duration_sec"], 60)

    def test_invalid_inputs(self):
        bad = [
            None,
            {"target_mode": "x"},
            {"target_mode": "pids", "target_value": []},
            {"target_mode": "pids", "target_value": list(range(1, 22))},
            {"target_mode": "pids", "target_value": [0]},
            {"target_mode": "pids", "target_value": ["a"]},
            {"target_mode": "pids", "target_value": "not json"},
            {"target_mode": "name_filter", "target_value": " "},
            {"target_mode": "top_n", "target_value": {"top_n": 0}},
            {"target_mode": "top_n", "target_value": {"top_n": "x"}},
            {"target_mode": "top_n", "target_value": {"sort": "io"}},
            {"target_mode": "top_n", "target_value": [1]},
            {"target_mode": "top_n", "interval_sec": 3},
            {"target_mode": "top_n", "interval_sec": "x"},
            {"target_mode": "top_n", "duration_sec": -1},
            {"target_mode": "top_n", "duration_sec": "x"},
            {"target_mode": "top_n", "duration_sec": 86401},
            {"target_mode": "top_n", "name": 5},
            {"target_mode": "pids", "target_value": [1], "stop_on_all_exited": "yes"},
        ]
        for body in bad:
            with self.assertRaises(recorder.RecorderError, msg=repr(body)):
                recorder.validate_request(body)


class RecorderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = os.path.join(self.tmp, "sub", "t.db")
        self.fake = FakeCollector([proc(10, "alpha", 5.0), proc(20, "beta", 1.0),
                                   proc(30, "gamma", 9.0, 50.0)])
        self.rec = recorder.Recorder(self.db, self.fake)

    def tearDown(self):
        try:
            self.rec.shutdown()
        except Exception:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def wait_done(self, task_id, timeout=8):
        end = time.time() + timeout
        while time.time() < end:
            t = self.rec.get_task(task_id)
            if t["status"] != "RECORDING":
                return t
            time.sleep(0.1)
        self.fail("task did not finish")

    def test_timed_recording_with_exited_process(self):
        t = self.rec.create_task({"target_mode": "pids", "target_value": [10, 99],
                                  "interval_sec": 1, "duration_sec": 2})
        self.assertTrue(t["name"].startswith("rec_"))
        time.sleep(0.3)
        self.fake.procs = [p for p in self.fake.procs if p["pid"] != 10]
        done = self.wait_done(t["id"])
        self.assertEqual(done["status"], "COMPLETED")
        self.assertEqual(done["sample_count"], 3)
        samples = self.rec.get_samples(t["id"])
        self.assertTrue(all(s["state"] == "EXITED" for s in samples if s["pid"] == 99))
        exited10 = [s for s in samples if s["pid"] == 10 and s["state"] == "EXITED"]
        self.assertTrue(exited10)
        self.assertEqual(exited10[0]["name"], "alpha")
        self.assertEqual(exited10[0]["cpu_percent"], 0.0)
        summary = recorder.build_summary(done, samples)
        self.assertEqual(summary["sample_count"], 3)
        by_pid = {p["pid"]: p for p in summary["processes"]}
        self.assertEqual(by_pid[10]["peak_cpu_percent"], 5.0)
        self.assertEqual(by_pid[99]["avg_cpu_percent"], 0.0)

    def test_manual_stop_and_limits(self):
        ids = [self.rec.create_task({"target_mode": "top_n", "target_value": {"top_n": 2}})["id"]
               for _ in range(3)]
        self.assertEqual(self.rec.running_count(), 3)
        with self.assertRaises(recorder.RecorderError) as ctx:
            self.rec.create_task({"target_mode": "top_n"})
        self.assertEqual(ctx.exception.status, 409)
        time.sleep(0.2)
        stopped = self.rec.stop_task(ids[0])
        self.assertEqual(stopped["status"], "STOPPED")
        self.assertIsNotNone(stopped["t1_ts"])
        self.assertEqual(self.rec.stop_task(ids[0])["status"], "STOPPED")
        samples = self.rec.get_samples(ids[0])
        self.assertEqual({s["pid"] for s in samples}, {10, 30})
        self.rec.delete_task(ids[1])  # running task: auto stop then delete
        self.assertIsNone(self.rec.get_task(ids[1]))
        self.assertEqual(self.rec.get_samples(ids[1]), [])
        with self.assertRaises(recorder.RecorderError):
            self.rec.delete_task(ids[1])
        with self.assertRaises(recorder.RecorderError):
            self.rec.stop_task(12345)
        self.assertEqual(len(self.rec.list_tasks()), 2)

    def test_name_filter_and_top_mem(self):
        self.fake.procs.append(proc(40, "worker", cmd="python3 alpha-job.py"))
        t = self.rec.create_task({"target_mode": "name_filter", "target_value": "ALPHA",
                                  "duration_sec": 1})
        self.wait_done(t["id"])
        self.assertEqual({s["pid"] for s in self.rec.get_samples(t["id"])}, {10, 40})
        t = self.rec.create_task({"target_mode": "top_n",
                                  "target_value": {"top_n": 1, "sort": "mem"}, "duration_sec": 1})
        self.wait_done(t["id"])
        self.assertEqual({s["pid"] for s in self.rec.get_samples(t["id"])}, {30})

    def test_stop_on_all_exited(self):
        t = self.rec.create_task({"target_mode": "pids", "target_value": [10],
                                  "interval_sec": 1, "duration_sec": 30,
                                  "stop_on_all_exited": True})
        self.assertTrue(t["stop_on_all_exited"])
        time.sleep(0.2)
        self.fake.procs = [p for p in self.fake.procs if p["pid"] != 10]
        done = self.wait_done(t["id"], timeout=4)
        self.assertEqual(done["status"], "COMPLETED")
        self.assertEqual(done["sample_count"], 2)
        samples = self.rec.get_samples(t["id"])
        self.assertEqual(samples[-1]["state"], "EXITED")

    def test_interrupted_on_restart(self):
        t = self.rec.create_task({"target_mode": "top_n"})
        time.sleep(0.2)
        # Simulate a crash: drop the in-memory state without finishing the task.
        task = self.rec._running.pop(t["id"])
        task.stop_event.set()
        task.thread.join()
        conn_rec = recorder.Recorder(self.db, self.fake)
        try:
            # The task thread wrote its final status; force RECORDING to emulate a crash.
            conn_rec._conn.execute("UPDATE recording_tasks SET status='RECORDING', t1_ts=NULL")
            conn_rec._conn.commit()
        finally:
            conn_rec.shutdown()
        again = recorder.Recorder(self.db, self.fake)
        try:
            row = again.get_task(t["id"])
            self.assertEqual(row["status"], "INTERRUPTED")
            self.assertIsNotNone(row["t1_ts"])
        finally:
            again.shutdown()

    def test_samples_store_private_memory(self):
        t = self.rec.create_task({"target_mode": "pids", "target_value": [10],
                                  "interval_sec": 1, "duration_sec": 2})
        done = self.wait_done(t["id"])
        samples = self.rec.get_samples(t["id"])
        self.assertTrue(samples)
        self.assertTrue(all(s["private_mb"] is not None and s["shared_mb"] is not None
                            for s in samples))
        summary = recorder.build_summary(done, samples)
        p = summary["processes"][0]
        self.assertEqual(p["avg_private_mb"], 8.0)
        self.assertEqual(p["peak_private_mb"], 8.0)


def sample_task():
    task = {"id": 7, "name": "demo <&> 测试", "target_mode": "pids", "target_value": "[1,2]",
            "interval_sec": 1, "duration_sec": 2, "t0_ts": 1700000000.0, "t1_ts": 1700000002.0,
            "status": "COMPLETED", "sample_count": 2, "created_at": "x"}
    samples = [
        {"ts": 1700000000.0, "pid": 1, "name": "a</script>", "state": "S", "cpu_percent": 1.5,
         "rss_mb": 10.0, "shared_mb": 4.0, "private_mb": 6.0, "mem_percent": 0.1,
         "threads": 1, "io_read_bytes": None,
         "io_write_bytes": None},
        {"ts": 1700000001.0, "pid": 1, "name": "a</script>", "state": "R", "cpu_percent": 3.0,
         "rss_mb": 12.0, "shared_mb": 4.5, "private_mb": 7.5, "mem_percent": 0.1,
         "threads": 1, "io_read_bytes": 5,
         "io_write_bytes": 6},
        {"ts": 1700000001.0, "pid": 2, "name": "", "state": "EXITED", "cpu_percent": 0.0,
         "rss_mb": 0.0, "shared_mb": 0.0, "private_mb": 0.0, "mem_percent": 0.0,
         "threads": 0, "io_read_bytes": None,
         "io_write_bytes": None},
    ]
    return task, samples


class ExporterTests(unittest.TestCase):
    def test_csv(self):
        task, samples = sample_task()
        data = exporter.export_csv(task, samples)
        self.assertEqual(data[:3], b"\xef\xbb\xbf")
        rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
        self.assertEqual(rows[0], exporter.CSV_COLUMNS)
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[2][1], "1.0")
        self.assertEqual(rows[1][9], "")

    def test_xls(self):
        task, samples = sample_task()
        root = ET.fromstring(exporter.export_xls(task, samples))
        ns = "{urn:schemas-microsoft-com:office:spreadsheet}"
        names = [ws.get(ns + "Name") for ws in root.findall(ns + "Worksheet")]
        self.assertEqual(names, ["Summary", "Samples"])
        rows = root.findall(ns + "Worksheet")[1].find(ns + "Table").findall(ns + "Row")
        self.assertEqual(len(rows), 4)

    def test_html(self):
        task, samples = sample_task()
        html = exporter.export_html(task, samples).decode("utf-8")
        self.assertNotIn("http://", html)
        self.assertNotIn("https://", html)
        self.assertNotIn("a</script>", html)
        self.assertIn("PLChart", html)
        self.assertIn("demo &lt;&amp;&gt;", html)
        self.assertIn('id="private"', html)
        self.assertIn('id="ioRead"', html)
        self.assertIn('id="ioWrite"', html)
        self.assertIn("磁盘读 I/O (KB)", html)
        self.assertIn("磁盘写 I/O (KB)", html)
        self.assertNotIn("磁盘读 I/O (MB)", html)
        self.assertIn("点击图表下方图例中的进程名", html)
        self.assertIn("onPick", html)
        self.assertIn("data:image/png;base64,", html)
        # Regression: fmtSt and fmtTs must both be complete function declarations,
        # otherwise the report script fails to parse and nothing renders.
        self.assertRegex(html, r"function fmtSt\(s\)\{return ST\[s\]\|\|s\|\|\"-\";\}")
        self.assertRegex(html, r"function fmtTs\(ts\)\{if\(ts==null\)return \"-\";.*\}")
        self.assertNotIn(';}if(ts==null)', html)
        start = html.index('type="application/json">') + len('type="application/json">')
        end = html.index("</script>", start)
        data = json.loads(html[start:end])
        self.assertEqual(len(data["samples"]), 3)

    def test_export_dispatch(self):
        task, samples = sample_task()
        body, ctype, name = exporter.export(task, samples, "csv")
        self.assertTrue(name.startswith("proclite_7_") and name.endswith(".csv"))
        # Non-ASCII task names must still yield an ASCII-only download filename.
        self.assertTrue(all(ord(c) < 128 for c in name))
        with self.assertRaises(KeyError):
            exporter.export(task, samples, "pdf")


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.app = server.App(os.path.join(cls.tmp, "s.db"))
        cls.httpd = server.ProcLiteServer(("127.0.0.1", 0), cls.app)
        cls.base = "http://127.0.0.1:%d" % cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.app.close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def req(self, method, path, body=None, raw=None):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        r = urllib.request.Request(self.base + path, data=data, method=method)
        if data is not None:
            r.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(r, timeout=10) as resp:
                return resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()

    def jreq(self, method, path, body=None, raw=None):
        status, headers, data = self.req(method, path, body, raw)
        return status, json.loads(data.decode("utf-8"))

    def test_static_and_traversal(self):
        status, headers, body = self.req("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"ProcLite", body)
        for name in ("/app.js", "/style.css", "/chart.js"):
            self.assertEqual(self.req("GET", name)[0], 200)
        for name in ("/favicon.png", "/favicon.ico"):
            status, headers, body = self.req("GET", name)
            self.assertEqual(status, 200)
            self.assertTrue(body)
        self.assertIn(b"favicon.png", self.req("GET", "/")[2])
        self.assertIn(self.req("GET", "/..%2fserver.py")[0], (403, 404))
        self.assertIn(self.req("GET", "/%2e%2e/%2e%2e/etc/passwd")[0], (403, 404))
        self.assertEqual(self.req("GET", "/missing.txt")[0], 404)
        self.assertEqual(self.jreq("POST", "/index.html", {})[0], 405)

    def test_system_and_processes(self):
        status, s = self.jreq("GET", "/api/system/summary")
        self.assertEqual(status, 200)
        self.assertIn("load_avg", s)
        self.assertEqual(s["version"], server.__version__)
        self.assertRegex(s["python_version"], r"^\d+\.\d+")
        status, data = self.jreq("GET", "/api/processes?sort=pid&order=asc")
        self.assertEqual(status, 200)
        pids = [p["pid"] for p in data["processes"]]
        self.assertEqual(pids, sorted(pids))
        self.assertEqual(set(data["processes"][0]), set(server.LIST_FIELDS))
        status, data = self.jreq("GET", "/api/processes?q=%d" % os.getpid())
        self.assertTrue(any(p["pid"] == os.getpid() for p in data["processes"]))
        self.assertEqual(self.jreq("GET", "/api/processes?sort=bad")[0], 400)
        self.assertEqual(self.jreq("GET", "/api/processes?order=bad")[0], 400)
        status, d = self.jreq("GET", "/api/processes/%d" % os.getpid())
        self.assertEqual(status, 200)
        self.assertIn("fd_count", d)
        self.assertIsInstance(d["children"], list)
        self.assertIn("descendant_count", d["subtree"])
        self.assertIn("total_private_mb", d["subtree"])
        self.assertIn("total_mem_percent", d["subtree"])
        status, data = self.jreq("GET", "/api/processes?ppid=%d" % os.getppid())
        self.assertEqual(status, 200)
        self.assertTrue(any(p["pid"] == os.getpid() for p in data["processes"]))
        self.assertEqual(self.jreq("GET", "/api/processes?ppid=abc")[0], 400)
        status, data = self.jreq("GET", "/api/processes?sort=none&order=none")
        self.assertEqual(status, 200)
        status, err = self.jreq("GET", "/api/processes/999999999")
        self.assertEqual(status, 404)
        self.assertIn("error", err)
        self.assertEqual(self.jreq("GET", "/api/nope")[0], 404)
        self.assertEqual(self.jreq("DELETE", "/api/system/summary")[0], 405)

    def test_recording_flow(self):
        self.assertEqual(self.jreq("POST", "/api/recordings", raw=b"{bad")[0], 400)
        self.assertEqual(self.jreq("POST", "/api/recordings", {"target_mode": "zzz"})[0], 400)
        status, task = self.jreq("POST", "/api/recordings", {
            "target_mode": "pids", "target_value": [os.getpid()], "interval_sec": 1,
            "duration_sec": 2, "name": "flow"})
        self.assertEqual(status, 201)
        tid = task["id"]
        self.assertEqual(self.jreq("GET", "/api/recordings/%d/export?format=csv" % tid)[0], 409)
        time.sleep(3.2)
        status, detail = self.jreq("GET", "/api/recordings/%d" % tid)
        self.assertEqual(detail["task"]["status"], "COMPLETED")
        self.assertGreaterEqual(detail["task"]["sample_count"], 2)
        self.assertEqual(len(detail["samples"]), detail["task"]["sample_count"])
        for fmt in ("csv", "xls", "html"):
            status, headers, body = self.req("GET", "/api/recordings/%d/export?format=%s" % (tid, fmt))
            self.assertEqual(status, 200)
            self.assertIn("attachment", headers["Content-Disposition"])
            self.assertTrue(body)
        self.assertEqual(self.jreq("GET", "/api/recordings/%d/export?format=pdf" % tid)[0], 400)
        status, manual = self.jreq("POST", "/api/recordings", {"target_mode": "top_n"})
        time.sleep(0.3)
        status, stopped = self.jreq("POST", "/api/recordings/%d/stop" % manual["id"])
        self.assertEqual(stopped["status"], "STOPPED")
        status, lst = self.jreq("GET", "/api/recordings")
        self.assertEqual(lst[0]["id"], manual["id"])
        self.assertEqual(self.jreq("DELETE", "/api/recordings/%d" % tid)[0], 200)
        self.assertEqual(self.jreq("GET", "/api/recordings/%d" % tid)[0], 404)
        self.assertEqual(self.jreq("GET", "/api/recordings/%d/export?format=csv" % tid)[0], 404)
        self.assertEqual(self.jreq("DELETE", "/api/recordings/%d" % tid)[0], 404)
        self.assertEqual(self.jreq("POST", "/api/recordings/999/stop")[0], 404)

    def test_filter_processes_helper(self):
        procs = [proc(5, "b", 2.0), proc(3, "a", 2.0), proc(9, "c", 1.0)]
        procs[1]["ppid"] = 5
        out = server.filter_processes(procs, sort="cpu", order="desc")
        self.assertEqual([p["pid"] for p in out], [3, 5, 9])
        out = server.filter_processes(procs, q="c")
        self.assertEqual([p["pid"] for p in out], [9])
        out = server.filter_processes(procs, ppid="5")
        self.assertEqual([p["pid"] for p in out], [3])
        out = server.filter_processes(procs, sort="none", order="none")
        self.assertEqual([p["pid"] for p in out], [5, 3, 9])
        procs[0]["private_mb"] = 30.0
        procs[1]["private_mb"] = 10.0
        procs[2]["private_mb"] = 20.0
        out = server.filter_processes(procs, sort="private", order="desc")
        self.assertEqual([p["pid"] for p in out], [5, 9, 3])
        out = server.filter_processes(procs, sort="private", order="asc")
        self.assertEqual([p["pid"] for p in out], [3, 9, 5])


if __name__ == "__main__":
    unittest.main()
