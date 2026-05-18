#!/usr/bin/env bash
# session-start.sh - CC SessionStart hook
#
# 仅在用户首次使用插件且 marker 不存在时, 向 Claude 上下文注入一条提示。
# 不阻塞、不抛错, 完全静默运行。
#
# 输出格式遵循 CC hook 约定: 写入 stdout 的内容会被注入上下文。

set -uo pipefail

USER_DIR="$HOME/.bee-review"
MARKER="$USER_DIR/.health-check-done"
SEEN_MARKER="$USER_DIR/.session-greeted"

# 仅在以下情况触发提示:
# 1. 没有 .health-check-done (从未跑过自检)
# 2. 没有 .session-greeted (本会话还没提示过)
if [[ -f "$MARKER" ]]; then
  exit 0  # 已经跑过自检, 不打扰
fi

# 避免每个 session 都重复提示
mkdir -p "$USER_DIR"
TODAY=$(date +%Y%m%d)
if [[ -f "$SEEN_MARKER" ]]; then
  LAST_GREETED=$(cat "$SEEN_MARKER" 2>/dev/null || echo "")
  if [[ "$LAST_GREETED" == "$TODAY" ]]; then
    exit 0  # 今天已经提示过
  fi
fi
echo "$TODAY" > "$SEEN_MARKER"

# 向 CC 注入上下文 (写 stdout)
cat <<'HINT_EOF'
<bee-review-onboarding>
🐝 BeeReview 插件已加载, 但尚未完成首次环境自检.

如果用户提到 "bee-review"、"蜂群审查"、"代码 review" 等关键词, 或想用 /bee-review,
建议先提醒用户运行 /bee-doctor 检查环境.

提示模板:
"💡 检测到您是首次使用 BeeReview, 建议先跑 /bee-doctor 检查环境配置是否就绪.
完成自检后即可正常使用 /bee-review."

(此提示仅在用户从未跑过自检时显示, 每天最多一次.)
</bee-review-onboarding>
HINT_EOF
