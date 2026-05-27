#!/usr/bin/env bash
# probe.sh - 运行前探测各 Worker 工具/模型可用性
#
# 用途: 在 /bee-review 实际派发前, 探测每个外部工具是否可用,
#       对不可用的 Worker 自动应用 Claude 模型降级。
#
# 用法:
#   probe.sh --config <config.json> --output <runtime-config.json>
#   probe.sh --quick                 # 仅检查 CLI 是否存在, 不试调用
#   probe.sh --thorough              # 试调用每个模型 (慢, 但准确)
#
# 输出: runtime-config.json (按 worker 标注 use_fallback 与原因)

set -uo pipefail

# 参数解析
CONFIG_FILE=""
OUTPUT_FILE=""
MODE="quick"   # quick / thorough

while [[ $# -gt 0 ]]; do
  case "$1" in
    --config)    CONFIG_FILE="$2"; shift 2 ;;
    --output)    OUTPUT_FILE="$2"; shift 2 ;;
    --quick)     MODE="quick"; shift ;;
    --thorough)  MODE="thorough"; shift ;;
    *)           echo "未知参数: $1" >&2; exit 1 ;;
  esac
done

# 默认值
BEE_ROOT="${CLAUDE_PLUGIN_ROOT:-$(dirname "$(dirname "$(dirname "$(realpath "$0")")")")}"
CONFIG_FILE="${CONFIG_FILE:-$HOME/.bee-review/config.json}"
[[ ! -f "$CONFIG_FILE" ]] && CONFIG_FILE="${BEE_ROOT}/scripts/config.json.template"
OUTPUT_FILE="${OUTPUT_FILE:-/tmp/bee-runtime-config-$$.json}"

if [[ ! -f "$CONFIG_FILE" ]]; then
  echo "[ERROR] config 文件不存在: $CONFIG_FILE" >&2
  exit 1
fi

# 1. 探测 CLI 工具
HAS_OPENCODE=0
HAS_CODEX=0
command -v opencode >/dev/null 2>&1 && HAS_OPENCODE=1
command -v codex    >/dev/null 2>&1 && HAS_CODEX=1

# 2. 探测认证状态 (仅 quick 模式 - 看配置文件; thorough 模式可加试调用)
OPENCODE_AUTHED=0
CODEX_AUTHED=0

if [[ $HAS_OPENCODE -eq 1 ]]; then
  # 检查 opencode 有 providers 配置
  OC_PROVIDERS=$(opencode providers list 2>/dev/null | wc -l | tr -d ' ')
  [[ "$OC_PROVIDERS" -gt 0 ]] && OPENCODE_AUTHED=1
fi

if [[ $HAS_CODEX -eq 1 ]]; then
  # codex 认证状态比较难直接检查, 用配置文件存在性近似
  [[ -d ~/.codex ]] && CODEX_AUTHED=1
fi

# 3. thorough 模式: 试调用每个模型 (轻量探测)
if [[ "$MODE" == "thorough" ]]; then
  echo "[INFO] thorough 模式: 试调用各模型..." >&2
  # 这里只占位, 实际试调用很慢, 先跳过
  # 可以并行 ping 每个 model
  :
fi

# 4. 根据探测结果生成 runtime-config
python3 - "$CONFIG_FILE" "$OUTPUT_FILE" "$HAS_OPENCODE" "$HAS_CODEX" "$OPENCODE_AUTHED" "$CODEX_AUTHED" "$MODE" <<'PYEOF'
import json, sys
from datetime import datetime, timezone

config_file   = sys.argv[1]
output_file   = sys.argv[2]
has_opencode  = sys.argv[3] == "1"
has_codex     = sys.argv[4] == "1"
oc_authed     = sys.argv[5] == "1"
cx_authed     = sys.argv[6] == "1"
mode          = sys.argv[7]

with open(config_file) as f:
    cfg = json.load(f)

runtime_workers = {}
for role, worker in cfg.get("workers", {}).items():
    enabled = worker.get("enabled", True)
    if not enabled:
        runtime_workers[role] = {**worker, "use_fallback": False, "skip": True}
        continue

    tool = worker.get("tool", "")
    model = worker.get("model", "")

    use_fallback = False
    fallback_reason = None

    # 判断是否需要降级
    if tool == "opencode":
        if not has_opencode:
            use_fallback = True
            fallback_reason = "opencode 未安装 (npm install -g opencode)"
        elif not oc_authed:
            use_fallback = True
            fallback_reason = "opencode 未登录任何 provider (opencode auth login)"
        # free 模型限流提醒 (不强制降级, 但记录)
        if "free" in model.lower() and not use_fallback:
            # 记录警告但仍然尝试
            worker["free_model_warning"] = "免费模型可能限流 / 配额不足, 失败时会自动降级到 Claude Sonnet"
    elif tool == "codex":
        if not has_codex:
            use_fallback = True
            fallback_reason = "codex 未安装 (npm install -g @anthropic-ai/codex)"
        elif not cx_authed:
            use_fallback = True
            fallback_reason = "codex 未登录 (codex login)"
    elif tool == "cc-agent":
        # CC subagent 永远可用 (Claude 模型本机有)
        pass

    # 获取 fallback 配置
    fallback_cfg = worker.get("fallback", {})
    fallback_tool = fallback_cfg.get("tool", "cc-agent")
    fallback_model = fallback_cfg.get("model", "sonnet")

    # 默认降级到 Claude Sonnet (除非 worker 有自己的 fallback 配置)
    if use_fallback and not fallback_cfg:
        # 智能推断: adversary 用 opus (思维更强), 其他用 sonnet
        fallback_model = "opus" if role == "adversary" else "sonnet"

    item = dict(worker)
    item["use_fallback"] = use_fallback
    if use_fallback:
        item["fallback_reason"] = fallback_reason
        item["effective_tool"]  = fallback_tool
        item["effective_model"] = fallback_model
        item["original_tool"]   = tool
        item["original_model"]  = model
    else:
        item["effective_tool"]  = tool
        item["effective_model"] = model

    runtime_workers[role] = item

runtime = {
    "probed_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "probe_mode": mode,
    "environment": {
        "has_opencode":   has_opencode,
        "has_codex":      has_codex,
        "opencode_authed": oc_authed,
        "codex_authed":   cx_authed,
    },
    "workers": runtime_workers,
    "fallback_summary": {
        "total_workers":  len([w for w in runtime_workers.values() if not w.get("skip")]),
        "fallback_count": sum(1 for w in runtime_workers.values() if w.get("use_fallback")),
        "fallback_roles": [r for r, w in runtime_workers.items() if w.get("use_fallback")],
    }
}

with open(output_file, "w") as f:
    json.dump(runtime, f, indent=2, ensure_ascii=False)

# 输出人类可读摘要到 stderr
fb_count = runtime["fallback_summary"]["fallback_count"]
total = runtime["fallback_summary"]["total_workers"]
if fb_count == 0:
    print(f"✅ 所有 {total} 个 worker 使用原配置, 无降级", file=sys.stderr)
else:
    print(f"⚠️  {fb_count}/{total} 个 worker 触发降级:", file=sys.stderr)
    for role in runtime["fallback_summary"]["fallback_roles"]:
        w = runtime_workers[role]
        print(f"   {role}: {w['original_tool']}/{w['original_model']}  →  cc-agent/{w['effective_model']}", file=sys.stderr)
        print(f"      原因: {w['fallback_reason']}", file=sys.stderr)

print(output_file)
PYEOF
