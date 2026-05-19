#!/usr/bin/env bash
# call_codex.sh - Codex CLI 统一调用封装 (v1.4.1 - 复用 opencode 的健壮架构)

set -uo pipefail

MODEL="${1:?model required}"
PROMPT_FILE="${2:?prompt file required}"
OUTPUT_FILE="${3:?output file required}"
TIMEOUT="${4:-180}"

WORKER_ID="codex-${MODEL}"
LOG_FILE="${OUTPUT_FILE%.json}.log"
RAW_FILE="${OUTPUT_FILE%.json}.raw"
TEXT_FILE="${OUTPUT_FILE%.json}.text"
PARSED_FILE="${OUTPUT_FILE%.json}.parsed"
START_TS=$(date +%s)

if [[ ! -f "$PROMPT_FILE" ]]; then
  echo "[ERROR] prompt file not found: $PROMPT_FILE" >&2
  exit 1
fi

EXIT_CODE=0
timeout "$TIMEOUT" bash -c "cat '$PROMPT_FILE' | codex exec -m '$MODEL' --skip-git-repo-check" \
  > "$RAW_FILE" 2> "$LOG_FILE" || EXIT_CODE=$?

END_TS=$(date +%s)
LATENCY=$((END_TS - START_TS))

PARSE_EXIT=0
python3 - "$RAW_FILE" "$TEXT_FILE" "$PARSED_FILE" <<'PYEOF' || PARSE_EXIT=$?
import sys, json, re

raw_file, text_file, parsed_file = sys.argv[1], sys.argv[2], sys.argv[3]

# Codex 输出的是混合文本 (含 banner + AI 回复), 全文当作文本提取
with open(raw_file, 'r', encoding='utf-8', errors='replace') as f:
    text = f.read()
with open(text_file, 'w') as f:
    f.write(text)

if not text.strip():
    sys.exit(1)

def try_parse(s):
    try:
        return json.loads(s)
    except Exception:
        return None

result = None
for pattern in [r"```json\s*\n?(.*?)\n?```", r"```\s*\n?(.*?)\n?```", r"(\{.*\})"]:
    m = re.search(pattern, text, re.DOTALL)
    if m:
        result = try_parse(m.group(1))
        if result:
            break

if result is None:
    result = try_parse(text.strip())

if result is None:
    sys.exit(2)

with open(parsed_file, 'w') as f:
    json.dump(result, f, ensure_ascii=False, indent=2)
sys.exit(0)
PYEOF

emit_response() {
  local status="$1"
  local error_msg="${2:-}"
  python3 - "$PARSED_FILE" "$status" "$error_msg" <<PYEOF
import json, sys, os
parsed_file = sys.argv[1]
status = sys.argv[2]
error_msg = sys.argv[3] if len(sys.argv) > 3 else ""

inner = {"findings": []}
if os.path.exists(parsed_file):
    try:
        with open(parsed_file) as f:
            inner = json.load(f)
    except Exception:
        inner = {"findings": [], "parse_error": True}

resp = {
    "worker_id": "$WORKER_ID",
    "model": "$MODEL",
    "tool": "codex",
    "status": status,
    "started_at": "$(date -u -r $START_TS '+%Y-%m-%dT%H:%M:%SZ' 2>/dev/null || date -u '+%Y-%m-%dT%H:%M:%SZ')",
    "latency_seconds": $LATENCY,
    "exit_code": $EXIT_CODE,
    "error": error_msg if error_msg else None,
    "findings": inner.get("findings", []),
    "role": inner.get("role"),
    "raw_meta": {k: v for k, v in inner.items() if k != "findings"}
}
print(json.dumps(resp, ensure_ascii=False, indent=2))
PYEOF
}

if [[ $EXIT_CODE -eq 124 ]]; then
  emit_response "timeout" "timeout after ${TIMEOUT}s" > "$OUTPUT_FILE"
  echo "[ERROR] $WORKER_ID timeout" >&2
  exit 124
elif [[ $EXIT_CODE -ne 0 ]]; then
  emit_response "failed" "exit code $EXIT_CODE; see $LOG_FILE" > "$OUTPUT_FILE"
  echo "[ERROR] $WORKER_ID exit=$EXIT_CODE" >&2
  exit "$EXIT_CODE"
elif [[ $PARSE_EXIT -ne 0 ]]; then
  emit_response "parse_failed" "could not extract JSON; see $RAW_FILE $TEXT_FILE" > "$OUTPUT_FILE"
  echo "[WARN] $WORKER_ID JSON parse failed (raw=$RAW_FILE)" >&2
  exit 2
else
  FINDING_COUNT=$(python3 -c "
import json
try:
    print(len(json.load(open('$PARSED_FILE')).get('findings', [])))
except:
    print(0)
")
  if [[ "$FINDING_COUNT" -eq 0 ]]; then
    TEXT_LEN=$(wc -c < "$TEXT_FILE" 2>/dev/null || echo 0)
    DIAGNOSTIC="LLM 返回有效 JSON 但 findings 为空。可能原因: (1)模型认为代码无问题 (2)模型限流/quota 不足 (3)prompt 格式问题。文本响应长度: ${TEXT_LEN} 字符"
    emit_response "ok_empty" "$DIAGNOSTIC" > "$OUTPUT_FILE"
    echo "[WARN] $WORKER_ID ok 但 findings 空 (${LATENCY}s) - 看 $TEXT_FILE 看 LLM 实际响应" >&2
    rm -f "$RAW_FILE" "$PARSED_FILE"
  else
    emit_response "ok" "" > "$OUTPUT_FILE"
    rm -f "$RAW_FILE" "$TEXT_FILE" "$PARSED_FILE"
    echo "[OK] $WORKER_ID done (${LATENCY}s, $FINDING_COUNT findings)"
  fi
fi
