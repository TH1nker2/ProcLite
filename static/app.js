/* ProcLite web UI (vanilla ES6, no external libraries). */
(function () {
  "use strict";

  var $ = function (id) { return document.getElementById(id); };
  var MAX_PIDS = 20;
  var HISTORY = 60;

  var state = {
    sort: "cpu", order: "desc", q: "", ppid: "", tree: false,
    refreshMs: 2000, timer: null, loading: false,
    selected: {},           // pid -> name
    procs: [],
    detailPid: null, detailStart: null, history: [],
    recs: [], recTimer: null, playbackId: null, playbackPid: null
  };

  // ---------- helpers ----------
  var STATE_LABELS = {
    R: "运行中 (R)",
    S: "休眠 (S)",
    D: "不可中断 (D)",
    Z: "僵尸 (Z)",
    T: "已停止 (T)",
    t: "调试暂停 (t)",
    I: "空闲 (I)",
    X: "已死亡 (X)",
    x: "已死亡 (x)",
    EXITED: "已退出"
  };
  function fmtState(s) { return STATE_LABELS[s] || s || "-"; }
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function na(v, fmt) { return v == null ? "N/A" : (fmt ? fmt(v) : v); }
  function fmtMb(mb) { return mb >= 1024 ? (mb / 1024).toFixed(2) + " GB" : mb.toFixed(0) + " MB"; }
  function fmtKb(v, digits) {
    return v == null ? "N/A" : (v / 1024).toFixed(digits == null ? 1 : digits) + " KB";
  }
  function fmtKbRate(v) { return v == null ? "-" : (v / 1024).toFixed(1) + " KB/s"; }
  function fmtDiskIo(p) {
    if (p.io_read_bytes == null && p.io_write_bytes == null) { return "N/A"; }
    return "读 " + fmtKbRate(p.io_read_rate) + " 写 " + fmtKbRate(p.io_write_rate);
  }
  function fmtTs(ts) {
    if (ts == null) { return "-"; }
    var d = new Date(ts * 1000);
    function p(n) { return (n < 10 ? "0" : "") + n; }
    return d.getFullYear() + "-" + p(d.getMonth() + 1) + "-" + p(d.getDate()) + " " +
      p(d.getHours()) + ":" + p(d.getMinutes()) + ":" + p(d.getSeconds());
  }
  var toastTimer = null;
  function toast(msg, isErr) {
    var t = $("toast");
    t.textContent = msg;
    t.className = "toast" + (isErr ? " err" : "");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { t.className = "toast hidden"; }, 3500);
  }
  function api(method, url, body) {
    var opts = { method: method, headers: {} };
    if (body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    return fetch(url, opts).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (data) {
        if (!r.ok) { throw new Error(data.error || ("HTTP " + r.status)); }
        return data;
      });
    });
  }

  // ---------- system summary + process list ----------
  function refresh() {
    if (state.loading) { return; }
    state.loading = true;
    var url = (state.sort && state.order)
      ? "/api/processes?sort=" + state.sort + "&order=" + state.order
      : "/api/processes?sort=none&order=none";
    Promise.all([api("GET", "/api/system/summary"), api("GET", url)]).then(function (res) {
      renderSummary(res[0]);
      state.procs = res[1].processes;
      renderProcs();
      if (state.detailPid != null) { loadDetail(); }
    }).catch(function (e) { toast("刷新失败：" + e.message, true); })
      .then(function () { state.loading = false; });
  }

  function renderSummary(s) {
    if ($("sysVersion")) {
      $("sysVersion").textContent = (s.version ? "v" + s.version : "v-") +
        " · Python " + (s.python_version || "-");
    }
    $("sCpu").textContent = s.cpu_percent.toFixed(1) + "%";
    $("sCores").textContent = s.cpu_cores;
    $("sMem").textContent = fmtMb(s.mem_used_mb) + " / " + fmtMb(s.mem_total_mb) + " (" + s.mem_percent.toFixed(1) + "%)";
    $("sLoad").textContent = s.load_avg.map(function (v) { return v.toFixed(2); }).join(" / ");
    $("sProcs").textContent = s.process_count;
  }

  function matches(p, q) {
    if (!q) { return true; }
    return String(p.pid) === q || p.name.toLowerCase().indexOf(q) >= 0 || p.cmdline.toLowerCase().indexOf(q) >= 0;
  }

  function visibleProcs() {
    var q = state.q.trim().toLowerCase();
    var ppidRaw = String(state.ppid || "").trim();
    var hasPpid = ppidRaw !== "" && /^\d+$/.test(ppidRaw);
    var ppidNum = hasPpid ? parseInt(ppidRaw, 10) : null;

    if (!state.tree) {
      return state.procs.filter(function (p) {
        if (hasPpid && p.ppid !== ppidNum) { return false; }
        return matches(p, q);
      }).map(function (p) { return { proc: p, prefix: "" }; });
    }

    // Build tree preserving current sort order among siblings.
    var byPid = {}, children = {};
    state.procs.forEach(function (p) {
      byPid[p.pid] = p;
      if (!children[p.ppid]) { children[p.ppid] = []; }
      children[p.ppid].push(p);
    });

    // Determine visible PIDs when q or ppid filter is active.
    var allowed = null;
    if (hasPpid || q) {
      allowed = {};
      var rootsForSubtree = [];
      if (hasPpid) {
        rootsForSubtree = (children[ppidNum] || []).slice();
      } else {
        rootsForSubtree = state.procs;
      }
      var collectSubtree = function (p) {
        if (allowed[p.pid]) { return; }
        allowed[p.pid] = true;
        (children[p.pid] || []).forEach(collectSubtree);
      };
      if (hasPpid && !q) {
        rootsForSubtree.forEach(collectSubtree);
      } else {
        var pool = hasPpid ? (function () {
          var sub = [];
          var grab = function (p) { sub.push(p); (children[p.pid] || []).forEach(grab); };
          rootsForSubtree.forEach(grab);
          return sub;
        })() : state.procs;
        pool.forEach(function (p) {
          if (matches(p, q)) {
            var cur = p;
            while (cur && !allowed[cur.pid]) {
              allowed[cur.pid] = true;
              if (hasPpid && cur.ppid === ppidNum) { break; }
              cur = byPid[cur.ppid];
            }
          }
        });
      }
    }

    var roots;
    if (hasPpid) {
      roots = (children[ppidNum] || []).filter(function (p) { return !allowed || allowed[p.pid]; });
    } else {
      roots = state.procs.filter(function (p) {
        return (!allowed || allowed[p.pid]) && (!byPid[p.ppid] || p.ppid === 0 || p.ppid === p.pid);
      });
    }

    // Precompute subtree totals (self + all descendants) with cycle guard.
    var totals = {};
    function calcSubtree(p, stack) {
      if (totals[p.pid]) { return totals[p.pid]; }
      var res = {
        count: 0, cpu: p.cpu_percent, rss: p.rss_mb,
        private: p.private_mb == null ? p.rss_mb : p.private_mb,
        mem: p.mem_percent
      };
      stack[p.pid] = true;
      (children[p.pid] || []).forEach(function (c) {
        if (stack[c.pid]) { return; }
        var sub = calcSubtree(c, stack);
        res.count += 1 + sub.count;
        res.cpu += sub.cpu;
        res.rss += sub.rss;
        res.private += sub.private;
        res.mem += sub.mem;
      });
      delete stack[p.pid];
      totals[p.pid] = res;
      return res;
    }
    state.procs.forEach(function (p) { calcSubtree(p, {}); });

    var out = [], seen = {};
    function walk(p, guide, isLast, isRoot) {
      if (seen[p.pid]) { return; }
      seen[p.pid] = true;
      var prefix = isRoot ? "" : guide + (isLast ? "└─ " : "├─ ");
      out.push({ proc: p, prefix: prefix, subtree: totals[p.pid] });
      var kids = (children[p.pid] || []).filter(function (c) {
        return (!allowed || allowed[c.pid]) && !seen[c.pid];
      });
      var nextGuide = isRoot ? "" : guide + (isLast ? "   " : "│  ");
      kids.forEach(function (c, idx) { walk(c, nextGuide, idx === kids.length - 1, false); });
    }
    roots.forEach(function (r, idx) { walk(r, "", idx === roots.length - 1, true); });
    return out;
  }

  function renderProcs() {
    var rows = visibleProcs().map(function (item) {
      var p = item.proc;
      var sub = item.subtree;
      var hasSub = sub && sub.count > 0;
      var checked = state.selected[p.pid] !== undefined ? " checked" : "";
      var active = p.pid === state.detailPid ? ' class="active"' : "";
      var cmd = p.cmdline || "[" + p.name + "]";
      var prefixHtml = item.prefix ? '<span class="tree-prefix">' + esc(item.prefix) + "</span>" : "";
      var badgeHtml = hasSub ? '<span class="tree-badge" title="含 ' + sub.count + ' 个子孙进程">+' + sub.count + "</span>" : "";
      var cpuSubHtml = hasSub ? '<span class="tree-sub" title="含子孙进程总计">树 ' + sub.cpu.toFixed(1) + "</span>" : "";
      var rssSubHtml = hasSub ? '<span class="tree-sub" title="含子孙进程总计">树 ' + sub.rss.toFixed(1) + "</span>" : "";
      var privSubHtml = hasSub ? '<span class="tree-sub" title="含子孙进程总计">树 ' + sub.private.toFixed(1) + "</span>" : "";
      var memSubHtml = hasSub ? '<span class="tree-sub" title="含子孙进程总计">树 ' + sub.mem.toFixed(2) + "</span>" : "";
      var ioTitle = (p.io_read_bytes == null && p.io_write_bytes == null)
        ? "无权限读取 /proc/" + p.pid + "/io"
        : "累计读 " + fmtKb(p.io_read_bytes || 0) + "，累计写 " + fmtKb(p.io_write_bytes || 0);
      var privateMb = p.private_mb == null ? p.rss_mb : p.private_mb;
      var privateTitle = "私有常驻内存 RSS - 共享内存，任务管理器口径；RSS " +
        p.rss_mb.toFixed(2) + " MB，共享 " + (p.shared_mb == null ? "N/A" : p.shared_mb.toFixed(2) + " MB");
      return "<tr data-pid=\"" + p.pid + "\"" + active + ">" +
        '<td class="chk"><input type="checkbox" data-pid="' + p.pid + '"' + checked + "></td>" +
        '<td class="num">' + p.pid + '</td><td class="num">' + p.ppid + "</td>" +
        '<td class="name-cell" title="' + esc(p.name) + '">' + prefixHtml + esc(p.name) + badgeHtml + '</td><td title="内核状态码: ' + esc(p.state) + '">' + esc(fmtState(p.state)) + "</td>" +
        '<td class="num' + (p.cpu_percent >= 50 ? " hot" : "") + '">' + p.cpu_percent.toFixed(1) + cpuSubHtml + "</td>" +
        '<td class="num">' + p.rss_mb.toFixed(1) + rssSubHtml + '</td>' +
        '<td class="num" title="' + esc(privateTitle) + '">' + privateMb.toFixed(1) + privSubHtml + "</td>" +
        '<td class="num">' + p.mem_percent.toFixed(2) + memSubHtml + "</td>" +
        '<td class="num" title="' + esc(ioTitle) + '">' + esc(fmtDiskIo(p)) + "</td>" +
        '<td class="num">' + p.threads + '</td><td class="cmd" title="' + esc(cmd) + '">' + esc(cmd) + "</td></tr>";
    });
    $("procBody").innerHTML = rows.join("") || '<tr><td colspan="12" class="muted">无匹配进程</td></tr>';
    document.querySelectorAll("#procTable th.sortable").forEach(function (th) {
      th.classList.remove("asc", "desc");
      if (state.sort && state.order && th.getAttribute("data-sort") === state.sort) {
        th.classList.add(state.order);
      }
    });
    updateSelInfo();
  }

  function updateSelInfo() {
    var n = Object.keys(state.selected).length;
    $("selInfo").textContent = "已勾选 " + n + " 个";
    $("recordSel").disabled = n === 0;
  }

  function setTimer() {
    clearInterval(state.timer);
    state.timer = null;
    if (state.refreshMs > 0) { state.timer = setInterval(refresh, state.refreshMs); }
  }

  // ---------- detail panel ----------
  function openDetail(pid) {
    state.detailPid = pid;
    state.detailStart = null;
    state.history = [];
    $("detail").classList.remove("hidden");
    $("dTitle").textContent = "进程 " + pid;
    $("dInfo").innerHTML = "";
    renderProcs();
    loadDetail();
  }

  function closeDetail() {
    state.detailPid = null;
    state.history = [];
    $("detail").classList.add("hidden");
    renderProcs();
  }

  function loadDetail() {
    var pid = state.detailPid;
    api("GET", "/api/processes/" + pid).then(function (d) {
      if (pid !== state.detailPid) { return; }
      if (state.detailStart !== null && state.detailStart !== d.starttime) { state.history = []; }
      state.detailStart = d.starttime;
      $("dGone").classList.add("hidden");
      state.history.push({
        ts: Date.now() / 1000, cpu: d.cpu_percent, rss: d.rss_mb,
        priv: d.private_mb == null ? d.rss_mb : d.private_mb
      });
      if (state.history.length > HISTORY) { state.history.shift(); }
      renderDetail(d);
    }).catch(function () {
      if (pid === state.detailPid) { $("dGone").classList.remove("hidden"); }
    });
  }

  function renderDetail(d) {
    $("dTitle").textContent = d.name + " (" + d.pid + ")";
    var rate = fmtKbRate;
    var items = [
      ["PID / PPID", d.pid + " / " + d.ppid],
      ["进程名", d.name], ["状态", fmtState(d.state)], ["UID", na(d.uid)],
      ["工作目录", na(d.cwd)], ["命令行", d.cmdline || "[" + d.name + "]"],
      ["CPU (%)", d.cpu_percent.toFixed(2) + "%"],
      ["物理内存 (RSS/top)", d.rss_mb.toFixed(2) + " MB"],
      ["私有内存 (任务管理器)", d.private_mb == null ? "N/A" : d.private_mb.toFixed(2) + " MB"],
      ["共享内存", d.shared_mb == null ? "N/A" : d.shared_mb.toFixed(2) + " MB"],
      ["虚拟内存 (VMS)", d.vms_mb.toFixed(2) + " MB"],
      ["内存占比 (%)", d.mem_percent.toFixed(2) + "%"], ["线程数", d.threads],
      ["打开 FD 数", na(d.fd_count)],
      ["IO 累计读", na(d.io_read_bytes, fmtKb)], ["IO 累计写", na(d.io_write_bytes, fmtKb)],
      ["IO 读速率", d.io_read_bytes == null ? "N/A" : na(d.io_read_rate, rate)],
      ["IO 写速率", d.io_write_bytes == null ? "N/A" : na(d.io_write_rate, rate)]
    ];
    $("dInfo").innerHTML = items.map(function (it) {
      return "<dt>" + esc(it[0]) + "</dt><dd>" + esc(it[1] == null ? "-" : it[1]) + "</dd>";
    }).join("");
    var kids = d.children || [];
    var sub = d.subtree;
    $("dChildrenWrap").classList.toggle("hidden", kids.length === 0);
    $("dChildrenTitle").textContent = "子进程 (" + kids.length + ")";
    if (sub && sub.descendant_count > 0) {
      $("dSubtreeSummary").textContent = "树总计(含自身+" + sub.descendant_count + "子孙): CPU " +
        sub.total_cpu_percent.toFixed(2) + "% / 物理内存 " + sub.total_rss_mb.toFixed(2) + " MB / 私有内存 " +
        (sub.total_private_mb == null ? "N/A" : sub.total_private_mb.toFixed(2) + " MB") + " / 内存占比 " +
        (sub.total_mem_percent == null ? "N/A" : sub.total_mem_percent.toFixed(2) + "%");
    } else {
      $("dSubtreeSummary").textContent = "";
    }
    $("dChildren").innerHTML = kids.map(function (c) {
      return '<li data-pid="' + c.pid + '"><span>' + c.pid + " " + esc(c.name) + " (" + esc(fmtState(c.state)) +
        ')</span><span class="num">' + c.cpu_percent.toFixed(1) + "% / " + c.rss_mb.toFixed(1) + "MB</span></li>";
    }).join("");
    var h = state.history;
    PLChart.draw($("dCpu"), { series: [{ name: "CPU (%)", color: "#2563eb", points: h.map(function (x) { return [x.ts, x.cpu]; }) }], xFormat: PLChart.timeFormat });
    PLChart.draw($("dRss"), { series: [{ name: "物理内存 MB", color: "#16a34a", points: h.map(function (x) { return [x.ts, x.rss]; }) }], xFormat: PLChart.timeFormat });
    PLChart.draw($("dPrivate"), { series: [{ name: "私有内存 MB", color: "#7c3aed", points: h.map(function (x) { return [x.ts, x.priv]; }) }], xFormat: PLChart.timeFormat });
  }

  // ---------- recordings ----------
  function describeTarget(t) {
    var v;
    try { v = JSON.parse(t.target_value); } catch (e) { v = t.target_value; }
    if (t.target_mode === "pids") { return "PID: " + v.join(", "); }
    if (t.target_mode === "name_filter") { return "关键字: " + (v.keyword || v); }
    return "Top " + v.top_n + " (" + (v.sort === "mem" ? "内存" : "CPU") + ")";
  }

  function loadRecs() {
    return api("GET", "/api/recordings").then(function (list) {
      state.recs = list;
      renderRecs();
    }).catch(function (e) { toast("加载录制列表失败：" + e.message, true); });
  }

  function renderRecs() {
    var running = 0;
    var rows = state.recs.map(function (t) {
      var isRun = t.status === "RECORDING";
      if (isRun) { running++; }
      var ops = isRun
        ? '<button data-act="stop" data-id="' + t.id + '">停止</button>'
        : '<button data-act="view" data-id="' + t.id + '">回放</button>' +
          '<button data-act="csv" data-id="' + t.id + '">CSV</button>' +
          '<button data-act="xls" data-id="' + t.id + '">XLS</button>' +
          '<button data-act="html" data-id="' + t.id + '">HTML</button>' +
          '<button data-act="del" data-id="' + t.id + '" class="danger">删除</button>';
      var dur = t.duration_sec ? " / 定时 " + t.duration_sec + "s" : " / 手动";
      if (t.stop_on_all_exited) { dur += " · 全退停"; }
      return "<tr><td class=\"num\">" + t.id + "</td><td>" + esc(t.name) + "</td><td>" + esc(describeTarget(t)) + "</td>" +
        "<td>" + fmtTs(t.t0_ts) + "</td><td>" + fmtTs(t.t1_ts) + "</td>" +
        '<td class="num">' + t.interval_sec + "s" + esc(dur) + '</td><td class="num">' + t.sample_count + "</td>" +
        '<td><span class="status ' + esc(t.status) + '">' + esc(t.status) + '</span></td><td><div class="ops">' + ops + "</div></td></tr>";
    });
    $("recBody").innerHTML = rows.join("") || '<tr><td colspan="9" class="muted">暂无录制任务</td></tr>';
    var badge = $("recBadge");
    badge.textContent = running;
    badge.classList.toggle("hidden", running === 0);
    clearTimeout(state.recTimer);
    if (running > 0) { state.recTimer = setTimeout(loadRecs, 2000); }
  }

  function recAction(act, id) {
    if (act === "stop") {
      api("POST", "/api/recordings/" + id + "/stop").then(function () { toast("录制已停止"); loadRecs(); })
        .catch(function (e) { toast(e.message, true); });
    } else if (act === "del") {
      if (!confirm("确认删除录制任务 #" + id + " 及其全部采样数据？")) { return; }
      api("DELETE", "/api/recordings/" + id).then(function () {
        toast("已删除");
        if (state.playbackId === id) { $("playback").classList.add("hidden"); state.playbackId = null; }
        loadRecs();
      }).catch(function (e) { toast(e.message, true); });
    } else if (act === "view") {
      showPlayback(id);
    } else {
      window.location.href = "/api/recordings/" + id + "/export?format=" + act;
    }
  }

  function showPlayback(id) {
    api("GET", "/api/recordings/" + id).then(function (d) {
      state.playbackId = id;
      state.playbackPid = null;
      $("playback").classList.remove("hidden");
      $("pbTitle").textContent = "趋势回放：#" + d.task.id + " " + d.task.name;
      renderPlaybackCharts(d);
      $("playback").scrollIntoView({ behavior: "smooth" });
    }).catch(function (e) { toast(e.message, true); });
  }

  function renderPlaybackCharts(d) {
      var activePid = state.playbackPid;
      var onPick = function (pid) {
        state.playbackPid = state.playbackPid === pid ? null : pid;
        renderPlaybackCharts(d);
      };
      var s = d.summary, peakCpu = null, peakRss = null, peakPriv = null;
      var ioReadTotal = 0, ioWriteTotal = 0, hasIo = false;
      s.processes.forEach(function (p) {
        if (!peakCpu || p.peak_cpu_percent > peakCpu.peak_cpu_percent) { peakCpu = p; }
        if (!peakRss || p.peak_rss_mb > peakRss.peak_rss_mb) { peakRss = p; }
        if (p.peak_private_mb != null && (!peakPriv || p.peak_private_mb > peakPriv.peak_private_mb)) { peakPriv = p; }
        if (p.io_read_total_bytes != null) { hasIo = true; ioReadTotal += p.io_read_total_bytes; }
        if (p.io_write_total_bytes != null) { hasIo = true; ioWriteTotal += p.io_write_total_bytes; }
      });
      var cards = [["开始 t0", fmtTs(s.t0_ts)], ["结束 t1", fmtTs(s.t1_ts)],
        ["持续时长", s.duration_sec.toFixed(1) + " s"], ["采样轮次 / 行数", s.sample_count + " / " + s.row_count],
        ["峰值 CPU (%)", peakCpu ? peakCpu.peak_cpu_percent + "% (" + peakCpu.pid + " " + peakCpu.name + ")" : "-"],
        ["峰值物理内存 (RSS)", peakRss ? peakRss.peak_rss_mb + " MB (" + peakRss.pid + " " + peakRss.name + ")" : "-"],
        ["峰值私有内存", peakPriv ? peakPriv.peak_private_mb + " MB (" + peakPriv.pid + " " + peakPriv.name + ")" : "N/A"],
        ["磁盘读合计", hasIo ? fmtKb(ioReadTotal, 2) : "N/A"],
        ["磁盘写合计", hasIo ? fmtKb(ioWriteTotal, 2) : "N/A"]];
      $("pbSummary").innerHTML = cards.map(function (c) {
        return '<div class="card"><div class="k">' + esc(c[0]) + '</div><div class="v">' + esc(c[1]) + "</div></div>";
      }).join("");
      var cpu = PLChart.seriesFromSamples(d.samples, "cpu_percent");
      var rss = PLChart.seriesFromSamples(d.samples, "rss_mb");
      var priv = PLChart.seriesFromSamples(d.samples, "private_mb");
      var toKb = function (v) { return v / 1024; };
      var ioRead = PLChart.seriesFromSamples(d.samples, "io_read_bytes", toKb, true);
      var ioWrite = PLChart.seriesFromSamples(d.samples, "io_write_bytes", toKb, true);
      PLChart.draw($("pbCpu"), { series: cpu, xFormat: PLChart.timeFormat, yLabel: "CPU (%)", activePid: activePid });
      PLChart.draw($("pbRss"), { series: rss, xFormat: PLChart.timeFormat, yLabel: "物理内存 MB", activePid: activePid });
      PLChart.draw($("pbPrivate"), { series: priv, xFormat: PLChart.timeFormat, yLabel: "私有内存 MB", activePid: activePid });
      PLChart.draw($("pbIoRead"), { series: ioRead, xFormat: PLChart.timeFormat, yLabel: "磁盘读 KB", activePid: activePid });
      PLChart.draw($("pbIoWrite"), { series: ioWrite, xFormat: PLChart.timeFormat, yLabel: "磁盘写 KB", activePid: activePid });
      PLChart.legend($("pbCpuLegend"), cpu, onPick, activePid);
      PLChart.legend($("pbRssLegend"), rss, onPick, activePid);
      PLChart.legend($("pbPrivateLegend"), priv, onPick, activePid);
      PLChart.legend($("pbIoReadLegend"), ioRead, onPick, activePid);
      PLChart.legend($("pbIoWriteLegend"), ioWrite, onPick, activePid);
  }

  // ---------- new recording dialog ----------
  function openModal(pids) {
    var f = $("recForm");
    f.reset();
    if (pids && pids.length) { f.pids.value = pids.join(","); }
    syncForm();
    $("formErr").classList.add("hidden");
    $("modal").classList.remove("hidden");
  }

  function syncForm() {
    var f = $("recForm");
    var mode = f.querySelector("input[name=mode]:checked").value;
    f.querySelectorAll("[data-mode]").forEach(function (el) {
      el.classList.toggle("hidden", el.getAttribute("data-mode") !== mode);
    });
    f.querySelector("[name=stopOnAllExited]").disabled = mode === "top_n";
    $("customWrap").classList.toggle("hidden", f.stopMode.value !== "custom");
  }

  function submitForm(ev) {
    ev.preventDefault();
    var f = $("recForm");
    var mode = f.querySelector("input[name=mode]:checked").value;
    var err = $("formErr");
    var body = { name: f.name.value.trim(), target_mode: mode, interval_sec: parseInt(f.interval.value, 10) };
    if (mode === "pids") {
      var pids = f.pids.value.split(/[\s,，]+/).filter(Boolean).map(Number);
      if (!pids.length || pids.some(function (p) { return !(p > 0) || p % 1 !== 0; })) {
        err.textContent = "请输入有效的 PID 列表"; err.classList.remove("hidden"); return;
      }
      if (pids.length > MAX_PIDS) { err.textContent = "最多 " + MAX_PIDS + " 个 PID"; err.classList.remove("hidden"); return; }
      body.target_value = pids;
    } else if (mode === "name_filter") {
      body.target_value = { keyword: f.keyword.value.trim() };
    } else {
      body.target_value = { top_n: parseInt(f.top_n.value, 10) || 10, sort: f.sort.value };
    }
    var sm = f.stopMode.value;
    body.duration_sec = sm === "manual" ? null : (sm === "custom" ? parseInt(f.customSec.value, 10) : parseInt(sm, 10));
    body.stop_on_all_exited = mode !== "top_n" && f.stopOnAllExited.checked;
    api("POST", "/api/recordings", body).then(function (t) {
      $("modal").classList.add("hidden");
      toast("录制已开始：" + t.name);
      switchTab("recs");
    }).catch(function (e) { err.textContent = e.message; err.classList.remove("hidden"); });
  }

  // ---------- tabs ----------
  function switchTab(name) {
    document.querySelectorAll(".tab").forEach(function (b) {
      b.classList.toggle("active", b.getAttribute("data-tab") === name);
    });
    $("tab-procs").classList.toggle("hidden", name !== "procs");
    $("tab-recs").classList.toggle("hidden", name !== "recs");
    if (name === "recs") { loadRecs(); }
  }

  // ---------- events ----------
  function bind() {
    document.querySelectorAll(".tab").forEach(function (b) {
      b.addEventListener("click", function () { switchTab(b.getAttribute("data-tab")); });
    });
    $("search").addEventListener("input", function () { state.q = this.value; renderProcs(); });
    $("ppidFilter").addEventListener("input", function () { state.ppid = this.value; renderProcs(); });
    $("treeMode").addEventListener("change", function () { state.tree = this.checked; renderProcs(); });
    $("refreshSel").addEventListener("change", function () { state.refreshMs = parseInt(this.value, 10); setTimer(); });
    $("refreshNow").addEventListener("click", refresh);
    document.querySelectorAll("#procTable th.sortable").forEach(function (th) {
      th.addEventListener("click", function () {
        var key = th.getAttribute("data-sort");
        var first = key === "pid" ? "asc" : "desc";
        var second = key === "pid" ? "desc" : "asc";
        if (state.sort !== key) {
          state.sort = key; state.order = first;
        } else if (state.order === first) {
          state.order = second;
        } else {
          state.sort = ""; state.order = "";
        }
        refresh();
      });
    });
    $("procBody").addEventListener("click", function (ev) {
      var t = ev.target;
      if (t.tagName === "INPUT" && t.type === "checkbox") {
        var pid = parseInt(t.getAttribute("data-pid"), 10);
        if (t.checked) {
          if (Object.keys(state.selected).length >= MAX_PIDS) { t.checked = false; toast("最多勾选 " + MAX_PIDS + " 个进程", true); return; }
          state.selected[pid] = true;
        } else { delete state.selected[pid]; }
        updateSelInfo();
        return;
      }
      var tr = t.closest("tr[data-pid]");
      if (tr) { openDetail(parseInt(tr.getAttribute("data-pid"), 10)); }
    });
    $("chkAll").addEventListener("change", function () {
      if (this.checked) {
        visibleProcs().slice(0, MAX_PIDS).forEach(function (item) {
          if (Object.keys(state.selected).length < MAX_PIDS) { state.selected[item.proc.pid] = true; }
        });
      } else { state.selected = {}; }
      renderProcs();
    });
    $("clearSel").addEventListener("click", function () { state.selected = {}; $("chkAll").checked = false; renderProcs(); });
    $("recordSel").addEventListener("click", function () { openModal(Object.keys(state.selected).map(Number)); });
    $("dClose").addEventListener("click", closeDetail);
    $("dChildren").addEventListener("click", function (ev) {
      var li = ev.target.closest("li[data-pid]");
      if (li) { openDetail(parseInt(li.getAttribute("data-pid"), 10)); }
    });
    $("dFilterChildren").addEventListener("click", function () {
      if (state.detailPid == null) { return; }
      state.ppid = String(state.detailPid);
      state.tree = true;
      $("ppidFilter").value = state.ppid;
      $("treeMode").checked = true;
      renderProcs();
    });
    $("dRecord").addEventListener("click", function () { if (state.detailPid != null) { openModal([state.detailPid]); } });
    $("newRec").addEventListener("click", function () { openModal(Object.keys(state.selected).map(Number)); });
    $("reloadRecs").addEventListener("click", loadRecs);
    $("recBody").addEventListener("click", function (ev) {
      var b = ev.target.closest("button[data-act]");
      if (b) { recAction(b.getAttribute("data-act"), parseInt(b.getAttribute("data-id"), 10)); }
    });
    $("pbClose").addEventListener("click", function () { $("playback").classList.add("hidden"); state.playbackId = null; });
    $("recForm").addEventListener("change", syncForm);
    $("recForm").addEventListener("submit", submitForm);
    $("cancelRec").addEventListener("click", function () { $("modal").classList.add("hidden"); });
    document.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape") { $("modal").classList.add("hidden"); }
    });
  }

  bind();
  refresh();
  setTimer();
  loadRecs();
})();
