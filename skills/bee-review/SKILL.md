---
name: bee-review
description: AI 蜂群代码审查系统。审查现有代码的逻辑/业务/安全/性能/可维护性问题, 而非纠结代码差异。跨厂商异构多模型协同 (Claude + DeepSeek + Qwen + GPT-5), 角色化分工 + Severity 分层聚合, 比单模型显著降低漏报率。触发词: "蜂群审查"、"AI 代码审查"、"多模型审查"、"代码审查"、"code review"、"/bee-review"。支持审查文件/方法/目录/diff/PR 等多种输入。
---

# 🐝 BeeReview - AI 蜂群代码审查

## 核心定位

**BeeReview 是代码审查工具, 不是变更对比工具。**

你的代码本身有 bug 吗? 有安全漏洞吗? 业务逻辑对吗? 性能能扛住吗?
BeeReview 用 5 个角色化 AI Worker 帮你找这些问题。

> ⚠️ BeeReview **不关心** "和老代码相比改了什么"。
> 它关心的是 **"这段代码本身写对了吗"**。

## 何时使用

- ✅ **审查现有代码** (类/方法/目录) 找出潜在 bug
- ✅ **PR/MR 提交前** 用 AI 蜂群做一道关卡
- ✅ **高风险变更** (auth/payment/migration) 多视角审查
- ✅ **接手老项目时** 快速找出关键风险点
- ✅ **建立 Ground Truth** 验证 review 系统效果

**不适用**:
- ❌ 简单的格式/语法检查 (用 linter)
- ❌ 单模型已足够的小变更 (用 /review)
- ❌ 涉密代码 (除非用 --privacy internal 限制本地模型)

## 5 种输入模式 (任选其一)

### 1. 审查指定代码 (主推)

```bash
# 审查整个文件
/bee-review --file src/main/java/PaymentService.java

# 审查单个方法 (附带类上下文)
/bee-review --file src/main/java/PaymentService.java --method processOrder

# 审查多个文件
/bee-review --files PaymentService.java,OrderService.java

# 审查整个目录
/bee-review --dir src/main/java/payment/
```

### 2. 审查变更 (PR/diff 场景)

```bash
# 审查当前未提交变更
/bee-review

# 审查 patch 文件
/bee-review --diff /tmp/x.patch

# 审查 git 范围
/bee-review --revision main..HEAD

# 审查 PR
/bee-review --pr 123
```

无论哪种模式, Worker 都会**审查代码本身**, 而非纠结变更细节。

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
│Sonnet│  │DeepSeek │  │(对抗者) │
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

## 5 个 Worker 角色

| 角色 | 关注点 | 模型 |
|------|--------|------|
| 🛡 security | OWASP / 注入 / 鉴权 | Haiku 4.5 |
| 🧹 maintainability | KISS / SOLID / 命名 | Sonnet |
| 🧠 logic | **业务正确性 / 边界条件** ← 重点 | DeepSeek-V4 Pro |
| ⚡ performance | N+1 / 算法复杂度 | Qwen3.6 Plus |
| 😈 adversary | 红队找其他人漏掉的问题 | GPT-5 |

**统一原则**: 每个 Worker 都**审查代码本身**, 找逻辑/业务/安全 bug, 不局限于"变更"。

## Severity 分层聚合规则

| Severity | 聚合逻辑 | 理由 |
|----------|---------|------|
| Critical | OR (任一 worker 提出即升级) | FN >> FP, 宁可误报不可漏报 |
| Major | OR (≥2 worker 或专家模型) | 平衡灵敏度与噪音 |
| Minor | TWO_OR_MORE (≥2 worker) | 多数确认 |
| Nit | MAJORITY (多数投票) | 风格问题降噪 |

## 关键文件

- `agents/bee-orchestrator.md` - L1 编排器
- `agents/bee-arbiter.md` - L4 仲裁者
- `commands/bee-review.md` - Slash 命令入口
- `scripts/lib/extract.py` - 代码提取 (支持 code / diff 两种格式)
- `scripts/lib/dispatcher.sh` - 并行派发
- `scripts/lib/aggregator.py` - L3 聚合
- `scripts/prompts/prompt-*.md` - 5 个 Worker 提示词

## 不要做的事

- ❌ 让 Worker 互相参考输出 (破坏独立性)
- ❌ 在 critical finding 上简单多数投票 (会漏报)
- ❌ 让 Opus 仅做票数统计 (浪费综合判断能力)
- ❌ 没有 Ground Truth 就声称"效果显著"
- ❌ **不要把 BeeReview 当 git diff 工具用**, 它是代码审查工具

## 配置

- 主配置模板: `${CLAUDE_PLUGIN_ROOT}/scripts/config.json.template`
- 用户配置: `~/.bee-review/config.json`
- 运行结果: `~/.bee-review/runs/<RUN_ID>/`

## 故障排查

详见 `${CLAUDE_PLUGIN_ROOT}/docs/troubleshooting.md`
