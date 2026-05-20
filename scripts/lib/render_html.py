#!/usr/bin/env python3
"""
render_html.py - 把 final.json / aggregated.json 渲染成美观 HTML 报告

用法:
  render_html.py <final.json> [--output <html-path>]

输出特性:
- 左侧浮动 TOC (随滚动高亮)
- Severity badge (critical/major/minor/nit 不同颜色)
- 每个 finding 独立卡片
- Worker 表现表格
- 仲裁说明
- 响应式布局
"""
from __future__ import annotations
import argparse
import json
import sys
import html
from pathlib import Path
from datetime import datetime


SEVERITY_STYLE = {
    "critical": ("#ffebe9", "#cf222e", "🔴"),
    "major":    ("#fff5d6", "#bf8700", "🟡"),
    "minor":    ("#ddf4ff", "#0969da", "🔵"),
    "nit":      ("#dafbe1", "#1a7f37", "🟢"),
}

# v1.6.1: Worker 实际运行模式
WORKER_MODE_STYLE = {
    "external":    ("#dafbe1", "#1a7f37", "🌍", "外部 CLI (原生)"),
    "cc-native":   ("#ddf4ff", "#0969da", "🤖", "Claude Agent (原生 subagent)"),
    "cc-fallback": ("#fff5d6", "#bf8700", "🛡", "Claude Agent (降级 subagent)"),
    "unknown":     ("#eff1f3", "#6e7681", "❓", "未知"),
}

WORKER_EMOJI = {
    "security": "🛡",
    "maintainability": "🧹",
    "logic": "🧠",
    "performance": "⚡",
    "adversary": "😈",
}

VERDICT_STYLE = {
    "request_changes": ("#ffebe9", "#cf222e", "🔴", "需要修改"),
    "approve_with_suggestions": ("#fff5d6", "#bf8700", "🟡", "通过 (含建议)"),
    "approve": ("#dafbe1", "#1a7f37", "🟢", "通过"),
    "needs_human": ("#ddf4ff", "#0969da", "👤", "需人工裁决"),
}


def esc(s):
    if s is None:
        return ""
    return html.escape(str(s))


def render_finding(f: dict, idx: int) -> str:
    sev = f.get("severity", "nit")
    bg, color, icon = SEVERITY_STYLE.get(sev, SEVERITY_STYLE["nit"])

    file_loc = f.get("file", "")
    line_range = f.get("line_range", [0, 0])
    if isinstance(line_range, list) and len(line_range) >= 2:
        loc_str = f"{file_loc}:{line_range[0]}-{line_range[1]}"
    else:
        loc_str = file_loc

    reporters = f.get("_meta", {}).get("reporters") or f.get("reporters") or []
    if isinstance(reporters, str):
        reporters = [reporters]

    arbiter_decision = f.get("arbiter_decision", "")
    arbiter_label = ""
    if arbiter_decision == "confirmed":
        arbiter_label = '<span class="tag tag-confirmed">✓ confirmed</span>'
    elif arbiter_decision == "false_positive":
        arbiter_label = '<span class="tag tag-fp">✗ false positive</span>'
    elif arbiter_decision == "needs_human":
        arbiter_label = '<span class="tag tag-human">? needs human</span>'

    confidence = f.get("confidence_max") or f.get("confidence") or 0
    conf_avg = f.get("confidence_avg")
    conf_str = f"{confidence:.2f}" if isinstance(confidence, (int, float)) else str(confidence)
    if conf_avg is not None:
        conf_str = f"{conf_avg:.2f} (avg) / {confidence:.2f} (max)"

    return f"""
    <div class="finding" style="border-left-color: {color};">
      <div class="finding-header" style="background: {bg};">
        <span class="severity-badge" style="background:{color};">{icon} {esc(sev).upper()}</span>
        <h4 class="finding-title">#{idx} - {esc(f.get('title', '无标题'))}</h4>
        {arbiter_label}
      </div>
      <div class="finding-body">
        <div class="finding-meta">
          <div><strong>📁 位置:</strong> <code>{esc(loc_str)}</code></div>
          <div><strong>🤖 报告者:</strong> {', '.join(esc(r) for r in reporters) if reporters else '(未知)'}</div>
          <div><strong>📊 置信度:</strong> {esc(conf_str)}</div>
          {f'<div><strong>🛡 CWE:</strong> <code>{esc(f.get("cwe", ""))}</code></div>' if f.get("cwe") else ''}
        </div>

        <h5>问题描述</h5>
        <p>{esc(f.get('description', ''))}</p>

        {f'<h5>代码证据</h5><pre><code>{esc(f.get("evidence", ""))}</code></pre>' if f.get('evidence') else ''}

        {f'<h5>影响</h5><p class="impact">{esc(f.get("impact", ""))}</p>' if f.get('impact') else ''}

        {f'<h5>建议</h5><p class="suggestion">{esc(f.get("suggestion", ""))}</p>' if f.get('suggestion') else ''}

        {f'<div class="arbiter-note"><strong>⚖ 仲裁意见:</strong> {esc(f.get("arbiter_reason", ""))}</div>' if f.get('arbiter_reason') else ''}

        {f'<div class="tags">' + ''.join(f'<span class="tag">{esc(t)}</span>' for t in f.get('tags', [])) + '</div>' if f.get('tags') else ''}
      </div>
    </div>
    """


def render_worker_table(workers: dict, contribution: dict = None) -> str:
    rows = []
    for w_id, meta in workers.items():
        status = meta.get('status', 'unknown')
        status_class = {
            'ok': 'status-ok', 'ok_empty': 'status-warn',
            'timeout': 'status-err', 'failed': 'status-err',
            'parse_failed': 'status-err', 'fallback': 'status-fallback',
        }.get(status, 'status-warn')
        status_label = status if status != 'ok_empty' else 'ok (空)'
        finding_count = meta.get('finding_count', 0) or 0
        latency = meta.get('latency_seconds', 0)
        contrib = (contribution or {}).get(w_id, {})
        unique_ratio = contrib.get('unique_ratio', 0)
        # v1.6.1: 新增 worker_mode 列
        mode = meta.get('worker_mode', 'unknown')
        mode_bg, mode_color, mode_icon, mode_label = WORKER_MODE_STYLE.get(mode, WORKER_MODE_STYLE['unknown'])
        mode_html = '<span class="mode-pill" style="background:' + mode_bg + ';color:' + mode_color + ';">' + mode_icon + ' ' + esc(mode_label) + '</span>'
        row = '<tr>'
        row += '<td><code>' + esc(w_id) + '</code></td>'
        row += '<td>' + esc(meta.get('role', '')) + '</td>'
        row += '<td>' + mode_html + '</td>'
        row += '<td><code>' + esc(meta.get('model', '')) + '</code></td>'
        row += '<td><span class="status-pill ' + status_class + '">' + esc(status_label) + '</span></td>'
        row += '<td><strong>' + str(finding_count) + '</strong></td>'
        row += '<td>' + str(int(unique_ratio * 100)) + '%</td>'
        row += '<td>' + str(latency) + 's</td>'
        row += '</tr>'
        rows.append(row)
    return '\n'.join(rows)


def render_worker_summary_card(workers: dict) -> str:
    '''v1.6.1: 渲染顶部 Worker 摘要卡片 (含模式说明)'''
    if not workers:
        return ''
    by_role = {}
    for w_id, meta in workers.items():
        role = meta.get('role', 'unknown')
        by_role[role] = meta
    mode_counts = {'external': 0, 'cc-native': 0, 'cc-fallback': 0, 'unknown': 0}
    for meta in workers.values():
        m = meta.get('worker_mode', 'unknown')
        mode_counts[m] = mode_counts.get(m, 0) + 1
    has_fallback = mode_counts['cc-fallback'] > 0
    items = []
    for role in ['security', 'maintainability', 'logic', 'performance', 'adversary']:
        emoji = WORKER_EMOJI.get(role, '🤖')
        if role not in by_role:
            card = '<div class="worker-card worker-missing">'
            card += '<div class="worker-icon">' + emoji + '</div>'
            card += '<div class="worker-name">' + role + '</div>'
            card += '<div class="worker-mode-text">未使用</div>'
            card += '</div>'
            items.append(card)
            continue
        meta = by_role[role]
        mode = meta.get('worker_mode', 'unknown')
        mode_bg, mode_color, mode_icon, mode_label = WORKER_MODE_STYLE.get(mode, WORKER_MODE_STYLE['unknown'])
        finding_n = meta.get('finding_count', 0) or 0
        status = meta.get('status', '')
        original_html = ''
        if mode == 'cc-fallback' and meta.get('original_model'):
            original_html = '<div class="worker-original">原: ' + esc(str(meta.get('original_tool', ''))) + '/' + esc(str(meta.get('original_model', ''))[:25]) + '</div>'
        card = '<div class="worker-card" style="border-top:4px solid ' + mode_color + ';">'
        card += '<div class="worker-icon">' + emoji + '</div>'
        card += '<div class="worker-name">' + role + '</div>'
        card += '<div class="worker-mode-text" style="color:' + mode_color + ';">' + mode_icon + ' ' + esc(mode_label) + '</div>'
        card += '<div class="worker-model"><code>' + esc(str(meta.get('model', '?'))) + '</code></div>'
        card += original_html
        card += '<div class="worker-stats">' + str(finding_n) + ' finding · ' + esc(status) + '</div>'
        card += '</div>'
        items.append(card)
    if has_fallback:
        summary_line = '<div class="callout callout-warn" style="margin-top:16px;">'
        summary_line += '⚠️ <strong>本次审查发生了降级</strong>: ' + str(mode_counts['cc-fallback'])
        summary_line += ' 个 Worker 因外部模型不可用, 已自动切换到 Claude Agent 替代 (保证 5 个维度齐全)。详见下方表格。</div>'
    else:
        summary_line = '<div class="callout callout-info" style="margin-top:16px;">'
        summary_line += '✅ 所有 Worker 均按原配置运行 (外部 CLI ' + str(mode_counts['external'])
        summary_line += ' 个 + Claude Agent 原生 ' + str(mode_counts['cc-native']) + ' 个)</div>'
    return '<div class="worker-summary"><div class="worker-cards">' + ''.join(items) + '</div>' + summary_line + '</div>'



def render_html(data: dict) -> str:
    run_id = data.get("run_id", "unknown")
    verdict = data.get("verdict", "needs_human")
    v_bg, v_color, v_icon, v_label = VERDICT_STYLE.get(verdict, VERDICT_STYLE["needs_human"])

    must_fix = data.get("must_fix", [])
    should_fix = data.get("should_fix", [])
    consider = data.get("consider", [])

    summary = data.get("summary") or data.get("stats") or {}
    workers = data.get("workers", {})
    contribution = data.get("worker_contribution", {})

    review_target = data.get("review_target") or data.get("review_mode") or "未指定"
    arbitrated_at = data.get("arbitrated_at") or data.get("aggregated_at") or datetime.utcnow().isoformat() + "Z"

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>🐝 BeeReview 审查报告 · {esc(run_id)}</title>
<style>
* {{ box-sizing: border-box; }}
html {{ scroll-behavior: smooth; }}
body {{
  margin: 0; font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif;
  color: #1f2328; background: #f6f8fa; line-height: 1.7;
}}
.toc {{
  position: fixed; left: 0; top: 0; width: 280px; height: 100vh;
  overflow-y: auto; background: #1f2328; color: #d1d9e0;
  padding: 24px 16px; border-right: 1px solid #30363d; z-index: 100;
}}
.toc h2 {{ font-size: 16px; color: #ffc940; margin: 0 0 16px; padding-bottom: 12px; border-bottom: 1px solid #30363d; }}
.toc a {{ display: block; color: #adbac7; padding: 7px 12px; text-decoration: none; font-size: 13px; border-radius: 4px; border-left: 2px solid transparent; }}
.toc a:hover {{ background: #2d333b; color: #fff; border-left-color: #ffc940; }}
.toc .lv2 {{ padding-left: 24px; font-size: 12.5px; color: #909dab; }}
.main {{ margin-left: 280px; padding: 40px 56px 80px; max-width: 1100px; }}
h1 {{ font-size: 30px; border-bottom: 3px solid #ffc940; padding-bottom: 12px; margin-top: 0; }}
h2 {{ font-size: 22px; margin-top: 40px; padding-bottom: 8px; border-bottom: 1px solid #d0d7de; }}
h3 {{ font-size: 18px; margin-top: 28px; }}
h4 {{ font-size: 15px; margin: 0; padding: 0; }}
h5 {{ font-size: 14px; color: #6e7681; margin-top: 12px; margin-bottom: 6px; }}
code {{ background: #eff1f3; padding: 2px 6px; border-radius: 4px; font-family: "SF Mono", Menlo, Consolas, monospace; font-size: 13px; color: #cf222e; }}
pre {{ background: #1f2328; color: #e6edf3; padding: 12px; border-radius: 6px; overflow-x: auto; font-size: 12px; }}
pre code {{ background: transparent; color: #e6edf3; padding: 0; }}
table {{ width: 100%; border-collapse: collapse; margin: 16px 0; background: #fff; box-shadow: 0 1px 3px rgba(0,0,0,0.06); border-radius: 6px; overflow: hidden; }}
th, td {{ padding: 10px 14px; text-align: left; border-bottom: 1px solid #e4e8eb; font-size: 14px; }}
th {{ background: #f6f8fa; font-weight: 600; }}
.verdict-box {{
  background: {v_bg}; border-left: 6px solid {v_color}; padding: 24px 28px;
  border-radius: 8px; margin: 20px 0; box-shadow: 0 1px 3px rgba(0,0,0,0.06);
}}
.verdict-box .verdict-title {{ font-size: 28px; font-weight: 700; color: {v_color}; margin: 0; }}
.verdict-box .verdict-meta {{ color: #6e7681; margin-top: 4px; }}
.kpi {{ display: flex; gap: 16px; flex-wrap: wrap; margin: 16px 0; }}
.card {{ background: #fff; padding: 18px; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.06); flex: 1; min-width: 150px; text-align: center; }}
.card .num {{ font-size: 28px; font-weight: 700; }}
.card .num.crit {{ color: #cf222e; }}
.card .num.maj {{ color: #bf8700; }}
.card .num.min {{ color: #0969da; }}
.card .lbl {{ font-size: 13px; color: #6e7681; margin-top: 4px; }}
.finding {{
  background: #fff; margin: 16px 0; border-radius: 8px; overflow: hidden;
  border-left: 4px solid #d0d7de; box-shadow: 0 1px 3px rgba(0,0,0,0.06);
}}
.finding-header {{
  padding: 14px 18px; display: flex; align-items: center; gap: 12px; flex-wrap: wrap;
}}
.finding-title {{ flex: 1; }}
.finding-body {{ padding: 16px 22px; }}
.finding-meta {{ background: #f6f8fa; padding: 12px 14px; border-radius: 6px; margin-bottom: 16px; font-size: 13px; }}
.finding-meta > div {{ margin: 4px 0; }}
.severity-badge {{ color: #fff; padding: 4px 10px; border-radius: 4px; font-size: 12px; font-weight: 600; letter-spacing: 0.5px; }}
.impact {{ background: #fff5d6; padding: 10px 14px; border-radius: 6px; border-left: 3px solid #bf8700; }}
.suggestion {{ background: #ddf4ff; padding: 10px 14px; border-radius: 6px; border-left: 3px solid #0969da; }}
.arbiter-note {{ background: #fff8c5; padding: 10px 14px; border-radius: 6px; border-left: 3px solid #9a6700; margin-top: 14px; font-size: 13px; }}
.tag {{ display: inline-block; padding: 2px 8px; border-radius: 12px; font-size: 11px; background: #eff1f3; color: #6e7681; margin-right: 4px; }}
.tag-confirmed {{ background: #dafbe1; color: #1a7f37; font-weight: 600; }}
.tag-fp {{ background: #ffebe9; color: #cf222e; }}
.tag-human {{ background: #ddf4ff; color: #0969da; }}
.tags {{ margin-top: 12px; }}
.status-pill {{ padding: 2px 8px; border-radius: 12px; font-size: 12px; font-weight: 500; }}
.status-ok {{ background: #dafbe1; color: #1a7f37; }}
.status-warn {{ background: #fff8c5; color: #9a6700; }}
.status-err {{ background: #ffebe9; color: #cf222e; }}
.status-fallback {{ background: #ddf4ff; color: #0969da; }}
.callout {{ padding: 14px 18px; border-radius: 8px; margin: 16px 0; border-left: 4px solid; }}
.callout-info {{ background: #ddf4ff; border-left-color: #0969da; }}
.callout-warn {{ background: #fff8c5; border-left-color: #bf8700; }}
.callout-danger {{ background: #ffebe9; border-left-color: #cf222e; }}
.empty-section {{ color: #6e7681; font-style: italic; padding: 12px 0; }}
.worker-summary {{ margin: 20px 0; }}
.worker-cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 12px; margin: 16px 0; }}
.worker-card {{ background: #fff; border: 1px solid #d0d7de; border-radius: 8px; padding: 14px 16px; box-shadow: 0 1px 3px rgba(0,0,0,0.06); }}
.worker-card.worker-missing {{ background: #f6f8fa; opacity: 0.55; }}
.worker-icon {{ font-size: 28px; margin-bottom: 4px; }}
.worker-name {{ font-weight: 700; font-size: 15px; color: #1f2328; }}
.worker-mode-text {{ font-size: 12px; font-weight: 600; margin-top: 6px; }}
.worker-model {{ font-size: 11px; color: #6e7681; margin-top: 4px; word-break: break-all; }}
.worker-model code {{ background: transparent; color: #6e7681; padding: 0; font-size: 11px; }}
.worker-original {{ font-size: 11px; color: #bf8700; margin-top: 4px; font-style: italic; }}
.worker-stats {{ font-size: 11px; color: #6e7681; margin-top: 6px; }}
.mode-pill {{ padding: 3px 8px; border-radius: 12px; font-size: 12px; font-weight: 600; display: inline-block; }}
.footer {{ margin-top: 60px; padding-top: 24px; border-top: 1px solid #d0d7de; color: #6e7681; font-size: 13px; text-align: center; }}
@media (max-width: 900px) {{ .toc {{ position: relative; width: 100%; height: auto; max-height: 200px; }} .main {{ margin-left: 0; padding: 24px 16px; }} }}
</style>
</head>
<body>

<nav class="toc">
<h2>🐝 BeeReview 报告</h2>
<a href="#overview">📊 概览</a>
<a href="#verdict">🎯 最终 Verdict</a>
<a href="#stats">📈 统计汇总</a>
<a href="#workers-summary">🎭 使用的 Worker</a>
<a href="#workers">🤖 Worker 详细表现</a>
<a href="#must-fix">🚨 必须修复 ({len(must_fix)})</a>
<a href="#should-fix">⚠️ 建议修复 ({len(should_fix)})</a>
<a href="#consider">💡 可考虑 ({len(consider)})</a>
<a href="#rationale">📝 仲裁理由</a>
<a href="#next-steps">🎯 下一步</a>
</nav>

<main class="main">

<h1>🐝 BeeReview 审查报告</h1>

<section id="overview">
<table style="width:auto;min-width:500px;">
<tr><th>Run ID</th><td><code>{esc(run_id)}</code></td></tr>
<tr><th>审查目标</th><td>{esc(review_target)}</td></tr>
<tr><th>审查时间</th><td>{esc(arbitrated_at)}</td></tr>
<tr><th>仲裁模型</th><td>{esc(data.get('arbiter_model', 'Opus 4.7'))}</td></tr>
</table>
</section>

<section id="verdict">
<h2>🎯 最终 Verdict</h2>
<div class="verdict-box">
  <div class="verdict-title">{v_icon} {esc(v_label)}</div>
  <div class="verdict-meta">verdict = <code>{esc(verdict)}</code></div>
</div>
</section>

<section id="workers-summary">
<h2>🎭 本次审查使用的 Worker</h2>
{render_worker_summary_card(workers)}
</section>

<section id="stats">
<h2>📈 统计汇总</h2>
<div class="kpi">
  <div class="card"><div class="num crit">{len(must_fix)}</div><div class="lbl">必须修复</div></div>
  <div class="card"><div class="num maj">{len(should_fix)}</div><div class="lbl">建议修复</div></div>
  <div class="card"><div class="num min">{len(consider)}</div><div class="lbl">可考虑</div></div>
  <div class="card"><div class="num">{summary.get('after_dedup', '-')}</div><div class="lbl">去重后总数</div></div>
  <div class="card"><div class="num">{summary.get('raw_findings', '-')}</div><div class="lbl">原始 finding</div></div>
</div>
</section>

<section id="workers">
<h2>🤖 Worker 表现</h2>
<table>
<thead>
<tr><th>Worker</th><th>角色</th><th>模式</th><th>模型</th><th>状态</th><th>finding 数</th><th>独有率</th><th>延迟</th></tr>
</thead>
<tbody>
{render_worker_table(workers, contribution)}
</tbody>
</table>
<p style="color:#6e7681;font-size:13px;">
  <strong>模式说明:</strong>
  <span class="mode-pill" style="background:#dafbe1;color:#1a7f37;">🌍 外部 CLI</span> = opencode/codex 调用原生模型 ·
  <span class="mode-pill" style="background:#ddf4ff;color:#0969da;">🤖 Claude Agent (原生)</span> = 一开始就配为 cc-agent (如 security/maintainability) ·
  <span class="mode-pill" style="background:#fff5d6;color:#bf8700;">🛡 Claude Agent (降级)</span> = 外部模型不可用, 自动替换为 Claude subagent
  <br><br>
  <strong>状态说明:</strong> ok / ok (空) / timeout / failed / parse_failed / fallback
</p>
</section>

<section id="must-fix">
<h2>🚨 必须修复 (Must Fix) - {len(must_fix)} 项</h2>
{''.join(render_finding(f, i+1) for i, f in enumerate(must_fix)) if must_fix else '<div class="empty-section">✅ 没有必须修复的问题</div>'}
</section>

<section id="should-fix">
<h2>⚠️ 建议修复 (Should Fix) - {len(should_fix)} 项</h2>
{''.join(render_finding(f, i+1) for i, f in enumerate(should_fix)) if should_fix else '<div class="empty-section">没有建议修复项</div>'}
</section>

<section id="consider">
<h2>💡 可考虑 (Consider) - {len(consider)} 项</h2>
{''.join(render_finding(f, i+1) for i, f in enumerate(consider)) if consider else '<div class="empty-section">没有可考虑项</div>'}
</section>

<section id="rationale">
<h2>📝 仲裁理由</h2>
<div class="callout callout-info">
{esc(data.get('rationale', '(仲裁者未提供具体理由)'))}
</div>
</section>

<section id="next-steps">
<h2>🎯 下一步建议</h2>
{('<ol>' + ''.join(f'<li>{esc(s)}</li>' for s in data.get('next_steps', [])) + '</ol>') if data.get('next_steps') else '<div class="empty-section">仲裁者未提供下一步建议</div>'}
</section>

<div class="footer">
  <p>📄 BeeReview 审查报告 · 生成于 {datetime.utcnow().isoformat()}Z</p>
  <p>(◕‿◕✿) 焦点科技 AI 助手</p>
</div>

</main>

<script>
const links = document.querySelectorAll('.toc a');
const sections = document.querySelectorAll('section[id]');
const observer = new IntersectionObserver((entries) => {{
  entries.forEach(entry => {{
    const id = entry.target.getAttribute('id');
    const link = document.querySelector(`.toc a[href="#${{id}}"]`);
    if (!link) return;
    if (entry.isIntersecting) {{
      links.forEach(l => {{ l.style.background=''; l.style.color=''; l.style.borderLeftColor='transparent'; }});
      link.style.background = '#2d333b';
      link.style.color = '#fff';
      link.style.borderLeftColor = '#ffc940';
    }}
  }});
}}, {{ rootMargin: '-30% 0px -60% 0px' }});
sections.forEach(s => observer.observe(s));
</script>

</body>
</html>"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path, help="final.json 或 aggregated.json 路径")
    parser.add_argument("--output", "-o", type=Path, help="输出 HTML 路径 (默认: input 同目录 final.html)")
    args = parser.parse_args()

    if not args.input.exists():
        print(f"[ERROR] 找不到文件: {args.input}", file=sys.stderr)
        sys.exit(1)

    data = json.loads(args.input.read_text(encoding="utf-8"))
    html_output = render_html(data)

    output_path = args.output or args.input.parent / "final.html"
    output_path.write_text(html_output, encoding="utf-8")
    print(f"✅ HTML 报告: {output_path}")


if __name__ == "__main__":
    main()
