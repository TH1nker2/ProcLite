# ProcLite

Lightweight, offline, read-only web process monitor and recorder for Linux
(amd64 / arm64). Backend uses only the Python 3.8+ standard library; frontend is
plain HTML/CSS/JS with hand-written canvas charts. No external network access.

Version: `0.5.0` (SemVer, see [CHANGELOG.MD](CHANGELOG.MD)).

## Quick start

```bash
chmod +x start.sh
./start.sh            # start (default HOST=0.0.0.0 PORT=19090)
PORT=9090 ./start.sh start
./start.sh status
./start.sh stop
./start.sh restart
```

Open the printed URL (e.g. `http://192.168.1.10:19090`) in a browser on the LAN.

## Install as systemd service (auto-start on boot)

```bash
chmod +x install.sh
sudo ./install.sh            # install to /opt/proclite, register & start proclite.service
sudo ./install.sh status     # check systemd status
sudo ./install.sh uninstall  # stop, disable, and remove unit file
```

Optional env overrides: `INSTALL_DIR=/opt/proclite`, `SERVICE_NAME=proclite`,
`SERVICE_USER=root`, `HOST=0.0.0.0`, `PORT=19090`, `PYTHON=/path/to/python3`.

## Python runtime selection

`start.sh` picks the interpreter in this order:

1. `PYTHON=/path/to/python3` environment variable;
2. bundled runtime `runtime/$(uname -m)/bin/python3` (e.g. `runtime/x86_64/`,
   `runtime/aarch64/`) — reserved for the offline multi-arch package;
3. `python3` on `PATH`.

All other files (`*.py`, `static/`, `start.sh`) are architecture independent.

## Layout

| Path | Purpose |
| --- | --- |
| `proclite/server.py` | HTTP server (ThreadingHTTPServer), API routing, static hosting |
| `proclite/collector.py` | `/proc` sampler (background thread, 1s snapshot) |
| `proclite/recorder.py` | Recording tasks and SQLite persistence (`data/proclite.db`) |
| `proclite/exporter.py` | CSV (UTF-8 BOM), SpreadsheetML `.xls`, offline HTML report |
| `static/` | Web UI (`index.html`, `style.css`, `app.js`, `chart.js`) |
| `tests/` | stdlib `unittest` suite |
| `data/`, `logs/` | Created at runtime |

## API

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/api/system/summary` | cpu_percent, cpu_cores, mem_*, load_avg, process_count, timestamp |
| GET | `/api/processes` | `q`, `ppid`, `sort`=cpu/rss/mem/pid/none, `order`=desc/asc/none |
| GET | `/api/processes/{pid}` | detail incl. uid, cwd, fd_count, io, children, subtree (null if unreadable) |
| POST | `/api/recordings` | body: name, target_mode, target_value, interval_sec, duration_sec, stop_on_all_exited |
| GET | `/api/recordings` | newest first |
| GET | `/api/recordings/{id}` | task, summary, samples |
| POST | `/api/recordings/{id}/stop` | manual stop |
| DELETE | `/api/recordings/{id}` | running tasks are stopped first |
| GET | `/api/recordings/{id}/export?format=csv\|xls\|html` | attachment download |

`target_value` formats: `pids` → `[1024, 2048]` (1–20 PIDs); `name_filter` →
`{"keyword": "nginx"}` or `"nginx"` (tracks up to 20 matching PIDs);
`top_n` → `{"top_n": 10, "sort": "cpu"|"mem"}`. Errors: `{"error": "..."}`.

## Tests

```bash
python3 -m unittest discover -s tests -v
```
