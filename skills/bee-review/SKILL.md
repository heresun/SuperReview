---
name: bee-review
description: AI 蜂群代码 Review。跨厂商异构多模型协同审查（Claude + DeepSeek + Qwen + GPT-5），角色化分工（安全/逻辑/性能/可维护性/对抗者）+ Severity 分层聚合，比单模型显著降低漏报率。触发词："蜂群审查"、"AI swarm review"、"多模型审查"、"代码审查"、"code review"、"/bee-review"。NOT for 单模型审查 (use /review) 或简单语法检查 (use linter)。
---

# 🐝 BeeReview - AI 蜂群代码 Review

## 概览

BeeReview 是一个**跨厂商异构多模型代码审查系统**，编排三种 CLI Agent 工具（Claude Code + OpenCode + Codex）协同审查代码变更。

**核心理念**: 不同厂商的 LLM 训练数据独立、错误模式互补，5 个角色化 Worker 并行审查 + Severity 分层聚合 → **显著降低单模型漏报率**。

## 何时使用

- ✅ PR / MR 提交前的代码自审
- ✅ 高风险变更（auth/payment/migration）的多视角审查
- ✅ 需要跨厂商验证的关键代码
- ✅ 想建立 Ground Truth 数据集验证 review 系统效果

**不适用**:
- ❌ 简单的格式/语法检查 (用 linter / formatter)
- ❌ 单模型已足够的小变更 (用 /review)
- ❌ 涉密代码（除非配置为纯本地模型模式）

## 工作流程

```
┌─── L1 编排器 (Opus 4.7) ───┐
│  风险评级 + 任务分发        │
└──────────────┬─────────────┘
               │ 并行派发
   ┌───────────┼───────────┐
   ▼           ▼           ▼
┌──────┐  ┌─────────┐  ┌─────────┐
│ CC + │  │OpenCode+│  │ Codex+  │
│Haiku │  │ Qwen3.6 │  │ GPT-5   │
│Sonnet│  │DeepSeek4│  │(对抗者) │
└──────┘  └─────────┘  └─────────┘
   └───────────┼───────────┘
               ▼
   ┌─── L3 聚合层 (Python) ────┐
   │  Severity 分层 + 去重     │
   └──────────────┬────────────┘
                  ▼
   ┌─── L4 仲裁 (Opus 4.7) ────┐
   │  分歧裁决 + 业务校准      │
   └──────────────┬────────────┘
                  ▼
   ┌── L5 复审 (GPT-5, 可选) ──┐
   │  Critical PR 独立第三方   │
   └──────────────┬────────────┘
                  ▼
              人工终审
```

## 使用方式

### 方式 1：Slash Command（推荐）

```
/bee-review                              # 审查当前未提交变更
/bee-review --diff /tmp/changes.patch    # 指定 diff 文件
/bee-review --revision main..feature/x   # git revision 范围
/bee-review --skip-l5                    # 跳过第三方复审
/bee-review --workers security,logic     # 仅启用指定 worker
/bee-review --privacy internal           # 内网模式（跳过外部模型）
```

### 方式 2：直接 Agent 调用

如果用户在对话中明确要求"用蜂群审查 X 代码"，调用 `bee-orchestrator` agent。

## 配置要点

- 主配置: `${CLAUDE_PLUGIN_ROOT}/scripts/config.json.template` → 复制到 `~/.bee-review/config.json` 后修改
- Worker 提示词: `${CLAUDE_PLUGIN_ROOT}/scripts/prompts/`
- 用户运行结果: `~/.bee-review/runs/<RUN_ID>/`

## 依赖检查

```bash
command -v opencode || echo "❌ 需安装 OpenCode"
command -v codex    || echo "❌ 需安装 Codex"
command -v python3  || echo "❌ 需安装 Python 3"
command -v jq       || echo "❌ 需安装 jq"
```

## Severity 分层聚合规则

| Severity | 聚合逻辑 | 理由 |
|----------|---------|------|
| Critical | OR (任一 worker 提出即升级) | FN >> FP，宁可误报不可漏报 |
| Major | OR (≥2 worker 或专家模型) | 平衡灵敏度与噪音 |
| Minor | TWO_OR_MORE (≥2 worker) | 多数确认 |
| Nit | MAJORITY (多数投票) | 风格问题降噪 |

## 关键文件

- `agents/bee-orchestrator.md` - L1 编排器
- `agents/bee-arbiter.md` - L4 仲裁者
- `commands/bee-review.md` - Slash 命令入口
- `scripts/lib/dispatcher.sh` - 并行派发
- `scripts/lib/aggregator.py` - L3 聚合
- `scripts/lib/backtest.py` - 回测脚本
- `scripts/lib/stats.py` - 监控统计
- `scripts/prompts/prompt-*.md` - 5 个 Worker 提示词

## 不要做的事

- ❌ 让 Worker 互相参考输出（破坏独立性）
- ❌ 在 critical finding 上简单多数投票（会漏报）
- ❌ 让 Opus 仅做票数统计（浪费综合判断能力）
- ❌ 没有 Ground Truth 就声称"效果显著"（无法验证）

## 故障排查

详见 `${CLAUDE_PLUGIN_ROOT}/docs/troubleshooting.md`
