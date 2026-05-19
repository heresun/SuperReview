# Changelog

所有显著变更将记录在此文件中。

格式遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，
版本号遵循 [SemVer](https://semver.org/lang/zh-CN/)。

## [Unreleased]

## [1.2.0] - 2026-05-19

### ✨ 新增 - 按文件/方法/目录审查

#### 新增 (Added)
- **代码提取脚本** `scripts/lib/extract.py` (358 行)
  - 多语言支持: Java / Kotlin / Python / TS / JS / Go / Rust / C++ / 等
  - 4 种提取模式: --file / --files / --method / --dir
  - 智能方法提取 (花括号配对 + Python 缩进识别)
  - 自动附带类上下文 (import / 字段 / 类签名) 让 Worker 更准确
  - 目录递归扫描自动跳过 .git/node_modules/target/build/test 等
- **`/bee-review` 新增 4 个参数**
  - `--file <path>` 审查整个文件
  - `--files <p1,p2>` 审查多个文件
  - `--method <name>` 配合 --file 审查单个方法
  - `--dir <path>` 递归审查目录 (默认上限 20 个文件)
  - `--max-files <n>` 调整目录扫描上限
- **`code-quality-review` 审查模式**
  - 区别于传统 `change-review` (变更审查)
  - 适用于审查现有代码质量, 不局限于 git 变更
  - Worker prompt 自动附带模式说明

#### 改进 (Changed)
- **orchestrator** 增加 `input_type` / `review_mode` / `review_target` 字段到 meta.json
- **bee-review.md** 命令支持 7 种输入源 (diff/revision/pr/file/files/method/dir/default-git-diff)

#### 修复 (Fixed) - **重要 bug 修复**
- **`call_opencode.sh` 完全重写** 修复 v1.0.0 起的 stdin 处理 bug
  - 之前: bash heredoc 抢占 stdin 导致 python 收不到管道数据
  - 现在: 改用临时文件传递 + python 多阶段 JSON 提取
  - OpenCode 流式 JSON (lines) 现在能正确解析
  - 兼容 ```json / ``` / 裸 JSON 三种返回格式
- **真实工作验证**: 端到端测试通过 (DeepSeek-Flash 38s 完成方法审查, 检出 critical+major 问题)

### 关键设计决策
- ✅ 多语言提取用启发式正则 (而非 AST), 覆盖 80% 场景足够, 维护成本低
- ✅ 方法提取附带类上下文, 避免单独方法上下文不足导致的误报
- ✅ `code-quality-review` 模式让 Worker 知道审查的是完整代码非变更
- ✅ stdin 用临时文件传递, 避免 shell 各种诡异的转义问题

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
