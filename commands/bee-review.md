---
description: 启动 BeeReview AI 蜂群代码审查 (Claude + OpenCode + Codex 异构编排)
argument-hint: [--pr <id>] [--diff <file>] [--revision <range>] [--skip-l5] [--workers <list>] [--privacy <level>]
---

# /bee-review - AI 蜂群代码 Review

启动 BeeReview 跨厂商异构多模型代码审查系统。

## 用户参数

参数 (args): $ARGUMENTS

## 你的任务

你现在扮演 **BeeReview 启动器**。你的工作是：

1. **解析用户参数** (从 `$ARGUMENTS` 中)：
   - `--pr <id>` → 从 git remote 拉取 PR/MR diff
   - `--diff <file>` → 读取本地 diff 文件
   - `--revision <range>` → `git diff <range>`
   - 无参数 → `git diff HEAD` (当前工作区变更)
   - `--skip-l5` → 跳过 L5 第三方复审
   - `--workers <list>` → 仅启用指定的 worker (逗号分隔)
   - `--privacy <level>` → public/internal/confidential，影响外部 worker 派发
   - `--max-cost <USD>` → 单次预算上限 (默认 1.0)

2. **委派给 bee-orchestrator agent**:
   使用 Agent tool 调用 `bee-orchestrator`，传递解析后的参数。
   
   如果 `bee-orchestrator` 未注册为 subagent_type，则使用 `general-purpose` + 设置 `model=opus`，并在 prompt 开头插入 bee-orchestrator agent 文件内容作为系统提示。

3. **等待编排完成**，简要汇报：
   - Run ID
   - 最终 verdict
   - must_fix / should_fix / consider 数量
   - 报告路径 (final.md 和 final.json)
   - 本次成本估算与延迟

## 默认行为

如用户未提供任何参数，默认行为:
```bash
# 1. 检查当前目录是否 git repo
git rev-parse --git-dir 2>/dev/null || { echo "❌ 当前不在 git 仓库"; exit 1; }

# 2. 提取当前未提交变更
git diff HEAD > /tmp/bee-review-current.patch

# 3. 调用 orchestrator
```

## 配置位置

主配置: `${CLAUDE_PLUGIN_ROOT}/scripts/config.json`
Worker 提示词: `${CLAUDE_PLUGIN_ROOT}/scripts/prompts/`
运行结果: `$HOME/.bee-review/runs/<RUN_ID>/`

## 调用 orchestrator 的示例

```
使用 Agent tool:
  subagent_type: general-purpose
  model: opus
  prompt: """
[orchestrator agent 内容]

---

# 本次调用参数
$ARGUMENTS

请按 bee-orchestrator agent 定义的流程完成 BeeReview 全链路任务。
完成后简要汇报 Run ID + verdict + 关键数字。
"""
```

## 严格要求

- 你**只负责启动**编排器，不要自己做代码审查
- 你**不要**修改 ${CLAUDE_PLUGIN_ROOT}/scripts/ 下的配置或脚本（除非用户明确要求）
- 如果发现 OpenCode 或 Codex 不可用，立即告知用户，建议先 `opencode auth login` / `codex login`
- 输出末尾给用户清晰的报告路径
