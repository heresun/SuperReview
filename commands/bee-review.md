---
description: 启动 BeeReview AI 蜂群代码审查 (Claude + OpenCode + Codex 异构编排)
argument-hint: [--pr <id>] [--diff <file>] [--revision <range>] [--skip-l5] [--workers <list>] [--privacy <level>] [--skip-health-check]
---

# /bee-review - AI 蜂群代码 Review

启动 BeeReview 跨厂商异构多模型代码审查系统。

## 用户参数

参数 (args): $ARGUMENTS

## 你的任务

你现在扮演 **BeeReview 启动器**。

### Step 0: 首次使用环境自检 (重要)

在派发 orchestrator 之前，**必须先检查环境就绪状态**。

```bash
BEE_ROOT="${CLAUDE_PLUGIN_ROOT:?CLAUDE_PLUGIN_ROOT not set}"
HEALTH_MARKER="$HOME/.bee-review/.health-check-done"

# 情况 1: 用户加了 --skip-health-check, 跳过检查
# 情况 2: HEALTH_MARKER 不存在 → 首次使用, 跑完整检查
# 情况 3: HEALTH_MARKER 存在 → 跑 quiet 模式快速验证 (不影响 UX)
```

**Step 0.1: 解析是否需要跳过检查**

如果 `$ARGUMENTS` 中包含 `--skip-health-check`，跳过 Step 0，直接进入 Step 1。

**Step 0.2: 检测首次使用**

```bash
if [[ ! -f "$HEALTH_MARKER" ]]; then
  FIRST_USE=1
else
  FIRST_USE=0
fi
```

**Step 0.3: 首次使用 → 完整自检**

```bash
echo ""
echo "🐝 检测到这是您第一次使用 BeeReview, 先做一次环境自检..."
echo ""
bash "${BEE_ROOT}/scripts/lib/health-check.sh"
HEALTH_EXIT=$?
```

**根据 HEALTH_EXIT 处理:**

- `HEALTH_EXIT = 0` (完全合规):
  - 写入完成标记: `bash "${BEE_ROOT}/scripts/lib/health-check.sh" --mark-done --quiet`
  - 继续 Step 1

- `HEALTH_EXIT = 2` (可选缺失):
  - 询问用户: "部分外部 worker 不可用 (logic/performance/adversary)，是否仅用 Claude 系列 worker 继续? [Y/n]"
  - 若 Y → 自动添加 `--workers security,maintainability`，写入标记，继续 Step 1
  - 若 N → 提示安装命令并 abort

- `HEALTH_EXIT = 1` (必需缺失):
  - 阻止继续，明确告知必需依赖缺失
  - 提示用户运行 `/bee-doctor --fix` 自动修复用户配置
  - 必需依赖（python3/jq/git）需要用户手动安装
  - **不要继续执行 review**

**Step 0.4: 非首次使用 → 快速验证**

```bash
# 仅检查关键插件资源, 不重新跑完整检查
if [[ ! -f "${BEE_ROOT}/scripts/lib/dispatcher.sh" ]]; then
  echo "❌ 插件文件缺失, 请重新安装插件"
  exit 1
fi
```

### Step 1: 解析用户参数

从 `$ARGUMENTS` 中:
- `--pr <id>` → 从 git remote 拉取 PR/MR diff
- `--diff <file>` → 读取本地 diff 文件
- `--revision <range>` → `git diff <range>`
- 无参数 → `git diff HEAD` (当前工作区变更)
- `--skip-l5` → 跳过 L5 第三方复审
- `--workers <list>` → 仅启用指定的 worker (逗号分隔)
- `--privacy <level>` → public/internal/confidential
- `--max-cost <USD>` → 单次预算上限 (默认 1.0)
- `--skip-health-check` → 跳过 Step 0 (调试用)

### Step 2: 委派给 bee-orchestrator agent

使用 Agent tool 调用 `bee-orchestrator`，传递解析后的参数。

如果 `bee-orchestrator` 未注册为 subagent_type，则使用 `general-purpose` + `model=opus`，在 prompt 开头插入 bee-orchestrator agent 内容。

### Step 3: 等待编排完成，简要汇报

- Run ID
- 最终 verdict
- must_fix / should_fix / consider 数量
- 报告路径 (final.md 和 final.json)
- 本次成本估算与延迟

## 默认行为

如用户未提供任何参数:

```bash
# 1. 检查当前目录是否 git repo
git rev-parse --git-dir 2>/dev/null || {
  echo "❌ 当前不在 git 仓库, 请先 cd 到你的项目目录"
  exit 1
}

# 2. 提取当前未提交变更
git diff HEAD > /tmp/bee-review-current.patch

# 3. 调用 orchestrator
```

## 配置位置

- 插件资源: `${CLAUDE_PLUGIN_ROOT}/`
- 主配置模板: `${CLAUDE_PLUGIN_ROOT}/scripts/config.json.template`
- 用户配置: `$HOME/.bee-review/config.json` (可选, 不存在则用 template)
- Worker 提示词: `${CLAUDE_PLUGIN_ROOT}/scripts/prompts/`
- 运行结果: `$HOME/.bee-review/runs/<RUN_ID>/`
- 健康检查标记: `$HOME/.bee-review/.health-check-done`

## 严格要求

- 你**只负责启动**编排器，不要自己做代码审查
- 你**不要**修改 ${CLAUDE_PLUGIN_ROOT}/ 下的插件文件
- 首次使用必须先自检，确保依赖完备再启动 review
- 如果检查失败，给出具体修复命令，**不要**强行继续执行
- 输出末尾给用户清晰的报告路径

## 调用 orchestrator 的示例

```
使用 Agent tool:
  subagent_type: general-purpose
  model: opus
  prompt: """
[bee-orchestrator agent 内容]

---

# 本次调用参数
$ARGUMENTS

请按 bee-orchestrator agent 定义的流程完成 BeeReview 全链路任务。
完成后简要汇报 Run ID + verdict + 关键数字。
"""
```

## 错误场景处理

| 场景 | 处理 |
|------|------|
| CLAUDE_PLUGIN_ROOT 未设置 | 提示用户重新安装插件 |
| health-check 必需缺失 | 阻止继续, 指引 /bee-doctor |
| 当前不在 git 仓库 | 提示 cd 到项目目录 |
| 当前 diff 为空 | 提示用户先做修改或用 --revision 指定范围 |
| OpenCode/Codex 未登录 | 引导跑 `opencode auth login` / `codex login` |
