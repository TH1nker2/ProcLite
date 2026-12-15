# ProcLite

Lightweight, offline, read-only web process monitor and recorder for Linux
(amd64 / arm64). Backend uses only the Python 3.8+ standard library; frontend is
plain HTML/CSS/JS with hand-written canvas charts. No external network access.

Version: `0.5.3` (SemVer, see [docs/CHANGELOG.MD](docs/CHANGELOG.MD)).

## Quick start

From the repository root (in release archives and `/opt/proclite`, `start.sh` and `install.sh` are placed at the root):

```bash
chmod +x scripts/start.sh
./scripts/start.sh            # start (default HOST=0.0.0.0 PORT=19090)
PORT=9090 ./scripts/start.sh start
./scripts/start.sh status
./scripts/start.sh stop
./scripts/start.sh restart
```

Open the printed URL (e.g. `http://192.168.1.10:19090`) in a browser on the LAN.
The top-left brand block shows the current ProcLite version and Python version
(also available in `/api/system/summary` as `version` and `python_version`).
The UI and exported offline HTML reports use a local, self-contained favicon
(`static/favicon.png` / `static/favicon.ico`; the report embeds it as a data URI).

## Install as systemd service (auto-start on boot)

```bash
chmod +x scripts/install.sh
sudo ./scripts/install.sh            # install to /opt/proclite, register & start proclite.service
sudo ./scripts/install.sh status     # check systemd status
sudo ./scripts/install.sh uninstall  # stop, disable, and remove unit file
```

Optional env overrides: `INSTALL_DIR=/opt/proclite`, `SERVICE_NAME=proclite`,
`SERVICE_USER=root`, `HOST=0.0.0.0`, `PORT=19090`, `PYTHON=/path/to/python3`.

## Python runtime selection

`scripts/start.sh` (or `start.sh` in release bundles) picks the interpreter in this order:

1. `PYTHON=/path/to/python3` environment variable;
2. bundled runtime `runtime/$(uname -m)/bin/python3` (e.g. `runtime/x86_64/`,
   `runtime/aarch64/`) — reserved for the offline multi-arch package;
3. `python3` on `PATH`.

All other files (`*.py`, `static/`, `scripts/*.sh`) are architecture independent.

## Layout

| Path | Purpose |
| --- | --- |
| `proclite/server.py` | HTTP server (ThreadingHTTPServer), API routing, static hosting |
| `proclite/collector.py` | `/proc` sampler (background thread, 1s snapshot) |
| `proclite/recorder.py` | Recording tasks and SQLite persistence (`data/proclite.db`) |
| `proclite/exporter.py` | CSV (UTF-8 BOM), SpreadsheetML `.xls`, offline HTML report |
| `static/` | Web UI (`index.html`, `style.css`, `app.js`, `chart.js`) |
| `scripts/` | Management and installer scripts (`start.sh`, `install.sh`) |
| `docs/` | Project documentation (`PRD.MD`, `CHANGELOG.MD`) |
| `tests/` | stdlib `unittest` suite |
| `data/`, `logs/` | Created at runtime |

## API

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/api/system/summary` | cpu_percent, cpu_cores, mem_*, load_avg, process_count, timestamp |
| GET | `/api/processes` | `q`, `ppid`, `sort`=cpu/rss/private/mem/pid/none, `order`=desc/asc/none; includes disk I/O fields |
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

Process rows also expose per-process disk I/O from `/proc/{pid}/io`:
`io_read_bytes`, `io_write_bytes` (cumulative bytes) and `io_read_rate`,
`io_write_rate` (bytes/s). Linux `/proc` does not expose per-process network
byte counters (`/proc/{pid}/net/dev` is only a per-network-namespace summary),
so under the zero-dependency `/proc`-only constraint `net_recv_rate` and
`net_send_rate` are always `null`; the web UI does not display a network I/O
column (accurate per-process traffic would require eBPF/`ss` or third-party
tooling, which the project excludes). RSS (`rss_mb`) is read from `/proc/{pid}/statm` resident pages, matching
`top`'s `RES` column. `shared_mb` and `private_mb` (`rss_mb - shared_mb`) are
also returned; `private_mb` matches the memory column of Kylin/UKUI system
monitor (`glibtop` `resident - share`).

`GET /api/processes/{pid}` returns `subtree` totals for the process and all
descendants: `descendant_count`, `total_cpu_percent`, `total_rss_mb`,
`total_private_mb` and `total_mem_percent`; tree view rows show the same
aggregates as `树 ...` sub-text.

The process detail panel keeps the latest 60 in-memory samples and draws three
native canvas sparklines: CPU (%), physical memory RSS (MB) and private memory
(MB).

Recording samples store both RSS (`rss_mb`) and private memory (`private_mb`,
`shared_mb`), as well as cumulative disk read/write bytes. The web playback
panel and the exported offline HTML report render separate line charts for
CPU, RSS memory, private memory, disk read I/O and disk write I/O (one line per
PID; I/O curves show the cumulative delta in KB relative to the first sample of
the recording). Older recordings created before `private_mb` existed show `N/A` / empty
private-memory charts. Clicking a process name in any chart legend isolates
that process (hides the other processes' lines); clicking the active legend
again restores all processes. This works in both the offline HTML report and
the web playback panel.

All user-facing disk I/O values are displayed in KB: process list rates
(`KB/s`), detail cumulative/rates (`KB`, `KB/s`), playback summary cards and
charts, and offline report cards/charts/tables. API, SQLite, CSV and XLS field
values remain raw bytes (`io_read_bytes`, `io_write_bytes`, `*_rate` in
bytes/s) to keep the machine-readable contract unchanged.

## Tests

```bash
python3 -m unittest discover -s tests -v
```
