# Changelog

所有显著变更将记录在此文件中。

格式遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，
版本号遵循 [SemVer](https://semver.org/lang/zh-CN/)。

## [Unreleased]

## [1.0.0] - 2026-05-18

### 🎉 首次发布

#### 新增 (Added)
- **L1 编排器** (`bee-orchestrator`) - 基于 Opus 4.7，负责风险评级、任务分发、Context 构建
- **L4 仲裁层** (`bee-arbiter`) - 基于 Opus 4.7，负责分歧裁决、业务校准、verdict 输出
- **5 个 Worker 角色**：
  - 🛡 `prompt-security` - 偏执安全审查员 (CC + Haiku)
  - 🧹 `prompt-maintainability` - 代码可维护性 (CC + Sonnet)
  - 🧠 `prompt-logic` - 业务逻辑（中文语境强） (OpenCode + DeepSeek-V4 Pro)
  - ⚡ `prompt-performance` - 性能瓶颈 (OpenCode + Qwen3.6 Plus)
  - 😈 `prompt-adversary` - 红队找茬者 (Codex + GPT-5)
- **CLI 调用封装**：`call_opencode.sh` + `call_codex.sh`（含超时、JSON 提取容错、统一输出 schema）
- **并行派发器** `dispatcher.sh`
- **L3 聚合器** `aggregator.py`（Severity 分层 + 位置/语义去重 + 模型贡献度统计）
- **回测脚本** `backtest.py`（Recall/Precision/F1）
- **监控统计** `stats.py`（HTML 报告 + 历史趋势）
- **Slash command** `/bee-review`（支持 --pr / --diff / --revision / --skip-l5 / --workers / --privacy / --max-cost）
- **Ground Truth 数据集** 模板与 SQL 注入示例 case
- **统一输出 Schema** `_schema.md`（所有 Worker 必须遵守）

#### 关键设计决策
- ✅ **抛弃多数投票**，改用 Severity 分层聚合（FN >> FP）
- ✅ **跨厂商异构** Worker（Claude + DeepSeek + Qwen + GPT）
- ✅ **Opus 仲裁而非计票**（综合判断 > 票数统计）
- ✅ **Worker 互不通气**（避免 anchoring bias）
- ✅ 用户数据放 `~/.bee-review/`，与插件目录分离

#### 已知限制
- L5 复审需手动配置 Codex 登录态
- 部分模型 ID 因 OpenCode 版本变化可能需要在 config 中更新
- 数据集回测需要用户手动构造真实 case
