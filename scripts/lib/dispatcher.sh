#!/usr/bin/env bash
# dispatcher.sh - 并行派发所有 Worker
# 用法: dispatcher.sh <run-dir>
#
# 输入: $run-dir/context/prompt-<role>.md
# 输出: $run-dir/findings/<role>.json (+ .log)
# 注意: CC Agent worker (security/maintainability) 不在此脚本调用，
#       由 orchestrator agent 用 Agent tool 派发。本脚本只负责
#       opencode/codex 这两种"外部 CLI" worker。

set -uo pipefail

RUN_DIR="${1:?run dir required}"
LIB_DIR="$(dirname "$(realpath "$0")")"
BEE_DIR="$(dirname "$LIB_DIR")"

if [[ ! -d "$RUN_DIR/context" ]]; then
  echo "[ERROR] $RUN_DIR/context not found" >&2
  exit 1
fi
mkdir -p "$RUN_DIR/findings"

# 读取 config.json 获取 worker 配置
CONFIG="$BEE_DIR/config.json"
if [[ ! -f "$CONFIG" ]]; then
  echo "[ERROR] $CONFIG not found" >&2
  exit 1
fi

echo "🐝 BeeReview dispatcher 启动 ($(date +%H:%M:%S))"

PIDS=()
WORKER_NAMES=()

# 派发外部 CLI worker
while IFS=$'\t' read -r role tool model timeout; do
  PROMPT_FILE="$RUN_DIR/context/prompt-${role}.md"
  OUTPUT_FILE="$RUN_DIR/findings/${role}.json"

  if [[ ! -f "$PROMPT_FILE" ]]; then
    echo "[SKIP] $role: no prompt file"
    continue
  fi

  case "$tool" in
    opencode)
      echo "  ▶ 派发 $role → opencode/$model (timeout ${timeout}s)"
      "$LIB_DIR/call_opencode.sh" "$model" "$PROMPT_FILE" "$OUTPUT_FILE" "$timeout" &
      PIDS+=($!)
      WORKER_NAMES+=("$role")
      ;;
    codex)
      echo "  ▶ 派发 $role → codex/$model (timeout ${timeout}s)"
      "$LIB_DIR/call_codex.sh" "$model" "$PROMPT_FILE" "$OUTPUT_FILE" "$timeout" &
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
with open("$CONFIG") as f:
    cfg = json.load(f)
for role, w in cfg["workers"].items():
    if not w.get("enabled", True):
        continue
    print(f"{role}\t{w['tool']}\t{w['model']}\t{w.get('timeout_seconds', 120)}")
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

# 不因 worker 失败而退出整个流程，让 aggregator 继续处理已有结果
exit 0
