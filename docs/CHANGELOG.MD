# Changelog

All notable changes follow [Semantic Versioning](https://semver.org/).

## [0.5.3] - 2026-12-15

### Added
- Topbar brand block now shows the ProcLite version and Python runtime version (`/api/system/summary` adds `version` and `python_version`).
- Added an offline local browser favicon (`static/favicon.png` and `static/favicon.ico`), also embedded as a data URI in exported offline HTML reports.
- Recording playback and offline HTML report now render separate line charts for disk read I/O and disk write I/O (cumulative delta in KB relative to the first sample, one series per PID).
- Recording samples now store `shared_mb` / `private_mb` (SQLite migration adds the columns automatically); playback and offline HTML report add a separate private-memory chart, and summary/cards/stats include private-memory and read/write I/O totals.

### Changed
- Removed the network I/O column, detail field and explanatory text from the web UI, and removed the extra memory-caliber note line from the process list/detail panel. The API keeps `net_recv_rate`/`net_send_rate` as `null` placeholders because `/proc` has no per-process network byte counters.
- The "私有内存 (MB)" column is now sortable (desc/asc/none) like CPU and RSS via `GET /api/processes?sort=private`.
- Tree view and process detail subtree summary now also aggregate private memory (`total_private_mb` / `树` row sub-text) and memory percent (`total_mem_percent` / `树` row sub-text), matching CPU and RSS.
- Process detail panel now keeps and renders a "私有内存 (MB) 最近 60 点" sparkline alongside CPU and physical memory.
- Offline HTML report and web playback legends are now clickable: clicking a process isolates it and hides other processes' lines across all charts; clicking the active legend again restores all processes.
- All user-facing process disk I/O values now use KB units globally: list rates in `KB/s`, detail cumulative/rates in `KB`/`KB/s`, playback cards and charts in `KB`, offline report cards/charts/stats/detail in `KB`. API/DB/CSV/XLS raw byte fields remain unchanged.

### Fixed
- Process name column no longer clips long names: widened the column, added full-name tooltip and allowed wrapping.
- Kylin V10 desktop memory mismatch: Kylin/UKUI system monitor displays private resident memory (`resident - share`), not full RSS. Added `shared_mb` / `private_mb` (`rss_mb - shared_mb`) to the collector/API/detail panel and a "私有内存 (MB)" column matching Kylin's task manager, while keeping `rss_mb` aligned with `top` RES.
- Recording list no longer leaves a large blank area on the right: flexible columns share remaining width and the operations column has a fixed width.

## [0.5.2] - 2026-12-15

### Fixed
- Read per-process VMS/RSS from `/proc/{pid}/statm` instead of `/proc/{pid}/stat`, so memory values match `top`'s `VIRT`/`RES` columns.
- Offline HTML report: restore the missing `fmtTs` function declaration that broke the report script and left charts/tables empty.
- Sanitize exported download filenames to ASCII so non-ASCII task names no longer fail the `Content-Disposition` header.
- Fix process/recording table column widths (`table-layout: fixed` + `<colgroup>`) so the layout no longer jitters horizontally while data refreshes.

### Added
- Per-process disk I/O columns in the process list (`io_read_bytes`, `io_write_bytes`, `io_read_rate`, `io_write_rate` from `/proc/{pid}/io`).
- Network I/O column (shows `N/A`; Linux `/proc` does not provide per-process network byte counters).

## [0.5.1] - 2026-12-13

### Changed
- Move `start.sh` and `install.sh` into `scripts/` and `CHANGELOG.MD` and `PRD.MD` into `docs/`, while keeping release bundles and `/opt/proclite` installations flattened at root.
- Standardize all Markdown filenames to uppercase `.MD` and point `GEMINI.MD` to `AGENTS.MD`.

## [0.5.0] - 2026-12-11

### Added
- `install.sh` to install ProcLite to `/opt/proclite`, register `proclite.service` with `systemd`, and enable auto-start on boot (`install` / `uninstall` / `status`).

## [0.4.3] - 2026-12-11

### Changed
- Format CPU and memory percentage column/chart labels with parentheses (`CPU (%)`, `内存占比 (%)`) across the web UI and offline HTML report.
- Support three-state column sorting (`desc` / `asc` / unsorted `none`) in `/api/processes` and the process table UI.

## [0.4.2] - 2026-12-11

### Changed
- Display human-readable Chinese labels for Linux process states (e.g. `休眠 (S)`, `运行中 (R)`) and physical memory (`物理内存 (MB)`) in the web UI and offline HTML report.

## [0.4.1] - 2026-12-11

### Changed
- Exclude `*.md` documentation files from release archive bundles in `.github/workflows/release.yml`.

## [0.4.0] - 2026-12-11

### Added
- `stop_on_all_exited` option for `pids` and `name_filter` recordings (UI checkbox + API + SQLite migration).

## [0.3.0] - 2026-12-11

### Added
- Subtree resource aggregation (`subtree`: `descendant_count`, `total_cpu_percent`, `total_rss_mb`) in `GET /api/processes/{pid}` and detail panel.
- Subtree CPU% and RSS totals plus descendant count badge in tree view rows.

## [0.2.0] - 2026-12-11

### Added
- Process tree indentation view and PPID filter in the process table toolbar.
- `children` list in `GET /api/processes/{pid}` and clickable child process list in the detail panel.
- Optional `ppid` query filter on `GET /api/processes`.

### Changed
- Move Python backend modules (`collector.py`, `recorder.py`, `exporter.py`, `server.py`) into the `proclite/` package.

## [0.1.1] - 2026-12-11

### Changed
- Change default listening port from `8080` to `19090` in `server.py` and `start.sh`.

## [0.1.0] - 2026-12-11

### Added
- `/proc` collector with background snapshot thread, dynamic `SC_PAGESIZE` / `SC_CLK_TCK`.
- Recording tasks (pids / name_filter / top_n), SQLite WAL persistence, interrupted-task recovery.
- CSV, SpreadsheetML `.xls` and self-contained HTML report exporters.
- HTTP API (9 endpoints) and offline web UI with native canvas charts.
- `start.sh` start/stop/restart/status with preflight checks.
- stdlib `unittest` test suite.
