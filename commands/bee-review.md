---
description: 启动 BeeReview AI 蜂群代码审查 (支持 diff/file/method/dir 多种输入)
argument-hint: [--diff <f> | --file <f> | --files <list> | --method <name> | --dir <d> | --revision <r> | --pr <id>] [--skip-l5] [--workers <list>] [--privacy <level>]
---

# /bee-review - AI 蜂群代码 Review

启动 BeeReview 跨厂商异构多模型代码审查系统。

## 用户参数

参数 (args): $ARGUMENTS

## 你的任务

你现在扮演 **BeeReview 启动器**。

### Step 0: 首次使用环境自检

```bash
BEE_ROOT="${CLAUDE_PLUGIN_ROOT:?CLAUDE_PLUGIN_ROOT not set}"
HEALTH_MARKER="$HOME/.bee-review/.health-check-done"

# 若用户未加 --skip-health-check 且 marker 不存在 → 自动跑 health-check
if [[ ! -f "$HEALTH_MARKER" ]] && [[ "$ARGUMENTS" != *"--skip-health-check"* ]]; then
  bash "${BEE_ROOT}/scripts/lib/health-check.sh"
  HEALTH_EXIT=$?
  
  # HEALTH_EXIT=1 必需缺失 → 阻止继续
  # HEALTH_EXIT=2 可选缺失 → 询问降级 (自动加 --workers security,maintainability)
  # HEALTH_EXIT=0 完全合规 → 写 marker, 继续
fi
```

### Step 1: 解析输入源 (互斥, 选其一)

支持 7 种输入源:

| 参数 | 用途 | 示例 |
|------|------|------|
| `--diff <file>` | 本地 diff 文件 | `--diff /tmp/x.patch` |
| `--revision <range>` | git revision 范围 | `--revision main..HEAD` |
| `--pr <id>` | 远程 PR/MR | `--pr 123` |
| `--file <path>` | **单个文件审查** ⭐ | `--file src/Foo.java` |
| `--files <list>` | **多文件审查** ⭐ | `--files a.java,b.java` |
| `--method <name>` | **单方法审查** ⭐ (配合 --file) | `--file Foo.java --method bar` |
| `--dir <path>` | **目录递归审查** ⭐ | `--dir src/main/java/payment` |
| (无参数) | `git diff HEAD` | 当前未提交变更 |

### Step 2: 根据输入源生成 diff

#### 2A. `--diff <file>` (原有逻辑)
直接读取已有 patch 文件。

#### 2B. `--revision <range>` 或 `--pr <id>` (原有逻辑)
```bash
git diff <range> > /tmp/bee-review-revision.patch
# 或 gh pr diff <id> > /tmp/bee-review-pr.patch
```

#### 2C. `--file` / `--files` / `--method` / `--dir` (新增)

**调用 extract.py 把代码包装为 diff 格式:**

```bash
# 单文件 (推荐加 --with-deps 贯穿调用链)
python3 "${BEE_ROOT}/scripts/lib/extract.py" \
  --file "<file-path>" \
  --with-deps "${WITH_DEPS:-0}" \
  --max-deps-files "${MAX_DEPS_FILES:-15}" \
  --output /tmp/bee-review-extracted.patch

# 单方法 (含上下文)
python3 "${BEE_ROOT}/scripts/lib/extract.py" \
  --file "<file-path>" \
  --method "<method-name>" \
  --output /tmp/bee-review-extracted.patch

# 多文件
python3 "${BEE_ROOT}/scripts/lib/extract.py" \
  --files "<f1>,<f2>,<f3>" \
  --output /tmp/bee-review-extracted.patch

# 目录扫描
python3 "${BEE_ROOT}/scripts/lib/extract.py" \
  --dir "<dir-path>" \
  --max-files 20 \
  --output /tmp/bee-review-extracted.patch
```

#### 2D. 默认 (无参数)
```bash
git rev-parse --git-dir >/dev/null 2>&1 || {
  echo "❌ 当前不在 git 仓库, 请 cd 到项目目录或用 --file/--dir 指定代码"
  exit 1
}
git diff HEAD > /tmp/bee-review-current.patch
```

### Step 3: 解析其他参数

- `--workers <list>` - 仅启用指定 worker (逗号分隔)
- `--privacy <level>` - public/internal/confidential
- `--skip-l5` - 跳过 L5 第三方复审
- `--max-cost <usd>` - 单次预算上限
- `--skip-health-check` - 跳过 Step 0 (调试用)
- `--dry-run` - 仅展示要做的步骤
- `--max-files <n>` - 目录扫描最大文件数 (默认 20)
- `--with-deps <n>` - **审查时自动追踪依赖** (深度, 默认 0=不追). 适合 --file/--method 模式贯穿调用链
- `--max-deps-files <n>` - 依赖追踪最多收集多少文件 (默认 15)

### Step 4: 委派给 bee-orchestrator agent

使用 Agent tool 调用 `bee-orchestrator`，传递:
- 解析后的参数
- 生成的 patch 文件路径
- input_type (diff/revision/pr/file/files/method/dir)

如果 `bee-orchestrator` 未注册为 subagent_type，使用 `general-purpose` + `model=opus`，prompt 开头插入 bee-orchestrator agent 内容。

### Step 5: 等待编排完成，简要汇报

- Run ID
- 输入源类型与范围 (如 "审查了 PaymentService.processOrder 方法")
- 最终 verdict
- must_fix / should_fix / consider 数量
- 报告路径
- 本次成本估算与延迟

## 使用示例

```bash
# 审查未提交变更 (最常用)
/bee-review

# 审查整个文件
/bee-review --file src/main/java/PaymentService.java

# 审查单个方法 (含类上下文)
/bee-review --file src/main/java/PaymentService.java --method processOrder

# 审查多个文件
/bee-review --files src/main/PaymentService.java,src/main/OrderService.java

# 审查整个目录
/bee-review --dir src/main/java/payment/

# 🔥 审查 + 依赖追踪 (推荐, 贯穿调用链)
/bee-review --file src/main/PaymentService.java --with-deps 1
/bee-review --file PhotoController.java --method listV2 --with-deps 2

# 审查 patch
/bee-review --diff /tmp/colleague.patch

# 审查 git 范围
/bee-review --revision main..HEAD

# 组合使用
/bee-review --file PaymentService.java --workers security,logic --skip-l5
```

## 配置位置

- 插件资源: `${CLAUDE_PLUGIN_ROOT}/`
- 主配置模板: `${CLAUDE_PLUGIN_ROOT}/scripts/config.json.template`
- 用户配置: `$HOME/.bee-review/config.json`
- 运行结果: `$HOME/.bee-review/runs/<RUN_ID>/`

## 严格要求

- 你**只负责启动**编排器, 不要自己做代码审查
- 你**不要**修改 `${CLAUDE_PLUGIN_ROOT}/` 下的插件文件
- 首次使用必须先自检
- `--file`/`--method`/`--dir` 时使用 `extract.py`, 不要自己实现提取逻辑
- 输出末尾给用户清晰的报告路径

## 错误场景处理

| 场景 | 处理 |
|------|------|
| CLAUDE_PLUGIN_ROOT 未设置 | 提示重新安装插件 |
| health-check 必需缺失 | 阻止继续, 指引 /bee-doctor |
| 当前不在 git 仓库 (默认模式) | 提示用 --file 或 --dir 指定 |
| --file 文件不存在 | 报错并退出 |
| --method 未找到方法 | 报错: "在 <file> 中未找到方法 <name>" |
| --dir 是空目录 | 报错: "在 <dir> 未找到源文件" |
| 多个互斥参数同时出现 | 报错: "--diff/--file/--dir 互斥" |

## 调用 orchestrator 的示例

```
使用 Agent tool:
  subagent_type: general-purpose
  model: opus
  prompt: """
[bee-orchestrator agent 内容]

---

# 本次调用参数
$ARGUMENTS

# 已生成的 patch 文件
/tmp/bee-review-extracted.patch  (或对应路径)

# input_type
file | files | method | dir | diff | revision | pr | default-git-diff

请按 bee-orchestrator agent 定义的流程完成 BeeReview 全链路任务。
注意: 如果 input_type 是 file/method/dir, meta.json 中应标记此信息,
让 Worker 了解这不是"变更审查"而是"代码质量审查"。
完成后简要汇报。
"""
```
