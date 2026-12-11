# Changelog

All notable changes follow [Semantic Versioning](https://semver.org/).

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
