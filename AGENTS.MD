# AGENTS.MD — ProcLite 项目规则与执行指南

本项目是一个运行在 **Linux ARM64 纯内网环境** 下的轻量级网页版进程监控与录制工具（ProcLite）。
在规划、编写、修改或测试任何代码前，请务必先完整阅读 [`docs/PRD.MD`](./docs/PRD.MD)，并严格遵守本文件定义的所有红线与验证流程。

---

## 1. 工程红线与防幻觉约束（强制执行）

1. **零外部依赖（Zero Dependencies）**：
   * **后端**：仅允许导入 Python 3.8+ 标准库模块。严禁使用 `psutil`、`flask`、`fastapi`、`openpyxl`、`pandas`、`requests` 等任何第三方包；严禁创建 `requirements.txt`、`pyproject.toml` 或执行 `pip install`。
   * **前端**：仅使用原生 HTML5 + CSS3 + ES6 JavaScript。折线图必须用原生 `<canvas>` 或 `<svg>` 手写实现；严禁使用 Node.js、npm、Vite、Chart.js、ECharts、Tailwind、FontAwesome 等任何构建工具、外部库或本地打包文件。
2. **严格离线（0 外网请求）**：
   * 全项目（含导出的 `.html` 离线报告）严禁出现任何外部 CDN、公网域名、Google Fonts、在线图标或遥测链接。
   * CSS 字体仅使用本地系统字体栈（如 `system-ui, -apple-system, sans-serif` 与等宽字体 `monospace`）。
3. **Linux ARM64 与 `/proc` 解析硬性细节**：
   * **禁止硬编码页大小与时钟频率**：必须动态调用 `os.sysconf("SC_PAGESIZE")` 与 `os.sysconf("SC_CLK_TCK")`，禁止写死 `4096` 或 `100`。
   * **安全解析 `/proc/{pid}/stat`**：进程名 `(comm)` 可能含空格甚至嵌套括号，禁止直接对整行 `split()`；必须用 `line.find('(')` 和 `line.rfind(')')` 提取进程名，再对其后的子串做 `split()`。
   * **防 PID 复用**：CPU% 增量计算缓存键必须是 `(pid, starttime)`，不能只用 `pid`。
   * **容错降级**：遍历 `/proc` 时必须捕获 `FileNotFoundError`、`ProcessLookupError`、`PermissionError`、`OSError`；无权读取的 `io`/`fd`/`cwd` 返回 `None`（前端展示 `N/A`），绝不抛出 HTTP 500。
4. **安全与契约红线**：
   * **绝对只读**：严禁实现 Kill 进程、调整优先级、执行 Shell 命令、登录鉴权等 `docs/PRD.MD` 第 4 节明确排除的功能。
   * **防目录穿越**：静态文件托管必须校验 `os.path.realpath` 位于 `static/` 目录内。
   * **契约对齐**：所有 API 路由、查询参数、返回字段及 SQLite 表结构必须严格匹配 `docs/PRD.MD` 第 5、6 节，不得擅自改名或删减。
   * **代码完整性**：禁止输出 `TODO`、`# 省略` 或占位逻辑，每个文件必须完整可运行。

---

## 2. 分步开发顺序

请先通读 `docs/PRD.MD` 并制定简洁的实施计划（Implementation Plan），再严格按以下 5 个阶段依次编码与验证：

### Phase 1：`collector.py`（核心采集器）
* 读取 `/proc/stat`、`/proc/meminfo`、`/proc/loadavg` 与 `/proc/{pid}/*`。
* 实现后台守护采样线程（默认 1s 更新内存快照，`threading.Lock` 保护并发读），HTTP 请求仅读取快照。
* **阶段验证**：通过终端用 `python3` 运行检查，确认可正常输出整机概览、Top 5 进程及当前 Python 进程详情。

### Phase 2：`recorder.py`（SQLite 持久化与录制管理）
* 自动创建 `./data/proclite.db`，启用 `PRAGMA journal_mode=WAL;` 和 `PRAGMA foreign_keys=ON;`。
* 启动初始化时将数据库残留的 `RECORDING` 任务状态修正为 `INTERRUPTED`。
* 支持 `pids`、`name_filter`、`top_n` 三种录制模式，支持手动/定时停止；限制并发录制上限 3 个、单次最大采样轮次 86400；目标进程中途退出时记录 `state='EXITED'` 且指标置 `0`。

### Phase 3：`exporter.py`（三格式离线导出）
* **CSV**：`utf-8-sig`（带 UTF-8 BOM），列完全对齐 `docs/PRD.MD` 第 3.4 节。
* **XLS**：纯标准库生成 SpreadsheetML（Excel 2003 XML），含 `Summary` 与 `Samples` 两个表；所有字符串字段必须做 XML 转义（`xml.sax.saxutils.escape`）。
* **HTML 离线报告**：单文件自包含，内联 CSS/JS/JSON 数据（对内嵌 JSON 中的 `</script>` 做转义），用原生 Canvas/SVG 绘制多进程 `CPU%` 和 `RSS (MB)` 折线图，支持鼠标悬停 Tooltip 与底部可折叠明细表。

### Phase 4：`server.py` 与 `static/` 前端
* `server.py` 基于 `http.server.ThreadingHTTPServer`，实现 `docs/PRD.MD` 第 6 节全部 9 个 API 与静态资源托管，统一返回 `{"error": "..."}` 错误结构，优雅处理 `SIGINT`/`SIGTERM`。
* `static/index.html`、`static/style.css`、`static/app.js` 实现：
  * 顶部系统状态栏 + 实时进程列表（搜索、表头排序、1s/2s/5s/暂停刷新、勾选加入录制）。
  * 单进程详情面板（含最近 60 点实时 CPU%/RSS 原生 Canvas 折线图）。
  * 录制任务面板（新建、停止、回放趋势图、导出 CSV/XLS/HTML、删除）。

### Phase 5：`scripts/start.sh`（一键启停脚本）
* 支持 `start`（默认）、`stop`、`restart`、`status` 命令，支持 `HOST` 和 `PORT` 环境变量覆盖。
* 启动前自检 `/proc/stat`、打印 `uname -m`、检查 `python3 >= 3.8` 与 `sqlite3`、检查端口占用，自动创建 `data/` 与 `logs/`，`nohup` 后台启动并输出内网访问地址与 PID。
* 赋予可执行权限（`chmod +x scripts/start.sh`）。

---

## 3. 交付前强制自测与验收指令

编码完成后，必须在终端实际运行以下全部验证项；任何一项未通过都必须修复后重跑，并在最终汇报中附上真实终端输出（**严禁伪造或跳过**）：

1. **静态合规审计**：
   * 检查所有 `.py` 文件的 `import` 列表，确认 100% 为 Python 标准库。
   * 执行 `grep -rnE "https?://" static/ exporter.py`，确认无外部 CDN/字体/脚本链接（仅允许 Excel XML 命名空间声明 `urn:schemas-microsoft-com:office:spreadsheet`）。
   * 确认 `collector.py` 使用了 `SC_PAGESIZE`、`SC_CLK_TCK` 与 `rfind(')')`。
2. **脚本生命周期验证**：
   * 执行 `PORT=18080 ./scripts/start.sh start`，确认启动成功并写入 `logs/proclite.pid`。
   * 执行 `PORT=18080 ./scripts/start.sh status`，确认输出运行中状态。
   * 再次执行 `PORT=18080 ./scripts/start.sh start`，确认能拦截重复启动/端口占用并安全退出（不产生多实例）。
3. **API 与录制端到端验证**：
   * 用 `curl` 验证 `GET /api/system/summary`、`GET /api/processes`、`GET /api/processes/<server_pid>` 返回 HTTP 200 且字段完整。
   * 调用 `POST /api/recordings` 对当前服务 PID 创建 `interval_sec=1, duration_sec=3` 的定时录制，等待 4 秒后请求 `GET /api/recordings/<id>`，确认状态为 `COMPLETED` 且 `sample_count >= 2`。
4. **导出文件结构验证**：
   * 分别导出 `csv`、`xls`、`html` 至 `/tmp/`：
     * 校验 `.csv` 前 3 字节为 UTF-8 BOM（`ef bb bf`）且行数大于 1。
     * 校验 `.xls` 可被 `xml.etree.ElementTree.parse()` 正常解析，且包含 `Summary` 与 `Samples` 两个表。
     * 校验 `.html` 非空、含采样数据且不含外域 `http://` / `https://` 资源引用。
5. **收尾清理**：
   * 执行 `./scripts/start.sh stop` 确认进程优雅退出且 PID 文件清除。
   * 删除 `/tmp/` 下的测试导出文件与 `./data/proclite.db` 中的测试脏数据，保持工作区干净。
