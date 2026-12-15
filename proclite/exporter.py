#!/usr/bin/env python3
"""ProcLite exporters: CSV (UTF-8 BOM), SpreadsheetML .xls and offline HTML."""

import base64
import csv
import io
import json
import os
import re
from datetime import datetime
from xml.sax.saxutils import escape

from .recorder import build_summary

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHART_JS_PATH = os.path.join(BASE_DIR, "static", "chart.js")
FAVICON_PATH = os.path.join(BASE_DIR, "static", "favicon.png")

CSV_COLUMNS = ["timestamp", "elapsed_sec", "pid", "name", "state", "cpu_percent", "rss_mb",
               "mem_percent", "threads", "io_read_bytes", "io_write_bytes"]


def iso_local(ts):
    if ts is None:
        return ""
    return datetime.fromtimestamp(ts).isoformat(timespec="seconds")


def _rows(task, samples):
    t0 = task["t0_ts"]
    for s in samples:
        yield [iso_local(s["ts"]), round(s["ts"] - t0, 3), s["pid"], s["name"], s["state"],
               s["cpu_percent"], s["rss_mb"], s["mem_percent"], s["threads"],
               s["io_read_bytes"], s["io_write_bytes"]]


def export_csv(task, samples):
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(CSV_COLUMNS)
    for row in _rows(task, samples):
        writer.writerow(["" if v is None else v for v in row])
    return buf.getvalue().encode("utf-8-sig")


def _cell(value):
    if value is None:
        return "<Cell/>"
    if isinstance(value, bool):
        value = int(value)
    if isinstance(value, (int, float)):
        return '<Cell><Data ss:Type="Number">%s</Data></Cell>' % repr(value)
    return '<Cell><Data ss:Type="String">%s</Data></Cell>' % escape(str(value))


def _row(values, style=None):
    attr = ' ss:StyleID="%s"' % style if style else ""
    return "<Row%s>%s</Row>" % (attr, "".join(_cell(v) for v in values))


def export_xls(task, samples):
    summary = build_summary(task, samples)
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<?mso-application progid="Excel.Sheet"?>',
           '<Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet" '
           'xmlns:o="urn:schemas-microsoft-com:office:office" '
           'xmlns:x="urn:schemas-microsoft-com:office:excel" '
           'xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet">',
           '<Styles><Style ss:ID="h"><Font ss:Bold="1"/></Style></Styles>',
           '<Worksheet ss:Name="Summary"><Table>']
    meta = [("task_id", task["id"]), ("name", task["name"]),
            ("target_mode", task["target_mode"]), ("target_value", task["target_value"]),
            ("status", task["status"]), ("t0", iso_local(task["t0_ts"])),
            ("t1", iso_local(task["t1_ts"])), ("duration_sec", summary["duration_sec"]),
            ("interval_sec", task["interval_sec"]), ("sample_count", task["sample_count"]),
            ("row_count", summary["row_count"])]
    for key, value in meta:
        out.append(_row([key, value]))
    out.append(_row([]))
    out.append(_row(["pid", "name", "points", "avg_cpu_percent", "peak_cpu_percent",
                     "avg_rss_mb", "peak_rss_mb"], "h"))
    for p in summary["processes"]:
        out.append(_row([p["pid"], p["name"], p["points"], p["avg_cpu_percent"],
                         p["peak_cpu_percent"], p["avg_rss_mb"], p["peak_rss_mb"]]))
    out.append('</Table></Worksheet><Worksheet ss:Name="Samples"><Table>')
    out.append(_row(CSV_COLUMNS, "h"))
    for row in _rows(task, samples):
        out.append(_row(row))
    out.append("</Table></Worksheet></Workbook>")
    return "\n".join(out).encode("utf-8")


def _safe_json(data):
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return text.replace("</", "<\\/").replace("<!--", "<\\!--")


REPORT_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ProcLite Report - __TITLE__</title>
<link rel="icon" type="image/png" href="__FAVICON__">
<style>
body{margin:0;font-family:system-ui,-apple-system,"Segoe UI","Microsoft YaHei",sans-serif;background:#f1f5f9;color:#0f172a}
header{background:#0f172a;color:#f8fafc;padding:14px 24px}
header h1{margin:0;font-size:18px}
header p{margin:4px 0 0;font-size:12px;color:#94a3b8}
main{padding:16px 24px;max-width:1280px;margin:0 auto}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px}
.card{background:#fff;border-radius:8px;padding:12px 14px;box-shadow:0 1px 2px rgba(0,0,0,.06)}
.card .k{font-size:12px;color:#64748b}.card .v{font-size:18px;font-weight:600;margin-top:4px}
section{background:#fff;border-radius:8px;padding:14px;margin-top:14px;box-shadow:0 1px 2px rgba(0,0,0,.06)}
h2{font-size:15px;margin:0 0 10px}
canvas{width:100%;height:280px;display:block}
.pl-legend-item{display:inline-flex;align-items:center;margin:4px 12px 0 0;font-size:12px}
.pl-legend-item i{width:10px;height:10px;border-radius:2px;margin-right:5px;display:inline-block}
.pl-legend-item.clickable{cursor:pointer;user-select:none;border-radius:4px;padding:2px 4px}
.pl-legend-item.clickable:hover{background:#f1f5f9}
.pl-legend-item.active{font-weight:600;background:#e2e8f0}
.pl-legend-item.dim{opacity:.4}
.hint{font-size:12px;color:#64748b;margin:10px 0 0}
table{border-collapse:collapse;width:100%;font-size:12px}
th,td{border-bottom:1px solid #e2e8f0;padding:4px 8px;text-align:right;white-space:nowrap}
th{background:#f8fafc;position:sticky;top:0}
td.l,th.l{text-align:left}
.scroll{max-height:480px;overflow:auto}
details summary{cursor:pointer;font-weight:600;font-size:15px}
</style>
</head>
<body>
<header><h1>ProcLite 录制报告：<span id="title"></span></h1><p id="sub"></p></header>
<main>
<div class="cards" id="cards"></div>
<p class="hint">提示：点击图表下方图例中的进程名，可隐藏其他进程只显示所选进程；再次点击恢复显示全部进程。</p>
<section><h2>CPU (%) 随时间变化（单核满载 = 100%）</h2><canvas id="cpu"></canvas><div id="cpuLegend"></div></section>
<section><h2>物理内存 RSS (MB) 随时间变化（top 口径）</h2><canvas id="rss"></canvas><div id="rssLegend"></div></section>
<section><h2>私有内存 (MB) 随时间变化（任务管理器口径）</h2><canvas id="private"></canvas><div id="privateLegend"></div></section>
<section><h2>磁盘读 I/O (KB) 随时间变化（录制期间累计增量）</h2><canvas id="ioRead"></canvas><div id="ioReadLegend"></div></section>
<section><h2>磁盘写 I/O (KB) 随时间变化（录制期间累计增量）</h2><canvas id="ioWrite"></canvas><div id="ioWriteLegend"></div></section>
<section><h2>进程统计</h2><div class="scroll"><table id="stats"></table></div></section>
<section><details><summary>采样明细（<span id="rowCount"></span> 行）</summary><div class="scroll"><table id="detail"></table></div></details></section>
</main>
<script>__CHART_JS__</script>
<script id="report-data" type="application/json">__DATA__</script>
<script>
(function(){
var D=JSON.parse(document.getElementById("report-data").textContent);
function esc(s){return String(s==null?"":s).replace(/[&<>"]/g,function(c){return{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c];});}
var ST={R:"运行中 (R)",S:"休眠 (S)",D:"不可中断 (D)",Z:"僵尸 (Z)",T:"已停止 (T)",t:"调试暂停 (t)",I:"空闲 (I)",X:"已死亡 (X)",x:"已死亡 (x)",EXITED:"已退出"};
function fmtSt(s){return ST[s]||s||"-";}
function fmtTs(ts){if(ts==null)return "-";var d=new Date(ts*1000);function p(n){return(n<10?"0":"")+n;}return d.getFullYear()+"-"+p(d.getMonth()+1)+"-"+p(d.getDate())+" "+p(d.getHours())+":"+p(d.getMinutes())+":"+p(d.getSeconds());}
var t=D.task,s=D.summary;
document.getElementById("title").textContent=t.name;
document.getElementById("sub").textContent="任务 #"+t.id+" · 模式 "+t.target_mode+" "+t.target_value+" · 状态 "+t.status+" · 导出于 "+D.generated_at;
function mbf(v){return v==null?"N/A":Number(v).toFixed(2);}
function bytesKb(v){return v==null?"N/A":(v/1024).toFixed(2);}
var peakCpu=0,peakRss=0,peakCpuName="-",peakRssName="-",peakPriv=null,peakPrivName="-",ioReadTotal=0,ioWriteTotal=0,hasIo=false;
s.processes.forEach(function(p){if(p.peak_cpu_percent>=peakCpu){peakCpu=p.peak_cpu_percent;peakCpuName=p.pid+" "+p.name;}if(p.peak_rss_mb>=peakRss){peakRss=p.peak_rss_mb;peakRssName=p.pid+" "+p.name;}if(p.peak_private_mb!=null&&(peakPriv===null||p.peak_private_mb>=peakPriv)){peakPriv=p.peak_private_mb;peakPrivName=p.pid+" "+p.name;}if(p.io_read_total_bytes!=null){hasIo=true;ioReadTotal+=p.io_read_total_bytes;}if(p.io_write_total_bytes!=null){hasIo=true;ioWriteTotal+=p.io_write_total_bytes;}});
var cards=[["开始 t0",fmtTs(s.t0_ts)],["结束 t1",fmtTs(s.t1_ts)],["持续时长",s.duration_sec.toFixed(1)+" s"],["采样间隔 / 轮次",s.interval_sec+" s / "+s.sample_count],["峰值 CPU (%)",peakCpu.toFixed(2)+"% ("+peakCpuName+")"],["峰值物理内存 (RSS)",peakRss.toFixed(2)+" MB ("+peakRssName+")"],["峰值私有内存",peakPriv==null?"N/A":peakPriv.toFixed(2)+" MB ("+peakPrivName+")"],["磁盘读合计",hasIo?(ioReadTotal/1024).toFixed(2)+" KB":"N/A"],["磁盘写合计",hasIo?(ioWriteTotal/1024).toFixed(2)+" KB":"N/A"]];
document.getElementById("cards").innerHTML=cards.map(function(c){return '<div class="card"><div class="k">'+esc(c[0])+'</div><div class="v">'+esc(c[1])+'</div></div>';}).join("");
var activePid=null;
function onPick(pid){activePid=(activePid===pid)?null:pid;drawAll();}
function chart(id,field,label,transform,subtractFirst){var series=PLChart.seriesFromSamples(D.samples,field,transform,subtractFirst);PLChart.draw(document.getElementById(id),{series:series,xFormat:PLChart.timeFormat,yLabel:label,activePid:activePid});PLChart.legend(document.getElementById(id+"Legend"),series,onPick,activePid);}
var toKb=function(v){return v/1024;};
function drawAll(){chart("cpu","cpu_percent","CPU (%)");chart("rss","rss_mb","物理内存 RSS MB");chart("private","private_mb","私有内存 MB");chart("ioRead","io_read_bytes","磁盘读 I/O KB",toKb,true);chart("ioWrite","io_write_bytes","磁盘写 I/O KB",toKb,true);}
drawAll();window.addEventListener("resize",drawAll);
var sh='<tr><th>PID</th><th class="l">进程名</th><th>点数</th><th>平均 CPU (%)</th><th>峰值 CPU (%)</th><th>平均物理内存 MB</th><th>峰值物理内存 MB</th><th>平均私有内存 MB</th><th>峰值私有内存 MB</th><th>磁盘读 (KB)</th><th>磁盘写 (KB)</th></tr>';
s.processes.forEach(function(p){sh+="<tr><td>"+p.pid+'</td><td class="l">'+esc(p.name)+"</td><td>"+p.points+"</td><td>"+p.avg_cpu_percent+"</td><td>"+p.peak_cpu_percent+"</td><td>"+p.avg_rss_mb+"</td><td>"+p.peak_rss_mb+"</td><td>"+mbf(p.avg_private_mb)+"</td><td>"+mbf(p.peak_private_mb)+"</td><td>"+bytesKb(p.io_read_total_bytes)+"</td><td>"+bytesKb(p.io_write_total_bytes)+"</td></tr>";});
document.getElementById("stats").innerHTML=sh;
document.getElementById("rowCount").textContent=D.samples.length;
var rows=['<tr><th class="l">时间</th><th>elapsed_sec</th><th>PID</th><th class="l">进程名</th><th class="l">状态</th><th>CPU (%)</th><th>物理内存 MB</th><th>私有内存 MB</th><th>内存占比 (%)</th><th>线程</th><th>IO 读 (KB)</th><th>IO 写 (KB)</th></tr>'];
D.samples.forEach(function(r){rows.push('<tr><td class="l">'+fmtTs(r.ts)+"</td><td>"+(r.ts-s.t0_ts).toFixed(3)+"</td><td>"+r.pid+'</td><td class="l">'+esc(r.name)+'</td><td class="l">'+esc(fmtSt(r.state))+"</td><td>"+r.cpu_percent+"</td><td>"+r.rss_mb+"</td><td>"+(r.private_mb==null?"N/A":r.private_mb)+"</td><td>"+r.mem_percent+"</td><td>"+r.threads+"</td><td>"+bytesKb(r.io_read_bytes)+"</td><td>"+bytesKb(r.io_write_bytes)+"</td></tr>");});
document.getElementById("detail").innerHTML=rows.join("");
})();
</script>
</body>
</html>
"""


def export_html(task, samples):
    summary = build_summary(task, samples)
    with open(CHART_JS_PATH, "r", encoding="utf-8") as fh:
        chart_js = fh.read().replace("</script", "<\\/script")
    try:
        with open(FAVICON_PATH, "rb") as fh:
            favicon = "data:image/png;base64," + base64.b64encode(fh.read()).decode("ascii")
    except OSError:
        favicon = "data:,"
    data = {"task": task, "summary": summary, "samples": samples,
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    values = {"__TITLE__": escape(task["name"]), "__CHART_JS__": chart_js,
              "__FAVICON__": favicon, "__DATA__": _safe_json(data)}
    # Single pass so user-provided text can never inject another placeholder.
    html = re.sub(r"__TITLE__|__CHART_JS__|__FAVICON__|__DATA__", lambda m: values[m.group(0)],
                  REPORT_TEMPLATE)
    return html.encode("utf-8")


EXPORTERS = {
    "csv": (export_csv, "text/csv; charset=utf-8"),
    "xls": (export_xls, "application/vnd.ms-excel"),
    "html": (export_html, "text/html; charset=utf-8"),
}


def export(task, samples, fmt):
    """Return (bytes, content_type, filename) or raise KeyError for bad format."""
    func, ctype = EXPORTERS[fmt]
    # Keep the download filename pure ASCII so it is always safe in an HTTP header.
    safe = "".join(c if (ord(c) < 128 and (c.isalnum() or c in "-_")) else "_"
                   for c in task["name"]).strip("_") or "recording"
    filename = "proclite_%d_%s.%s" % (task["id"], safe, fmt)
    return func(task, samples), ctype, filename
