---
description: 🐝 启动 BeeReview AI 蜂群代码审查 (v1.6+ 支持自然语言, 无需记参数)
argument-hint: <自然语言描述 或 文件路径 或 --legacy-args>
---

# /bee-review - AI 蜂群代码审查

**v1.6+ 体验升级**: 不用记参数, 直接说人话!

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
- `mode`: file / method / dir / diff / pr / revision / legacy
- `target`: 原始目标字符串 (可能需要 fuzzy matching)
- `params`: 修饰词带来的参数 (skip_l5, workers, privacy 等)
- `extra`: 方法模式下的 class_name / method_name

### Step 3: 模糊匹配 (mode = file/method/dir 时)

```bash
# 文件路径不精确时调 fuzzy_matcher.py
python3 "${BEE_ROOT}/scripts/lib/fuzzy_matcher.py" find-file "<target>" --cwd "$(pwd)" > /tmp/fuzzy.json
```

读取结果:
- `count == 1`: 自动用此路径, 进入 Step 4
- `count > 1`: **反问用户**展示候选列表, 让用户选
- `count == 0`: 提示用户检查路径或换关键字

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

## 错误场景处理

| 场景 | 处理 |
|------|------|
| intent_parser 返回 mode=unknown | 询问用户具体审查什么 |
| fuzzy_matcher count=0 | 提示用户检查路径或换关键字 |
| fuzzy_matcher count>1 | 列出候选, 让用户选 |
| 健康检查必需缺失 | 阻止, 指引 /bee-doctor --fix |
| 当前不在 git 仓库 + 无 target | 提示 cd 或具体指定 |
| 估算成本超 max_cost | 询问是否继续 |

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
