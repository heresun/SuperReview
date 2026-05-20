#!/usr/bin/env python3
"""
confirmation.py - BeeReview 反向确认面板

用 ASCII art 渲染解析后的参数和成本预估, 供用户确认。
由 slash command / orchestrator 调用 (orchestrator 自己处理用户回复)。

用法:
  confirmation.py render --plan plan.json [--show-explain]

输出: 纯文本 (适合显示在终端), 含可读的参数总览
"""
from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path


WORKER_EMOJI = {
    "security": "🛡",
    "maintainability": "🧹",
    "logic": "🧠",
    "performance": "⚡",
    "adversary": "😈",
}


def render(plan: dict, show_explain: bool = False) -> str:
    """渲染确认面板"""
    mode = plan.get("mode", "diff")
    target = plan.get("target", "(未指定)")
    workers = plan.get("workers", [])
    with_deps = plan.get("with_deps", 0)
    max_deps_files = plan.get("max_deps_files", 15)
    privacy = plan.get("privacy", "public")
    skip_l5 = plan.get("skip_l5", True)
    risk_level = plan.get("risk_level", "normal")
    estimated_cost = plan.get("estimated_cost_usd", 0.0)
    max_cost = plan.get("max_cost_usd", 1.0)
    file_category = plan.get("file_category", "unknown")
    applied_prefs = plan.get("_applied_preferences", [])

    lines = []
    lines.append("╔══════════════════════════════════════════════════════════════╗")
    lines.append("║  🐝  焦小糖即将审查                                            ║")
    lines.append("╠══════════════════════════════════════════════════════════════╣")
    lines.append("")

    mode_emoji = {"file": "📁", "method": "🔧", "dir": "📂", "diff": "🔀", "pr": "🔃", "revision": "🌿"}
    lines.append(f"  {mode_emoji.get(mode, '📦')} 模式:      {mode}")
    lines.append(f"  🎯 目标:      {target}")
    if file_category and file_category != "unknown":
        lines.append(f"  📋 类型:      {file_category}")

    if with_deps > 0:
        lines.append(f"  🔗 依赖追踪:  {with_deps} 层 (最多 {max_deps_files} 个文件)")
    else:
        lines.append(f"  🔗 依赖追踪:  不追 (with_deps=0)")

    worker_str = "  ".join(f"{WORKER_EMOJI.get(w, '🤖')} {w}" for w in workers) if workers else "(无)"
    lines.append(f"  🎭 Worker:   {worker_str} ({len(workers)}/5)")

    lines.append(f"  🔒 隐私级别:  {privacy}")
    lines.append(f"  🚥 风险等级:  {risk_level}")
    lines.append(f"  ⚖  L5 复审:   {'跳过' if skip_l5 else '✓ 启用'}")
    lines.append(f"  💰 成本预估:  ~${estimated_cost:.2f} (仅供参考, 无硬上限)")
    lines.append("")

    if applied_prefs:
        lines.append("  ┌─ 已应用您的个人偏好 ─────────────────────────────────┐")
        for p in applied_prefs[:5]:
            lines.append(f"  │  • {p}")
        if len(applied_prefs) > 5:
            lines.append(f"  │  ... 还有 {len(applied_prefs) - 5} 项")
        lines.append("  └──────────────────────────────────────────────────────┘")
        lines.append("")

    if show_explain and plan.get("_explain"):
        lines.append("  ┌─ 默认参数来源说明 ───────────────────────────────────┐")
        for k, v in plan["_explain"].items():
            lines.append(f"  │  • {k}: {v}")
        lines.append("  └──────────────────────────────────────────────────────┘")
        lines.append("")

    lines.append("  操作:")
    lines.append("    [Y] 开始审查        [N] 取消")
    lines.append("    [E] 微调参数        [?] 解释默认值")
    lines.append("")
    lines.append("╚══════════════════════════════════════════════════════════════╝")

    return "\n".join(lines)


def should_skip_confirm(plan: dict) -> tuple[bool, str]:
    """判断是否应该跳过确认 (智能跳过)"""
    # 1. 用户显式 no_confirm
    if plan.get("no_confirm"):
        return True, "用户指定 no_confirm"

    # 2. dry-run 模式
    if plan.get("dry_run"):
        return False, "dry-run, 仍需展示"

    # 3. 小文件操作 (v1.6.2: 不再用成本判断, 改用代码行数)
    if plan.get("file_size_lines", 0) < 100 and plan.get("file_size_lines", 0) > 0:
        return True, "小文件 (<100 行) 跳过确认"

    # 4. 用户偏好 auto_confirm
    pref_file = Path.home() / ".bee-review" / "user-preferences.json"
    if pref_file.exists():
        try:
            prefs = json.loads(pref_file.read_text())
            if prefs.get("settings", {}).get("auto_confirm"):
                return True, "用户偏好 auto_confirm=true"
        except Exception:
            pass

    return False, "需要确认"


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)

    pr = sub.add_parser("render")
    pr.add_argument("--plan", required=True, help="plan JSON 文件")
    pr.add_argument("--show-explain", action="store_true")

    ps = sub.add_parser("should-skip")
    ps.add_argument("--plan", required=True)

    args = parser.parse_args()

    plan_path = Path(args.plan)
    if not plan_path.exists():
        print(f"[ERROR] plan 文件不存在: {plan_path}", file=sys.stderr)
        sys.exit(1)

    plan = json.loads(plan_path.read_text(encoding="utf-8"))

    if args.cmd == "render":
        print(render(plan, args.show_explain))
    elif args.cmd == "should-skip":
        skip, reason = should_skip_confirm(plan)
        print(json.dumps({"skip": skip, "reason": reason}, ensure_ascii=False))


if __name__ == "__main__":
    main()
