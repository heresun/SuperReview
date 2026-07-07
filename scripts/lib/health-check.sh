#!/usr/bin/env bash
# health-check.sh - SuperReview 环境自检脚本
#
# 用法:
#   health-check.sh              # 完整检查 + 彩色输出
#   health-check.sh --json       # JSON 输出（机器可读）
#   health-check.sh --quiet      # 仅输出 exit code (0=合规, 1=必需缺失, 2=可选缺失)
#   health-check.sh --mark-done  # 通过后写入完成标记
#
# 退出码:
#   0 = 完全合规
#   1 = 必需依赖缺失 (无法使用)
#   2 = 可选依赖缺失 (部分 worker 不可用)

set -uo pipefail

# 老数据自动迁移 (bee-review → SuperReview 改名, 一次性, 幂等)
if [[ -d "$HOME/.bee-review" && ! -e "$HOME/.sr" ]]; then
  mv "$HOME/.bee-review" "$HOME/.sr" 2>/dev/null \
    && echo "📦 已迁移旧数据目录 ~/.bee-review → ~/.sr (经验库/偏好/历史 runs 无损保留)"
fi

# 颜色（终端检测）
if [[ -t 1 ]] && [[ "${NO_COLOR:-}" != "1" ]]; then
  C_RED='\033[0;31m'; C_GREEN='\033[0;32m'; C_YELLOW='\033[0;33m'
  C_BLUE='\033[0;34m'; C_CYAN='\033[0;36m'; C_BOLD='\033[1m'; C_RESET='\033[0m'
else
  C_RED=''; C_GREEN=''; C_YELLOW=''; C_BLUE=''; C_CYAN=''; C_BOLD=''; C_RESET=''
fi

# 解析参数
MODE="human"   # human | json | quiet
MARK_DONE=0
for arg in "$@"; do
  case "$arg" in
    --json)      MODE="json" ;;
    --quiet)     MODE="quiet" ;;
    --mark-done) MARK_DONE=1 ;;
    -h|--help)
      grep "^#" "$0" | head -20 | sed 's/^# \?//'
      exit 0
      ;;
  esac
done

# 全局结果收集
declare -a RESULTS_JSON
REQUIRED_MISSING=0
OPTIONAL_MISSING=0
TOTAL_CHECKS=0
PASSED_CHECKS=0

# 检查辅助函数
record() {
  local key="$1" status="$2" level="$3" message="$4" fix="${5:-}"
  TOTAL_CHECKS=$((TOTAL_CHECKS + 1))
  [[ "$status" == "ok" ]] && PASSED_CHECKS=$((PASSED_CHECKS + 1))
  [[ "$status" == "missing" && "$level" == "required" ]] && REQUIRED_MISSING=$((REQUIRED_MISSING + 1))
  [[ "$status" == "missing" && "$level" == "optional" ]] && OPTIONAL_MISSING=$((OPTIONAL_MISSING + 1))

  # JSON 收集
  local item
  item=$(python3 -c "
import json
print(json.dumps({
  'key': '$key', 'status': '$status', 'level': '$level',
  'message': '$message', 'fix': '$fix'
}, ensure_ascii=False))")
  RESULTS_JSON+=("$item")
}

# 人类可读输出（每项）
print_check() {
  local key="$1" status="$2" level="$3" message="$4" fix="${5:-}"
  [[ "$MODE" == "quiet" || "$MODE" == "json" ]] && return

  local icon color
  case "$status" in
    ok)      icon="✅"; color="$C_GREEN" ;;
    missing) [[ "$level" == "required" ]] && icon="❌" && color="$C_RED" || { icon="⚠️ "; color="$C_YELLOW"; }; ;;
    warn)    icon="⚠️ "; color="$C_YELLOW" ;;
    *)       icon="❓"; color="$C_BLUE" ;;
  esac
  printf "  ${color}%s${C_RESET} %-30s %s\n" "$icon" "$key" "$message"
  [[ -n "$fix" && "$status" != "ok" ]] && printf "      ${C_CYAN}→ %s${C_RESET}\n" "$fix"
}

check_and_record() {
  local key="$1" status="$2" level="$3" message="$4" fix="${5:-}"
  record "$key" "$status" "$level" "$message" "$fix"
  print_check "$key" "$status" "$level" "$message" "$fix"
}

# ─────────────────────────────────────────────────────────────
# 检查项定义
# ─────────────────────────────────────────────────────────────

if [[ "$MODE" == "human" ]]; then
  echo ""
  printf "${C_BOLD}🧬 SuperReview 环境自检${C_RESET}\n"
  printf "${C_BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${C_RESET}\n"
fi

# ─────────────────────────────────────────────────────────────
# 1. 必需依赖
# ─────────────────────────────────────────────────────────────
[[ "$MODE" == "human" ]] && printf "\n${C_BOLD}[1/5] 必需依赖${C_RESET}\n"

check_command() {
  local cmd="$1" level="$2" install_hint="$3"
  if command -v "$cmd" >/dev/null 2>&1; then
    local version
    version=$("$cmd" --version 2>&1 | head -1 | tr -d '\n')
    check_and_record "$cmd" "ok" "$level" "$version" ""
    return 0
  else
    check_and_record "$cmd" "missing" "$level" "未找到 $cmd" "$install_hint"
    return 1
  fi
}

check_command "python3" "required" "macOS: brew install python3 | Ubuntu: apt install python3"
check_command "jq"      "required" "macOS: brew install jq | Ubuntu: apt install jq"
check_command "git"     "required" "macOS: brew install git | Ubuntu: apt install git"

# v1.8+ 调用链审查需要 javalang
if command -v python3 >/dev/null 2>&1; then
  if python3 -c "import javalang" 2>/dev/null; then
    JL_VER=$(python3 -c "import javalang; print(getattr(javalang, '__version__', 'unknown'))" 2>/dev/null || echo "unknown")
    check_and_record "python-javalang" "ok" "optional" "javalang $JL_VER (调用链审查可用)" ""
  else
    check_and_record "python-javalang" "missing" "optional" \
      "javalang 未安装 (调用链审查 /sr --entry 不可用)" \
      "pip3 install --user --break-system-packages javalang"
  fi
fi

# Python 版本检查
if command -v python3 >/dev/null 2>&1; then
  PY_VER=$(python3 -c "import sys; print('.'.join(map(str, sys.version_info[:2])))" 2>/dev/null || echo "0.0")
  PY_OK=$(python3 -c "import sys; print(1 if sys.version_info >= (3,8) else 0)" 2>/dev/null || echo 0)
  if [[ "$PY_OK" == "1" ]]; then
    check_and_record "python3-version" "ok" "required" "Python $PY_VER (≥ 3.8)" ""
  else
    check_and_record "python3-version" "missing" "required" "Python $PY_VER 过低" "需要 Python ≥ 3.8"
  fi
fi

# ─────────────────────────────────────────────────────────────
# 2. 可选依赖 (影响 worker 可用性)
# ─────────────────────────────────────────────────────────────
[[ "$MODE" == "human" ]] && printf "\n${C_BOLD}[2/5] 可选依赖 (影响 Worker 可用性)${C_RESET}\n"

HAS_OPENCODE=0
HAS_CODEX=0

if command -v opencode >/dev/null 2>&1; then
  HAS_OPENCODE=1
  check_and_record "opencode" "ok" "optional" "$(opencode --version 2>&1 | head -1)" ""
else
  check_and_record "opencode" "missing" "optional" \
    "未找到 opencode (logic, performance worker 不可用)" \
    "npm install -g opencode"
fi

if command -v codex >/dev/null 2>&1; then
  HAS_CODEX=1
  check_and_record "codex" "ok" "optional" "$(codex --version 2>&1 | head -1)" ""
else
  check_and_record "codex" "missing" "optional" \
    "未找到 codex (adversary worker 不可用)" \
    "npm install -g @anthropic-ai/codex"
fi

# ─────────────────────────────────────────────────────────────
# 3. 认证状态
# ─────────────────────────────────────────────────────────────
[[ "$MODE" == "human" ]] && printf "\n${C_BOLD}[3/5] 认证状态${C_RESET}\n"

if [[ $HAS_OPENCODE -eq 1 ]]; then
  # 检查是否已登录至少一个 provider
  OC_PROVIDERS=$(opencode providers list 2>/dev/null | wc -l | tr -d ' ')
  if [[ "$OC_PROVIDERS" -gt 0 ]]; then
    check_and_record "opencode-auth" "ok" "optional" "已配置 provider" ""
  else
    check_and_record "opencode-auth" "missing" "optional" \
      "OpenCode 未登录任何 provider" \
      "运行: opencode auth login"
  fi
fi

if [[ $HAS_CODEX -eq 1 ]]; then
  # Codex 登录状态较难直接检查，检查配置文件
  if [[ -d ~/.codex && -f ~/.codex/.env ]] || [[ -f ~/.codex/auth.json ]]; then
    check_and_record "codex-auth" "ok" "optional" "已配置认证" ""
  else
    check_and_record "codex-auth" "warn" "optional" \
      "Codex 认证状态未知" \
      "如有问题运行: codex login"
  fi
fi

# ─────────────────────────────────────────────────────────────
# 4. 插件资源就位
# ─────────────────────────────────────────────────────────────
[[ "$MODE" == "human" ]] && printf "\n${C_BOLD}[4/5] 插件资源${C_RESET}\n"

SR_ROOT="${CLAUDE_PLUGIN_ROOT:-$(dirname "$(dirname "$(realpath "$0")")")}"
SR_ROOT="$(dirname "$SR_ROOT")"   # 从 scripts/lib/health-check.sh 找到插件根

# 探测插件根（如果 CLAUDE_PLUGIN_ROOT 未设置）
if [[ -z "${CLAUDE_PLUGIN_ROOT:-}" ]]; then
  for candidate in \
    "$HOME/.claude/plugins/marketplaces/super-review" \
    "$HOME/AIProjects/SuperReview"; do
    if [[ -f "$candidate/.claude-plugin/plugin.json" ]]; then
      SR_ROOT="$candidate"
      break
    fi
  done
fi

check_file() {
  local path="$1" level="$2" desc="$3"
  if [[ -e "$path" ]]; then
    check_and_record "${desc// /-}" "ok" "$level" "$path" ""
  else
    check_and_record "${desc// /-}" "missing" "$level" "$desc 缺失: $path" "重新安装插件"
  fi
}

check_file "$SR_ROOT/.claude-plugin/plugin.json"           "required" "plugin.json"
check_file "$SR_ROOT/.claude-plugin/marketplace.json"      "required" "marketplace.json"
check_file "$SR_ROOT/agents/sr-orchestrator.md"           "required" "orchestrator agent"
check_file "$SR_ROOT/agents/sr-arbiter.md"                "required" "arbiter agent"
check_file "$SR_ROOT/commands/sr.md"               "required" "sr command"
check_file "$SR_ROOT/skills/sr/SKILL.md"           "required" "sr skill"
check_file "$SR_ROOT/scripts/lib/dispatcher.sh"            "required" "dispatcher.sh"
check_file "$SR_ROOT/scripts/lib/aggregator.py"            "required" "aggregator.py"
check_file "$SR_ROOT/scripts/prompts/_schema.md"           "required" "output schema"

# 检查可执行权限
if [[ -f "$SR_ROOT/scripts/lib/dispatcher.sh" && ! -x "$SR_ROOT/scripts/lib/dispatcher.sh" ]]; then
  check_and_record "executable-perm" "warn" "required" \
    "脚本无执行权限" \
    "chmod +x $SR_ROOT/scripts/lib/*.sh $SR_ROOT/scripts/lib/*.py"
else
  check_and_record "executable-perm" "ok" "required" "可执行权限正常" ""
fi

# ─────────────────────────────────────────────────────────────
# 5. 用户配置
# ─────────────────────────────────────────────────────────────
[[ "$MODE" == "human" ]] && printf "\n${C_BOLD}[5/5] 用户配置${C_RESET}\n"

USER_DIR="$HOME/.sr"
USER_CONFIG="$USER_DIR/config.json"

if [[ ! -d "$USER_DIR" ]]; then
  check_and_record "user-dir" "warn" "optional" \
    "$USER_DIR 不存在 (将使用默认配置)" \
    "mkdir -p $USER_DIR"
else
  check_and_record "user-dir" "ok" "optional" "$USER_DIR" ""
fi

if [[ ! -f "$USER_CONFIG" ]]; then
  check_and_record "user-config" "warn" "optional" \
    "用户配置不存在 (使用默认 template)" \
    "cp $SR_ROOT/scripts/config.json.template $USER_CONFIG"
else
  # 验证 JSON 合法性
  if python3 -c "import json; json.load(open('$USER_CONFIG'))" 2>/dev/null; then
    check_and_record "user-config" "ok" "optional" "$USER_CONFIG (合法 JSON)" ""
  else
    check_and_record "user-config" "missing" "required" \
      "$USER_CONFIG 不是合法 JSON" \
      "检查或删除: $USER_CONFIG"
  fi
fi

# 检查 runs 目录权限
if [[ ! -d "$USER_DIR/runs" ]]; then
  check_and_record "runs-dir" "warn" "optional" \
    "$USER_DIR/runs 不存在 (将在首次运行时自动创建)" \
    "mkdir -p $USER_DIR/runs"
else
  check_and_record "runs-dir" "ok" "optional" "$USER_DIR/runs" ""
fi

# ─────────────────────────────────────────────────────────────
# 输出总结
# ─────────────────────────────────────────────────────────────

if [[ "$MODE" == "human" ]]; then
  echo ""
  printf "${C_BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${C_RESET}\n"
  printf "${C_BOLD}📊 自检汇总${C_RESET}\n"
  printf "  通过: ${C_GREEN}%d${C_RESET} / %d\n" "$PASSED_CHECKS" "$TOTAL_CHECKS"
  printf "  必需缺失: ${C_RED}%d${C_RESET}\n" "$REQUIRED_MISSING"
  printf "  可选缺失: ${C_YELLOW}%d${C_RESET}\n" "$OPTIONAL_MISSING"
  echo ""

  # 可用 worker 评估
  AVAILABLE_WORKERS=()
  AVAILABLE_WORKERS+=("security" "maintainability")  # CC subagent 永远可用
  [[ $HAS_OPENCODE -eq 1 ]] && AVAILABLE_WORKERS+=("logic" "performance")
  [[ $HAS_CODEX -eq 1 ]] && AVAILABLE_WORKERS+=("adversary")
  AVAILABLE_COUNT=${#AVAILABLE_WORKERS[@]}

  printf "${C_BOLD}🎭 当前可用 Worker (%d / 5):${C_RESET}\n" "$AVAILABLE_COUNT"
  for w in "${AVAILABLE_WORKERS[@]}"; do
    printf "  ${C_GREEN}✓${C_RESET} %s\n" "$w"
  done
  echo ""

  # 最终结论
  if [[ $REQUIRED_MISSING -gt 0 ]]; then
    printf "${C_RED}${C_BOLD}❌ 必需依赖缺失，SuperReview 无法正常工作${C_RESET}\n"
    printf "${C_CYAN}请按上方提示修复必需项后重新检查${C_RESET}\n"
  elif [[ $OPTIONAL_MISSING -gt 0 ]]; then
    printf "${C_YELLOW}${C_BOLD}⚠️  可选依赖缺失，部分 Worker 不可用${C_RESET}\n"
    printf "${C_CYAN}基础功能可用，建议补齐外部 CLI 工具以获得完整异构能力${C_RESET}\n"
    printf "\n${C_BLUE}💡 当前可以使用的命令:${C_RESET}\n"
    if [[ $AVAILABLE_COUNT -ge 2 && $HAS_OPENCODE -eq 0 && $HAS_CODEX -eq 0 ]]; then
      printf "   /sr --workers security,maintainability\n"
    else
      printf "   /sr --workers $(IFS=,; echo "${AVAILABLE_WORKERS[*]}")\n"
    fi
  else
    printf "${C_GREEN}${C_BOLD}✅ 所有检查通过，SuperReview 已就绪！${C_RESET}\n"
    printf "${C_CYAN}立即试试: /sr${C_RESET}\n"
  fi
  echo ""
fi

# JSON 输出
if [[ "$MODE" == "json" ]]; then
  python3 <<PY
import json
results = [json.loads(r) for r in [$(IFS=,; echo "\"${RESULTS_JSON[*]// /\",\"}\"")] if r]
summary = {
  "total_checks": $TOTAL_CHECKS,
  "passed": $PASSED_CHECKS,
  "required_missing": $REQUIRED_MISSING,
  "optional_missing": $OPTIONAL_MISSING,
  "has_opencode": $HAS_OPENCODE == 1,
  "has_codex": $HAS_CODEX == 1,
  "verdict": "fail" if $REQUIRED_MISSING > 0 else ("partial" if $OPTIONAL_MISSING > 0 else "pass"),
  "results": results
}
print(json.dumps(summary, ensure_ascii=False, indent=2))
PY
fi

# 写入完成标记
if [[ $MARK_DONE -eq 1 && $REQUIRED_MISSING -eq 0 ]]; then
  mkdir -p "$USER_DIR"
  cat > "$USER_DIR/.health-check-done" <<DONE_EOF
{
  "checked_at": "$(date -u +"%Y-%m-%dT%H:%M:%SZ")",
  "has_opencode": $([ $HAS_OPENCODE -eq 1 ] && echo true || echo false),
  "has_codex": $([ $HAS_CODEX -eq 1 ] && echo true || echo false),
  "passed_checks": $PASSED_CHECKS,
  "total_checks": $TOTAL_CHECKS
}
DONE_EOF
fi

# 退出码
if [[ $REQUIRED_MISSING -gt 0 ]]; then
  exit 1
elif [[ $OPTIONAL_MISSING -gt 0 ]]; then
  exit 2
else
  exit 0
fi
