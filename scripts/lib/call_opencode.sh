#!/usr/bin/env bash
# call_opencode.sh - OpenCode CLI 统一调用封装
# 用途: 调用 OpenCode 运行任意非交互式 Worker
#
# 用法:
#   call_opencode.sh <model> <prompt-file> <output-file> [timeout_seconds]
#
# 示例:
#   call_opencode.sh "deepseek/deepseek-v4-pro" prompt.md findings.json 120

set -uo pipefail

MODEL="${1:?model required}"
PROMPT_FILE="${2:?prompt file required}"
OUTPUT_FILE="${3:?output file required}"
TIMEOUT="${4:-120}"

WORKER_ID="opencode-${MODEL//\//-}"
LOG_FILE="${OUTPUT_FILE%.json}.log"
START_TS=$(date +%s)

# 检查 prompt 文件存在
if [[ ! -f "$PROMPT_FILE" ]]; then
  echo "[ERROR] prompt file not found: $PROMPT_FILE" >&2
  exit 1
fi

# 调用 opencode run，prompt 通过 stdin 传入，避免命令行参数长度限制
RAW_OUTPUT=$(timeout "$TIMEOUT" opencode run \
  -m "$MODEL" \
  --format json \
  --dangerously-skip-permissions \
  "$(cat "$PROMPT_FILE")" \
  2> "$LOG_FILE") || EXIT_CODE=$?

EXIT_CODE="${EXIT_CODE:-0}"
END_TS=$(date +%s)
LATENCY=$((END_TS - START_TS))

# 提取 JSON: 优先匹配 ```json...``` 代码块，否则取第一个 {...}
extract_json() {
  local input="$1"
  local json
  # 1. ```json ... ``` 代码块
  json=$(echo "$input" | awk '/```json/{flag=1;next}/```/{flag=0}flag')
  if [[ -n "$json" ]] && echo "$json" | python3 -c "import json,sys;json.loads(sys.stdin.read())" 2>/dev/null; then
    echo "$json"
    return 0
  fi
  # 2. ``` ... ``` 任意代码块
  json=$(echo "$input" | awk '/^```/{flag=!flag;next}flag')
  if [[ -n "$json" ]] && echo "$json" | python3 -c "import json,sys;json.loads(sys.stdin.read())" 2>/dev/null; then
    echo "$json"
    return 0
  fi
  # 3. 第一个 {...} 块（贪婪匹配）
  json=$(echo "$input" | python3 -c "
import sys, re
text = sys.stdin.read()
match = re.search(r'\{.*\}', text, re.DOTALL)
if match:
    print(match.group(0))
" 2>/dev/null)
  if [[ -n "$json" ]] && echo "$json" | python3 -c "import json,sys;json.loads(sys.stdin.read())" 2>/dev/null; then
    echo "$json"
    return 0
  fi
  # 4. 直接尝试整个输入
  if echo "$input" | python3 -c "import json,sys;json.loads(sys.stdin.read())" 2>/dev/null; then
    echo "$input"
    return 0
  fi
  return 1
}

# 构造标准化输出
build_response() {
  local status="$1"
  local findings_json="$2"
  local error_msg="${3:-}"

  python3 <<PY
import json, sys
findings_json = '''$findings_json'''
try:
    inner = json.loads(findings_json) if findings_json else {"findings": []}
except Exception:
    inner = {"findings": [], "parse_error": True, "raw_excerpt": findings_json[:500]}

resp = {
    "worker_id": "$WORKER_ID",
    "model": "$MODEL",
    "tool": "opencode",
    "status": "$status",
    "started_at": "$(date -u -r $START_TS '+%Y-%m-%dT%H:%M:%SZ' 2>/dev/null || date -u '+%Y-%m-%dT%H:%M:%SZ')",
    "latency_seconds": $LATENCY,
    "exit_code": $EXIT_CODE,
    "error": "$error_msg" or None,
    "findings": inner.get("findings", []),
    "role": inner.get("role"),
    "raw_meta": {k: v for k, v in inner.items() if k != "findings"}
}
print(json.dumps(resp, ensure_ascii=False, indent=2))
PY
}

# 处理结果
if [[ $EXIT_CODE -eq 124 ]]; then
  build_response "timeout" "" "timeout after ${TIMEOUT}s" > "$OUTPUT_FILE"
  echo "[ERROR] $WORKER_ID timeout" >&2
  exit 124
elif [[ $EXIT_CODE -ne 0 ]]; then
  build_response "failed" "" "exit code $EXIT_CODE; see $LOG_FILE" > "$OUTPUT_FILE"
  echo "[ERROR] $WORKER_ID exit=$EXIT_CODE" >&2
  exit "$EXIT_CODE"
fi

# 提取 JSON
if PARSED=$(extract_json "$RAW_OUTPUT"); then
  build_response "ok" "$PARSED" > "$OUTPUT_FILE"
  echo "[OK] $WORKER_ID done (${LATENCY}s)"
else
  echo "$RAW_OUTPUT" > "${OUTPUT_FILE%.json}.raw"
  build_response "parse_failed" "" "could not extract JSON from output, see ${OUTPUT_FILE%.json}.raw" > "$OUTPUT_FILE"
  echo "[WARN] $WORKER_ID JSON parse failed" >&2
  exit 2
fi
