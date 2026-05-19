#!/usr/bin/env bash
# call_opencode.sh - OpenCode CLI 统一调用封装 (v3 - 用临时文件传递, 避免转义问题)

set -uo pipefail

MODEL="${1:?model required}"
PROMPT_FILE="${2:?prompt file required}"
OUTPUT_FILE="${3:?output file required}"
TIMEOUT="${4:-120}"

WORKER_ID="opencode-${MODEL//\//-}"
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
timeout "$TIMEOUT" opencode run \
  -m "$MODEL" \
  --format json \
  --dangerously-skip-permissions \
  "$(cat "$PROMPT_FILE")" \
  > "$RAW_FILE" 2> "$LOG_FILE" || EXIT_CODE=$?

END_TS=$(date +%s)
LATENCY=$((END_TS - START_TS))

# 提取文本 + JSON, 结果保存到 PARSED_FILE
PARSE_EXIT=0
python3 - "$RAW_FILE" "$TEXT_FILE" "$PARSED_FILE" <<'PYEOF' || PARSE_EXIT=$?
import sys, json, re

raw_file = sys.argv[1]
text_file = sys.argv[2]
parsed_file = sys.argv[3]

# Stage 1: 拼接所有 text 段
text_parts = []
with open(raw_file, 'r', encoding='utf-8', errors='replace') as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        if obj.get("type") == "text" and isinstance(obj.get("part"), dict):
            t = obj["part"].get("text", "")
            if t:
                text_parts.append(t)

assistant_text = "".join(text_parts)
with open(text_file, 'w', encoding='utf-8') as f:
    f.write(assistant_text)

if not assistant_text:
    sys.exit(1)

# Stage 2: 提取 JSON
def try_parse(s):
    try:
        return json.loads(s)
    except Exception:
        return None

result = None
m = re.search(r"```json\s*\n?(.*?)\n?```", assistant_text, re.DOTALL)
if m:
    result = try_parse(m.group(1))
if result is None:
    m = re.search(r"```\s*\n?(.*?)\n?```", assistant_text, re.DOTALL)
    if m:
        result = try_parse(m.group(1))
if result is None:
    m = re.search(r"(\{.*\})", assistant_text, re.DOTALL)
    if m:
        result = try_parse(m.group(1))
if result is None:
    result = try_parse(assistant_text.strip())

if result is None:
    sys.exit(2)

with open(parsed_file, 'w', encoding='utf-8') as f:
    json.dump(result, f, ensure_ascii=False, indent=2)
sys.exit(0)
PYEOF

# 构造最终输出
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
    "tool": "opencode",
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
  # 检查 findings 是否为空 → 输出更详细的 ok_empty 诊断
  FINDING_COUNT=$(python3 -c "
import json, os
try:
    d = json.load(open('$PARSED_FILE'))
    print(len(d.get('findings', [])))
except Exception:
    print(0)
")
  if [[ "$FINDING_COUNT" -eq 0 ]]; then
    # ok_empty: 调用成功但 LLM 没产生 finding
    # 可能原因: 1) LLM 觉得代码没问题  2) 限流/quota 导致空响应  3) prompt 没传到位
    DIAGNOSTIC="LLM 返回有效 JSON 但 findings 为空。可能原因: (1)模型认为代码无问题 (2)模型限流/quota 不足 (3)prompt 格式问题。文本响应长度: $(wc -c < $TEXT_FILE 2>/dev/null || echo 0) 字符"
    emit_response "ok_empty" "$DIAGNOSTIC" > "$OUTPUT_FILE"
    echo "[WARN] $WORKER_ID ok 但 findings 空 (${LATENCY}s) - 看 ${OUTPUT_FILE%.json}.text 看 LLM 实际响应" >&2
    # 保留 text 文件供诊断
    rm -f "$RAW_FILE" "$PARSED_FILE"
  else
    emit_response "ok" "" > "$OUTPUT_FILE"
    rm -f "$RAW_FILE" "$TEXT_FILE" "$PARSED_FILE"
    echo "[OK] $WORKER_ID done (${LATENCY}s, $FINDING_COUNT findings)"
  fi
fi
