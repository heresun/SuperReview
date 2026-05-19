#!/usr/bin/env bash
# dispatcher.sh - 并行派发外部 CLI worker (支持降级)
#
# 用法:
#   dispatcher.sh <run-dir>
#
# 行为:
# 1. 读取 <run-dir>/runtime-config.json (由 probe.sh 生成)
# 2. 只派发 use_fallback=false 且 tool != cc-agent 的 worker
# 3. 派发失败时写 <run-dir>/findings/_fallback-needed-<role>.json
#    供 orchestrator 后续用 CC Agent 接管

set -uo pipefail

RUN_DIR="${1:?run dir required}"
LIB_DIR="$(dirname "$(realpath "$0")")"
BEE_DIR="$(dirname "$LIB_DIR")"

if [[ ! -d "$RUN_DIR/context" ]]; then
  echo "[ERROR] $RUN_DIR/context not found" >&2
  exit 1
fi
mkdir -p "$RUN_DIR/findings"

# 优先读 runtime-config.json (probe.sh 生成), 否则 fallback 到原始 config
RUNTIME_CONFIG="$RUN_DIR/runtime-config.json"
ORIG_CONFIG="$BEE_DIR/config.json"
[[ ! -f "$ORIG_CONFIG" ]] && ORIG_CONFIG="$BEE_DIR/config.json.template"

CONFIG_TO_USE="$ORIG_CONFIG"
[[ -f "$RUNTIME_CONFIG" ]] && CONFIG_TO_USE="$RUNTIME_CONFIG"

if [[ ! -f "$CONFIG_TO_USE" ]]; then
  echo "[ERROR] 找不到 config: $CONFIG_TO_USE" >&2
  exit 1
fi

echo "🐝 BeeReview dispatcher 启动 ($(date +%H:%M:%S))"
echo "   config: $CONFIG_TO_USE"

PIDS=()
WORKER_NAMES=()

# 派发 worker
while IFS=$'\t' read -r role tool model timeout use_fallback fallback_reason; do
  PROMPT_FILE="$RUN_DIR/context/prompt-${role}.md"
  OUTPUT_FILE="$RUN_DIR/findings/${role}.json"

  if [[ ! -f "$PROMPT_FILE" ]]; then
    echo "  ⏭ 跳过 $role: 无 prompt 文件"
    continue
  fi

  # 如果标记为降级 → 写 fallback-needed marker, 让 orchestrator 用 CC Agent 接管
  if [[ "$use_fallback" == "True" || "$use_fallback" == "true" ]]; then
    cat > "$RUN_DIR/findings/_fallback-needed-${role}.json" <<MARKER
{
  "role": "$role",
  "original_tool": "$tool",
  "original_model": "$model",
  "fallback_reason": "$fallback_reason",
  "prompt_file": "$PROMPT_FILE",
  "output_file": "$OUTPUT_FILE",
  "marked_by": "dispatcher",
  "marked_at": "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
}
MARKER
    echo "  ⚠️  标记 $role 需 CC fallback: $fallback_reason"
    continue
  fi

  case "$tool" in
    opencode)
      echo "  ▶ 派发 $role → opencode/$model (timeout ${timeout}s)"
      (
        "$LIB_DIR/call_opencode.sh" "$model" "$PROMPT_FILE" "$OUTPUT_FILE" "$timeout"
        EXIT=$?
        # 检查输出文件的 status, ok_empty 也应触发降级
        STATUS=$(python3 -c "
import json
try:
    print(json.load(open('$OUTPUT_FILE')).get('status', 'unknown'))
except:
    print('unknown')
" 2>/dev/null || echo "unknown")
        if [[ $EXIT -ne 0 ]] || [[ "$STATUS" == "ok_empty" ]] || [[ "$STATUS" == "timeout" ]] || [[ "$STATUS" == "parse_failed" ]] || [[ "$STATUS" == "failed" ]]; then
          # 失败 → 写 fallback marker, 让 orchestrator 用 CC 接管
          cat > "$RUN_DIR/findings/_fallback-needed-${role}.json" <<RT_MARKER
{
  "role": "$role",
  "original_tool": "$tool",
  "original_model": "$model",
  "fallback_reason": "运行时失败 (exit=$EXIT, status=$STATUS, 见 ${OUTPUT_FILE%.json}.log)",
  "prompt_file": "$PROMPT_FILE",
  "output_file": "$OUTPUT_FILE",
  "marked_by": "dispatcher-runtime",
  "marked_at": "$(date -u +%Y-%m-%dT%H:%M:%SZ)",
  "original_exit_code": $EXIT
}
RT_MARKER
          echo "  ⚠️  $role 运行时失败, 已标记降级 (exit=$EXIT)" >&2
        fi
      ) &
      PIDS+=($!)
      WORKER_NAMES+=("$role")
      ;;
    codex)
      echo "  ▶ 派发 $role → codex/$model (timeout ${timeout}s)"
      (
        "$LIB_DIR/call_codex.sh" "$model" "$PROMPT_FILE" "$OUTPUT_FILE" "$timeout"
        EXIT=$?
        STATUS=$(python3 -c "
import json
try:
    print(json.load(open('$OUTPUT_FILE')).get('status', 'unknown'))
except:
    print('unknown')
" 2>/dev/null || echo "unknown")
        if [[ $EXIT -ne 0 ]] || [[ "$STATUS" == "ok_empty" ]] || [[ "$STATUS" == "timeout" ]] || [[ "$STATUS" == "parse_failed" ]] || [[ "$STATUS" == "failed" ]]; then
          cat > "$RUN_DIR/findings/_fallback-needed-${role}.json" <<RT_MARKER
{
  "role": "$role",
  "original_tool": "$tool",
  "original_model": "$model",
  "fallback_reason": "运行时失败 (exit=$EXIT, status=$STATUS, 见 ${OUTPUT_FILE%.json}.log)",
  "prompt_file": "$PROMPT_FILE",
  "output_file": "$OUTPUT_FILE",
  "marked_by": "dispatcher-runtime",
  "marked_at": "$(date -u +%Y-%m-%dT%H:%M:%SZ)",
  "original_exit_code": $EXIT
}
RT_MARKER
          echo "  ⚠️  $role 运行时失败, 已标记降级 (exit=$EXIT)" >&2
        fi
      ) &
      PIDS+=($!)
      WORKER_NAMES+=("$role")
      ;;
    cc-agent)
      echo "  ⏭ 跳过 $role (cc-agent 类型由 orchestrator 直接派发)"
      ;;
    *)
      echo "  ❓ 未知 tool: $tool ($role)"
      ;;
  esac
done < <(python3 <<PY
import json
with open("$CONFIG_TO_USE") as f:
    cfg = json.load(f)
for role, w in cfg.get("workers", {}).items():
    if w.get("skip", False):
        continue
    if not w.get("enabled", True):
        continue
    # runtime-config 提供 effective_tool/effective_model, 但 dispatcher 用原始 tool/model
    # (effective 是 CC Agent 用的, dispatcher 不调 CC)
    tool = w.get("tool", "")
    model = w.get("model", "")
    timeout = w.get("timeout_seconds", 120)
    use_fallback = w.get("use_fallback", False)
    fallback_reason = w.get("fallback_reason", "")
    # 转义 tab
    fallback_reason = fallback_reason.replace("\t", " ").replace("\n", " ")
    print(f"{role}\t{tool}\t{model}\t{timeout}\t{use_fallback}\t{fallback_reason}")
PY
)

echo ""
echo "⏳ 等待 ${#PIDS[@]} 个外部 Worker 完成..."

FAILED=()
SUCCEEDED=()
for i in "${!PIDS[@]}"; do
  PID="${PIDS[$i]}"
  NAME="${WORKER_NAMES[$i]}"
  if wait "$PID"; then
    SUCCEEDED+=("$NAME")
  else
    FAILED+=("$NAME (exit=$?)")
  fi
done

echo ""
echo "📊 派发完成: 成功 ${#SUCCEEDED[@]} / 失败 ${#FAILED[@]}"
[[ ${#SUCCEEDED[@]} -gt 0 ]] && echo "  ✅ ${SUCCEEDED[*]}"
[[ ${#FAILED[@]} -gt 0 ]] && echo "  ❌ ${FAILED[*]}"

# 检查 fallback marker
FALLBACK_COUNT=$(find "$RUN_DIR/findings/" -name "_fallback-needed-*.json" 2>/dev/null | wc -l | tr -d ' ')
if [[ "$FALLBACK_COUNT" -gt 0 ]]; then
  echo ""
  echo "⚠️  $FALLBACK_COUNT 个 worker 需要 CC fallback, 由 orchestrator 接管"
fi

exit 0
