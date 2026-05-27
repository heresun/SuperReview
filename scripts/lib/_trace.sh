#!/usr/bin/env bash
# _trace.sh - BeeReview 留痕辅助 (R1-1 / R1-2 / R1-7)
#
# 供 call_opencode.sh / call_codex.sh source 复用, 避免两处重复 (DRY)。
# 把"实际下发的 prompt 全文"与"外部 CLI 原始 stdout"永久落盘, 并写注释头标明
# worker_id/model/tool/role/run_id/prompt_hash/ts —— 任何一份留痕文件单独拎出来都能溯源。
#
# 调用方约定 (source 前应已设置):
#   WORKER_ID  - 如 opencode-deepseek-v4
#   MODEL      - 模型名
#   OUTPUT_FILE- <run-dir>/findings/<role>.json (用于反推 run 目录与 role)
#
# 提供函数:
#   bee_sha256 <file>                 -> 打印文件 SHA256 (跨平台), 失败打印 "unavailable"
#   bee_trace_prompt <prompt_file> <tool>  -> 落 prompts/<role>.prompt.txt + 头, 打印 prompt_hash
#   bee_trace_raw    <raw_file>    <tool>  -> 落 raw/<role>.stdout + 头 (永不删)

# 跨平台 SHA256
bee_sha256() {
  local f="$1"
  if [[ ! -f "$f" ]]; then
    echo "unavailable"
    return 0
  fi
  if command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$f" 2>/dev/null | awk '{print $1}'
  elif command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$f" 2>/dev/null | awk '{print $1}'
  else
    echo "unavailable"
  fi
}

# 从 OUTPUT_FILE (= <run-dir>/findings/<role>.json) 反推 run 目录
bee_run_dir() {
  dirname "$(dirname "$1")"
}

# 从 OUTPUT_FILE 反推 role (去掉 .json)
bee_role() {
  local base
  base="$(basename "$1")"
  echo "${base%.json}"
}

# R1-1: 把实际下发给 CLI 的 prompt 全文永久落盘 + 注释头; 打印 prompt_hash
bee_trace_prompt() {
  local prompt_file="$1" tool="$2"
  local run_dir role ph ts dst run_id
  run_dir="$(bee_run_dir "$OUTPUT_FILE")"
  role="$(bee_role "$OUTPUT_FILE")"
  run_id="$(basename "$run_dir")"
  mkdir -p "$run_dir/prompts"
  ph="$(bee_sha256 "$prompt_file")"
  ts="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  dst="$run_dir/prompts/${role}.prompt.txt"
  {
    echo "# worker_id=${WORKER_ID} model=${MODEL} tool=${tool} role=${role} run_id=${run_id} prompt_hash=${ph} ts=${ts}"
    echo "# --- 以下为实际下发给 ${tool} CLI 的 prompt 全文 (R1-1, 永久留底) ---"
    cat "$prompt_file" 2>/dev/null
  } > "$dst"
  echo "$ph"
}

# R1-2: 把外部 CLI 原始 stdout 永久落盘 + 注释头 (无论成功失败都留, 不删)
bee_trace_raw() {
  local raw_file="$1" tool="$2"
  local run_dir role ts dst run_id
  run_dir="$(bee_run_dir "$OUTPUT_FILE")"
  role="$(bee_role "$OUTPUT_FILE")"
  run_id="$(basename "$run_dir")"
  mkdir -p "$run_dir/raw"
  ts="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  dst="$run_dir/raw/${role}.stdout"
  {
    echo "# worker_id=${WORKER_ID} model=${MODEL} tool=${tool} role=${role} run_id=${run_id} ts=${ts}"
    echo "# --- 以下为 ${tool} CLI 的原始 stdout 全文 (R1-2, 永久留底, 不删) ---"
    [[ -f "$raw_file" ]] && cat "$raw_file" 2>/dev/null
  } > "$dst"
}
