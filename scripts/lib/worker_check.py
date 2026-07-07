#!/usr/bin/env python3
"""
worker_check.py - SuperReview Worker 可用性实测

检查 5 个 Worker 在"非降级模式"下的实际可用性:
1. CLI 工具是否安装
2. 是否登录认证
3. 模型是否真的能调通 (可选 ping)
4. 是否会触发 ok_empty 异常

用法:
  worker_check.py                  # 完整检测 (含 ping, 推荐)
  worker_check.py --quick          # 仅检查工具/认证, 不 ping
  worker_check.py --json           # 输出 JSON (机器可读)
  worker_check.py --worker logic   # 只检测某个 worker
"""
from __future__ import annotations
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional


# ─────────────────────────────────────────────────────────────
# 状态常量
# ─────────────────────────────────────────────────────────────
STATUS_OK         = "ok"            # 完全可用
STATUS_OK_QUICK   = "ok_quick"      # 快速模式确认可用 (未 ping)
STATUS_NOT_PINGED = "not_pinged"    # 未做 ping 测试
STATUS_OK_EMPTY   = "ok_empty"      # 调通但 prompt 没传到 LLM (假可用)
STATUS_UNAUTHED   = "unauthed"      # 未登录认证
STATUS_NOT_INSTALLED = "not_installed"  # 工具未安装
STATUS_TIMEOUT    = "timeout"       # 超时
STATUS_ERROR      = "error"         # 其他错误

STATUS_EMOJI = {
    STATUS_OK:         "✅",
    STATUS_OK_QUICK:   "✅",
    STATUS_NOT_PINGED: "❓",
    STATUS_OK_EMPTY:   "⚠️",
    STATUS_UNAUTHED:   "🔒",
    STATUS_NOT_INSTALLED: "❌",
    STATUS_TIMEOUT:    "⏱",
    STATUS_ERROR:      "❌",
}

STATUS_LABEL_CN = {
    STATUS_OK:            "可用",
    STATUS_OK_QUICK:      "可用 (未实测)",
    STATUS_NOT_PINGED:    "未实测",
    STATUS_OK_EMPTY:      "假可用 (prompt 未到 LLM)",
    STATUS_UNAUTHED:      "未登录认证",
    STATUS_NOT_INSTALLED: "工具未安装",
    STATUS_TIMEOUT:       "超时",
    STATUS_ERROR:         "异常",
}

WORKER_EMOJI = {
    "security": "🛡",
    "maintainability": "🧹",
    "logic": "🧠",
    "performance": "⚡",
    "adversary": "😈",
}


# ─────────────────────────────────────────────────────────────
# 工具检测
# ─────────────────────────────────────────────────────────────
def check_cli(cmd: str) -> tuple[bool, Optional[str]]:
    """检查 CLI 是否安装, 返回 (installed, version)"""
    if not shutil.which(cmd):
        return False, None
    try:
        r = subprocess.run([cmd, "--version"], capture_output=True, text=True, timeout=5)
        return True, (r.stdout + r.stderr).strip().split("\n")[0]
    except Exception:
        return True, "unknown"


def check_opencode_auth() -> tuple[bool, list]:
    """检查 opencode 是否登录, 返回 (authed, provider_list)"""
    try:
        r = subprocess.run(["opencode", "providers", "list"], capture_output=True, text=True, timeout=10)
        out = r.stdout + r.stderr
        # 提取 provider 名: 行内含 ● Xxx
        providers = re.findall(r"●\s+(\S+)", out)
        return len(providers) > 0, providers
    except Exception:
        return False, []


def check_codex_auth() -> bool:
    """检查 codex 是否登录"""
    auth_file = Path.home() / ".codex" / "auth.json"
    if not auth_file.exists():
        return False
    try:
        # 检查内容非空
        return auth_file.stat().st_size > 10
    except Exception:
        return False


# ─────────────────────────────────────────────────────────────
# 模型 ping (实际调用)
# ─────────────────────────────────────────────────────────────
def ping_opencode(model: str, timeout: int = 30) -> dict:
    """实测调用 opencode 一次, 返回详细状态"""
    start = time.time()
    try:
        proc = subprocess.run(
            ["opencode", "run", "-m", model, "--format", "json",
             "--dangerously-skip-permissions", "回复 OK"],
            capture_output=True, text=True, timeout=timeout
        )
    except subprocess.TimeoutExpired:
        return {"status": STATUS_TIMEOUT, "latency": timeout, "detail": f"timeout {timeout}s"}
    except Exception as e:
        return {"status": STATUS_ERROR, "latency": time.time() - start, "detail": str(e)}

    latency = round(time.time() - start, 1)
    out = proc.stdout

    # 解析流式 JSON
    input_tok = 0
    output_tok = 0
    cache_write = 0
    has_text = False
    for line in out.split("\n"):
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        if obj.get("type") == "step_finish":
            tokens = obj.get("part", {}).get("tokens", {})
            input_tok = tokens.get("input", 0)
            output_tok = tokens.get("output", 0)
            cache_write = tokens.get("cache", {}).get("write", 0)
        if obj.get("type") == "text" and obj.get("part", {}).get("text"):
            has_text = True

    # 关键判断
    detail = {
        "input_tokens": input_tok,
        "output_tokens": output_tok,
        "cache_write": cache_write,
    }

    # ok_empty: input 极小 + cache 极大 → prompt 没传到 LLM
    if input_tok < 50 and cache_write > 1000 and not has_text:
        return {"status": STATUS_OK_EMPTY, "latency": latency, "detail": detail,
                "warning": "input_tokens 异常低, cache_write 异常高 — 实际审查时会触发降级"}

    if output_tok > 0:
        return {"status": STATUS_OK, "latency": latency, "detail": detail}

    return {"status": STATUS_ERROR, "latency": latency, "detail": detail,
            "warning": "无 output tokens"}


def ping_codex(model: str, timeout: int = 30) -> dict:
    """实测调用 codex 一次"""
    start = time.time()
    try:
        proc = subprocess.run(
            ["bash", "-c", f"echo '回复 OK' | codex exec -m '{model}' --skip-git-repo-check"],
            capture_output=True, text=True, timeout=timeout
        )
    except subprocess.TimeoutExpired:
        return {"status": STATUS_TIMEOUT, "latency": timeout, "detail": f"timeout {timeout}s"}
    except Exception as e:
        return {"status": STATUS_ERROR, "latency": time.time() - start, "detail": str(e)}

    latency = round(time.time() - start, 1)
    out = (proc.stdout + proc.stderr)

    # 检查错误关键字
    if re.search(r"401|Unauthorized", out):
        return {"status": STATUS_UNAUTHED, "latency": latency, "detail": "codex 401 Unauthorized — 需要 codex login"}
    if re.search(r"403|Forbidden", out):
        return {"status": STATUS_ERROR, "latency": latency, "detail": "codex 403 Forbidden"}
    if "OK" in out or "ok" in out.lower()[-200:]:
        return {"status": STATUS_OK, "latency": latency, "detail": "响应正常"}
    return {"status": STATUS_ERROR, "latency": latency, "detail": out[-200:]}


# ─────────────────────────────────────────────────────────────
# 单 Worker 检测
# ─────────────────────────────────────────────────────────────
def check_worker(role: str, worker_cfg: dict, do_ping: bool, env: dict) -> dict:
    """检测单个 worker, 返回完整状态字典"""
    tool = worker_cfg.get("tool", "")
    model = worker_cfg.get("model", "")
    fallback = worker_cfg.get("fallback", {})

    result = {
        "role": role,
        "tool": tool,
        "model": model,
        "fallback_to": f"{fallback.get('tool', 'cc-agent')}/{fallback.get('model', 'sonnet')}" if fallback else None,
        "status": STATUS_NOT_PINGED,
        "latency": None,
        "detail": None,
        "warning": None,
    }

    # cc-agent 永远可用
    if tool == "cc-agent":
        result["status"] = STATUS_OK
        result["detail"] = "Claude Code 本机调用"
        return result

    # opencode 类
    if tool == "opencode":
        if not env["has_opencode"]:
            result["status"] = STATUS_NOT_INSTALLED
            result["detail"] = "opencode CLI 未安装"
            return result
        if not env["opencode_authed"]:
            result["status"] = STATUS_UNAUTHED
            result["detail"] = "opencode 未登录任何 provider"
            return result
        if not do_ping:
            result["status"] = STATUS_OK_QUICK
            return result
        # 实际 ping
        ping = ping_opencode(model, timeout=30)
        result.update(ping)
        return result

    # codex 类
    if tool == "codex":
        if not env["has_codex"]:
            result["status"] = STATUS_NOT_INSTALLED
            result["detail"] = "codex CLI 未安装"
            return result
        if not env["codex_authed"]:
            result["status"] = STATUS_UNAUTHED
            result["detail"] = "codex 未登录 (无 ~/.codex/auth.json)"
            return result
        if not do_ping:
            result["status"] = STATUS_OK_QUICK
            return result
        ping = ping_codex(model, timeout=30)
        result.update(ping)
        return result

    result["status"] = STATUS_ERROR
    result["detail"] = f"未知 tool: {tool}"
    return result


# ─────────────────────────────────────────────────────────────
# 主流程
# ─────────────────────────────────────────────────────────────
def detect_env() -> dict:
    has_oc, oc_ver = check_cli("opencode")
    has_cx, cx_ver = check_cli("codex")
    oc_authed, providers = check_opencode_auth() if has_oc else (False, [])
    cx_authed = check_codex_auth() if has_cx else False
    return {
        "has_opencode": has_oc, "opencode_version": oc_ver,
        "has_codex": has_cx, "codex_version": cx_ver,
        "opencode_authed": oc_authed, "opencode_providers": providers,
        "codex_authed": cx_authed,
    }


def load_config() -> dict:
    """加载配置 (优先用户 config, 兜底 template)"""
    candidates = [
        Path.home() / ".sr" / "config.json",
        Path(os.environ.get("CLAUDE_PLUGIN_ROOT", "")) / "scripts" / "config.json.template",
        Path.home() / ".claude" / "plugins" / "marketplaces" / "super-review" / "scripts" / "config.json.template",
        Path.home() / "AIProjects" / "super-review" / "scripts" / "config.json.template",
    ]
    for c in candidates:
        if c.exists():
            try:
                return json.loads(c.read_text(encoding="utf-8"))
            except Exception:
                continue
    return {}


def render_human(env: dict, results: list, do_ping: bool) -> str:
    """人类可读输出"""
    lines = []
    lines.append("")
    lines.append("╔══════════════════════════════════════════════════════════════════════════════╗")
    lines.append("║  🧬  SuperReview Worker 可用性检测                                              ║")
    lines.append("╠══════════════════════════════════════════════════════════════════════════════╣")
    lines.append("")
    lines.append(f"  环境:  opencode {'✅' if env['has_opencode'] else '❌'}  "
                 f"codex {'✅' if env['has_codex'] else '❌'}  "
                 f"oc_auth {'✅' if env['opencode_authed'] else '❌'}  "
                 f"cx_auth {'✅' if env['codex_authed'] else '❌'}")
    if env["opencode_providers"]:
        lines.append(f"  OpenCode providers: {', '.join(env['opencode_providers'])}")
    lines.append("")
    lines.append("  " + "─" * 76)
    lines.append("  " + f"{'Worker':<18} {'工具+模型':<42} {'状态':<14} 耗时")
    lines.append("  " + "─" * 76)

    counts = {"ok": 0, "ok_empty": 0, "unauthed": 0, "not_installed": 0, "timeout": 0, "error": 0, "ok_quick": 0, "not_pinged": 0}
    for r in results:
        emoji = STATUS_EMOJI.get(r["status"], "❓")
        label = STATUS_LABEL_CN.get(r["status"], r["status"])
        role_emoji = WORKER_EMOJI.get(r["role"], "🤖")
        tool_model = f"{r['tool']} / {r['model']}"[:40]
        latency_s = f"{r['latency']}s" if r.get('latency') else "-"
        lines.append(f"  {role_emoji} {r['role']:<14} {tool_model:<42} {emoji} {label:<12} {latency_s}")
        if r.get("warning"):
            lines.append(f"     ⚠️  {r['warning']}")
        if r.get("detail") and r["status"] not in ("ok", "ok_quick"):
            detail_str = str(r["detail"])[:80]
            lines.append(f"     └─ {detail_str}")
        counts[r["status"]] = counts.get(r["status"], 0) + 1

    lines.append("  " + "─" * 76)
    lines.append("")

    # 汇总
    native_ok = counts.get("ok", 0) + counts.get("ok_quick", 0)
    will_fallback = counts.get("ok_empty", 0) + counts.get("unauthed", 0) + counts.get("not_installed", 0) + counts.get("timeout", 0) + counts.get("error", 0)
    total = len(results)

    lines.append(f"  📊 汇总: {native_ok}/{total} 原生可用 · {will_fallback}/{total} 将触发降级 (用 Claude 替代)")
    lines.append("")

    # 操作建议
    suggestions = []
    for r in results:
        if r["status"] == STATUS_NOT_INSTALLED and r["tool"] == "opencode":
            suggestions.append("  • 安装 opencode: npm install -g opencode")
        elif r["status"] == STATUS_NOT_INSTALLED and r["tool"] == "codex":
            suggestions.append("  • 安装 codex: npm install -g @anthropic-ai/codex")
        elif r["status"] == STATUS_UNAUTHED and r["tool"] == "opencode":
            suggestions.append("  • 登录 opencode: opencode auth login")
        elif r["status"] == STATUS_UNAUTHED and r["tool"] == "codex":
            suggestions.append("  • 登录 codex: codex login")
        elif r["status"] == STATUS_OK_EMPTY:
            suggestions.append(f"  • {r['role']} 触发 ok_empty (caching bug), 建议升级 {r['model']} 到付费版")

    if suggestions:
        lines.append("  🛠 修复建议:")
        # 去重
        for s in dict.fromkeys(suggestions):
            lines.append(s)
        lines.append("")

    if will_fallback > 0:
        lines.append("  💡 即使有降级, SuperReview 仍能完成审查 (用 Claude Agent 替代)")
        lines.append("     5 个 worker 维度永远齐全 ✅")
    else:
        lines.append("  🎉 全部 5 个 worker 原生可用!")

    lines.append("")
    lines.append("╚══════════════════════════════════════════════════════════════════════════════╝")
    if not do_ping:
        lines.append("\n  (--quick 模式: 仅检查工具/认证, 未实际 ping 模型. 完整模式去掉 --quick)")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument("--quick", action="store_true", help="跳过 ping 测试")
    parser.add_argument("--worker", help="只检测指定 worker (security/maintainability/logic/performance/adversary)")
    args = parser.parse_args()

    cfg = load_config()
    if not cfg:
        print("[ERROR] 找不到 config.json", file=sys.stderr)
        sys.exit(1)

    env = detect_env()
    do_ping = not args.quick

    results = []
    workers = cfg.get("workers", {})
    if args.worker:
        if args.worker not in workers:
            print(f"[ERROR] 未知 worker: {args.worker}", file=sys.stderr)
            sys.exit(1)
        workers = {args.worker: workers[args.worker]}

    for role, w_cfg in workers.items():
        if not w_cfg.get("enabled", True):
            continue
        if not args.json:
            print(f"  ⏳ 检测 {role}...", file=sys.stderr)
        r = check_worker(role, w_cfg, do_ping, env)
        results.append(r)

    out = {
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "ping_mode": "full" if do_ping else "quick",
        "environment": env,
        "results": results,
        "summary": {
            "total": len(results),
            "ok_native": sum(1 for r in results if r["status"] in ("ok", "ok_quick")),
            "will_fallback": sum(1 for r in results if r["status"] in ("ok_empty", "unauthed", "not_installed", "timeout", "error")),
        }
    }

    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print(render_human(env, results, do_ping))


if __name__ == "__main__":
    main()
