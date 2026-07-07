# Changelog

所有显著变更将记录在此文件中。

格式遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，
版本号遵循 [SemVer](https://semver.org/lang/zh-CN/)。

## [Unreleased]

## [2.2.0] - 2026-06-04

### 🧬 品牌改名: BeeReview → SuperReview (Breaking)

项目随仓库迁移 (github.com/heresun/SuperReview) 完成全面改名,
定位语更新为**「异构多模型协同代码审查」**(强调异构多模型, 替代原"AI 蜂群"叙事), emoji 🐝 → 🧬。

#### 用户可见变更 (Breaking)
- 命令简写: `/bee-review` → **`/sr`**, `/bee-doctor` → **`/sr-doctor`**, `/bee-workers` → **`/sr-workers`**
- 插件/marketplace 名: `bee-review` → **`super-review`** — 老用户需重装:
  `/plugin marketplace add heresun/SuperReview` + `/plugin install super-review@super-review`
- 数据目录: `~/.bee-review/` → **`~/.sr/`** — 首次运行自动整目录迁移
  (health-check.sh 主入口 + lessons.py / preference_store.py 幂等兜底), 经验库/偏好/历史 runs 无损保留
- Agent: `bee-orchestrator`/`bee-arbiter` → `sr-orchestrator`/`sr-arbiter`; skill 名 → `sr`

#### 内部一致性 (全量同步, 无新旧混血)
- 标识符: `BEE_ROOT`→`SR_ROOT`, `BEE_HOME`→`SR_HOME`, `bee_trace_*`→`sr_trace_*`, `bee_sha256`→`sr_sha256`,
  `BEE_DIR`→`SR_DIR`, worker 代号 `bee-*`→`sr-*`, 临时文件 `/tmp/bee-*`→`/tmp/sr-*`
- 留痕外锚提交身份: `user.name=bee-review` → `user.name=sr`
- CHANGELOG 历史条目保留原文 (历史即历史)

### ⭐ L1.5 业务规格注入 + 不变量驱动审查 (随本版补记, 见 575a16e)
- context_builder 新增 `build_business_spec()`: 扫被审项目 `docs/req·prd` 的 FR 需求,
  蒸馏为「业务契约」按相关性注入 logic / business-flow 的 L1 上下文 (config `context.business_spec` 可调)
- prompt-logic 焊入「提取不变量 → 逐路径证伪」三步法 + 8 类业务不变量 checklist
- finding schema 新增可选字段 `violated_invariant` / `trigger_scenario`
- 新增 27 章完整 HTML 使用手册 (docs/)

## [2.1.0] - 2026-05-28

### 📋 统一审阅报告 —— 决策层 + 审计层一体化

把原先散落在 ~10 个文件 (`final.json` / `aggregated.json` / `manifest.json` /
`context/bundle.*` / `prompts/*` / `raw/*` / `findings/*` / `lessons_diff.json`) 的审查信息
**汇总进单份 HTML**, 解决"人工挨个翻阅效率低"的痛点。一份文档同时支持「人工快速决策」与「留底审计」。

#### 新增 (Added)
- **`scripts/lib/render_html.py`** 重构 (+707/-40):
  - `load_run_data()`: 从 `final.json` 反推 run 目录, 一次性聚合全部审计数据; 缺辅助文件**优雅降级** (仅传 `final.json` 也能渲染)
  - **Part I · 决策层** (展开):
    - 🚦 Quality Gate 警示带: `needs_human` / `evidence_failed` / `schema_violation` / `suspicious` / `allowlist` 红黄绿状态 + 详情
    - 💚 Worker 健康仪表盘: 每 worker 健康分大数字 + evidence/schema 条形 + investigation/suspicious/repair 离散因子
    - 增强 finding 卡: `needs_human` 醒目横幅 + evidence_check 状态徽章 + Schema 归一化折叠 + **真实源码片段** (`file:line_range` ±3 行, 目标行高亮)
  - **Part II · 审计层** (默认折叠):
    - 🔬 Per-Worker 详情: 健康因子全展 / 注入的 ContextBundle (L0+L1+L2) / 实际下发 prompt 全文 / CLI 原始 stdout / 全量原始 findings (含被过滤的) / manifest 三件套 SHA256
    - 🧠 经验库本次变化: new / reinforced / decayed / retired 四组带权重变化
    - 🔏 manifest 留痕总账: tamper-evidence 方案 + 各 role SHA256 矩阵
  - 数据加载告警浮现到 HTML 顶部 (文件存在但解析失败时提示, 正常时不显示)
- **`scripts/lib/lessons.py`**: `distill` 顺手输出 `report/lessons_diff.json` (本次经验变化集), 供报告渲染
- **领域经验库时间衰减 (R3-7 补全)**:
  - `inject` 用**有效权重** `weight * 0.5^(days_since_last_seen / age_halflife_days)` 过滤+排序
  - `distill` 时超 `age_retire_days` (默认 90 天) 未复现的 active 经验**自动 retired**
  - config 新增 `lessons.age_halflife_days` (30) / `lessons.age_retire_days` (90)

#### 修改 (Changed)
- `agents/bee-arbiter.md`: 注明 v2.1+ 增强报告呈现规则 (决策层展开 + 审计层折叠)

#### 修复 (Fixed)
- `render_html.py`: 两处 `datetime.utcnow()` 弃用警告 + footer 双 `Z` 字符 bug

#### 设计判断
- **不新增 worker**: worker 是 L2 找问题层, 报告是 L5 呈现层, 跨层混用会污染分工; 数据已结构化, 无需 LLM 再综合 → 扩展确定性的 `render_html.py` 而非引入新 worker

#### 验证
- 端到端合成测试 18/18 关键元素通过; 全量编译/语法/JSON 三零异常; 向后兼容 (仅 `final.json`) 与降级路径均验证

## [2.0.0] - 2026-05-27

### 🧬 v2 四阶段升级 —— 留痕 / Harness 加固 / 上下文预填充 / 领域经验库

基于 23 条澄清决策 (Q1-A~F / Q2-A~D / Q3-A~H / Q4-A~E), 把 BeeReview 从"能跑的多模型审查"
升级为"**可追溯、可校验、会学习**的审查系统"。**Breaking change**: 采用新 run 目录结构 + 新 schema, 不做向前兼容垫片。

#### Phase 1 · 留痕与校验 (Added)
- **`scripts/lib/_trace.sh`** (新增): worker prompt 全文 + CLI 原始 stdout **永久留痕** (`prompts/<role>.prompt.txt` + `raw/<role>.stdout`), 含 `worker_id/model/tool/run_id/prompt_hash/ts` 注释头
- **`scripts/lib/schema.json`** (新增): 机读输出契约 (零依赖纯 Python 校验, 不引 jsonschema)
- **`scripts/prompts/_schema.md`** + 6 个 `prompt-*.md`: 强制 `investigation` 字段 (worker 自报读了哪些文件/搜了哪些符号/推理链, 缺失即判 schema_violation)
- **`aggregator.py`** 三层 schema 校验 (R2-1): ① 顶层崩→整 worker 丢+重试 ② 单条字段违规→归一化/置 null + `needs_human` ③ 真空壳才丢, **绝不静默丢真问题**
- **`aggregator.py`** evidence 接地校验 (R1-4): 文件存在性 + line_range 边界 + evidence 引用比对, 失败标 `needs_human`
- **`aggregator.py`** manifest + SHA256 (R1-7/R1-8): tamper-evident 留痕总账, 配 git commit 外锚

#### Phase 2 · 上下文预填充 (Added)
- **`scripts/lib/context_builder.py`** (新增): L0 项目指纹 (技术栈/框架版本/数据库类型/CLAUDE.md 摘要/README 首屏), 所有 worker 共享
- **worker 注册表化** (`config.json.template`): worker 配置含 `context_layers` / `extra_context_hints` / `dimension` / `modes`; 新增 worker 只需改一段 JSON + 加 prompt 文件, 不动主流程
- **business-flow 注册为正式 worker** (此前是孤儿硬编码)

#### Phase 3 · 差异化 (Added)
- **L1 角色定制** (R3-4): 按 `extra_context_hints` 静态 glob 出各角色"领域重点文件清单"
- **L2 自适应** (R3-5): 变更文件 <300 行给完整内容, 否则只给 diff + 上下文
- **repair-retry** (R2-3): `call_*.sh` JSON 解析失败回灌原输出重试最多 2 次
- **输出配额检查** (R2-4): finding 数异常 (0 个且 <5s / >50 个且全 minor) 标 `suspicious`

#### Phase 4 · 治理与复利学习 (Added)
- **worker 健康分** (R1-5/R2-6): `aggregator.py` 用 evidence/schema/investigation/suspicious/status 五因子合成 `health_score` (代码产出, 非 worker 自报), arbiter 用作置信度调节因子
- **文件读 allowlist 反查** (R2-5): 用 `investigation.files_read` 反查越权读 (prompt 约定 + 留痕审计)
- **`scripts/lib/call_cc_agent.sh`** (新增): CC subagent 产出归一化成与外部 worker 统一的 envelope + 留痕目录
- **领域经验库** (R3-6/R3-7): arbiter 蒸馏"确认为真"的 finding 入库 → 复现加权 / 误报反向衰减至 retired → 高权重经验注入 L1「重点关注清单」(仅提示, 不抑制新发现); 按 finding 文件归属 fan-out 到 `~/.bee-review/<project>/domain_lessons/`

#### 存储布局 (Changed, Breaking)
- 全部数据集中于 `~/.bee-review/` (不污染被审项目仓库)
- `runs/<id>/` 短命产物 (id = `yyyymmdd-hhmmss-uniqId`, 全局不绑项目, 支持跨项目大型 review)
- `<project>/domain_lessons/` 跨 review 持久知识 (按项目隔离)

## [1.9.0] - 2026-05-22

### 🔗 新增 - 多入口合并调用链审查

针对"一次 PR 改动多个 Controller 方法 / 跨 Controller / HTTP+Job 共用底层"等场景, 支持单条命令传入多个入口,
构建**合并的调用链图**并自动识别**共享节点**, 用于发现跨入口副作用串扰类问题 (v1.8 单入口模式无法发现)。

#### 新增 (Added)
- **`scripts/lib/call_graph.py`** 多入口支持:
  - `CallGraph.entries: list[str]` 替代单一 `entry` (`entry` 属性保留为兼容)
  - `MethodNode.callers` / `MethodNode.entry_origins` 新增字段
  - `CallGraphBuilder.build_multi(entries)` 主路径, 共享 visited 集 BFS
  - `_propagate_origins()` 反向传播确保 entry_origins 闭包完整
  - `_compute_per_entry_subgraphs()` 为每个入口截取独立子图
  - `shared_nodes` 列表自动统计被 2+ 入口共享的节点
  - Mermaid 共享节点用红粗框 + ⚠×N 标注, 入口节点用梯形
- **`scripts/lib/intent_parser.py`** 多方法自然语言识别:
  - `_extract_multi_methods()` 识别 `/ 、 , + 和` 5 种分隔符
  - 支持 "OrderController 的 create / cancel / refund" 中文写法 (类与方法间有"的/中/里")
  - 多 FQN 自动收集为 entries list
  - **≥2 个方法自动切到 entry 模式**, 不再强依赖"入口/调用链"等 hint
- **`scripts/prompts/prompt-business-flow.md`** 新增**维度 7: 共享节点副作用串扰**:
  - ThreadLocal / static / 实例字段跨入口污染
  - SecurityContext / RequestContext 在 Job 入口下失效
  - 入参范围假设冲突 (单条 vs 批量)
  - @Transactional 传播级别冲突
  - 副作用顺序假设差异
- **`commands/bee-review.md`** CLI 支持:
  - `--entry` 可重复指定, 多入口构建合并调用链
  - `--entries A,B,C` 逗号分隔便捷写法 (与 `--entry` 互斥)
  - 入口上限 10 个, 超出报错并建议拆分
- **`scripts/lib/render_html.py`** 多入口可视化:
  - 多入口时 header 用 chip 列出每个入口 + 方法数
  - 新增"⚠️ 共享节点"独立区块, 表格列出每个共享方法的层级 + 来源入口
  - Mermaid 图共享节点红框高亮 + ⚠×N 标注
  - "按入口分章" 折叠区, 列出每个入口涉及的 finding IDs

#### 修改 (Changed)
- `agents/bee-orchestrator.md`: Step 4.6 调用 call_graph.py 时拼装多 `--entry` 参数; meta.json 写入 entries list + shared_method_count
- `agents/bee-orchestrator.md`: Step 5C 显式给 worker 喂 entries 列表 + shared_nodes 列表 + 5 个跨入口检查清单
- `agents/bee-orchestrator.md`: business-flow worker 在 entry_count≥2 时升级模型为 Opus (跨入口推理复杂度更高)
- `scripts/lib/call_graph.py`: `--max-nodes` 默认从 80 提升到 100, 适应多入口场景
- `scripts/lib/call_graph.py`: 噪音过滤补充, 边集自动去重

#### 设计要点 (5 项关键决策, 均按推荐方案实施)
- ✅ **入口数量硬上限 10**: 防止上下文爆炸; 超出报错并建议拆分多次审查
- ✅ **共享节点不重复展开**: BFS 遇到已访问节点仅累加 origin, 不重复展开下游; 由 `_propagate_origins()` 兜底确保 entry_origins 闭包完整
- ✅ **HTML 按入口分章**: 共享节点单列 + 每个入口独立 details 折叠, 用户阅读体验更好
- ✅ **worker prompt 显式喂共享节点**: shared_nodes 列表 + 5 个检查清单显式注入, 不让 worker 自己从 graph 推理
- ✅ **单入口统一走 build_multi([entry])**: 不保留双代码路径, 避免分裂; `CallGraph.entry` 属性保留为 `entries[0]` 兼容

#### 验证
- 单入口回归: UserController.getUser → 3 方法 / 0 共享 ✅
- 多入口 fixture: getUser + createUser → 7 方法 / 1 共享节点 (UserMapper.selectById) ✅
- 真实项目 media: PhotoController.countList + list → 25 方法 / **5 共享节点** ✅
  - 包含真业务共享: `PhotoServiceImpl.richCondition` (查询条件预处理)
  - PhotoConvertor 2 个共享方法 (请求参数转换 + 过滤)
- 自然语言 9 个场景全通过 (单/多方法 × FQN/短形式 × 5 种分隔符)

#### 已知限制 (v1.10 计划)
- 方法节点 key 只用方法名, 不支持参数感知 → 重载方法 (如 ResponseVO.fail() / fail(String)) 映射到同一节点, 产生自环 (业务影响小, 但拓扑图略失真)
- 多入口必须在同一 project_root, 跨项目入口暂不支持
- 仅 Java/Spring/MyBatis 项目支持多入口, 其他语言保持单入口能力

## [1.8.0] - 2026-05-22

### 🔗 新增 - 调用链审查模式 (call-graph-review)

针对"修改了 Controller 入口方法, 需要把 Service/Dao 都拉进来一起审"的场景,
新增端到端调用链追踪与业务链路审查能力。

#### 新增 (Added)
- **`scripts/lib/call_graph.py`** (~600 行) - Java 调用链提取器
  - 基于 javalang AST + Spring DI 启发式
  - 自动识别 `@Autowired/@Resource/构造器注入` 字段类型
  - 接口 → @Service/@Component 实现类自动定位
  - MyBatis Mapper 接口 → XML SQL 自动关联
  - 跨层调用追踪 (Controller → Service → Mapper / Dao)
  - 内置噪音过滤 (logger / Utils / POJO getter/setter)
  - 输出: `call_graph.json` + `code-input.md` + Mermaid 流程图
- **`scripts/prompts/prompt-business-flow.md`** - 业务链路审查 worker prompt
  - 专审 跨层一致性: 参数透传 / 事务边界 / 异常传播 / SQL-Java 类型匹配
  - 仅在 `call-graph-review` 模式下启用
- **新命令参数**: `/bee-review --entry <FQN>` `--trace-depth <N>` `--max-call-nodes <N>`
- **新自然语言入口**: "审查 com.xxx.Foo.bar", "沿着 XxxController.method 一路追到 dao"

#### 修改 (Changed)
- `commands/bee-review.md`: 新增 Step 2.5 (Controller 启发式询问) + Step 3.5 (entry 解析)
- `agents/bee-orchestrator.md`: 新增 review_mode = call-graph-review + Step 4.6 调用链构建
- `agents/bee-arbiter.md`: 新增按层归类 + cross-layer findings 优先级提升
- `scripts/lib/intent_parser.py`: 新增 `entry` 模式 + `call_graph` / `call_graph_deep` modifiers
- `scripts/lib/aggregator.py`: 识别 business-flow role (critical 级专家); 修复 stem 推断含 `-` 命名
- `scripts/lib/render_html.py`: 新增调用链审查 section + Mermaid 可视化 (CDN)
- `scripts/lib/health-check.sh`: 检测 javalang 依赖

#### 设计要点
- ✅ entry 模式与原有 file/method/dir/diff/pr 模式完全正交, 不破坏向后兼容
- ✅ 噪音过滤后, 真实项目 (media/PhotoController) 未解析率从 80% 降到 4%
- ✅ Service 接口注入自动跳到 Impl, 无需用户手动指定
- ✅ 默认深度 3, 最大节点 80, 防止上下文爆炸
- ✅ business-flow worker 与 logic worker 并行运行, 视角互补

#### 依赖
- 需要 `javalang` Python 包: `pip3 install --user --break-system-packages javalang`
- 仅 Java + Spring + MyBatis 项目支持 (其他语言走原有模式)

## [1.7.0] - 2026-05-20

### ✨ 新增 - Worker 可用性主动检测

#### 新增 (Added)
- **`scripts/lib/worker_check.py`** (425 行) - Worker 可用性实测脚本
  - 检测 5 个 worker 在非降级模式下的实际可用性
  - 检查 CLI 工具安装 + 认证 + 模型 ping
  - 智能识别 ok_empty 假可用 (input/cache token 异常)
  - 6 种状态: ok / ok_quick / ok_empty / unauthed / not_installed / timeout / error
  - 输出格式: 人类可读 ASCII 表格 + JSON (供机器)
- **`commands/bee-workers.md`** - 新增 `/bee-workers` slash command
  - `/bee-workers` 完整 ping 检测 (推荐)
  - `/bee-workers --quick` 快速检测 (不 ping)
  - `/bee-workers --json` 机器可读
  - `/bee-workers --worker <name>` 单 worker 检测

#### 设计要点
- ✅ ok_empty 智能识别: input < 50 + cache_write > 1000 + 无文本 → 标记假可用
- ✅ 给用户具体修复建议 (npm install / opencode auth login / codex login)
- ✅ 即使有降级, 提示用户"5 个 worker 维度永远齐全 ✅"
- ✅ 不重复实现检测逻辑 (slash command 直接调脚本)

#### 使用场景
| 场景 | 推荐 |
|------|------|
| 第一次安装 BeeReview | `/bee-workers` 确认环境 |
| 怀疑某个 worker 总是降级 | `/bee-workers --worker performance` |
| 快速看状态 (不等 ping) | `/bee-workers --quick` |
| CI / 监控对接 | `/bee-workers --json` |

#### 实测效果示例

```
╔══════════════════════════════════════════════════════════╗
║  🐝  BeeReview Worker 可用性检测                          ║
╠══════════════════════════════════════════════════════════╣
║                                                          ║
║  环境:  opencode ✅  codex ✅  oc_auth ✅  cx_auth ✅      ║
║                                                          ║
║  🛡 security      cc-agent/haiku         ✅ 可用    -      ║
║  🧹 maintainability cc-agent/sonnet      ✅ 可用    -      ║
║  🧠 logic         opencode/deepseek-v4-pro ✅ 可用  3.3s   ║
║  ⚡ performance   opencode/qwen3.6-plus-free ✅ 可用 5.1s ║
║  😈 adversary     codex/gpt-5            🔒 未登录  26.6s  ║
║                                                          ║
║  📊 4/5 原生可用 · 1/5 将降级 (用 Claude 替代)            ║
║  🛠 修复: codex login                                    ║
╚══════════════════════════════════════════════════════════╝
```

## [1.6.2] - 2026-05-20

### 🧹 简化 - 移除预算硬上限

#### 移除 (Removed)
- **`workers.*.max_tokens`** 字段 (从 security/maintainability worker 移除)
  - LLM 自行决定 token, 无需人为限制
- **`budget.max_cost_usd_per_run`** 字段 (单次预算上限)
- **`budget.downgrade_on_overrun`** 字段 (超支降级开关)
- **`experience.auto_confirm_threshold_usd`** 字段 (低成本自动跳过确认)
- `--max-cost` 参数标记为废弃 (向后兼容: 仍可指定但被忽略)

#### 改进 (Changed)
- **estimated_cost_usd** 仅作为参考显示, 不再硬限制执行
- 反向确认面板的成本提示: `~$0.45 / 上限 $0.50` → `~$0.45 (仅供参考, 无硬上限)`
- 小文件 (<100 行) 自动跳过确认改用代码行数判断 (替代之前的成本阈值)
- smart_defaults 不再计算 max_cost, 简化为仅估算 estimated_cost

#### 保留 (Kept)
- `budget.max_latency_seconds`: 时间预算保留 (避免无限等待)
- `estimated_cost_usd`: 供用户参考, 但不强制

### 关键设计决策
- ✅ 用户已经掌握成本意识, 不需要工具强制
- ✅ 实际成本受多因素影响, 硬上限容易误杀正常审查
- ✅ 通过反向确认展示成本估算, 让用户自己决定是否继续

## [1.6.1] - 2026-05-20

### ✨ 改进

#### 改进 (Changed)
- **adversary worker**: codex 次级模型从 `gpt-4o` 升级为 `gpt-5.4-high` (高功率版)
  - 主用仍是 `gpt-5`
  - 失败时 codex 内降级用 gpt-5.4 高功率, 而非 gpt-4o
  - L5 复审模型也同步升级到 gpt-5.4-high
- **HTML 报告首部新增 "本次审查使用的 Worker" 卡片** (位于"统计汇总"之前)
  - 网格展示 5 个 worker, 每个 worker 标注实际运行模式:
    - 🌍 **外部 CLI (原生)** - opencode/codex 调用原生模型 (DeepSeek/Qwen/GPT-5)
    - 🤖 **Claude Agent (原生 subagent)** - 一开始就配为 cc-agent (security/maintainability)
    - 🛡 **Claude Agent (降级 subagent)** - 外部模型不可用, 自动替换为 Claude subagent
    - ❓ 未使用 (淡化显示)
  - 降级 worker 显示"原: opencode/qwen3.6..."告知用户原本应用的模型
  - 顶部 callout 提示: 是否发生降级 + 降级数量
- **Worker 表格新增"模式"列** + 模式说明
- **aggregator.py 自动检测 worker_mode** 元信息 (external/cc-native/cc-fallback)
  - finding 的 raw_meta 中如有 fallback_used 字段, 自动标记为 cc-fallback

### 关键设计
- ✅ HTML 一眼看出每个 worker 是原生还是降级运行
- ✅ 降级时清楚展示原本的模型 → 现在的模型
- ✅ 升级 codex 模型时一并同步 L5 复审, 保持一致性

## [1.6.0] - 2026-05-19

### 🎉 重大升级 - 自然语言交互 (易用性革命)

#### 背景
v1.5.x 之前用户必须记 7+ 个参数, 心智负担太大。
v1.6 完成"自然语言优先 + 智能默认 + 反向确认 + 偏好学习"的体验大改造。

#### 新增 (Added) - 6 大新模块

1. **scripts/lib/intent_parser.py** (200 行) - 自然语言意图解析器
   - 自动识别文件/方法/目录/PR/diff/revision 6 种 mode
   - 修饰词识别: 快速/深度/只看安全/性能/内网/直接来 等
   - 双轨入口: -- 开头走严格参数, 其他走自然语言

2. **scripts/lib/smart_defaults.py** (361 行) - 智能默认引擎
   - 按文件类型自动设置参数: Controller/Service/DAO/DTO/Util/Test/Config
   - 隐私级别智能检测 (敏感关键字 → internal)
   - 风险等级智能评估 (auth/payment → critical)
   - 成本动态估算 + max_cost 自适应

3. **scripts/lib/fuzzy_matcher.py** (208 行) - 模糊路径匹配
   - 精确路径 → 文件名搜索 → 反问 三级匹配
   - 类名模糊匹配 (基于内容搜索)
   - 方法名模糊前缀 (refund → refund + refundPartial)

4. **scripts/lib/confirmation.py** (150 行) - 反向确认面板
   - ASCII art 美观面板
   - Y/N/E (微调) /? (解释) 操作
   - 智能跳过 (低成本/auto_confirm/no_confirm)

5. **scripts/lib/preference_store.py** (271 行) - 偏好学习
   - 持久化 ~/.bee-review/user-preferences.json
   - 按文件类型/目录/全局三级学习
   - 累计 3 次后开始应用偏好

6. **docs/natural-language-examples.md** (245 行) - 30+ 自然语言示例

#### 改进 (Changed)

- **commands/bee-review.md 完全重写** - 双轨入口 (自然语言 + 老语法)
- **skills/bee-review/SKILL.md 完全重写** - Layer 0 自动触发模式
  - 用户说"看看 PhotoController.java"自动调 /bee-review (无需打 slash)
- **agents/bee-orchestrator.md** - 加入 v1.6 plan.json 调用约定 + 偏好记录
- **scripts/config.json.template** - 新增 experience 节, 用户可关闭各层

#### 用户体验对比

**v1.5 (旧)**:
```
/bee-review --file media-site/src/.../PhotoController.java --with-deps 1 \
            --workers security,logic,maintainability,performance,adversary \
            --skip-l5 --max-cost 0.5
```

**v1.6 (新)**:
```
/bee-review PhotoController.java
# 系统自动:
# - intent_parser: 识别为 file 模式
# - fuzzy_matcher: 找到唯一文件路径
# - smart_defaults: controller → deps=1, 全 worker, skip L5
# - confirmation: 展示面板让用户 Y/N/E
# - 执行后 preference_store 记录用户实际选择
```

### 关键设计决策

- ✅ **自然语言优先**: 用户不需要学语法, 直接说人话
- ✅ **保留参数式**: -- 开头走老语法, CI/CD 不受影响
- ✅ **智能默认**: 按文件类型/路径自动配置, 不强迫用户决策
- ✅ **反向确认**: 关键操作前展示, 防误操作 + 教学
- ✅ **偏好学习**: 越用越懂用户, 自适应个人习惯
- ✅ **隐私保护**: 只记参数不记代码, 用户可 reset

### 兼容性

- 100% 向后兼容: -- 开头的老语法仍工作
- CI/CD 脚本无需修改
- 老用户可在 config.experience 中关闭新层

## [1.5.0] - 2026-05-19

### ✨ 重大新增 - 依赖追踪 + HTML 报告 + ok_empty 智能识别

#### 背景
用户实战反馈两个核心问题:
1. 指定文件 review 时, 不会追踪依赖的其他类/方法, 无法贯穿调用链
2. opencode 调用 Qwen3.6 Plus free 时返回 "ok（空）" — 实际是 opencode caching bug 导致 prompt 没传给 LLM

#### 新增 (Added)
- **`--with-deps <N>` 依赖追踪** (核心架构升级)
  - 解析文件 import 语句, 自动追溯被依赖的项目内类
  - 跳过 java.*/javax.*/org.springframework.* 等外部库
  - 控制深度 (默认 0=不追, 1=直接依赖, 2=二阶依赖)
  - 默认上限 15 个文件, 可调
  - 支持 Java/Kotlin/Python/TS/JS 多语言
  - 示例: `/bee-review --file PhotoController.java --with-deps 1`
- **HTML 报告替代 Markdown** (`final.html`)
  - `scripts/lib/render_html.py` 把 final.json 渲染为美观 HTML
  - 左侧浮动 TOC (随滚动高亮当前章节)
  - 每个 finding 独立卡片 (含 severity badge / impact / suggestion 区块)
  - Worker 表现表格 (含状态颜色: ok/ok 空/timeout/failed/fallback)
  - 仲裁理由 + 下一步建议
  - 响应式布局
- **ok_empty 智能识别** (修复 v1.4.x 的盲区)
  - 检测 input_tokens 异常: prompt > 2000 字符但 input < 100 token
  - 直接判定为 ok_empty (opencode caching bug 没把 prompt 传给 LLM)
  - 自动触发降级到 Claude

#### 改进 (Changed)
- **bee-arbiter.md 重大调整**: 不再写 final.md, 改写 final.json + 调用 render_html.py
- **commands/bee-review.md 新增 --with-deps 参数说明**
- **extract.py 加入依赖收集模块** (extract_imports/find_file_for_class/collect_dependencies)

#### Bug 修复 (Fixed)
- 通过 input_tokens 检测, 修复"opencode cache 全占用但 LLM 没收到 prompt"的盲区

### 关键设计决策
- ✅ 依赖追踪用启发式 (import 解析 + 文件名匹配), 覆盖 80% 场景, 避免 AST 重型方案
- ✅ HTML 替代 MD: 不再让 arbiter 手写, 用 render_html 统一渲染, 维护成本低
- ✅ ok_empty 检测加 token 维度, 更精准识别 opencode 异常路径

### 用法对比
**v1.4.x (旧, 只看一个文件)**:
```
/bee-review --file PhotoController.java
→ LLM 只看到 PhotoController, 不知道下游 service/dao 怎么写, blind spot 多
```

**v1.5.0 (新, 贯穿调用链)**:
```
/bee-review --file PhotoController.java --with-deps 1
→ LLM 同时看到 PhotoController + IPhotoService + PhotoConvertor 等依赖
→ 能判断业务逻辑是否在各分支自洽
```

## [1.4.1] - 2026-05-19

### 🐛 Bug 修复 + 体验改进

#### 修复 (Fixed)
- **DeepSeek-V4 Pro 超时**: 实测 Pro 模型对长 prompt 推理时间 ≥ 240s
  - logic worker timeout: 120s → 360s
  - performance worker: 120s → 240s
  - adversary worker:   120s → 240s
  - 整轮预算: 180s → 480s
- **`ok-empty` 状态明确化**: 之前 worker 返回 ok 但 findings 为空时无法区分原因
  - 新增 `ok_empty` 状态 (区别于 `ok`)
  - 附带诊断信息: 模型/限流/prompt 问题
  - 保留 .text 文件供用户检查 LLM 实际响应
- **`ok_empty` 自动触发降级**: dispatcher 检测到 ok_empty 状态后, 写 fallback marker
  - 即使外部 CLI exit 0, 只要 findings 空也会用 Claude 替代

#### 改进 (Changed)
- **call_codex.sh 完全重写**: 复用 call_opencode.sh 的健壮架构
  - 修复早期版本的 stdin 抢占 bug
  - 加入 ok_empty 诊断 + 多阶段 JSON 提取
  - 加入 raw/text/parsed 文件保留供调试
- **probe.sh free 模型提醒**: 检测到 "*-free" 模型时记录限流提醒
- **fallback_reason 信息增强**: 包含具体的 status (timeout/parse_failed/ok_empty)

### 关键设计决策
- ✅ timeout 改大但 dispatcher 检测 status, **timeout 立即触发降级**而非死等
- ✅ ok_empty 视为失败 (review 失败 = 没产生 finding), 触发降级
- ✅ 保留 .text 文件让用户能看到 LLM 实际响应, 方便诊断

## [1.4.0] - 2026-05-19

### 🛡 新增 - 智能降级 (Fallback) 策略

#### 背景
v1.3 之前: 如果 opencode/codex 不可用或指定模型不可用, 对应 worker 直接失败,
导致蜂群审查覆盖不全。v1.4 引入完整的降级机制, 任何外部 worker 失败都
自动用 Claude 模型替代, 保证 5 个维度永远齐全。

#### 新增 (Added)
- **`scripts/lib/probe.sh`** - 运行前可用性探测器 (177 行)
  - 探测 opencode/codex CLI 是否安装 + 是否登录
  - 生成 `runtime-config.json` 标注每个 worker 是否需降级
  - --quick (默认) / --thorough (试调用各模型) 两种模式
- **config.json.template fallback 字段**
  - 每个外部 worker 配置 Claude 替代模型
  - logic / performance → Claude Sonnet
  - adversary → Claude Opus (思维链强, 适合红队)
- **`fallback_policy` 顶层配置**
  - `auto_fallback_on_unavailable`: 工具不可用时自动降级
  - `auto_fallback_on_failure`: 运行时失败自动降级
  - `max_retries_before_fallback`: 降级前重试次数

#### 改进 (Changed)
- **`scripts/lib/dispatcher.sh` 增加 fallback 标记机制**
  - 读 runtime-config.json (优先) 或 config.json (兜底)
  - use_fallback=true 的 worker 跳过派发, 写 `_fallback-needed-<role>.json`
  - 外部 CLI 运行时失败也写 marker (运行时降级)
- **`agents/bee-orchestrator.md` 新增 Step 5.5 + 6d**
  - Step 5.5: 派发前调 probe.sh 探测可用性
  - Step 6d: 派发后扫描 fallback marker, 用 CC Agent 接管失败 worker
  - 在 finding 的 raw_meta 中标注 fallback_used 元信息

#### 降级策略对照表

| 原 Worker | 主用 | 降级到 |
|-----------|------|--------|
| logic     | OpenCode + DeepSeek-V4 Pro | CC Agent + Sonnet |
| performance | OpenCode + Qwen3.6 Plus | CC Agent + Sonnet |
| adversary | Codex + GPT-5 | CC Agent + Opus |

#### 触发降级的场景
- ✅ opencode 未安装 → logic/performance 走 Sonnet
- ✅ codex 未安装 → adversary 走 Opus
- ✅ opencode 未登录任何 provider → 同上
- ✅ codex 401 unauthorized → adversary 降级
- ✅ 外部 CLI 运行时失败 (exit != 0 / timeout) → 实时降级
- ✅ 指定模型不可用 (404 / 451) → 同上

### 关键设计决策
- ✅ **保底原则**: 5 个 worker 维度永远齐全, 即使外部工具不可用
- ✅ **透明降级**: finding 中标注 fallback_used, 让用户知道某个 worker 是降级版
- ✅ **双层降级**: 派发前探测 (probe.sh) + 派发后运行时失败 (dispatcher 标记)
- ✅ **不静默失败**: dispatcher 失败 → 立即标记 → orchestrator 接管, 而非简单跳过

### 兼容性
- 完全向后兼容: 老 config.json 没有 fallback 字段也能工作 (用默认 sonnet/opus)
- runtime-config.json 不存在时 dispatcher 退回到 config.json

## [1.3.0] - 2026-05-19

### 🎯 重大重构 - 从"diff 审查"到"代码审查"

#### 背景
v1.0~1.2 的设计偏向"diff/变更对比", 但用户的真实需求是"审查代码本身, 找出逻辑/业务 bug"。
v1.3 完成根本性重新定位: BeeReview 是**代码审查工具**, 不是变更对比工具。

#### 改进 (Changed) - **核心变化**
- **重构 5 个 Worker 提示词** (security/maintainability/logic/performance/adversary)
  - 加入"⚠️ 核心原则: 你审查的是代码本身, 不是代码变更"
  - 每个 prompt 都明确: "评估代码现状, 不要纠结 diff 里加了什么"
  - 移除"聚焦新增/修改的代码"等 diff-centric 引导
- **重构 _schema.md**
  - 新增"你的根本任务"段落, 强调"评判代码本身"
  - 新增"关于输入格式"表格, 统一原则: 任何输入都是"待评判的代码"
- **extract.py 新增 `--format code` 默认输出**
  - 不再强行包装为 diff 格式
  - 输出带行号的代码块 + 文件元数据 + 上下文 (类成员/import)
  - --diff/--revision 自动用 diff 格式 (变更场景), --file/--method/--dir 自动用 code 格式
- **orchestrator 按 review_mode 注入不同 prompt**
  - code-quality-review 模式: 用 code 格式 (行号代码块)
  - change-review 模式: 用 diff 格式, 但 prompt 提醒"审查代码本身, 不只是变更"
- **README + SKILL.md 全面重新定位**
  - 开头明确: "BeeReview 是代码审查工具, 不是变更对比工具"
  - 主推用法从 /bee-review (diff) 改为 /bee-review --file/--method (代码审查)
  - PR/diff 审查降为"其中一种输入模式"

#### 设计原则
- ✅ 用户在意"代码对不对", 不是"和老代码差什么"
- ✅ 即使输入是 diff, Worker 也要把它当"待评判的代码"
- ✅ 文件/方法/目录是主推用法 (代码审查), diff/PR 是次要用法 (变更审查)
- ✅ Worker prompt 反复强调"代码本身", 抵抗 LLM 被 diff 格式带偏

#### 兼容性
- 完全向后兼容: --diff/--revision/--pr 仍可用
- 默认 git diff HEAD 行为不变
- extract.py 提供 --format diff 保留旧行为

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
