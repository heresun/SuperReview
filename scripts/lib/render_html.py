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
from datetime import datetime, timezone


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
    "business-flow": "🔗",
}

LAYER_STYLE = {
    "controller": ("#ddf4ff", "#0969da", "🎮", "Controller 层"),
    "service":    ("#dafbe1", "#1a7f37", "⚙️", "Service 层"),
    "mapper":     ("#fff5d6", "#bf8700", "🗃", "Mapper 层"),
    "dao":        ("#fff5d6", "#bf8700", "🗃", "DAO 层"),
    "cross-layer":("#ffebe9", "#cf222e", "🔗", "跨层问题"),
    "other":      ("#eff1f3", "#6e7681", "🧩", "其他"),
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


# ============================================================
# v2.1 数据加载层: 从 final.json 反推 run-dir, 收集全部审计数据
# ============================================================

MAX_PROMPT_EMBED = 60000           # 嵌入 HTML 的 prompt 最大字符 (含 ContextBundle 后可能很长)
MAX_RAW_EMBED = 30000              # 嵌入的 CLI 原始 stdout 最大字符
MAX_CODE_BYTES = 200_000           # 抓取源码片段时单文件读取上限
MAX_FILE_BYTES_DEFAULT = 60000     # 默认嵌入文本上限 (bundle.l*.md 等)


def _safe_load_json(p: Path, warnings: list | None = None) -> dict:
    try:
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        msg = f"读取 {p.name} 失败 (文件存在但解析出错, 已降级跳过): {e}"
        print(f"[WARN] {msg}", file=sys.stderr)
        if warnings is not None:
            warnings.append(msg)
    return {}


def _safe_load_text(p: Path, max_bytes: int = MAX_FILE_BYTES_DEFAULT, warnings: list | None = None) -> tuple[str, bool]:
    """返回 (text, truncated)。"""
    try:
        if not p.exists():
            return "", False
        size = p.stat().st_size
        with p.open("r", encoding="utf-8", errors="replace") as f:
            data = f.read(max_bytes)
        return data, (size > max_bytes)
    except Exception as e:
        msg = f"读取 {p.name} 失败 (文件存在但读取出错, 已降级跳过): {e}"
        print(f"[WARN] {msg}", file=sys.stderr)
        if warnings is not None:
            warnings.append(msg)
        return "", False


def load_run_data(final_path: Path) -> dict:
    """聚合 run 目录下所有渲染所需数据。final_path 是 <run-dir>/report/final.json (或类似)。
    缺文件优雅降级 — 任何子部分缺失只影响对应章节, 不影响整体渲染。"""
    warnings: list[str] = []
    final_path = Path(final_path).expanduser().resolve()
    final = _safe_load_json(final_path, warnings)
    # 反推 run_dir = .../report/final.json 上两级
    run_dir = final_path.parent.parent if final_path.parent.name == "report" else final_path.parent

    meta = _safe_load_json(run_dir / "context" / "meta.json", warnings)
    aggregated = _safe_load_json(run_dir / "report" / "aggregated.json", warnings)
    manifest = _safe_load_json(run_dir / "manifest.json", warnings)
    lessons_diff = _safe_load_json(run_dir / "report" / "lessons_diff.json", warnings)
    bundle = _safe_load_json(run_dir / "context" / "bundle.json", warnings)

    # 关键审计文件缺失 (非解析失败, 而是根本不存在) → info 级提示, 让用户知道审计区为何降级
    if not aggregated and not (run_dir / "report" / "aggregated.json").exists():
        warnings.append("未找到 aggregated.json — 健康分/质量警示带/per-worker 审计将降级 (可能是旧版 run 或仅有 final.json)")
    if not manifest and not (run_dir / "manifest.json").exists():
        warnings.append("未找到 manifest.json — 留痕 SHA256 总账将降级")

    # 上下文 markdown (供审计层展示原文)
    l0_md, _ = _safe_load_text(run_dir / "context" / "bundle.l0.md", warnings=warnings)
    l2_md, l2_trunc = _safe_load_text(run_dir / "context" / "bundle.l2.md", MAX_PROMPT_EMBED, warnings)

    # 找所有 worker role (从 aggregated.workers 或 findings/ 推断)
    workers_meta = aggregated.get("workers") or final.get("workers") or {}
    roles: set[str] = set()
    for w in workers_meta.values():
        if w.get("role"):
            roles.add(w["role"])
    # 兼容 — 扫 findings/ 目录补全
    fdir = run_dir / "findings"
    if fdir.exists():
        for jf in fdir.glob("*.json"):
            if not jf.name.startswith("_"):
                roles.add(jf.stem)

    bundle_l1: dict[str, str] = {}
    findings_raw: dict[str, dict] = {}
    prompts_text: dict[str, dict] = {}
    raw_text: dict[str, dict] = {}
    for role in sorted(roles):
        # L1 角色定制
        t, _ = _safe_load_text(run_dir / "context" / f"bundle.l1.{role}.md")
        if t:
            bundle_l1[role] = t
        # 原始 findings (含被丢弃的也都在这里)
        f = _safe_load_json(run_dir / "findings" / f"{role}.json")
        if f:
            findings_raw[role] = f
        # 实际 prompt 与 raw stdout (嵌入审计区)
        pt, pt_tr = _safe_load_text(run_dir / "prompts" / f"{role}.prompt.txt", MAX_PROMPT_EMBED)
        if pt:
            prompts_text[role] = {"text": pt, "truncated": pt_tr}
        rt, rt_tr = _safe_load_text(run_dir / "raw" / f"{role}.stdout", MAX_RAW_EMBED)
        if rt:
            raw_text[role] = {"text": rt, "truncated": rt_tr}

    project_root_str = meta.get("project_root")
    project_root = Path(project_root_str).expanduser() if project_root_str and Path(project_root_str).expanduser().exists() else None

    return {
        "final": final,
        "aggregated": aggregated,
        "manifest": manifest,
        "meta": meta,
        "lessons_diff": lessons_diff,
        "bundle": bundle,
        "bundle_l0_md": l0_md,
        "bundle_l1_md": bundle_l1,
        "bundle_l2_md": l2_md,
        "bundle_l2_truncated": l2_trunc,
        "findings_raw": findings_raw,
        "prompts_text": prompts_text,
        "raw_text": raw_text,
        "run_dir": run_dir,
        "project_root": project_root,
        "load_warnings": warnings,
    }


def render_load_warnings(warnings: list) -> str:
    """v2.1: 数据加载告警浮现到 HTML 顶部 (无告警时不显示)。"""
    if not warnings:
        return ""
    items = ''.join(f'<li>{esc(w)}</li>' for w in warnings)
    return (f'<section id="load-warnings" style="background:#fbe9dc;border:1px solid #c95a1e;'
            f'border-left:5px solid #c95a1e;border-radius:8px;padding:14px 20px;margin:16px 0;">'
            f'<h3 style="margin:0 0 8px;font-size:15px;color:#c95a1e;">⚠️ 报告数据加载提示 '
            f'({len(warnings)} 项)</h3>'
            f'<ul style="margin:0;padding-left:20px;font-size:13px;color:#5a3f10;">{items}</ul>'
            f'<p style="margin:8px 0 0;font-size:12px;color:#7a6b4f;">'
            f'以上文件未能加载, 对应报告区块已降级。本提示仅在加载异常时出现。</p></section>')


def read_code_snippet(project_root: Path | None, file_rel: str, line_range, ctx: int = 3) -> dict:
    """读取 file 在 line_range ±ctx 行的代码片段, 用于 finding 卡片嵌入。
    返回 {ok, start_line, end_line, target_start, target_end, lines:[str]} 或 {ok:False, reason}。"""
    if not project_root or not file_rel or not isinstance(line_range, list) or len(line_range) < 2:
        return {"ok": False, "reason": "无 project_root 或 line_range 缺失"}
    p = (project_root / file_rel) if not Path(file_rel).is_absolute() else Path(file_rel)
    if not p.exists() or not p.is_file():
        return {"ok": False, "reason": f"文件不存在: {file_rel}"}
    try:
        if p.stat().st_size > MAX_CODE_BYTES:
            return {"ok": False, "reason": f"文件过大 (>{MAX_CODE_BYTES} bytes)"}
        text = p.read_text(encoding="utf-8", errors="replace")
    except Exception as e:
        return {"ok": False, "reason": f"读文件失败: {e}"}
    lines = text.splitlines()
    total = len(lines)
    try:
        a, b = int(line_range[0]), int(line_range[1])
    except Exception:
        return {"ok": False, "reason": "line_range 非整数"}
    if a < 1 or b > total or a > b:
        return {"ok": False, "reason": f"line_range {[a,b]} 超出文件 1~{total}"}
    start = max(1, a - ctx)
    end = min(total, b + ctx)
    snippet = lines[start - 1: end]
    return {"ok": True, "start_line": start, "end_line": end,
            "target_start": a, "target_end": b, "lines": snippet, "total": total}


def render_code_snippet(snippet: dict) -> str:
    """渲染 read_code_snippet 返回的代码片段块, 目标行高亮 + 行号"""
    if not snippet.get("ok"):
        return (f'<div style="color:#9a6700;font-size:13px;padding:8px 12px;'
                f'background:#fff8c5;border-left:3px solid #bf8700;border-radius:4px;">'
                f'📄 源码片段不可用: {esc(snippet.get("reason",""))}</div>')
    lines_html = []
    for i, line in enumerate(snippet["lines"]):
        ln = snippet["start_line"] + i
        is_target = snippet["target_start"] <= ln <= snippet["target_end"]
        row_style = 'background:#fff5d6;' if is_target else ''
        marker = '▶ ' if is_target else '  '
        lines_html.append(
            f'<div style="display:flex;{row_style}">'
            f'<span style="color:#6e7681;width:48px;text-align:right;padding-right:10px;flex:none;border-right:1px solid #d0d7de;">{ln}</span>'
            f'<span style="padding-left:8px;white-space:pre;">{esc(marker)}{esc(line)}</span></div>'
        )
    return (f'<pre style="background:#f6f8fa;color:#1f2328;border:1px solid #d0d7de;'
            f'padding:0;margin:0;font-size:12px;line-height:1.55;border-radius:6px;'
            f'overflow-x:auto;font-family:\'SF Mono\',Menlo,Consolas,monospace;">'
            f'{"".join(lines_html)}</pre>')


def render_evidence_check_badge(check: dict) -> str:
    if not check:
        return ""
    if check.get("passed"):
        return ('<span class="tag" style="background:#dafbe1;color:#1a7f37;'
                'font-weight:600;">✓ evidence 接地</span>')
    problems = check.get("problems") or []
    tooltip = "; ".join(problems) if problems else "evidence 失败"
    return (f'<span class="tag" style="background:#ffebe9;color:#cf222e;font-weight:600;" '
            f'title="{esc(tooltip)}">⚠ evidence 失败</span>')


def render_schema_violations(viols: dict) -> str:
    if not viols:
        return ""
    notes = viols.get("notes") or []
    raw_bad = viols.get("raw_bad") or {}
    if not notes and not raw_bad:
        return ""
    notes_html = ''.join(f'<li>{esc(n)}</li>' for n in notes)
    raw_html = ''
    if raw_bad:
        raw_html = '<div style="margin-top:8px;"><strong>原始非法值:</strong><pre style="font-size:12px;">' \
                   + esc(json.dumps(raw_bad, ensure_ascii=False, indent=2)) + '</pre></div>'
    return (f'<details style="margin-top:10px;background:#fff8c5;padding:8px 12px;border-radius:6px;'
            f'border-left:3px solid #bf8700;font-size:13px;">'
            f'<summary style="cursor:pointer;font-weight:600;color:#9a6700;">⚠ Schema 归一化记录 ({len(notes)} 条)</summary>'
            f'<ul>{notes_html}</ul>{raw_html}</details>')


def render_finding(f: dict, idx: int, project_root: Path | None = None) -> str:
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

    # v2.1: needs_human 顶部醒目标记 (无论 arbiter_decision 如何)
    needs_human_banner = ""
    if f.get("needs_human"):
        needs_human_banner = ('<div style="background:#ffebe9;color:#cf222e;padding:10px 14px;'
                              'border-left:4px solid #cf222e;margin:0 0 12px;border-radius:4px;'
                              'font-weight:600;">⚠ 此 finding 标记 needs_human · 必须人工/arbiter 复核</div>')

    confidence = f.get("confidence_max") or f.get("confidence") or 0
    conf_avg = f.get("confidence_avg")
    conf_str = f"{confidence:.2f}" if isinstance(confidence, (int, float)) else str(confidence)
    if conf_avg is not None:
        conf_str = f"{conf_avg:.2f} (avg) / {confidence:.2f} (max)"

    ev_check_badge = render_evidence_check_badge(f.get("_evidence_check"))
    schema_viol_html = render_schema_violations(f.get("_schema_violations"))

    # v2.1: 真实代码上下文 (file:line_range ±3 行)
    code_ctx_html = ""
    if project_root and file_loc and isinstance(line_range, list) and len(line_range) >= 2:
        snippet = read_code_snippet(project_root, file_loc, line_range)
        code_ctx_html = f'<h5>代码上下文 (±3 行, ▶ 标示目标行)</h5>{render_code_snippet(snippet)}'

    return f"""
    <div class="finding" style="border-left-color: {color};">
      <div class="finding-header" style="background: {bg};">
        <span class="severity-badge" style="background:{color};">{icon} {esc(sev).upper()}</span>
        <h4 class="finding-title">#{idx} - {esc(f.get('title', '无标题'))}</h4>
        {arbiter_label}
        {ev_check_badge}
      </div>
      <div class="finding-body">
        {needs_human_banner}
        <div class="finding-meta">
          <div><strong>📁 位置:</strong> <code>{esc(loc_str)}</code></div>
          <div><strong>🤖 报告者:</strong> {', '.join(esc(r) for r in reporters) if reporters else '(未知)'}</div>
          <div><strong>📊 置信度:</strong> {esc(conf_str)}</div>
          {f'<div><strong>🛡 CWE:</strong> <code>{esc(f.get("cwe", ""))}</code></div>' if f.get("cwe") else ''}
        </div>

        <h5>问题描述</h5>
        <p>{esc(f.get('description', ''))}</p>

        {f'<h5>代码证据 (模型引用)</h5><pre><code>{esc(f.get("evidence", ""))}</code></pre>' if f.get('evidence') else ''}

        {code_ctx_html}

        {f'<h5>影响</h5><p class="impact">{esc(f.get("impact", ""))}</p>' if f.get('impact') else ''}

        {f'<h5>建议</h5><p class="suggestion">{esc(f.get("suggestion", ""))}</p>' if f.get('suggestion') else ''}

        {schema_viol_html}

        {f'<div class="arbiter-note"><strong>⚖ 仲裁意见:</strong> {esc(f.get("arbiter_reason", ""))}</div>' if f.get('arbiter_reason') else ''}

        {f'<div class="tags">' + ''.join(f'<span class="tag">{esc(t)}</span>' for t in f.get('tags', [])) + '</div>' if f.get('tags') else ''}
      </div>
    </div>
    """


def render_quality_alerts(quality_gate: dict) -> str:
    """v2.1: 顶部 quality_gate 警示带 - 红黄绿状态展示 + 可点击跳转。"""
    if not quality_gate:
        return ""
    needs_human = quality_gate.get("needs_human", 0) or 0
    ev_failed = quality_gate.get("evidence_failed", 0) or 0
    schema_norm = quality_gate.get("schema_normalized", 0) or 0
    dropped = quality_gate.get("dropped_empty_shell", 0) or 0
    sv_workers = quality_gate.get("schema_violation_workers", []) or []
    susp = quality_gate.get("suspicious_workers", []) or []
    allow = quality_gate.get("allowlist_flags", []) or []

    def pill(label: str, count, severity: str, anchor: str | None = None) -> str:
        colors = {
            "red":    ("#ffebe9", "#cf222e"),
            "yellow": ("#fff8c5", "#9a6700"),
            "blue":   ("#ddf4ff", "#0969da"),
            "green":  ("#dafbe1", "#1a7f37"),
            "gray":   ("#eff1f3", "#6e7681"),
        }
        bg, fg = colors.get(severity, colors["gray"])
        inner = f'<strong style="font-size:18px;">{count}</strong><div style="font-size:11px;margin-top:2px;">{esc(label)}</div>'
        if anchor:
            return (f'<a href="#{anchor}" style="text-decoration:none;color:{fg};">'
                    f'<div style="background:{bg};border:1px solid {fg};padding:8px 14px;border-radius:6px;'
                    f'min-width:90px;text-align:center;">{inner}</div></a>')
        return (f'<div style="background:{bg};color:{fg};padding:8px 14px;border-radius:6px;'
                f'min-width:90px;text-align:center;border:1px solid {fg};">{inner}</div>')

    pills = [
        pill("needs_human", needs_human, "red" if needs_human else "green", "must-fix"),
        pill("evidence 失败", ev_failed, "red" if ev_failed else "green"),
        pill("schema 归一化", schema_norm, "blue" if schema_norm else "gray"),
        pill("空壳丢弃", dropped, "gray"),
        pill("schema 违规 worker", len(sv_workers), "red" if sv_workers else "green"),
        pill("suspicious worker", len(susp), "yellow" if susp else "green"),
        pill("allowlist 越权", len(allow), "blue" if allow else "green"),
    ]
    detail_lines = []
    if sv_workers:
        ws = ", ".join(f'<code>{esc(w.get("worker_id") or w.get("file",""))}</code>' for w in sv_workers)
        detail_lines.append(f'<div>⚠️ schema 违规 worker: {ws}</div>')
    if susp:
        ws = ", ".join(f'<code>{esc(w["worker_id"])}</code> ({esc("; ".join(w.get("reasons", [])))})' for w in susp)
        detail_lines.append(f'<div>⚠️ suspicious worker: {ws}</div>')
    if allow:
        ws = ", ".join(f'<code>{esc(w["worker_id"])}</code> 读了 {len(w["files"])} 个范围外文件' for w in allow)
        detail_lines.append(f'<div>ℹ️ allowlist 越权: {ws}</div>')
    detail_html = ''
    if detail_lines:
        detail_html = (f'<div style="margin-top:12px;font-size:13px;color:#6e7681;line-height:1.8;">'
                       + ''.join(detail_lines) + '</div>')

    return (f'<section id="quality-alerts" style="background:#fff;border:1px solid #d0d7de;'
            f'border-radius:8px;padding:16px 20px;margin:16px 0;box-shadow:0 1px 3px rgba(0,0,0,0.06);">'
            f'<h3 style="margin:0 0 12px;font-size:16px;color:#1f2328;">🚦 Quality Gate 警示带</h3>'
            f'<div style="display:flex;gap:10px;flex-wrap:wrap;">{"".join(pills)}</div>'
            f'{detail_html}</section>')


def _health_color(score) -> str:
    try:
        s = float(score)
    except Exception:
        return "#6e7681"
    if s >= 0.8:
        return "#1a7f37"
    if s >= 0.5:
        return "#bf8700"
    return "#cf222e"


def render_health_dashboard(worker_audit: dict) -> str:
    """v2.1: worker_audit 健康仪表盘 - 每 worker 一张卡, 含健康分大数字 + 5 因子条形。"""
    if not worker_audit:
        return ""
    cards = []
    factors_def = [
        ("evidence_pass_rate", "evidence 接地通过率"),
        ("schema_clean_rate", "schema 干净率"),
    ]
    for wid, a in worker_audit.items():
        score = a.get("health_score", 0)
        color = _health_color(score)
        # 条形因子 (0-1 数值的)
        bars = []
        for key, label in factors_def:
            v = a.get(key, 0) or 0
            v = max(0.0, min(1.0, float(v)))
            pct = int(round(v * 100))
            bar_color = _health_color(v)
            bars.append(
                f'<div style="margin:6px 0;">'
                f'<div style="display:flex;justify-content:space-between;font-size:11px;color:#6e7681;">'
                f'<span>{esc(label)}</span><span>{pct}%</span></div>'
                f'<div style="background:#eff1f3;height:6px;border-radius:3px;overflow:hidden;">'
                f'<div style="width:{pct}%;height:100%;background:{bar_color};"></div></div></div>'
            )
        # 离散因子用 ✓/✗
        def chk(key, label):
            ok = a.get(key)
            if ok is True:
                return f'<span style="color:#1a7f37;">✓ {esc(label)}</span>'
            return f'<span style="color:#cf222e;">✗ {esc(label)}</span>'
        suspicious = a.get("suspicious", False)
        susp_tag = '<span style="color:#cf222e;">⚠ suspicious</span>' if suspicious else '<span style="color:#1a7f37;">✓ 非 suspicious</span>'
        repair_n = a.get("repair_attempts", 0) or 0
        repair_tag = f'<span style="color:#bf8700;">↻ repair x{repair_n}</span>' if repair_n else ''
        flags = [chk("investigation_ok", "investigation"), susp_tag,
                 f'<span style="color:#6e7681;">status: <code>{esc(a.get("status",""))}</code></span>']
        if repair_tag:
            flags.append(repair_tag)

        cards.append(
            f'<div style="background:#fff;border:1px solid #d0d7de;border-top:4px solid {color};'
            f'border-radius:8px;padding:14px 16px;box-shadow:0 1px 3px rgba(0,0,0,0.06);">'
            f'<div style="display:flex;justify-content:space-between;align-items:baseline;">'
            f'<div><strong style="font-size:13px;">{esc(a.get("role",""))}</strong>'
            f'<div style="font-size:11px;color:#6e7681;"><code>{esc(wid)}</code></div></div>'
            f'<div style="font-size:28px;font-weight:700;color:{color};">{score}</div></div>'
            f'<div style="font-size:11px;color:#6e7681;margin-top:6px;">findings={a.get("findings",0)} · '
            f'latency={a.get("latency_seconds","-")}s · model=<code>{esc(a.get("model",""))}</code></div>'
            f'{"".join(bars)}'
            f'<div style="margin-top:10px;font-size:12px;display:flex;gap:8px;flex-wrap:wrap;">{"".join(flags)}</div>'
            f'</div>'
        )
    return (f'<section id="health-dashboard"><h2>💚 Worker 健康仪表盘 (R1-5/R2-6)</h2>'
            f'<p style="font-size:13px;color:#6e7681;">健康分 0-1 由 harness 代码合成 (非 worker 自报), '
            f'arbiter 用作置信度调节因子。≥0.8 绿, 0.5-0.8 黄, &lt;0.5 红。</p>'
            f'<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:14px;">'
            f'{"".join(cards)}</div></section>')


def _render_kv_table(d: dict, keys: list[tuple[str, str]] | None = None) -> str:
    """渲染 dict 为紧凑表 (审计区用)。keys=None 时显示全部, 否则按 (key, label) 顺序展示。"""
    if not d:
        return ""
    if keys is None:
        items = list(d.items())
    else:
        items = [(label, d.get(key)) for key, label in keys if key in d]
    rows = ''.join(
        f'<tr><th style="background:#f6f8fa;font-size:12px;width:160px;">{esc(k)}</th>'
        f'<td style="font-size:12px;"><code>{esc(json.dumps(v, ensure_ascii=False) if isinstance(v,(dict,list)) else str(v))}</code></td></tr>'
        for k, v in items if v not in (None, "", [], {})
    )
    if not rows:
        return ""
    return f'<table style="margin:8px 0;font-size:12px;">{rows}</table>'


def render_per_worker_audit(bundle: dict) -> str:
    """v2.1 Part II 审计层: 每 worker 一个 details 折叠, 含因子/Context/prompt/raw/全findings/manifest 哈希。"""
    audit = (bundle.get("aggregated") or {}).get("worker_audit") or {}
    workers_meta = (bundle.get("aggregated") or {}).get("workers") or {}
    if not audit and not workers_meta:
        return ""
    manifest_roles = (bundle.get("manifest") or {}).get("roles") or {}
    bundle_l0_md = bundle.get("bundle_l0_md") or ""
    bundle_l1_md = bundle.get("bundle_l1_md") or {}
    bundle_l2_md = bundle.get("bundle_l2_md") or ""
    prompts_text = bundle.get("prompts_text") or {}
    raw_text = bundle.get("raw_text") or {}
    findings_raw = bundle.get("findings_raw") or {}

    # 以 worker_id 为 key 收集所有 (audit 优先, fallback workers_meta)
    keys = list(audit.keys()) or list(workers_meta.keys())
    blocks = []
    for wid in keys:
        a = audit.get(wid) or {}
        m = workers_meta.get(wid) or {}
        role = a.get("role") or m.get("role") or wid
        score = a.get("health_score")
        color = _health_color(score) if score is not None else "#6e7681"
        summary_health = f'<span style="background:{color};color:#fff;padding:2px 8px;border-radius:10px;font-size:12px;margin-left:8px;">health={score}</span>' if score is not None else ''
        status = a.get("status") or m.get("status") or "?"
        finding_n = a.get("findings", m.get("finding_count", 0)) or 0

        # 健康因子全展
        factor_table = _render_kv_table(a, [
            ("health_score", "🎯 health_score"),
            ("evidence_pass_rate", "evidence 接地通过率"),
            ("schema_clean_rate", "schema 干净率"),
            ("avg_confidence", "平均置信度"),
            ("investigation_ok", "investigation 齐备"),
            ("suspicious", "suspicious"),
            ("repair_attempts", "repair 次数"),
            ("latency_seconds", "延迟 (s)"),
            ("prompt_hash", "prompt SHA"),
        ]) or '<p style="font-size:12px;color:#6e7681;">无 worker_audit 数据</p>'

        # ContextBundle 段
        ctx_parts = []
        if bundle_l0_md:
            ctx_parts.append(f'<details><summary style="cursor:pointer;font-weight:600;">L0 项目指纹</summary>'
                             f'<pre style="font-size:11px;max-height:300px;overflow-y:auto;">{esc(bundle_l0_md)}</pre></details>')
        if role in bundle_l1_md:
            ctx_parts.append(f'<details><summary style="cursor:pointer;font-weight:600;">L1 角色定制 ({esc(role)})</summary>'
                             f'<pre style="font-size:11px;max-height:300px;overflow-y:auto;">{esc(bundle_l1_md[role])}</pre></details>')
        if bundle_l2_md:
            ctx_parts.append(f'<details><summary style="cursor:pointer;font-weight:600;">L2 变更上下文</summary>'
                             f'<pre style="font-size:11px;max-height:300px;overflow-y:auto;">{esc(bundle_l2_md[:8000])}{"...(更多见 bundle.l2.md)" if len(bundle_l2_md) > 8000 else ""}</pre></details>')
        ctx_html = ''.join(ctx_parts) if ctx_parts else '<p style="font-size:12px;color:#6e7681;">无 ContextBundle 数据</p>'

        # Prompt 全文
        ptxt = prompts_text.get(role) or {}
        if ptxt:
            note = '<div style="font-size:11px;color:#bf8700;">⚠ prompt 过长已截断, 完整见 prompts/' + esc(role) + '.prompt.txt</div>' if ptxt.get("truncated") else ''
            prompt_html = f'{note}<pre style="font-size:11px;max-height:400px;overflow-y:auto;">{esc(ptxt["text"])}</pre>'
        else:
            prompt_html = '<p style="font-size:12px;color:#6e7681;">无 prompts/' + esc(role) + '.prompt.txt</p>'

        # Raw stdout
        rtxt = raw_text.get(role) or {}
        if rtxt:
            note = '<div style="font-size:11px;color:#bf8700;">⚠ raw 过长已截断, 完整见 raw/' + esc(role) + '.stdout</div>' if rtxt.get("truncated") else ''
            raw_html = f'{note}<pre style="font-size:11px;max-height:400px;overflow-y:auto;">{esc(rtxt["text"])}</pre>'
        else:
            raw_html = '<p style="font-size:12px;color:#6e7681;">无 raw/' + esc(role) + '.stdout</p>'

        # 该 worker 全量原始 findings
        fr = findings_raw.get(role) or {}
        envelope_keys = [("worker_id","worker_id"),("model","model"),("tool","tool"),("status","status"),
                         ("latency_seconds","latency"),("exit_code","exit_code"),("repair_attempts","repair"),
                         ("prompt_hash","prompt_hash"),("fallback_used","fallback_used")]
        envelope_table = _render_kv_table(fr, envelope_keys)
        inv = fr.get("investigation") or (fr.get("raw_meta") or {}).get("investigation") or {}
        inv_html = ''
        if inv:
            files_n = len(inv.get("files_read") or [])
            sym_n = len(inv.get("symbols_searched") or [])
            inv_html = (f'<details><summary style="cursor:pointer;font-weight:600;">Investigation '
                        f'({files_n} files / {sym_n} symbols)</summary>'
                        f'<pre style="font-size:11px;max-height:300px;overflow-y:auto;">{esc(json.dumps(inv, ensure_ascii=False, indent=2))}</pre>'
                        f'</details>')
        raw_findings = fr.get("findings") or []
        thresh = 0.6  # confidence_submit_threshold
        rf_rows = []
        for rf in raw_findings:
            conf = rf.get("confidence")
            low = isinstance(conf, (int, float)) and conf < thresh
            tag = '<span style="color:#bf8700;">已过滤</span>' if low else '<span style="color:#1a7f37;">通过</span>'
            lr = rf.get("line_range") or []
            loc = f"{rf.get('file','')}:{lr[0] if lr else '?'}"
            rf_rows.append(
                f'<tr><td><code>{esc(rf.get("id",""))}</code></td>'
                f'<td>{esc(rf.get("severity",""))}</td>'
                f'<td><code>{esc(loc)}</code></td>'
                f'<td>{esc(rf.get("title",""))[:60]}</td>'
                f'<td>{conf}</td><td>{tag}</td></tr>'
            )
        rf_table = (f'<table style="margin-top:8px;font-size:12px;">'
                    f'<tr><th>id</th><th>severity</th><th>位置</th><th>title</th><th>conf</th><th>过滤</th></tr>'
                    f'{"".join(rf_rows)}</table>') if rf_rows else \
                   '<p style="font-size:12px;color:#6e7681;">该 worker 无原始 finding</p>'

        # manifest 三件套
        mrole = manifest_roles.get(role) or {}
        manifest_html = ''
        if mrole:
            rows = []
            for kind, label in [("prompt_file", "prompt"), ("raw_file", "raw"), ("findings_file", "findings")]:
                f_info = mrole.get(kind) or {}
                if f_info:
                    sha = f_info.get("sha256", "")
                    rows.append(f'<tr><td>{esc(label)}</td><td><code style="font-size:10px;">{esc(f_info.get("path",""))}</code></td>'
                                f'<td>{f_info.get("bytes","")} B</td><td><code style="font-size:10px;">{esc(sha[:24])}…</code></td></tr>')
            if rows:
                manifest_html = (f'<table style="margin:8px 0;font-size:12px;">'
                                 f'<tr><th>类型</th><th>路径</th><th>大小</th><th>SHA256</th></tr>{"".join(rows)}</table>')
        else:
            manifest_html = '<p style="font-size:12px;color:#6e7681;">无 manifest 该 worker 信息</p>'

        block = (
            f'<details style="background:#fff;border:1px solid #d0d7de;border-radius:8px;padding:14px 18px;margin:10px 0;">'
            f'<summary style="cursor:pointer;font-weight:600;font-size:15px;">'
            f'🤖 <code>{esc(wid)}</code> · {esc(role)} {summary_health} '
            f'<span style="color:#6e7681;font-size:13px;font-weight:400;"> · status={esc(status)} · findings={finding_n}</span>'
            f'</summary>'
            f'<div style="margin-top:12px;">'
            f'<h5 style="margin:14px 0 6px;">健康因子</h5>{factor_table}'
            f'<h5 style="margin:14px 0 6px;">注入的 ContextBundle</h5>{ctx_html}'
            f'<h5 style="margin:14px 0 6px;">实际下发 prompt</h5>{prompt_html}'
            f'<h5 style="margin:14px 0 6px;">CLI 原始 stdout</h5>{raw_html}'
            f'<h5 style="margin:14px 0 6px;">Worker 信封 + Investigation + 全量原始 findings</h5>'
            f'{envelope_table}{inv_html}{rf_table}'
            f'<h5 style="margin:14px 0 6px;">Manifest 留痕 (SHA256)</h5>{manifest_html}'
            f'</div></details>'
        )
        blocks.append(block)
    return (f'<section id="per-worker-audit"><h2>🔬 Per-Worker 审计详情 (默认折叠)</h2>'
            f'<p style="font-size:13px;color:#6e7681;">点击展开任一 worker 查看其健康因子全展、注入的 ContextBundle、'
            f'实际下发 prompt、CLI 原始 stdout、全量原始 findings(含被过滤的)、留痕 SHA256。</p>'
            f'{"".join(blocks)}</section>')


def render_lessons_diff(lessons_diff: dict) -> str:
    """v2.1 R3-7: 渲染本次经验库变化集 (new/reinforced/decayed/retired)。"""
    if not lessons_diff:
        return (f'<section id="lessons-diff"><h2>🧠 领域经验库本次变化</h2>'
                f'<p style="font-size:13px;color:#6e7681;">未生成 lessons_diff.json (arbiter 未蒸馏或文件缺失)。</p></section>')
    stats = lessons_diff.get("stats") or {}
    sections = [("new", "🆕 新增经验", "确认为真的首次出现签名"),
                ("reinforced", "📈 复现加权", "已有经验再次被 confirmed, 权重 +"),
                ("decayed", "📉 反向衰减", "被判 false_positive, 权重 -"),
                ("retired", "🪦 本次 retired", "衰减至 floor, 进入 retired 状态")]
    rendered = []
    for key, label, hint in sections:
        items = lessons_diff.get(key) or []
        if not items:
            rendered.append(f'<details><summary style="cursor:pointer;color:#6e7681;">{label} (0)</summary>'
                            f'<p style="font-size:12px;color:#6e7681;">{esc(hint)} — 本次无</p></details>')
            continue
        rows = []
        for it in items:
            sig = it.get("signature", "")
            cwe = it.get("cwe") or "-"
            title = it.get("title", "")
            role = it.get("role", "")
            project = it.get("project", "")
            if key == "new":
                wcol = f'w={it.get("weight")} (新) · hits={it.get("hits")}'
            elif key == "reinforced":
                wcol = f'{it.get("weight_before")} → <strong style="color:#1a7f37;">{it.get("weight_after")}</strong> · hits={it.get("hits")}'
            else:
                wcol = f'{it.get("weight_before")} → <strong style="color:#cf222e;">{it.get("weight_after")}</strong> · status={esc(it.get("status_after",""))}'
            rows.append(
                f'<tr><td><code style="font-size:11px;">{esc(sig)}</code></td>'
                f'<td>{esc(title)[:50]}</td><td><code>{esc(cwe)}</code></td>'
                f'<td>{esc(role)}</td><td><code style="font-size:11px;">{esc(project)}</code></td>'
                f'<td>{wcol}</td></tr>'
            )
        table = (f'<table style="font-size:12px;margin:8px 0;">'
                 f'<tr><th>签名</th><th>标题</th><th>CWE</th><th>角色</th><th>项目 key</th><th>权重</th></tr>'
                 f'{"".join(rows)}</table>')
        rendered.append(f'<details open><summary style="cursor:pointer;font-weight:600;">{label} ({len(items)})</summary>'
                        f'<p style="font-size:12px;color:#6e7681;">{esc(hint)}</p>{table}</details>')
    return (f'<section id="lessons-diff"><h2>🧠 领域经验库本次变化 (R3-7)</h2>'
            f'<p style="font-size:13px;color:#6e7681;">'
            f'stats: distilled={stats.get("distilled",0)} · decayed={stats.get("decayed",0)} · '
            f'skipped_runs={stats.get("skipped_runs",0)}</p>'
            f'{"".join(rendered)}</section>')


def render_manifest_table(manifest: dict) -> str:
    """v2.1 R1-7/R1-8: 渲染完整 manifest - tamper-evidence 总账 + 各 worker 三件套 SHA256 矩阵。"""
    if not manifest:
        return (f'<section id="manifest-table"><h2>🔏 留痕总账 (manifest)</h2>'
                f'<p style="font-size:13px;color:#6e7681;">无 manifest.json (旧版本 run 或未生成)。</p></section>')
    run_id = manifest.get("run_id", "")
    projects = manifest.get("projects") or []
    tamper = manifest.get("tamper_evidence") or {}
    roles_meta = manifest.get("roles") or {}
    head = (f'<div style="background:#fff;padding:14px 18px;border-radius:8px;border-left:4px solid #0969da;'
            f'margin-bottom:14px;font-size:13px;">'
            f'<div><strong>run_id</strong>: <code>{esc(run_id)}</code></div>'
            f'<div><strong>projects</strong>: {", ".join(f"<code>{esc(p)}</code>" for p in projects) or "(空)"}</div>'
            f'<div style="margin-top:6px;color:#6e7681;"><strong>防篡改方案</strong>: {esc(tamper.get("scheme",""))}</div>'
            f'<div style="font-size:12px;color:#6e7681;">{esc(tamper.get("note",""))}</div></div>')
    rows = []
    for role, info in roles_meta.items():
        for kind, label in [("prompt_file", "prompt"), ("raw_file", "raw"), ("findings_file", "findings")]:
            f_info = info.get(kind) or {}
            if not f_info:
                continue
            rows.append(
                f'<tr><td>{esc(role)}</td><td>{esc(label)}</td>'
                f'<td><code style="font-size:11px;">{esc(f_info.get("path",""))}</code></td>'
                f'<td style="text-align:right;">{f_info.get("bytes","")} B</td>'
                f'<td><code style="font-size:10px;">{esc((f_info.get("sha256","") or "")[:48])}…</code></td></tr>'
            )
    table = (f'<table style="font-size:12px;"><tr><th>role</th><th>类型</th><th>路径</th>'
             f'<th>大小</th><th>SHA256</th></tr>{"".join(rows)}</table>') if rows else \
            '<p style="font-size:12px;color:#6e7681;">manifest 无 roles 信息</p>'
    return (f'<section id="manifest-table"><h2>🔏 留痕总账 (R1-7/R1-8)</h2>{head}{table}</section>')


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



def render_call_graph_section(data: dict) -> str:
    """渲染调用链审查 section (仅 call-graph-review 模式有数据) - (v1.9+) 多入口"""
    cgs = data.get("call_graph_summary") or {}
    if not cgs:
        return ""

    # (v1.9+) 多入口适配
    entries = cgs.get("entries") or ([cgs["entry"]] if cgs.get("entry") else [])
    entry_count = len(entries)
    total = cgs.get("total_methods", 0)
    by_layer = cgs.get("by_layer") or {}
    issues_by_layer = cgs.get("issues_by_layer") or {}
    shared_nodes = cgs.get("shared_nodes") or []
    shared_count = cgs.get("shared_method_count", len(shared_nodes))
    by_entry_node_count = cgs.get("by_entry_node_count") or {}
    narrative = cgs.get("narrative", "")
    mermaid_diagram = cgs.get("mermaid_diagram", "")
    per_entry_findings = cgs.get("per_entry_findings") or {}   # entry_fqn -> [finding_id]

    # 入口 chip 展示
    entry_chips = ""
    if entry_count == 1:
        entry_chips = f'<code>{esc(entries[0])}</code>'
    else:
        chip_items = []
        for e in entries:
            node_count = by_entry_node_count.get(e, "-")
            chip_items.append(
                f'<span class="entry-chip">'
                f'<code>{esc(e)}</code>'
                f'<small style="color:#6e7681;"> ({esc(node_count)} 方法)</small>'
                f'</span>'
            )
        entry_chips = " ".join(chip_items)

    # 层级统计卡片
    layer_cards = []
    for layer, count in by_layer.items():
        if count <= 0:
            continue
        bg, color, icon, label = LAYER_STYLE.get(layer, LAYER_STYLE["other"])
        layer_cards.append(
            f'<div class="card" style="background:{bg};border-left:4px solid {color};">'
            f'<div class="num" style="color:{color};">{count}</div>'
            f'<div class="lbl">{icon} {label}</div></div>'
        )

    # 按层归类的 issue id 列表
    issue_rows = []
    for layer in ("controller", "service", "mapper", "dao", "cross-layer", "other"):
        ids = issues_by_layer.get(layer) or []
        if not ids:
            continue
        bg, color, icon, label = LAYER_STYLE.get(layer, LAYER_STYLE["other"])
        ids_html = " ".join(f'<code>{esc(i)}</code>' for i in ids[:30])
        more = f' <span style="color:#6e7681;">...还有 {len(ids)-30} 项</span>' if len(ids) > 30 else ""
        issue_rows.append(
            f'<tr><td><span class="layer-pill" style="background:{bg};color:{color};">'
            f'{icon} {esc(label)}</span></td>'
            f'<td><strong>{len(ids)}</strong> 项</td>'
            f'<td style="font-size:12px;">{ids_html}{more}</td></tr>'
        )

    # (v1.9+) 共享节点区
    shared_section = ""
    if entry_count >= 2 and shared_nodes:
        rows = []
        for sn in shared_nodes:
            if isinstance(sn, dict):
                fqn = sn.get("fqn", "?")
                origins = sn.get("entry_origins") or []
                layer = sn.get("layer", "other")
            else:
                fqn = sn
                origins = []
                layer = "other"
            bg, color, icon, label = LAYER_STYLE.get(layer, LAYER_STYLE["other"])
            origins_html = " ".join(f'<code>{esc(o)}</code>' for o in origins)
            rows.append(
                f'<tr>'
                f'<td><code style="background:#ffebe9;color:#cf222e;font-weight:600;">{esc(fqn)}</code></td>'
                f'<td><span class="layer-pill" style="background:{bg};color:{color};">{icon} {esc(label)}</span></td>'
                f'<td>{origins_html or "<em>-</em>"}</td>'
                f'</tr>'
            )
        shared_section = f'''
<h3>⚠️ 共享节点 ({shared_count} 个, 跨入口副作用风险点)</h3>
<div class="callout callout-warn">
  <strong>共享节点</strong>是被 2+ 入口调用的方法, 业务行为必须同时满足所有入口的预期。
  business-flow worker 已重点审查此类节点。
</div>
<table>
<thead><tr><th>共享方法 FQN</th><th>层级</th><th>来自入口</th></tr></thead>
<tbody>{''.join(rows)}</tbody>
</table>
'''

    # (v1.9+) 按入口分章 section (仅多入口时)
    per_entry_section = ""
    if entry_count >= 2:
        chunks = []
        for idx, entry in enumerate(entries):
            findings_ids = per_entry_findings.get(entry, [])
            ids_html = " ".join(f'<code>{esc(i)}</code>' for i in findings_ids[:20]) if findings_ids else '<em style="color:#6e7681;">无 finding</em>'
            more = f' <span style="color:#6e7681;">...还有 {len(findings_ids)-20} 项</span>' if len(findings_ids) > 20 else ""
            chunks.append(f'''
<details open style="margin:10px 0;padding:14px 16px;background:#fff;border-radius:8px;border-left:4px solid #0969da;">
  <summary style="cursor:pointer;font-weight:600;font-size:15px;">
    入口 {idx + 1}: <code>{esc(entry)}</code>
    <span style="color:#6e7681;font-size:13px;font-weight:400;"> · {esc(by_entry_node_count.get(entry, "-"))} 方法</span>
  </summary>
  <div style="margin-top:10px;font-size:13px;">
    <strong>本入口涉及 finding</strong>: {ids_html}{more}
  </div>
</details>
''')
        per_entry_section = f'''
<h3>📚 按入口分章</h3>
{''.join(chunks)}
'''

    mermaid_block = ""
    if mermaid_diagram:
        legend = ""
        if entry_count >= 2:
            legend = ('<p style="font-size:12px;color:#6e7681;">'
                      '🔴 红框节点 = 共享方法 (被 2+ 入口调用) · '
                      '梯形节点 = 入口方法 · '
                      '矩形节点 = 普通方法</p>')
        mermaid_block = f'''
<h3>🌳 调用链可视化</h3>
{legend}
<div class="mermaid">
{esc(mermaid_diagram)}
</div>
'''

    header_callout = (
        f'<div class="callout callout-info">'
        f'<strong>入口 ({entry_count} 个)</strong>: {entry_chips} · '
        f'<strong>追溯深度</strong>: {esc(cgs.get("depth", "-"))} · '
        f'<strong>共追到</strong> {total} 个方法 / {cgs.get("total_edges", "-")} 条调用边'
        + (f' · <strong style="color:#cf222e;">{shared_count} 共享节点</strong>' if shared_count else '')
        + '</div>'
    )

    return f'''
<section id="call-graph">
<h2>🔗 调用链审查 (call-graph-review{" · 多入口" if entry_count >= 2 else ""})</h2>

{header_callout}

<h3>按层级分布</h3>
<div class="kpi">{''.join(layer_cards) if layer_cards else '<div class="empty-section">无层级数据</div>'}</div>

{shared_section}

<h3>按层归类的问题分布</h3>
<table>
<thead><tr><th>层级</th><th>问题数</th><th>finding ID</th></tr></thead>
<tbody>{''.join(issue_rows) if issue_rows else '<tr><td colspan="3" class="empty-section">无按层归类信息</td></tr>'}</tbody>
</table>

{per_entry_section}

{mermaid_block}

<h3>链路健康度叙述</h3>
<div class="callout callout-warn">
{esc(narrative) if narrative else "(仲裁者未提供链路叙述)"}
</div>

</section>
'''


def render_html(bundle: dict) -> str:
    # v2.1: 入参从单一 final dict 升级为统一 bundle (含 aggregated/manifest/lessons_diff 等)
    # 向后兼容: 调用方传纯 final dict 时也能跑 (各审计段降级为空)
    if "final" not in bundle and ("verdict" in bundle or "must_fix" in bundle):
        bundle = {"final": bundle}
    data = bundle.get("final") or {}
    aggregated = bundle.get("aggregated") or {}
    project_root = bundle.get("project_root")
    quality_gate = aggregated.get("quality_gate") or {}
    worker_audit = aggregated.get("worker_audit") or {}
    lessons_diff = bundle.get("lessons_diff") or {}
    manifest = bundle.get("manifest") or {}

    run_id = data.get("run_id", "unknown")
    verdict = data.get("verdict", "needs_human")
    v_bg, v_color, v_icon, v_label = VERDICT_STYLE.get(verdict, VERDICT_STYLE["needs_human"])

    must_fix = data.get("must_fix", [])
    should_fix = data.get("should_fix", [])
    consider = data.get("consider", [])

    summary = data.get("summary") or data.get("stats") or aggregated.get("stats") or {}
    workers = data.get("workers", {}) or aggregated.get("workers", {})
    contribution = data.get("worker_contribution", {}) or aggregated.get("worker_contribution", {})

    review_target = data.get("review_target") or data.get("review_mode") or "未指定"
    arbitrated_at = data.get("arbitrated_at") or data.get("aggregated_at") or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    # 预渲染各审计段 (即使为空也返回安全占位)
    alerts_html = render_quality_alerts(quality_gate)
    load_warnings_html = render_load_warnings(bundle.get("load_warnings") or [])
    health_html = render_health_dashboard(worker_audit)
    audit_blocks = render_per_worker_audit(bundle)
    lessons_html = render_lessons_diff(lessons_diff)
    manifest_html = render_manifest_table(manifest)

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>🧬 SuperReview 审查报告 · {esc(run_id)}</title>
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
.toc-section {{ color: #909dab; font-size: 11px; margin: 14px 0 6px; padding: 12px 12px 4px; border-top: 1px solid #30363d; letter-spacing: 0.5px; }}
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
.layer-pill {{ padding: 4px 10px; border-radius: 12px; font-size: 12px; font-weight: 600; display: inline-block; }}
.mermaid {{ background: #fff; padding: 20px; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.06); margin: 16px 0; text-align: center; }}
.entry-chip {{ display: inline-block; background: #ddf4ff; color: #0969da; padding: 4px 10px; border-radius: 6px; margin: 2px 4px 2px 0; font-size: 13px; }}
.entry-chip code {{ background: transparent; color: inherit; padding: 0; }}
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
<h2>🧬 SuperReview 报告</h2>
<div class="toc-section">— Part I · 决策层 —</div>
<a href="#overview">📊 概览</a>
<a href="#verdict">🎯 最终 Verdict</a>
<a href="#quality-alerts">🚦 Quality Gate 警示</a>
<a href="#stats">📈 统计汇总</a>
<a href="#health-dashboard">💚 Worker 健康仪表盘</a>
<a href="#workers-summary">🎭 使用的 Worker</a>
{('<a href="#call-graph">🔗 调用链审查</a>' if data.get('call_graph_summary') else '')}
<a href="#must-fix">🚨 必须修复 ({len(must_fix)})</a>
<a href="#should-fix">⚠️ 建议修复 ({len(should_fix)})</a>
<a href="#consider">💡 可考虑 ({len(consider)})</a>
<a href="#rationale">📝 仲裁理由</a>
<a href="#next-steps">🎯 下一步</a>
<div class="toc-section">— Part II · 审计层 (默认折叠) —</div>
<a href="#per-worker-audit">🔬 Per-Worker 审计</a>
<a href="#lessons-diff">🧠 经验库变化</a>
<a href="#manifest-table">🔏 留痕总账</a>
<a href="#workers">🤖 Worker 表(汇总)</a>
</nav>

<main class="main">

<h1>🧬 SuperReview 审查报告</h1>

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

{load_warnings_html}

{alerts_html}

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

{health_html}

<section id="workers-summary">
<h2>🎭 本次审查使用的 Worker</h2>
{render_worker_summary_card(workers)}
</section>

{render_call_graph_section(data)}

<section id="must-fix">
<h2>🚨 必须修复 (Must Fix) - {len(must_fix)} 项</h2>
{''.join(render_finding(f, i+1, project_root) for i, f in enumerate(must_fix)) if must_fix else '<div class="empty-section">✅ 没有必须修复的问题</div>'}
</section>

<section id="should-fix">
<h2>⚠️ 建议修复 (Should Fix) - {len(should_fix)} 项</h2>
{''.join(render_finding(f, i+1, project_root) for i, f in enumerate(should_fix)) if should_fix else '<div class="empty-section">没有建议修复项</div>'}
</section>

<section id="consider">
<h2>💡 可考虑 (Consider) - {len(consider)} 项</h2>
{''.join(render_finding(f, i+1, project_root) for i, f in enumerate(consider)) if consider else '<div class="empty-section">没有可考虑项</div>'}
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

<hr style="margin:40px 0;border:none;border-top:3px dashed #d0d7de;">
<div style="text-align:center;color:#6e7681;font-size:13px;margin:-30px 0 30px;">
  ↓ 以下为 <strong>Part II · 审计层</strong> · 默认折叠 · 供留底与复核 ↓
</div>

{audit_blocks}

{lessons_html}

{manifest_html}

<section id="workers">
<h2>🤖 Worker 表现汇总表 (审计)</h2>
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
  <span class="mode-pill" style="background:#ddf4ff;color:#0969da;">🤖 Claude Agent (原生)</span> = 一开始就配为 cc-agent ·
  <span class="mode-pill" style="background:#fff5d6;color:#bf8700;">🛡 Claude Agent (降级)</span> = 外部模型不可用, 自动替换为 Claude subagent
  <br><br>
  <strong>状态说明:</strong> ok / ok (空) / timeout / failed / parse_failed / fallback
</p>
</section>

<div class="footer">
  <p>📄 SuperReview 审查报告 · 生成于 {datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}</p>
  <p>(◕‿◕✿) SuperReview AI 助手</p>
</div>

</main>

<script src="https://cdn.jsdelivr.net/npm/mermaid@10/dist/mermaid.min.js"></script>
<script>
if (typeof mermaid !== 'undefined') {{
  mermaid.initialize({{ startOnLoad: true, theme: 'default', flowchart: {{ curve: 'basis' }} }});
}}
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

    # v2.1: 改用 load_run_data 聚合整个 run 目录的数据 (final + aggregated + manifest + bundle + prompts/raw 留痕等)
    bundle = load_run_data(args.input)
    if not bundle.get("final"):
        print(f"[ERROR] 无法解析 {args.input.name} 为合法 JSON", file=sys.stderr)
        sys.exit(1)
    html_output = render_html(bundle)

    output_path = args.output or args.input.parent / "final.html"
    output_path.write_text(html_output, encoding="utf-8")
    print(f"✅ HTML 报告: {output_path}")


if __name__ == "__main__":
    main()
