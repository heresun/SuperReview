# Changelog

所有显著变更将记录在此文件中。

格式遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，
版本号遵循 [SemVer](https://semver.org/lang/zh-CN/)。

## [Unreleased]

## [1.1.0] - 2026-05-18

### ✨ 新增 - 环境自检体系

#### 新增 (Added)
- **核心自检脚本** `scripts/lib/health-check.sh` (359 行)
  - 5 大类 21 项检查 (必需依赖 / 可选依赖 / 认证状态 / 插件资源 / 用户配置)
  - 彩色终端输出 + JSON 输出 + 静默模式
  - 退出码区分: 0=合规, 1=必需缺失, 2=可选缺失
  - `--mark-done` 写入 `~/.bee-review/.health-check-done` 标记完成
- **`/bee-doctor` slash command** - 用户主动诊断
  - 支持 `--json` (机器可读) 和 `--fix` (自动修复)
  - 自动初始化用户配置目录、复制 config template、修正可执行权限
  - **不会自动安装系统依赖** (python3/jq/opencode/codex 需用户主动安装)
- **SessionStart Hook** `hooks/hooks.json` + `hooks/session-start.sh`
  - 首次启动 CC 时, 若未跑过自检, 注入提示让 Claude 提醒用户
  - 每天最多 1 次, 完全静默 (不阻塞、不抛错)
- **`docs/distribution-sop.md`** - 团队分发 SOP (360 行, 4 大渠道 + 培训方案)

#### 改进 (Changed)
- **`/bee-review` 命令** - 加入 Step 0 首次自检逻辑
  - 检测 `~/.bee-review/.health-check-done` 是否存在
  - 不存在 → 自动跑 health-check, 根据结果决定继续/降级/阻止
  - 可选缺失 → 询问用户是否进入"仅 Claude 系列 worker"降级模式
  - 必需缺失 → 阻止继续, 指引 `/bee-doctor --fix`
  - 新增 `--skip-health-check` 参数 (调试用)

#### 修复 (Fixed)
- 同步 v1.0.0 中遗漏的 `docs/distribution-sop.md` 到 git 仓库

### 关键设计决策
- ✅ **三层提醒机制**: Hook 被动提醒 + /bee-review 主动拦截 + /bee-doctor 主动诊断
- ✅ **优雅降级**: 缺失外部 CLI 时, 自动建议"仅 Claude 系列" worker 组合
- ✅ **不打扰原则**: 通过完成标记避免重复检查
- ✅ **不越界**: 不自动安装系统依赖、不修改插件文件、不代用户登录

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
