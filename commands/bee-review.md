---
description: 🐝 启动 BeeReview AI 蜂群代码审查 (v1.9+ 支持多入口调用链)
argument-hint: <自然语言描述 或 文件路径 或 --entry FQN [--entry FQN ...] 或 --legacy-args>
---

# /bee-review - AI 蜂群代码审查

**v1.9+ 新增**: 支持<strong>多入口合并调用链</strong>, 自动识别共享 Service / Mapper, 揭示跨入口副作用串扰。

## 用法示例

```
/bee-review PhotoController.java              # 审查文件
/bee-review 看看 PaymentService.refund        # 审查方法
/bee-review 审查 src/payment 目录              # 审查目录
/bee-review 我刚改的代码                       # git diff HEAD
/bee-review PR 123                            # 审查 PR
/bee-review 快速看下 Util.java                 # 快速模式
/bee-review 深度审查 OrderService.java         # 深度模式
/bee-review Secrets.java 别外发                # 内网模式
/bee-review 只看安全 Login.java                # 仅安全 worker
/bee-review --file Foo.java --with-deps 2     # 兼容老语法

# v1.8 单入口调用链审查
/bee-review com.xxx.PhotoController.uploadPhoto       # FQN 入口
/bee-review 沿着 OrderController.create 一路追到 dao   # 自然语言
/bee-review --entry com.xxx.PayService.refund --trace-depth 3

# v1.9+ 多入口合并审查 (识别共享节点)
/bee-review --entry com.xxx.OrderController.create \
            --entry com.xxx.OrderController.cancel \
            --entry com.xxx.OrderController.refund   # 同 Controller 多方法
/bee-review --entries com.xxx.OrderController.create,com.xxx.UserController.register  # 便捷写法
/bee-review 审查 OrderController 的 create、cancel 和 refund                       # 自然语言
/bee-review 一起审 OrderController.placeOrder 和 StockController.deduct            # 跨 Controller
```

## 你的任务

参数 (args): $ARGUMENTS

你是 BeeReview 启动器。按以下流程处理:

### Step 0: 环境自检 (首次使用)

```bash
BEE_ROOT="${CLAUDE_PLUGIN_ROOT:?CLAUDE_PLUGIN_ROOT not set}"
HEALTH_MARKER="$HOME/.bee-review/.health-check-done"

# 首次使用自动跑 health-check
if [[ ! -f "$HEALTH_MARKER" ]] && [[ "$ARGUMENTS" != *"--skip-health-check"* ]]; then
  bash "${BEE_ROOT}/scripts/lib/health-check.sh"
  HEALTH_EXIT=$?
  
  if [[ $HEALTH_EXIT -eq 1 ]]; then
    # 必需缺失 → 阻止
    echo "❌ 环境检查失败, 请先 /bee-doctor --fix"
    exit 1
  fi
fi
```

### Step 1: 双轨入口判断

```bash
if [[ "$ARGUMENTS" == --* ]]; then
  ENTRY_MODE="legacy"     # 严格参数式 (向后兼容)
else
  ENTRY_MODE="natural"    # 自然语言模式 (v1.6 主路径)
fi
```

### Step 2A: 自然语言路径

```bash
# 调用 intent_parser.py 解析意图
python3 "${BEE_ROOT}/scripts/lib/intent_parser.py" "$ARGUMENTS" > /tmp/bee-intent.json

# 输出含: mode, target, params (来自修饰词), applied_modifiers
```

读取 `/tmp/bee-intent.json`, 提取:
- `mode`: file / method / dir / diff / pr / revision / entry / legacy
- `target`: 原始目标字符串 (可能需要 fuzzy matching)
- `params`: 修饰词带来的参数 (skip_l5, workers, privacy, trace_call_graph 等)
- `extra`: 方法/入口模式下的 class_name / method_name / fqn

### Step 2.5: Controller 启发式 (mode = file 时)

如果 `mode=file` 且 target 文件名以 `Controller.java` / `RestController.java` 结尾,
**反向询问用户**是否启用调用链审查模式:

```
检测到您要审查的是 Controller 文件 (XxxController.java)。
是否启用「调用链审查模式」? 这会沿 Spring DI 自动追溯到 Service/Mapper 层一并审查。

  [Y] 启用 — 按方法逐个追溯 (推荐 Controller 审查)
  [N] 不启用 — 仅审查 Controller 类本身
  [E] 指定单个方法 + 调用链 (请说明方法名)
```

- 用户选 Y → 切换 `mode=file_with_call_graph`, 后续阶段会对每个 public 方法都跑一次调用链
- 用户选 N → 保持 `mode=file`, 走原流程
- 用户选 E → 改为 `mode=entry`, 等待用户提供方法名

### Step 3: 模糊匹配 (mode = file/method/dir 时)

```bash
# 文件路径不精确时调 fuzzy_matcher.py
python3 "${BEE_ROOT}/scripts/lib/fuzzy_matcher.py" find-file "<target>" --cwd "$(pwd)" > /tmp/fuzzy.json
```

读取结果:
- `count == 1`: 自动用此路径, 进入 Step 4
- `count > 1`: **反问用户**展示候选列表, 让用户选
- `count == 0`: 提示用户检查路径或换关键字

### Step 3.5: 入口解析 (mode = entry 时, v1.9+ 支持多入口)

`entry` 模式需要把 target 解析为绝对路径 + 项目根。
**(v1.9+)** 如果 `extra.entries` 字段是 list 且长度 ≥ 2, 走多入口流程; 否则走单入口流程 (兼容 v1.8)。

```bash
# 1. 收集入口列表 entries[]
#    - 优先用 extra.entries (intent_parser 已解析)
#    - 否则只有一个: [target]
# 2. 对每个入口拆分 FQN: 最后一段是 method, 前面是 class FQN
# 3. 短 FQN (Class.method) 时用 fuzzy_matcher 找文件
for entry in "${ENTRIES[@]}"; do
  python3 "${BEE_ROOT}/scripts/lib/fuzzy_matcher.py" find-file "<class>.java" --cwd "$(pwd)"
done
# 4. 探测共同的 project root (所有入口必须在同一 project)
#    - 多个入口探测到不同 root 时, 报错并提示用户拆分
# 5. 将以下字段写入 /tmp/bee-plan.json:
#    - entries: list[FQN]                 ⬅ (v1.9+) 完整入口列表
#    - entry_fqn: 第一个入口 (向后兼容)
#    - entry_files: list[绝对路径]         ⬅ (v1.9+) 每个入口的源文件
#    - project_root: 共同项目根
#    - trace_depth: 来自 modifier (默认 3)
#    - max_call_nodes: 默认 100 (多入口建议 150+)
```

**多入口数量约束**:
- 1 ≤ N ≤ 10, 超出时报错并建议拆分多次审查
- 重复的入口自动去重保序
- 任一入口解析失败时, 记录到 unresolved 并继续 (除非全部失败)

如果 fuzzy_matcher 返回 count>1, **反问用户**让其指定具体文件 (按入口顺序逐个问)。

### Step 4: 智能默认补全

```bash
python3 "${BEE_ROOT}/scripts/lib/smart_defaults.py" \
  --target "<resolved-path>" \
  --mode "<mode>" > /tmp/bee-defaults.json
```

读取 defaults, 合并优先级:
1. 用户在自然语言中明示的参数 (Step 2 的 params) [最高]
2. smart_defaults.py 的智能默认 (已含用户偏好覆盖)
3. config.json 兜底默认 [最低]

合并后写入 `/tmp/bee-plan.json` (最终 plan)。

### Step 5: 反向确认 (Layer 4)

```bash
# 先判断是否应该跳过确认
SKIP=$(python3 "${BEE_ROOT}/scripts/lib/confirmation.py" should-skip --plan /tmp/bee-plan.json)
SKIP_FLAG=$(echo "$SKIP" | python3 -c "import json,sys;print(json.load(sys.stdin)['skip'])")

if [[ "$SKIP_FLAG" != "True" ]]; then
  # 展示确认面板
  python3 "${BEE_ROOT}/scripts/lib/confirmation.py" render --plan /tmp/bee-plan.json
fi
```

**展示后等待用户回复**:
- `Y` / `y` / `好` / `开始` → 进入 Step 6
- `N` / `n` / `取消` / `算了` → 停止
- `E` / `e` / `微调` → 进入交互式调整
- `?` → 调用 `confirmation.py render --show-explain` 展示规则
- 其他 → 询问澄清

### Step 6: 委派给 bee-orchestrator

```bash
# 把 /tmp/bee-plan.json 传给 orchestrator
```

使用 Agent tool 调用:
- subagent_type: bee-orchestrator (如已注册) 或 general-purpose
- model: opus
- prompt: 包含 plan 路径 + bee-orchestrator agent 内容

### Step 7: 完成后记录偏好

```bash
# orchestrator 完成后, 用真实使用的参数记录到偏好库
python3 "${BEE_ROOT}/scripts/lib/preference_store.py" learn \
  --target "<final-target>" \
  --params "<final-params-json>" \
  --verdict "<final-verdict>"
```

### Step 8: 简要汇报

- Run ID
- 解析后的目标 + 模式
- 最终 verdict
- HTML 报告路径 (用户浏览器打开)
- 本次成本与延迟
- 已记录到偏好库 (X 次累计)

## Step 2B: 严格参数路径 (向后兼容)

如 `ENTRY_MODE=legacy`, 直接按老逻辑解析 `--xxx` 参数, 跳过 intent_parser, 直接 → Step 4 智能默认补全 → Step 5/6/7。

**v1.8+ 新增 legacy 参数**:
- `--entry <FQN>`: 设 mode=entry, target=FQN, 自动启用调用链
- **(v1.9+)** `--entry` 可重复使用, 形成多入口列表 (最多 10 个)
- **(v1.9+)** `--entries A,B,C`: 多入口便捷写法 (与 `--entry` 互斥)
- `--trace-depth <N>`: 调用链追溯深度 (默认 3)
- `--max-call-nodes <N>`: 调用链最大节点数 (默认 100, 多入口建议 150+)

**Confirmation 面板**: 多入口模式下面板展示 N 个入口 + 推断的共享层级层数。

## 错误场景处理

| 场景 | 处理 |
|------|------|
| intent_parser 返回 mode=unknown | 询问用户具体审查什么 |
| fuzzy_matcher count=0 | 提示用户检查路径或换关键字 |
| fuzzy_matcher count>1 | 列出候选, 让用户选 |
| 健康检查必需缺失 | 阻止, 指引 /bee-doctor --fix |
| 当前不在 git 仓库 + 无 target | 提示 cd 或具体指定 |
| 估算成本超 max_cost | 询问是否继续 |
| mode=entry 且 javalang 缺失 | 阻止, 提示 `pip3 install --user --break-system-packages javalang` |
| 调用链构建找不到入口方法 | 报错并列出该类的可用方法, 让用户选 |
| 调用链节点数达到 max-call-nodes 上限 | 提示已截断, 建议调小 trace-depth |
| **(v1.9+)** 入口数量 > 10 | 报错并建议拆分多次审查 |
| **(v1.9+)** 多入口跨项目 (不同 project_root) | 报错并提示用户分多次审查; v1.10 才支持 multi-root |
| **(v1.9+)** 部分入口解析失败 | 记录到 unresolved, 仍用剩余入口继续 (除非全部失败) |

## 严格要求

- ✅ 你**只负责启动**编排器, 不要自己做代码审查
- ✅ 你**不要**修改 ${BEE_ROOT}/ 下的插件文件
- ✅ 首次使用必须先自检
- ✅ 自然语言模式必须经过 intent_parser → fuzzy_matcher → smart_defaults → confirmation 完整链路
- ✅ 关键决策展示给用户 (除非显式 no_confirm)
- ✅ 完成后记录偏好

## 输出格式

```
🐝 BeeReview 启动 (v1.6.0)

【解析】
  原始输入: <user input>
  识别模式: <mode>
  解析目标: <target>
  应用修饰: <modifiers>

【确认】(如有)
  [展示 confirmation panel]

【执行】
  Run ID: <RUN_ID>
  ... [orchestrator output] ...

【完成】
  Verdict: <verdict>
  报告: <run_dir>/report/final.html (用浏览器打开)
  耗时: <s>s · 成本: ~$<usd>
  已学习偏好 (累计 <N> 次)
```
