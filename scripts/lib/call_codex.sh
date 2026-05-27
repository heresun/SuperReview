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

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=_trace.sh
source "$SCRIPT_DIR/_trace.sh"

if [[ ! -f "$PROMPT_FILE" ]]; then
  echo "[ERROR] prompt file not found: $PROMPT_FILE" >&2
  exit 1
fi

# R1-1: 永久留痕实际下发给 CLI 的 prompt 全文 (返回 prompt_hash)
PROMPT_HASH="$(bee_trace_prompt "$PROMPT_FILE" "codex")"

REPAIR_ATTEMPTS=0
MAX_REPAIR=2
CUR_PROMPT_FILE="$PROMPT_FILE"
EXIT_CODE=0
PARSE_EXIT=0

# R2-3: 调用 + 解析; JSON 解析失败时回灌原输出让模型修, 最多 2 次 repair-retry (共 3 次尝试)
while : ; do
EXIT_CODE=0
timeout "$TIMEOUT" bash -c "cat '$CUR_PROMPT_FILE' | codex exec -m '$MODEL' --skip-git-repo-check" \
  > "$RAW_FILE" 2> "$LOG_FILE" || EXIT_CODE=$?

END_TS=$(date +%s)
LATENCY=$((END_TS - START_TS))

# R1-2: 永久留痕原始 stdout (无论成功/失败/超时都留; 后续成功路径只删 findings 下临时副本)
bee_trace_raw "$RAW_FILE" "codex"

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

  # R2-3: 决定是否 repair-retry
  if [[ $EXIT_CODE -ne 0 || $PARSE_EXIT -eq 0 ]]; then
    break   # 硬失败(超时/非0退出, repair 无意义) 或 已解析成功
  fi
  if [[ $REPAIR_ATTEMPTS -ge $MAX_REPAIR ]]; then
    break   # 重试额度耗尽
  fi
  REPAIR_ATTEMPTS=$((REPAIR_ATTEMPTS + 1))
  echo "[WARN] $WORKER_ID JSON 解析失败, 第 ${REPAIR_ATTEMPTS}/${MAX_REPAIR} 次 repair-retry" >&2
  REPAIR_PROMPT_FILE="${OUTPUT_FILE%.json}.repair.prompt"
  {
    cat "$PROMPT_FILE"
    printf '\n\n---\n⚠ 你上一次的输出无法被解析为合法 JSON。请**只输出一个合法 JSON 对象**, 严格遵守上方 schema, 不要任何 markdown 围栏之外的文字与解释。\n你上一次输出的片段(供你修正):\n```\n'
    head -c 2000 "$TEXT_FILE" 2>/dev/null || head -c 2000 "$RAW_FILE" 2>/dev/null
    printf '\n```\n'
  } > "$REPAIR_PROMPT_FILE"
  CUR_PROMPT_FILE="$REPAIR_PROMPT_FILE"
done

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
    "prompt_hash": "$PROMPT_HASH",
    "status": status,
    "started_at": "$(date -u -r $START_TS '+%Y-%m-%dT%H:%M:%SZ' 2>/dev/null || date -u '+%Y-%m-%dT%H:%M:%SZ')",
    "latency_seconds": $LATENCY,
    "exit_code": $EXIT_CODE,
    "repair_attempts": $REPAIR_ATTEMPTS,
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
    rm -f "$RAW_FILE" "$TEXT_FILE" "$PARSED_FILE" "${OUTPUT_FILE%.json}.repair.prompt"
    echo "[OK] $WORKER_ID done (${LATENCY}s, $FINDING_COUNT findings)"
  fi
fi
