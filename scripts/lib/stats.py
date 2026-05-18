#!/usr/bin/env python3
"""
stats.py - BeeReview 监控与统计

扫描历史 runs/，输出:
  - 每个 worker 的累计 finding 数 / 独有发现数 / 贡献度
  - 单次成本 / 延迟分布
  - 漏报趋势 (基于历史回测)
  - HTML 报告输出到 ~/Documents/reports/

用法:
  stats.py [--window <days>] [--output <html-file>] [--json]
"""
from __future__ import annotations
import argparse
import json
import sys
import os
from pathlib import Path
from datetime import datetime, timedelta
from collections import defaultdict


BEE_ROOT = Path(__file__).resolve().parent.parent
REPORTS_DIR = Path.home() / "Documents" / "reports"


def load_runs(window_days: int = 30) -> list[dict]:
    """加载最近 N 天的 run 数据"""
    runs_dir = BEE_ROOT / "runs"
    if not runs_dir.exists():
        return []

    cutoff = datetime.utcnow() - timedelta(days=window_days)
    runs = []
    for run_dir in sorted(runs_dir.iterdir()):
        if not run_dir.is_dir():
            continue
        agg_file = run_dir / "report" / "aggregated.json"
        if not agg_file.exists():
            continue
        try:
            data = json.loads(agg_file.read_text())
        except Exception:
            continue

        ts_str = data.get("aggregated_at", "")
        try:
            ts = datetime.fromisoformat(ts_str.replace("Z", ""))
        except Exception:
            ts = datetime.utcfromtimestamp(run_dir.stat().st_mtime)
        if ts < cutoff:
            continue

        # 读取 final.json（如果存在）
        final_file = run_dir / "report" / "final.json"
        if final_file.exists():
            try:
                final_data = json.loads(final_file.read_text())
                data["_verdict"] = final_data.get("verdict")
            except Exception:
                pass

        data["_run_dir"] = str(run_dir)
        data["_ts"] = ts
        runs.append(data)
    return runs


def compute_stats(runs: list[dict]) -> dict:
    """计算汇总指标"""
    worker_stats = defaultdict(lambda: {
        "total_runs": 0,
        "total_findings": 0,
        "unique_findings": 0,
        "ok_count": 0,
        "failed_count": 0,
        "total_latency": 0,
    })
    verdict_counts = defaultdict(int)
    total_findings_per_run = []
    severity_counts = defaultdict(int)

    for run in runs:
        verdict = run.get("_verdict") or "unknown"
        verdict_counts[verdict] += 1
        total_findings_per_run.append(run["stats"]["after_dedup"])

        for w_id, meta in run.get("workers", {}).items():
            ws = worker_stats[w_id]
            ws["total_runs"] += 1
            ws["total_findings"] += meta.get("finding_count", 0)
            ws["total_latency"] += meta.get("latency_seconds", 0) or 0
            if meta.get("status") == "ok":
                ws["ok_count"] += 1
            else:
                ws["failed_count"] += 1
            ws["role"] = meta.get("role")
            ws["model"] = meta.get("model")
            ws["tool"] = meta.get("tool")

        for w_id, c in run.get("worker_contribution", {}).items():
            worker_stats[w_id]["unique_findings"] += c.get("unique_findings", 0)

        for bucket in ("must_fix", "should_fix", "consider"):
            for f in run.get(bucket, []):
                severity_counts[f.get("severity", "unknown")] += 1

    for w_id, ws in worker_stats.items():
        ws["avg_latency_seconds"] = round(ws["total_latency"] / max(ws["total_runs"], 1), 1)
        ws["success_rate"] = round(ws["ok_count"] / max(ws["total_runs"], 1), 2)
        ws["unique_ratio"] = round(ws["unique_findings"] / max(ws["total_findings"], 1), 2)

    return {
        "total_runs": len(runs),
        "verdict_counts": dict(verdict_counts),
        "worker_stats": dict(worker_stats),
        "severity_counts": dict(severity_counts),
        "avg_findings_per_run": round(sum(total_findings_per_run) / max(len(total_findings_per_run), 1), 1),
    }


def render_html(stats: dict, window_days: int) -> str:
    rows_worker = []
    for w_id, ws in sorted(stats["worker_stats"].items(), key=lambda kv: -kv[1].get("unique_findings", 0)):
        rows_worker.append(f"""
        <tr>
          <td><code>{w_id}</code></td>
          <td>{ws.get('role','')}</td>
          <td>{ws.get('model','')}</td>
          <td>{ws.get('total_runs',0)}</td>
          <td>{ws.get('total_findings',0)}</td>
          <td><strong>{ws.get('unique_findings',0)}</strong></td>
          <td>{int(ws.get('unique_ratio',0)*100)}%</td>
          <td>{ws.get('avg_latency_seconds',0)}s</td>
          <td>{int(ws.get('success_rate',0)*100)}%</td>
        </tr>
        """)
    rows_severity = "".join(
        f"<li><strong>{k}:</strong> {v}</li>"
        for k, v in sorted(stats["severity_counts"].items(), key=lambda kv: -kv[1])
    )
    rows_verdict = "".join(
        f"<li><strong>{k}:</strong> {v}</li>"
        for k, v in sorted(stats["verdict_counts"].items(), key=lambda kv: -kv[1])
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8"><title>BeeReview 监控报告</title>
<style>
* {{ box-sizing: border-box; }}
body {{ margin:0; font-family:-apple-system,"PingFang SC",sans-serif; background:#f6f8fa; color:#1f2328; line-height:1.6; }}
.toc {{ position:fixed; left:0; top:0; width:240px; height:100vh; background:#1f2328; color:#d1d9e0; padding:24px 16px; overflow-y:auto; }}
.toc h2 {{ font-size:16px; color:#fff; margin:0 0 16px; border-bottom:1px solid #30363d; padding-bottom:12px; }}
.toc a {{ display:block; color:#adbac7; padding:8px 12px; text-decoration:none; border-radius:4px; font-size:13px; }}
.toc a:hover {{ background:#2d333b; color:#fff; }}
.main {{ margin-left:240px; padding:32px 48px 80px; max-width:1000px; }}
h1 {{ font-size:28px; border-bottom:2px solid #d0d7de; padding-bottom:12px; }}
h2 {{ font-size:20px; margin-top:32px; border-bottom:1px solid #d0d7de; padding-bottom:6px; }}
table {{ width:100%; border-collapse:collapse; background:#fff; box-shadow:0 1px 3px rgba(0,0,0,0.06); border-radius:6px; overflow:hidden; }}
th, td {{ padding:10px 14px; text-align:left; border-bottom:1px solid #e4e8eb; font-size:14px; }}
th {{ background:#f6f8fa; }}
code {{ background:#eff1f3; padding:2px 6px; border-radius:4px; }}
.kpi {{ display:flex; gap:16px; flex-wrap:wrap; margin:16px 0; }}
.card {{ background:#fff; padding:20px; border-radius:8px; box-shadow:0 1px 3px rgba(0,0,0,0.06); flex:1; min-width:180px; }}
.card .num {{ font-size:28px; font-weight:700; color:#0969da; }}
.card .lbl {{ font-size:13px; color:#6e7681; margin-top:4px; }}
</style></head><body>
<nav class="toc">
<h2>📑 目录</h2>
<a href="#summary">1. 概览</a>
<a href="#workers">2. 模型表现</a>
<a href="#severity">3. 严重程度分布</a>
<a href="#verdicts">4. Verdict 分布</a>
</nav>
<main class="main">
<h1>🐝 BeeReview 监控报告</h1>
<p style="color:#6e7681">窗口期: 最近 {window_days} 天 · 生成时间: {datetime.utcnow().isoformat()}Z</p>

<section id="summary">
<h2>1. 概览</h2>
<div class="kpi">
  <div class="card"><div class="num">{stats['total_runs']}</div><div class="lbl">总 Review 次数</div></div>
  <div class="card"><div class="num">{stats['avg_findings_per_run']}</div><div class="lbl">平均 finding 数/次</div></div>
  <div class="card"><div class="num">{sum(ws.get('unique_findings',0) for ws in stats['worker_stats'].values())}</div><div class="lbl">总独有发现</div></div>
  <div class="card"><div class="num">{len(stats['worker_stats'])}</div><div class="lbl">活跃 Worker 数</div></div>
</div>
</section>

<section id="workers">
<h2>2. 模型表现 (按独有发现降序)</h2>
<table>
<thead><tr>
  <th>Worker ID</th><th>角色</th><th>模型</th>
  <th>参与次数</th><th>总 findings</th><th>独有发现</th>
  <th>独有率</th><th>平均延迟</th><th>成功率</th>
</tr></thead>
<tbody>
{''.join(rows_worker)}
</tbody>
</table>
<p style="color:#6e7681;font-size:13px"><strong>提示:</strong> 独有率 &lt; 5% 的 worker 是冗余候选, 应考虑剔除。</p>
</section>

<section id="severity">
<h2>3. 严重程度分布</h2>
<ul>{rows_severity}</ul>
</section>

<section id="verdicts">
<h2>4. Verdict 分布</h2>
<ul>{rows_verdict}</ul>
</section>

</main></body></html>"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--window", type=int, default=30, help="窗口天数 (默认 30)")
    parser.add_argument("--output", type=Path, help="输出 HTML 路径")
    parser.add_argument("--json", action="store_true", help="同时输出 JSON")
    args = parser.parse_args()

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    runs = load_runs(args.window)
    stats = compute_stats(runs)

    out_html = args.output or REPORTS_DIR / f"{datetime.utcnow().strftime('%Y-%m-%d')}-bee-review-stats.html"
    out_html.write_text(render_html(stats, args.window), encoding="utf-8")
    print(f"✅ HTML 报告: {out_html}")

    if args.json:
        out_json = out_html.with_suffix(".json")
        # 转换 datetime 等不可序列化对象
        def default(o):
            return str(o) if isinstance(o, datetime) else o
        out_json.write_text(json.dumps(stats, ensure_ascii=False, indent=2, default=default), encoding="utf-8")
        print(f"✅ JSON 报告: {out_json}")

    print(f"📊 共 {stats['total_runs']} 次 review, {len(stats['worker_stats'])} 个 worker")


if __name__ == "__main__":
    main()
