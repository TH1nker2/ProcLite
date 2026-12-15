/* ProcLite native canvas line chart (no external libraries).
 * Shared by the web UI and the offline HTML report.
 * Usage: PLChart.draw(canvas, {series:[{name, color, points:[[x, y], ...]}],
 *                              xFormat: fn, yFormat: fn, yLabel: "CPU %"})
 */
(function (global) {
  "use strict";

  var PALETTE = ["#2563eb", "#dc2626", "#16a34a", "#d97706", "#7c3aed", "#0891b2",
    "#db2777", "#65a30d", "#ea580c", "#4f46e5", "#0d9488", "#b91c1c",
    "#9333ea", "#ca8a04", "#2dd4bf", "#f43f5e", "#84cc16", "#06b6d4", "#a855f7", "#f59e0b"];

  function color(i) { return PALETTE[i % PALETTE.length]; }

  function niceMax(v) {
    if (!(v > 0)) { return 1; }
    var p = Math.pow(10, Math.floor(Math.log(v) / Math.LN10));
    var steps = [1, 2, 2.5, 5, 10];
    for (var i = 0; i < steps.length; i++) {
      if (steps[i] * p >= v) { return steps[i] * p; }
    }
    return 10 * p;
  }

  function defaultFormat(v) {
    return Math.abs(v) >= 100 ? v.toFixed(0) : v.toFixed(1);
  }

  function render(canvas, state, hoverX) {
    var opts = state.opts;
    var dpr = global.devicePixelRatio || 1;
    var w = canvas.clientWidth || 600;
    var h = canvas.clientHeight || 220;
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
    }
    var ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    ctx.font = "11px system-ui, -apple-system, sans-serif";

    var allSeries = opts.series || [];
    var series = opts.activePid == null ? allSeries : allSeries.filter(function (s) {
      return s.pid == null || s.pid === opts.activePid;
    });
    var xMin = Infinity, xMax = -Infinity, yMax = 0;
    series.forEach(function (s) {
      s.points.forEach(function (p) {
        if (p[0] < xMin) { xMin = p[0]; }
        if (p[0] > xMax) { xMax = p[0]; }
        if (p[1] > yMax) { yMax = p[1]; }
      });
    });
    var pad = { l: 52, r: 12, t: 12, b: 24 };
    var pw = w - pad.l - pad.r, ph = h - pad.t - pad.b;
    var xf = opts.xFormat || defaultFormat;
    var yf = opts.yFormat || defaultFormat;

    if (!isFinite(xMin)) {
      ctx.fillStyle = "#94a3b8";
      ctx.textAlign = "center";
      ctx.fillText("No data", w / 2, h / 2);
      state.layout = null;
      return;
    }
    if (xMax === xMin) { xMax = xMin + 1; }
    yMax = niceMax(yMax * 1.05);
    function sx(x) { return pad.l + (x - xMin) / (xMax - xMin) * pw; }
    function sy(y) { return pad.t + ph - y / yMax * ph; }

    ctx.strokeStyle = "#e2e8f0";
    ctx.fillStyle = "#64748b";
    ctx.lineWidth = 1;
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    for (var i = 0; i <= 4; i++) {
      var yv = yMax * i / 4, yy = Math.round(sy(yv)) + 0.5;
      ctx.beginPath(); ctx.moveTo(pad.l, yy); ctx.lineTo(w - pad.r, yy); ctx.stroke();
      ctx.fillText(yf(yv), pad.l - 6, yy);
    }
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    var ticks = Math.max(2, Math.min(6, Math.floor(pw / 90)));
    for (var j = 0; j <= ticks; j++) {
      var xv = xMin + (xMax - xMin) * j / ticks;
      ctx.fillText(xf(xv), sx(xv), pad.t + ph + 6);
    }
    if (opts.yLabel) {
      ctx.save();
      ctx.textAlign = "left";
      ctx.fillStyle = "#475569";
      ctx.fillText(opts.yLabel, pad.l + 4, pad.t);
      ctx.restore();
    }

    series.forEach(function (s, idx) {
      ctx.strokeStyle = s.color || color(idx);
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      s.points.forEach(function (p, k) {
        if (k === 0) { ctx.moveTo(sx(p[0]), sy(p[1])); } else { ctx.lineTo(sx(p[0]), sy(p[1])); }
      });
      ctx.stroke();
      if (s.points.length === 1) {
        ctx.fillStyle = ctx.strokeStyle;
        ctx.beginPath(); ctx.arc(sx(s.points[0][0]), sy(s.points[0][1]), 2.5, 0, Math.PI * 2); ctx.fill();
      }
    });
    state.layout = { pad: pad, pw: pw, xMin: xMin, xMax: xMax, sx: sx, sy: sy };

    if (hoverX == null) { return; }
    var xVal = xMin + (hoverX - pad.l) / pw * (xMax - xMin);
    var lines = [], target = null;
    series.forEach(function (s, idx) {
      var best = null;
      s.points.forEach(function (p) {
        if (best === null || Math.abs(p[0] - xVal) < Math.abs(best[0] - xVal)) { best = p; }
      });
      if (best) {
        if (target === null || Math.abs(best[0] - xVal) < Math.abs(target - xVal)) { target = best[0]; }
        lines.push({ c: s.color || color(idx), t: s.name + ": " + yf(best[1]), p: best });
      }
    });
    if (target === null) { return; }
    var gx = Math.round(sx(target)) + 0.5;
    ctx.strokeStyle = "#94a3b8";
    ctx.setLineDash([3, 3]);
    ctx.beginPath(); ctx.moveTo(gx, pad.t); ctx.lineTo(gx, pad.t + ph); ctx.stroke();
    ctx.setLineDash([]);
    lines.forEach(function (l) {
      ctx.fillStyle = l.c;
      ctx.beginPath(); ctx.arc(sx(l.p[0]), sy(l.p[1]), 3, 0, Math.PI * 2); ctx.fill();
    });
    var title = xf(target);
    var shown = lines.slice(0, 12);
    if (lines.length > 12) { shown.push({ c: "#64748b", t: "... +" + (lines.length - 12) }); }
    var bw = ctx.measureText(title).width;
    shown.forEach(function (l) { bw = Math.max(bw, ctx.measureText(l.t).width + 14); });
    bw += 14;
    var bh = 16 * (shown.length + 1) + 8;
    var bx = gx + 10;
    if (bx + bw > w) { bx = gx - 10 - bw; }
    var by = pad.t + 4;
    ctx.fillStyle = "rgba(15,23,42,0.88)";
    ctx.fillRect(bx, by, bw, bh);
    ctx.textAlign = "left";
    ctx.textBaseline = "top";
    ctx.fillStyle = "#f8fafc";
    ctx.fillText(title, bx + 7, by + 6);
    shown.forEach(function (l, k) {
      var ly = by + 6 + 16 * (k + 1);
      ctx.fillStyle = l.c;
      ctx.fillRect(bx + 7, ly + 2, 8, 8);
      ctx.fillStyle = "#f8fafc";
      ctx.fillText(l.t, bx + 21, ly);
    });
  }

  function draw(canvas, opts) {
    var state = canvas._plchart;
    if (!state) {
      state = { opts: opts, layout: null };
      canvas._plchart = state;
      canvas.addEventListener("mousemove", function (ev) {
        var rect = canvas.getBoundingClientRect();
        var x = ev.clientX - rect.left;
        var L = state.layout;
        render(canvas, state, L && x >= L.pad.l && x <= L.pad.l + L.pw ? x : null);
      });
      canvas.addEventListener("mouseleave", function () { render(canvas, state, null); });
    }
    state.opts = opts;
    render(canvas, state, null);
  }

  function legend(container, series, onPick, activePid) {
    container.innerHTML = "";
    series.forEach(function (s, idx) {
      var item = document.createElement("span");
      item.className = "pl-legend-item";
      if (onPick) {
        item.className += " clickable";
        if (activePid != null) {
          item.className += (s.pid === activePid) ? " active" : " dim";
        }
        item.title = (activePid === s.pid) ? "点击恢复显示全部进程" : "点击只显示该进程";
        item.addEventListener("click", function () { onPick(s.pid); });
      }
      var sw = document.createElement("i");
      sw.style.background = s.color || color(idx);
      item.appendChild(sw);
      item.appendChild(document.createTextNode(s.name));
      container.appendChild(item);
    });
  }

  function timeFormat(ts) {
    var d = new Date(ts * 1000);
    function p(n) { return (n < 10 ? "0" : "") + n; }
    return p(d.getHours()) + ":" + p(d.getMinutes()) + ":" + p(d.getSeconds());
  }

  /* Group flat samples [{ts,pid,name,...}] into per-PID series.
   * Missing/null field values are skipped; an optional transform maps raw values. */
  function seriesFromSamples(samples, field, transform, subtractFirst) {
    var map = {}, order = [];
    var baseline = {};
    samples.forEach(function (s) {
      var value = s[field];
      if (value == null || (typeof value === "number" && isNaN(value))) { return; }
      if (subtractFirst) {
        if (!Object.prototype.hasOwnProperty.call(baseline, s.pid)) { baseline[s.pid] = value; }
        value = Math.max(0, value - baseline[s.pid]);
      }
      if (transform) { value = transform(value); }
      if (!map[s.pid]) { map[s.pid] = { name: "", points: [] }; order.push(s.pid); }
      if (s.name) { map[s.pid].name = s.name; }
      map[s.pid].points.push([s.ts, value]);
    });
    return order.filter(function (pid) {
      return map[pid].points.length > 0;
    }).map(function (pid, idx) {
      return { pid: pid, name: pid + " " + map[pid].name, color: color(idx), points: map[pid].points };
    });
  }

  global.PLChart = { draw: draw, legend: legend, color: color, timeFormat: timeFormat,
    seriesFromSamples: seriesFromSamples };
})(window);
