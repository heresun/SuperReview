#!/usr/bin/env bash
# call_cc_agent.sh - 把 CC subagent 的产出归一化成统一 envelope + 留痕 (R1-6, Q1-D)
#
# CC 内部 worker (security/maintainability/business-flow) 由 orchestrator 经 Agent tool 派发,
# subagent 直接写出 schema JSON (role/investigation/findings)。本 wrapper 把它包装成与
# call_opencode.sh / call_codex.sh 完全一致的 envelope (worker_id/model/tool/prompt_hash/status...),
# 并走 _trace.sh 落 prompts/raw 留痕, 使 CC worker 与外部 worker 的留痕目录结构与 manifest 统一。
#
# 用法:
#   call_cc_agent.sh <model> <prompt_file> <output_file> <raw_json_file> [latency_seconds]
#     raw_json_file = CC subagent 写出的原始 schema JSON
#     output_file   = <run-dir>/findings/<role>.json (归一化后产物)

set -uo pipefail

MODEL="${1:?model required}"
PROMPT_FILE="${2:?prompt file required}"
OUTPUT_FILE="${3:?output file required}"
RAW_JSON="${4:?raw json file required}"
LATENCY="${5:-}"

WORKER_ID="cc-${MODEL}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=_trace.sh
source "$SCRIPT_DIR/_trace.sh"

# R1-1/R1-2: 统一留痕 (prompt 全文 + 原始产物)
PROMPT_HASH="$(bee_trace_prompt "$PROMPT_FILE" "cc-agent")"
bee_trace_raw "$RAW_JSON" "cc-agent"

# 归一化成统一 envelope
python3 - "$RAW_JSON" "$WORKER_ID" "$MODEL" "$PROMPT_HASH" "$OUTPUT_FILE" "$LATENCY" <<'PY'
import json, sys
raw_json, worker_id, model, prompt_hash, out, latency = sys.argv[1:7]
try:
    inner = json.load(open(raw_json, encoding="utf-8"))
    if not isinstance(inner, dict):
        inner = {"findings": [], "parse_error": True}
except Exception:
    inner = {"findings": [], "parse_error": True}

findings = inner.get("findings", []) or []
status = "ok" if findings else "ok_empty"
try:
    lat = int(latency) if latency else None
except Exception:
    lat = None

resp = {
    "worker_id": worker_id,
    "model": model,
    "tool": "cc-agent",
    "prompt_hash": prompt_hash,
    "status": status,
    "latency_seconds": lat,
    "exit_code": 0,
    "repair_attempts": 0,
    "error": None,
    "findings": findings,
    "role": inner.get("role"),
    "raw_meta": {k: v for k, v in inner.items() if k != "findings"},
}
with open(out, "w", encoding="utf-8") as f:
    json.dump(resp, f, ensure_ascii=False, indent=2)
print(f"[OK] {worker_id} normalized ({len(findings)} findings, status={status})")
PY
