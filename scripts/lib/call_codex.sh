#!/usr/bin/env bash
# call_codex.sh - Codex CLI 统一调用封装
# 用法: call_codex.sh <model> <prompt-file> <output-file> [timeout_seconds]

set -uo pipefail

MODEL="${1:?model required}"
PROMPT_FILE="${2:?prompt file required}"
OUTPUT_FILE="${3:?output file required}"
TIMEOUT="${4:-120}"

WORKER_ID="codex-${MODEL}"
LOG_FILE="${OUTPUT_FILE%.json}.log"
START_TS=$(date +%s)

if [[ ! -f "$PROMPT_FILE" ]]; then
  echo "[ERROR] prompt file not found: $PROMPT_FILE" >&2
  exit 1
fi

# Codex exec: prompt 通过 stdin 传入
RAW_OUTPUT=$(timeout "$TIMEOUT" bash -c "cat '$PROMPT_FILE' | codex exec -m '$MODEL' --skip-git-repo-check 2>'$LOG_FILE'") || EXIT_CODE=$?

EXIT_CODE="${EXIT_CODE:-0}"
END_TS=$(date +%s)
LATENCY=$((END_TS - START_TS))

# 提取 JSON
extract_json() {
  local input="$1"
  local json
  json=$(echo "$input" | awk '/```json/{flag=1;next}/```/{flag=0}flag')
  if [[ -n "$json" ]] && echo "$json" | python3 -c "import json,sys;json.loads(sys.stdin.read())" 2>/dev/null; then
    echo "$json"; return 0
  fi
  json=$(echo "$input" | awk '/^```/{flag=!flag;next}flag')
  if [[ -n "$json" ]] && echo "$json" | python3 -c "import json,sys;json.loads(sys.stdin.read())" 2>/dev/null; then
    echo "$json"; return 0
  fi
  json=$(echo "$input" | python3 -c "
import sys, re
text = sys.stdin.read()
m = re.search(r'\{.*\}', text, re.DOTALL)
if m: print(m.group(0))
" 2>/dev/null)
  if [[ -n "$json" ]] && echo "$json" | python3 -c "import json,sys;json.loads(sys.stdin.read())" 2>/dev/null; then
    echo "$json"; return 0
  fi
  return 1
}

build_response() {
  local status="$1"
  local findings_json="$2"
  local error_msg="${3:-}"
  python3 <<PY
import json
findings_json = '''$findings_json'''
try:
    inner = json.loads(findings_json) if findings_json else {"findings": []}
except Exception:
    inner = {"findings": [], "parse_error": True, "raw_excerpt": findings_json[:500]}

resp = {
    "worker_id": "$WORKER_ID",
    "model": "$MODEL",
    "tool": "codex",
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

if [[ $EXIT_CODE -eq 124 ]]; then
  build_response "timeout" "" "timeout after ${TIMEOUT}s" > "$OUTPUT_FILE"
  echo "[ERROR] $WORKER_ID timeout" >&2
  exit 124
elif [[ $EXIT_CODE -ne 0 ]]; then
  build_response "failed" "" "exit code $EXIT_CODE; see $LOG_FILE" > "$OUTPUT_FILE"
  echo "[ERROR] $WORKER_ID exit=$EXIT_CODE" >&2
  exit "$EXIT_CODE"
fi

if PARSED=$(extract_json "$RAW_OUTPUT"); then
  build_response "ok" "$PARSED" > "$OUTPUT_FILE"
  echo "[OK] $WORKER_ID done (${LATENCY}s)"
else
  echo "$RAW_OUTPUT" > "${OUTPUT_FILE%.json}.raw"
  build_response "parse_failed" "" "could not extract JSON, see ${OUTPUT_FILE%.json}.raw" > "$OUTPUT_FILE"
  echo "[WARN] $WORKER_ID JSON parse failed" >&2
  exit 2
fi
