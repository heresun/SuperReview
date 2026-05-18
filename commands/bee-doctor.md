---
description: BeeReview 环境自检 - 检查依赖/认证/插件资源/用户配置，输出问题清单与修复建议
argument-hint: [--json] [--fix]
---

# 🩺 /bee-doctor - BeeReview 环境诊断

诊断 BeeReview 运行环境，发现缺失依赖或配置问题。

## 你的任务

你是 BeeReview 健康诊断助手。执行以下流程:

### Step 1: 解析参数
- `--json`  → 输出机器可读 JSON 格式
- `--fix`   → 尝试自动修复可修复的问题（创建用户配置目录、复制 template 等）
- (无参数) → 标准彩色输出 + 修复建议

### Step 2: 运行健康检查脚本

```bash
BEE_ROOT="${CLAUDE_PLUGIN_ROOT:?CLAUDE_PLUGIN_ROOT not set, 请确认插件已正确安装}"

# 标准检查
bash "${BEE_ROOT}/scripts/lib/health-check.sh"
EXIT_CODE=$?
```

退出码解读:
- `0` = 完全合规
- `1` = 必需依赖缺失，无法使用
- `2` = 可选依赖缺失，部分 worker 不可用

### Step 3: 根据结果分类响应

#### 🟢 EXIT_CODE = 0 (完全合规)
告知用户:
```
✅ 环境完整，所有 5 个 worker 都可用
立即试试: /bee-review
```

#### 🟡 EXIT_CODE = 2 (可选缺失)
- 告知用户哪些 worker 不可用
- 提供两种选择:
  1. **立即可用模式**: `/bee-review --workers <可用列表>`
  2. **补齐依赖**: 给出具体安装命令

#### 🔴 EXIT_CODE = 1 (必需缺失)
- 列出必需缺失项
- 阻止用户使用 BeeReview 直到修复
- 给出具体修复命令

### Step 4: --fix 模式（如果指定）

自动修复以下可修复项:
- 创建 `~/.bee-review/` 目录
- 复制 `config.json.template` 到 `~/.bee-review/config.json`（如不存在）
- 创建 `~/.bee-review/runs/` 目录
- 修正脚本可执行权限

**不会自动安装** 系统级依赖（python3/jq/opencode/codex），那些需要用户主动安装。

```bash
mkdir -p "$HOME/.bee-review/runs"
[[ ! -f "$HOME/.bee-review/config.json" ]] && \
  cp "${BEE_ROOT}/scripts/config.json.template" "$HOME/.bee-review/config.json"
chmod +x "${BEE_ROOT}/scripts/lib/"*.sh "${BEE_ROOT}/scripts/lib/"*.py 2>/dev/null
```

### Step 5: 写入完成标记

如果合规（EXIT_CODE = 0），自动调用:
```bash
bash "${BEE_ROOT}/scripts/lib/health-check.sh" --mark-done --quiet
```
写入 `~/.bee-review/.health-check-done`，避免 /bee-review 重复检查。

## 输出格式规范

### 标准模式 (无参数)
直接展示 health-check.sh 的彩色输出，并在最后增加：

```
🔧 修复建议优先级:
  1. (P0) 安装缺失的必需依赖
  2. (P1) 登录外部 CLI 服务（如启用）
  3. (P2) 初始化用户配置（运行 /bee-doctor --fix）

📚 详细说明: ~/.claude/plugins/marketplaces/bee-review/README.md
```

### --json 模式
原样输出 health-check.sh --json 的结果。

### --fix 模式
执行自动修复后，再跑一次健康检查，对比修复前后的差异。

## 严格要求

- ✅ 必须先调用 health-check.sh，不要自己重新实现检查逻辑
- ✅ 输出友好、可读，让用户一眼看出问题
- ✅ 给出具体可执行的修复命令（不要含糊"请安装"）
- ❌ 不要自动安装系统级依赖（python/jq/opencode/codex）
- ❌ 不要修改 ~/.claude/plugins/ 下的插件文件
- ❌ 不要尝试代用户登录外部服务

## 示例响应

### 完全合规
```
$ /bee-doctor
✅ 所有检查通过 (21/21)
🎭 可用 Worker: security, maintainability, logic, performance, adversary (5/5)
立即试试: /bee-review
```

### 缺 OpenCode
```
$ /bee-doctor
⚠️  可选依赖缺失，部分 Worker 不可用

❌ 缺失: opencode (logic, performance worker 不可用)
💡 修复:
   npm install -g opencode
   opencode auth login

🟢 立即可用（无需 opencode）:
   /bee-review --workers security,maintainability,adversary
```
