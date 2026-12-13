# PRD：Linux ARM64 内网轻量级进程监控与录制工具（ProcLite）

> **致 AI 编程助手（Execution Directive）**：本文档为可直接执行的工程规格说明书。请配合根目录的 `AGENTS.MD` 规范，严格遵守「零外部依赖」「纯内网零外联」「Linux ARM64 兼容」「极简免登录」四项硬性红线，优先保障代码简洁、稳定、可一键运行，不要自行扩展未提及的功能。

---

## 1. 项目概述

* **产品定位**：运行于 Linux ARM64（aarch64）内网环境的轻量级网页版任务管理器，用于实时查看系统与进程资源占用，支持对指定时间段（`t0` 至 `t1`）的进程运行数据进行采样录制，并导出为离线可查看的表格与可视化报告。
* **目标用户**：内网开发、测试、运维人员。
* **核心原则**：开箱即用、只读监控、单机自包含、完全离线。

---

## 2. 硬性技术与安全约束（红线）

在设计与编写代码时，**必须**无条件满足以下约束：

1. **零外网交互（严格离线）**：
   * 后端禁止发起任何公网 HTTP/HTTPS/DNS 请求、遥测上报或版本检查。
   * 前端禁止引用任何外部 CDN 资源（包括但不限于 Google Fonts、unpkg、jsDelivr、外部图标库、在线图表库）。所有 CSS、JS、SVG 图标与图表渲染代码必须全部本地托管。
2. **零外部依赖（Zero External Dependencies）**：
   * **后端**：仅使用 **Python 3（3.8 及以上）标准库**（`http.server`、`sqlite3`、`csv`、`json`、`os`、`time`、`threading`、`urllib` 等），**禁止**任何 `pip install` 第三方包（禁止 Flask/FastAPI/psutil/openpyxl 等）。
   * **前端**：仅使用原生 HTML5 + CSS3 + ES6 JavaScript，图表使用原生 `<canvas>` 或 `<svg>` 手写实现，**禁止** Node.js、npm、Webpack/Vite 构建流程。
   * **数据采集**：直接读取 Linux `/proc` 伪文件系统，不依赖 `top`、`htop`、`iostat` 等可能存在发行版差异的外部命令行工具。
3. **Linux ARM64 架构适配**：
   * **严禁硬编码内存页大小为 4096 字节**：ARM64 Linux 常见 4KB、16KB 或 64KB 页大小，计算 RSS 内存时必须动态调用 `os.sysconf("SC_PAGESIZE")`。
   * 计算 CPU 时间片必须动态调用 `os.sysconf("SC_CLK_TCK")`。
4. **免登录与只读安全边界**：
   * 无用户系统、无登录页、无权限控制，启动后局域网内访问对应 IP 和端口即可直接使用。
   * 仅做只读查询与录制，**严禁**提供 Kill 进程、修改优先级、执行 Shell 命令等写操作接口。
5. **一键启动**：
   * `scripts/` 目录提供 `start.sh` 脚本（发布打包与安装时置于根目录），无需手动配置环境即可一键启停与查看状态。

---

## 3. 功能需求（MVP 范围）

### 3.1 模块一：系统概览与实时进程列表

* **顶部系统状态栏**（基于 `/proc/stat`、`/proc/meminfo`、`/proc/loadavg`）：
  * CPU 总使用率（%）、逻辑核心数。
  * 物理内存已用 / 总量（MB 或 GB）及使用率（%）。
  * 系统负载（Load Average 1m / 5m / 15m）与当前总进程数。
* **进程列表表格**：
  * 展示字段：`PID`、`PPID`、`进程名 (Name)`、`状态 (State)`、`CPU%`、`物理内存 RSS (MB)`、`内存占比 (MEM%)`、`线程数`、`启动命令 (Cmdline)`。
  * **搜索与过滤**：支持按 PID、进程名或命令行关键字进行实时过滤（前端即时过滤或后端传参过滤）。
  * **排序**：支持点击表头按 `CPU%`（默认降序）、`RSS`、`MEM%`、`PID` 升序/降序切换。
  * **自动刷新**：支持刷新频率切换（`1s` / `2s` / `5s` / `暂停`），默认 `2s`，同时提供「立即刷新」按钮。
  * **快捷勾选**：每行提供复选框或「加入录制」按钮，方便将目标进程一键带入录制配置。

### 3.2 模块二：单进程实时详情

点击任意进程行，在右侧抽屉或下方详情面板展示：

* **基础信息**：PID、PPID、进程名、完整命令行、运行状态、所属 UID、工作目录（`/proc/{pid}/cwd`，无权限时显示 `N/A`）。
* **资源指标**：
  * 实时 CPU%（明确采用单核满载为 100% 的 `top` 口径，并在界面小字注明）。
  * RSS 物理内存、VMS 虚拟内存、内存占比。
  * 线程数（`/proc/{pid}/status` 中 `Threads`）。
  * 打开文件描述符数（`/proc/{pid}/fd` 数量，无权限时显示 `N/A`）。
  * 磁盘 I/O 累计读写字节与实时速率（`/proc/{pid}/io`，无权限时显示 `N/A`）。
* **实时迷你趋势图**：使用原生 Canvas 绘制该进程最近 60 个采样点的 `CPU%` 与 `RSS (MB)` 折线图（仅驻留前端内存，关闭面板即释放）。

### 3.3 模块三：时间段录制（`t0` 至 `t1`）

支持将指定进程在 `t0` 到 `t1` 时间段内的指标持续采样并持久化到本地 SQLite 数据库：

* **创建录制任务**：
  * **任务名称**：选填，默认自动生成（如 `rec_20261211_143000`）。
  * **录制范围**（二选一）：
    1. 指定进程：支持输入或从列表勾选 1 至 20 个 PID，或按进程名关键字匹配。
    2. 全量 Top N：每次采样记录当前 CPU 或内存排名前 N（默认 Top 10）的进程。
  * **采样间隔**：可选 `1s`（默认）、`2s`、`5s`、`10s`。
  * **停止方式**：
    1. 手动停止：点击「开始录制」记录 `t0`，随时点击「停止录制」记录 `t1`。
    2. 定时停止：设定持续时长（如 `60s`、`300s`、`1800s` 或自定义秒数），到达 `t1` 自动结束。
* **录制运行与管理**：
  * 顶部或独立标签页展示「录制任务列表」：任务名称、录制范围、开始时间 `t0`、结束时间 `t1`、采样间隔、已采集点数、状态（`RECORDING` / `COMPLETED` / `STOPPED` / `INTERRUPTED`）。
  * 支持对运行中任务执行「立即停止」，对历史任务执行「查看趋势回放」「导出文件」「删除记录」。
* **稳定性与边界保护**：
  * 目标进程在录制中途退出时，不得中断任务或崩溃；该时间点记录状态为 `EXITED` 且指标置 `0`。
  * 限制同时运行中的录制任务数上限为 `3` 个；单次任务最大采样轮次默认上限 `86400` 次（防止磁盘写满）。
  * 服务异常重启时，启动阶段自动将数据库中残留的 `RECORDING` 状态任务标记为 `INTERRUPTED`。

### 3.4 模块四：录制结果导出（多格式离线文件）

对任意已停止或已完成的录制任务（包含 `t0` 至 `t1` 全部采样数据），提供一键下载导出：

1. **CSV 表格（`.csv`）**：
   * 使用 **UTF-8 with BOM**（`utf-8-sig`）编码，确保内网 Windows 机器用 Excel 双击打开不出现中文乱码。
   * 列包含：`timestamp`（ISO8601 本地时间）、`elapsed_sec`（相对 `t0` 秒数）、`pid`、`name`、`state`、`cpu_percent`、`rss_mb`、`mem_percent`、`threads`、`io_read_bytes`、`io_write_bytes`。
2. **Excel 兼容表格（`.xls`）**：
   * 使用 Python 标准库生成标准 **SpreadsheetML（Excel 2003 XML 格式）**，扩展名 `.xls`，零第三方依赖，可被 Excel / WPS / LibreOffice 直接打开。
   * 包含两个工作表（Worksheet）：
     * `Summary`：任务元信息（`t0`、`t1`、采样间隔、总点数）及按 PID 聚合的统计表（平均 CPU%、峰值 CPU%、平均 RSS、峰值 RSS）。
     * `Samples`：完整的时序采样明细。
3. **自包含离线可视化报告（`.html`）**：
   * 导出单个完整 HTML 文件（零外部资源引用，内联 CSS/JS 与采样 JSON 数据）。
   * 双击在任意浏览器打开即可离线查看：
     * 顶部汇总卡片（时间范围 `t0` 至 `t1`、持续时长、目标进程峰值汇总）。
     * 原生 Canvas/SVG 绘制的 **CPU% 随时间变化折线图** 与 **内存 RSS (MB) 随时间变化折线图**（支持鼠标悬停显示具体时间点数值，多进程用不同颜色图例区分）。
     * 底部可折叠的明细数据表。

---

## 4. 明确不做的范围（Out of Scope）

为保持极简与安全，以下功能**明确排除**：

* 用户注册、登录、Session/JWT 鉴权与权限分级。
* 终止进程（Kill）、重启服务、修改 Nice 值、Web 终端等任何写操作。
* 多节点集群监控、告警规则引擎、邮件/钉钉/Webhook 推送。
* Docker 镜像构建脚本或第三方反向代理配置。

---

## 5. 数据存储设计（SQLite）

本地数据统一存储在项目目录 `./data/proclite.db`，启用 WAL 模式（`PRAGMA journal_mode=WAL;`）以提升并发读写性能。

```sql
-- 录制任务表
CREATE TABLE IF NOT EXISTS recording_tasks (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL,
    target_mode     TEXT NOT NULL,        -- 'pids' | 'name_filter' | 'top_n'
    target_value    TEXT NOT NULL,        -- JSON字符串，如 "[1024,2048]" 或 "{"top_n":10,"sort":"cpu"}"
    interval_sec    INTEGER NOT NULL DEFAULT 1,
    duration_sec    INTEGER,              -- NULL 表示手动停止
    t0_ts           REAL NOT NULL,        -- Unix 时间戳（秒）
    t1_ts           REAL,                 -- 结束时间戳
    status          TEXT NOT NULL,        -- 'RECORDING' | 'COMPLETED' | 'STOPPED' | 'INTERRUPTED'
    sample_count    INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL
);

-- 采样明细表
CREATE TABLE IF NOT EXISTS recording_samples (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id         INTEGER NOT NULL,
    ts              REAL NOT NULL,        -- 采样 Unix 时间戳
    pid             INTEGER NOT NULL,
    name            TEXT NOT NULL,
    state           TEXT NOT NULL,
    cpu_percent     REAL NOT NULL,
    rss_mb          REAL NOT NULL,
    mem_percent     REAL NOT NULL,
    threads         INTEGER NOT NULL DEFAULT 0,
    io_read_bytes   INTEGER,              -- 无权限时为 NULL
    io_write_bytes  INTEGER,              -- 无权限时为 NULL
    FOREIGN KEY (task_id) REFERENCES recording_tasks(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_samples_task_ts ON recording_samples(task_id, ts);
```

---

## 6. 后端 HTTP API 契约

统一返回 `Content-Type: application/json; charset=utf-8`，错误结构统一为 `{"error": "具体错误说明"}`。

| 方法 | 路径 | 说明 | 核心参数 / 响应 |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/system/summary` | 获取整机资源概览 | 返回 `cpu_percent`, `cpu_cores`, `mem_total_mb`, `mem_used_mb`, `mem_percent`, `load_avg`, `process_count`, `timestamp` |
| `GET` | `/api/processes` | 获取当前进程列表 | 查询参数：`q`（关键字）、`sort`（`cpu`/`rss`/`mem`/`pid`）、`order`（`desc`/`asc`） |
| `GET` | `/api/processes/{pid}` | 获取单个进程详细信息 | 返回进程明细及 I/O、fd 数量、cwd（无权限字段返回 `null`） |
| `POST` | `/api/recordings` | 开始新录制任务（记录 `t0`） | Body：`name`, `target_mode`, `target_value`, `interval_sec`, `duration_sec`；返回新建任务对象 |
| `GET` | `/api/recordings` | 获取所有录制任务列表 | 按创建时间倒序返回任务数组 |
| `GET` | `/api/recordings/{id}` | 获取单个任务元信息与采样数据 | 用于前端回放渲染，包含 `task`、`summary`、`samples` |
| `POST` | `/api/recordings/{id}/stop` | 手动停止录制（记录 `t1`） | 返回更新后的任务对象 |
| `DELETE` | `/api/recordings/{id}` | 删除录制任务及明细 | 仅允许删除非运行中任务（或先自动停止后删除） |
| `GET` | `/api/recordings/{id}/export` | 导出录制文件 | 查询参数：`format=csv` / `xls` / `html`；返回带 `Content-Disposition: attachment` 的文件流 |

---

## 7. 推荐目录结构与一键启动规范

### 7.1 极简目录结构

```text
proclite/
├── AGENTS.MD                # 项目开发与验收规范
├── GEMINI.MD                # 入口指引（指向 AGENTS.MD）
├── docs/
│   ├── CHANGELOG.MD         # 版本变更日志
│   └── PRD.MD               # 产品需求规格说明书
├── scripts/
│   ├── start.sh             # 一键启停与状态管理脚本（chmod +x）
│   └── install.sh           # systemd 服务安装脚本（chmod +x）
├── server.py                # HTTP 服务入口与路由分发（ThreadingHTTPServer）
├── collector.py             # Linux /proc 指标采集器（ARM64 页大小与时间片适配）
├── recorder.py              # 后台录制线程管理器与 SQLite 持久化
├── exporter.py              # CSV / Excel XML (.xls) / 离线 HTML 报告生成器
├── static/
│   ├── index.html           # 单页应用入口（零外链）
│   ├── style.css            # 极简清晰样式（纯本地系统字体栈）
│   └── app.js               # 前端交互与原生 Canvas 折线图逻辑
├── data/                    # 运行时自动创建（存放 proclite.db）
└── logs/                    # 运行时自动创建（存放 server.log 与 proclite.pid）
```

### 7.2 `scripts/start.sh` 脚本行为规范

* **命令接口**（仓库内通过 `./scripts/start.sh` 执行；发布包与 `/opt/proclite` 安装目录中位于根目录 `./start.sh`）：
  * `./scripts/start.sh` 或 `./scripts/start.sh start`：后台启动服务（`nohup`），输出监听地址（自动探测本机内网 IP，如 `http://192.168.1.10:8080`）与 PID。
  * `./scripts/start.sh stop`：根据 `logs/proclite.pid` 优雅停止服务并清理 PID 文件。
  * `./scripts/start.sh restart`：先停后启。
  * `./scripts/start.sh status`：显示当前运行状态、PID 与端口。
* **可配置环境变量**：
  * `HOST`（默认 `0.0.0.0`）、`PORT`（默认 `8080`）。支持 `PORT=9090 ./scripts/start.sh start`。
* **启动前自检**：
  1. 检查当前系统存在 `/proc/stat`（确认运行在 Linux 环境），并打印 `uname -m` 架构信息。
  2. 检查 `python3` 是否存在且版本大于等于 `3.8`，并检测标准库 `sqlite3` 可用性。
  3. 检查目标端口是否已被占用，若被占用则给出明确提示并退出（退出码非 0）。
  4. 自动创建 `data/` 与 `logs/` 目录，确保脚本在任意工作路径下执行（无论位于仓库 `scripts/` 或发布包根目录）均能正确定位项目根目录。

---

## 8. 采集精度与异常容错要点

1. **CPU% 计算逻辑**：
   * 维护上一轮采样的 `(pid, start_time) -> (utime + stime)` 缓存与对应时间戳，计算两次差值：
     `cpu_percent = ((delta_proc_ticks / clk_tck) / delta_wall_sec) * 100.0`
   * 使用 `(pid, start_time)` 作为唯一键，防止短时间内 PID 复用导致数据错乱。
   * 后台常驻一个轻量级采样线程（默认每 1 秒更新一次内存快照），HTTP 请求直接读取最新快照，避免多浏览器同时打开页面时重复扫描 `/proc` 造成系统卡顿。
2. **权限与瞬时进程容错**：
   * 扫描 `/proc` 期间进程可能随时退出，必须捕获 `FileNotFoundError` 与 `ProcessLookupError` 并跳过该进程。
   * 普通用户访问高权限进程的 `/proc/{pid}/io`、`/proc/{pid}/fd`、`/proc/{pid}/cwd` 时会触发 `PermissionError`，必须优雅降级返回 `None`（前端展示 `N/A`），不得影响主流程。
3. **自身开销目标**：
   * 常规状态下（500 个进程以内，1s 刷新）工具自身常驻内存小于 `50MB`，CPU 占用小于 `2%`。

---

## 9. 验收标准（AI 开发完成自测清单）

交付代码前，需按以下条目逐一验证：

* [ ] **离线纯净度验证**：在无互联网的内网环境打开网页，开启浏览器 DevTools Network 面板刷新页面与导出报告，**0 个外域请求**，**0 个 404 资源错误**。
* [ ] **零依赖启动验证**：在未安装任何第三方 Python 包的 Linux ARM64 环境下，仅执行 `./scripts/start.sh`（或发布包根目录 `./start.sh`）即可成功启动并可通过局域网浏览器访问。
* [ ] **ARM64 指标准确性**：验证 `collector.py` 使用 `os.sysconf("SC_PAGESIZE")` 与 `os.sysconf("SC_CLK_TCK")`，页面显示的 RSS 内存和 CPU% 与系统 `top` 命令基本一致。
* [ ] **录制闭环验证**：选定 2 个进程执行手动录制（`t0` 至 `t1`）和 10 秒定时录制，数据正常落库；服务重启后历史记录仍在。
* [ ] **三格式导出验证**：分别导出 `.csv`、`.xls`、`.html` 文件；CSV 与 XLS 在离线 Excel 中打开无乱码且数据完整；HTML 报告在离线浏览器双击打开后可正常渲染 CPU 与内存折线图。
* [ ] **脚本健壮性**：依次执行 `./scripts/start.sh start` -> `./scripts/start.sh status` -> `./scripts/start.sh stop`，重复启动不会产生僵尸或重复进程。
