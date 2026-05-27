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

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=_trace.sh
source "$SCRIPT_DIR/_trace.sh"

if [[ ! -f "$PROMPT_FILE" ]]; then
  echo "[ERROR] prompt file not found: $PROMPT_FILE" >&2
  exit 1
fi

# R1-1: 永久留痕实际下发给 CLI 的 prompt 全文 (返回 prompt_hash)
PROMPT_HASH="$(bee_trace_prompt "$PROMPT_FILE" "opencode")"

REPAIR_ATTEMPTS=0
MAX_REPAIR=2
CUR_PROMPT_FILE="$PROMPT_FILE"
EXIT_CODE=0
PARSE_EXIT=0

# R2-3: 调用 + 解析; JSON 解析失败时回灌原输出让模型修, 最多 2 次 repair-retry (共 3 次尝试)
while : ; do
EXIT_CODE=0
timeout "$TIMEOUT" opencode run \
  -m "$MODEL" \
  --format json \
  --dangerously-skip-permissions \
  "$(cat "$CUR_PROMPT_FILE")" \
  > "$RAW_FILE" 2> "$LOG_FILE" || EXIT_CODE=$?

END_TS=$(date +%s)
LATENCY=$((END_TS - START_TS))

# R1-2: 永久留痕原始 stdout (无论成功/失败/超时都留; 后续成功路径只删 findings 下临时副本)
bee_trace_raw "$RAW_FILE" "opencode"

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
  # 检查 findings 是否为空 → 输出更详细的 ok_empty 诊断
  FINDING_COUNT=$(python3 -c "
import json, os
try:
    d = json.load(open('$PARSED_FILE'))
    print(len(d.get('findings', [])))
except Exception:
    print(0)
")
  # v1.5: 额外检查 input_tokens 异常 (opencode caching bug 时 input 会很小)
  # 注: 用 heredoc + argv 传 RAW_FILE, 避免 python -c 双引号 f-string 与 bash 引号冲突 (旧版此处静默坏成 0,0,0)
  TOKEN_INFO=$(python3 - "$RAW_FILE" 2>/dev/null <<'PY' || echo "0,0,0"
import json, sys
raw_file = sys.argv[1]
try:
    last = None
    with open(raw_file) as f:
        for line in f:
            try:
                obj = json.loads(line.strip())
                if obj.get('type') == 'step_finish':
                    last = obj
            except Exception:
                continue
    if last:
        t = last.get('part', {}).get('tokens', {})
        print(f"{t.get('input', 0)},{t.get('output', 0)},{t.get('cache', {}).get('write', 0)}")
    else:
        print('0,0,0')
except Exception:
    print('0,0,0')
PY
)
  INPUT_TOK=$(echo "$TOKEN_INFO" | cut -d, -f1)
  OUTPUT_TOK=$(echo "$TOKEN_INFO" | cut -d, -f2)
  CACHE_TOK=$(echo "$TOKEN_INFO" | cut -d, -f3)
  PROMPT_LEN=$(wc -c < "$PROMPT_FILE" 2>/dev/null || echo 0)

  # 异常判定: prompt 很长 (>2000 字) 但 input_tokens 极小 (<100) 且 cache_write 大
  # → opencode 把 prompt 全缓存了但没传给 LLM, 视为 ok_empty
  PROMPT_NOT_DELIVERED=0
  if [[ "$PROMPT_LEN" -gt 2000 ]] && [[ "$INPUT_TOK" -lt 100 ]] && [[ "$CACHE_TOK" -gt 1000 ]]; then
    PROMPT_NOT_DELIVERED=1
  fi

  if [[ "$FINDING_COUNT" -eq 0 ]] || [[ "$PROMPT_NOT_DELIVERED" -eq 1 ]]; then
    # ok_empty: 调用成功但 review 实际没起作用
    TEXT_LEN=$(wc -c < "$TEXT_FILE" 2>/dev/null || echo 0)
    if [[ "$PROMPT_NOT_DELIVERED" -eq 1 ]]; then
      DIAGNOSTIC="opencode 把 prompt 全部缓存了, 但没传给 LLM (prompt=${PROMPT_LEN} 字符, input_tokens=${INPUT_TOK}, cache_write=${CACHE_TOK}). 可能是 free 模型限流或 opencode caching bug. 已触发降级到 Claude."
      echo "[WARN] $WORKER_ID prompt 未传到 LLM! input=${INPUT_TOK}, cache=${CACHE_TOK} - 触发降级" >&2
    else
      DIAGNOSTIC="LLM 返回有效 JSON 但 findings 为空。tokens: input=${INPUT_TOK}/output=${OUTPUT_TOK}. 文本响应长度: ${TEXT_LEN} 字符。可能原因: 模型认为代码无问题/限流/prompt 格式问题"
      echo "[WARN] $WORKER_ID ok 但 findings 空 (${LATENCY}s, tokens i=${INPUT_TOK}/o=${OUTPUT_TOK})" >&2
    fi
    emit_response "ok_empty" "$DIAGNOSTIC" > "$OUTPUT_FILE"
    # 保留 text/raw 文件供诊断
    rm -f "$PARSED_FILE"
  else
    emit_response "ok" "" > "$OUTPUT_FILE"
    rm -f "$RAW_FILE" "$TEXT_FILE" "$PARSED_FILE" "${OUTPUT_FILE%.json}.repair.prompt"
    echo "[OK] $WORKER_ID done (${LATENCY}s, $FINDING_COUNT findings, tokens i=${INPUT_TOK}/o=${OUTPUT_TOK})"
  fi
fi
