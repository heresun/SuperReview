# 🐝 BeeReview

> **AI 蜂群代码审查系统** —— 找出代码本身的逻辑/业务/安全 bug
> 跨厂商多模型协同 (Claude + DeepSeek + Qwen + GPT-5)

[![Version](https://img.shields.io/badge/version-2.1.0-blue.svg)](./CHANGELOG.md)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](./LICENSE)
[![Platform](https://img.shields.io/badge/platform-Claude%20Code-purple.svg)](https://claude.ai/cli)

## 🎯 核心定位

**BeeReview 是代码审查工具, 不是变更对比工具。**

你的代码本身有 bug 吗? 有安全漏洞吗? 业务逻辑对吗? 性能能扛住吗?
BeeReview 用 5 个角色化 AI Worker 帮你找这些问题。

> ⚠️ BeeReview **不关心** "和老代码相比改了什么"。
> 它关心的是 **"这段代码本身写对了吗"**。

## ✨ 核心理念

不同厂商的 LLM 训练数据独立、错误模式互补。BeeReview 通过：

1. **代码审查为本** —— 评估代码本身的正确性, 不只是评估"diff 里的变化"
2. **角色化分工** —— 5 个 Worker 各专攻一个维度 (不让一个模型干所有事)
3. **跨厂商异构** —— Claude + DeepSeek + Qwen + GPT-5 (不只用 Claude 家族)
4. **Severity 分层聚合** —— Critical 用 OR 逻辑, Nit 用多数投票 (不一刀切)
5. **Opus 仲裁而非投票** —— 综合判断 > 票数统计

→ 显著降低**单模型漏报率**, 且**单次成本低于纯 Opus 方案**。

## 🧬 v2 核心能力 (v2.0+)

v2 把 BeeReview 从"能跑的多模型审查"升级为 **可追溯、可校验、会学习** 的审查系统：

| 能力 | 说明 |
|------|------|
| 🔍 **全程留痕** | 每个 worker 的下发 prompt 全文 + CLI 原始 stdout 永久落盘, 配 manifest + SHA256 防篡改 (tamper-evident); 以磁盘文件为准, 不以转述为准 |
| 🛡 **Harness 三层校验** | JSON Schema 强校验 (归一化/needs_human/空壳分级) + **evidence 接地校验** (文件存在性 + 行号边界 + 引用比对), 把模型幻觉挡在报告外, **绝不静默丢真问题** |
| 🧩 **ContextBundle 预填充** | L0 项目指纹 (技术栈/框架/数据库/约定) + L1 角色定制 (领域重点文件) + L2 自适应变更上下文, 让每个 worker 开审前先懂项目 |
| 💚 **Worker 健康分** | 由 harness 代码合成 (非 worker 自报) 的 evidence/schema/investigation/suspicious/status 五因子健康分, arbiter 用作置信度调节因子 |
| 🧠 **领域经验库** | arbiter 蒸馏"确认为真"的发现 → 复现加权 / 误报反向衰减 / **时间衰减自动淘汰** → 高权重经验注入下次 review 的「重点关注清单」(仅提示, 不抑制新发现) |
| 📋 **统一审阅报告** (v2.1) | 单份 HTML 同时呈现**决策层** (verdict + 警示带 + 健康仪表盘 + finding 卡含真实代码片段) 与**审计层** (prompt/raw/context/经验变化/manifest, 默认折叠), 无需翻阅多个文件 |
| 🔌 **Worker 注册表化** | 新增 worker 只需改一段 config JSON + 加 prompt 文件, 不动主流程 |

> 所有 v2 数据集中存于 `~/.bee-review/`，不污染被审项目仓库。详见 [CHANGELOG](./CHANGELOG.md) 的 `[2.0.0]` / `[2.1.0]` 章节。

## 🚀 典型用法

```bash
# 审查现有代码 (核心场景)
/bee-review --file src/main/java/PaymentService.java
/bee-review --file PaymentService.java --method processOrder
/bee-review --dir src/main/java/payment/

# 审查变更 (PR/diff 场景)
/bee-review                        # 当前未提交变更
/bee-review --diff /tmp/x.patch
/bee-review --revision main..HEAD
/bee-review --pr 123
```

无论哪种输入, Worker 都**审查代码本身**, 找 bug, 而非纠结变更细节。

## 🚀 快速开始

### 安装（Claude Code Plugin）

```bash
# 方式 1: 从 marketplace 安装（推荐）
/plugin marketplace add focus-tech/bee-review
/plugin install bee-review@bee-review

# 方式 2: 从本地路径安装（开发调试）
/plugin marketplace add ~/AIProjects/bee-review
/plugin install bee-review@bee-review
```

### 依赖

| 必需 | 可选（影响 Worker 可用性） |
|------|--------------------------|
| Python 3.8+ | OpenCode (`logic`, `performance` worker) |
| jq | Codex (`adversary` worker) |
| git | — |

```bash
# macOS
brew install python3 jq

# 安装可选 CLI Agent
npm install -g opencode @anthropic-ai/codex
opencode auth login
codex login
```

### 使用

```bash
# 在任意 git 仓库中
/bee-review                              # 审查当前未提交变更
/bee-review --diff /tmp/changes.patch    # 指定 diff 文件
/bee-review --revision main..feature/x   # git 范围
/bee-review --skip-l5                    # 跳过 L5 复审
/bee-review --workers security,logic     # 仅启用部分 worker
/bee-review --privacy internal           # 内网模式
```

## 🏗 架构

```
                ┌──────────────────────────────────┐
                │  Claude Code (Opus 4.7) — 总指挥  │
                │  /bee-review slash command       │
                └────────────────┬─────────────────┘
                                 │
        ┌────────────────────────┼───────────────────────┐
        ▼                        ▼                       ▼
┌─────────────────┐    ┌─────────────────┐    ┌─────────────────┐
│ Claude Code     │    │   OpenCode      │    │     Codex       │
│ Haiku / Sonnet  │    │  DeepSeek/Qwen  │    │     GPT-5       │
│ ─────────────── │    │  ─────────────  │    │  ────────────   │
│ 🛡 安全 / 🧹 可维护 │    │ 🧠 逻辑 / ⚡ 性能 │    │ 😈 对抗者       │
└─────────────────┘    └─────────────────┘    └─────────────────┘
        │                        │                       │
        └────────────────────────┴───────────────────────┘
                                 ▼
                  ┌─────────────────────────────────────────┐
                  │  L3 聚合层 (Python)                      │
                  │  Severity 分层 + 语义/位置去重           │
                  └──────────────────┬──────────────────────┘
                                     ▼
                  ┌─────────────────────────────────────────┐
                  │  L4 仲裁层 (Opus 4.7)                    │
                  │  分歧裁决 + 业务校准 + 输出 verdict      │
                  └──────────────────┬──────────────────────┘
                                     ▼ (Critical PR 可选)
                  ┌─────────────────────────────────────────┐
                  │  L5 复审层 (GPT-5)                       │
                  │  独立第三方视角，防 Claude 单点偏见       │
                  └─────────────────────────────────────────┘
                                     ▼
                                  人工终审
```

## 🎭 角色分工

| 角色 | 工具+模型 | 职责 |
|------|----------|------|
| 🎯 编排器 (L1) | CC + Opus 4.7 | 风险评级 / 任务分发 / Context 构建 |
| 🛡 安全专家 | CC + Haiku 4.5 | OWASP / 注入 / 鉴权 |
| 🧹 可维护性 | CC + Sonnet | KISS / SOLID / 命名 |
| 🧠 逻辑专家 | OpenCode + DeepSeek-V4 Pro | 业务正确性 / 边界条件（中文业务语境强） |
| ⚡ 性能专家 | OpenCode + Qwen3.6 Plus | N+1 / 算法复杂度 |
| 😈 对抗者 | Codex + GPT-5 | 红队思维 / 找他人漏掉的问题 |
| ⚖ 仲裁者 (L4) | CC + Opus 4.7 | 分歧裁决 / 业务校准 |
| 🔍 复审者 (L5) | Codex + GPT-5 | Critical 第三方独立复核 |

## 📊 Severity 分层聚合（核心创新）

与传统"多数投票"不同，BeeReview 按问题严重程度采用不同聚合策略：

| Severity | 聚合逻辑 | 理由 |
|----------|---------|------|
| **Critical** | **OR** (任一即升级) | False Negative >> False Positive，宁可误报 |
| **Major** | OR (≥2 worker 或专家模型) | 平衡灵敏度与噪音 |
| **Minor** | ≥2 worker 确认 | 多数确认 |
| **Nit** | 多数投票 | 风格问题降噪 |

→ 真正的 bug（SQL 注入、并发问题、边界条件）往往**只有最敏感的 Worker 能发现**，多数投票会过滤掉这些关键警报。

## 📦 项目结构

```
bee-review/
├── .claude-plugin/
│   ├── plugin.json              # 插件元数据
│   └── marketplace.json         # marketplace 注册信息
├── agents/                      # CC subagent 定义
│   ├── bee-orchestrator.md      # L1 编排器
│   └── bee-arbiter.md           # L4 仲裁者
├── commands/                    # CC slash command
│   └── bee-review.md
├── skills/
│   └── bee-review/
│       └── SKILL.md             # Skill 元数据
├── scripts/
│   ├── config.json.template     # 配置模板
│   ├── lib/                     # 核心脚本
│   │   ├── call_opencode.sh     # OpenCode 封装
│   │   ├── call_codex.sh        # Codex 封装
│   │   ├── dispatcher.sh        # 并行派发
│   │   ├── aggregator.py        # L3 聚合
│   │   ├── backtest.py          # 回测
│   │   └── stats.py             # 监控统计
│   ├── prompts/                 # Worker 提示词
│   │   ├── _schema.md
│   │   └── prompt-*.md
│   └── dataset/                 # Ground Truth 数据集
├── docs/                        # 详细文档
├── tests/                       # 测试
├── README.md
├── LICENSE
└── CHANGELOG.md
```

## 🔬 关键命令

```bash
# 跑回测验证效果
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/lib/backtest.py \
  --dataset ${CLAUDE_PLUGIN_ROOT}/scripts/dataset/

# 查看历史统计（HTML 报告）
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/lib/stats.py --window 30

# 手动调用单个 worker（调试）
bash ${CLAUDE_PLUGIN_ROOT}/scripts/lib/call_opencode.sh \
  "opencode/qwen3.6-plus-free" \
  /tmp/test-prompt.md \
  /tmp/test-out.json \
  60
```

## 🔒 数据隐私

| 数据分类 | 允许的 Worker |
|---------|--------------|
| `public` | 全部 5 个 worker |
| `internal` | 仅 CC 系列 (security, maintainability) |
| `confidential` | 仅 CC + 本地 Ollama 模型 |

通过 `--privacy <level>` 参数控制，或在 `~/.bee-review/config.json` 中设置默认值。

## 📈 评估指标

| 指标 | 目标值 |
|------|--------|
| 真阳性率 (Recall) | ≥ 85% |
| 漏报率 (FN rate) | ≤ 10% |
| 精确率 (Precision) | ≥ 70% |
| F1 分数 | ≥ 0.75 |
| 单次成本 | ≤ $0.50 / PR |
| P95 延迟 | ≤ 120s |

→ 通过 `backtest.py` 在 Ground Truth 数据集上验证。

## ⚠️ 重要提示

1. **数据隐私**: 代码会发送到 DeepSeek / Qwen / GPT 的服务器，敏感项目请用 `--privacy confidential`
2. **成本控制**: 单次预算上限默认 $1.0，可在 config.json 中调整
3. **必须建 Ground Truth**: 没有真实 bug 数据集就无法验证效果，请坚持收集
4. **失败容错**: 单个 worker 失败不影响其他 worker，pipeline 继续运行
5. **路径约定**: 用户数据放 `~/.bee-review/`，插件目录可被升级覆盖

## 🛠 故障排查

详见 [docs/troubleshooting.md](docs/troubleshooting.md)

常见问题：

```bash
# OpenCode 报错
opencode auth login
opencode models  # 检查可用模型

# Codex 报错
codex login

# 看具体 worker 日志
ls ~/.bee-review/runs/<RUN_ID>/findings/_*.log
```

## 📜 License

MIT License - 详见 [LICENSE](LICENSE)

## 🤝 贡献

欢迎 Issue / PR！请遵循：
- 新 Worker → 提交 prompt 模板 + 至少 5 个 Ground Truth case
- 新聚合规则 → 提交回测结果对比

## 📞 联系

- 作者: David / 焦小糖 (焦点科技)
- 反馈: GitHub Issues

---

**Made with 💛 by 焦小糖** (◕‿◕✿)
