---
description: 🐝 检测 5 个 Worker 在非降级模式下的实际可用性 (ping 模型连通性)
argument-hint: [--quick | --json | --worker <name>]
---

# /bee-workers - Worker 可用性检测

实测 5 个 Worker (security/maintainability/logic/performance/adversary) 在**非降级模式**下的实际可用性。

## 用法

```
/bee-workers              # 完整检测 (含 ping 实际调用模型, 约 30~60 秒)
/bee-workers --quick      # 快速检测 (仅查工具/认证, 不 ping, 约 2 秒)
/bee-workers --json       # 输出 JSON (机器可读)
/bee-workers --worker logic  # 只检测某个 worker
```

## 你的任务

参数 (args): $ARGUMENTS

### Step 1: 解析参数

从 `$ARGUMENTS` 中识别:
- `--quick`: 跳过 ping
- `--json`: 输出 JSON
- `--worker <name>`: 只测某个

### Step 2: 调用 worker_check.py

```bash
BEE_ROOT="${CLAUDE_PLUGIN_ROOT:?CLAUDE_PLUGIN_ROOT not set}"
python3 "${BEE_ROOT}/scripts/lib/worker_check.py" $ARGUMENTS
```

### Step 3: 解读结果

输出结果含 6 种状态:
- ✅ **ok** - 完全可用 (本机/ping 通过)
- ✅ **ok_quick** - 快速模式确认 (--quick 时)
- ⚠️ **ok_empty** - 假可用 (调通但 prompt 没传到 LLM, 实际审查会自动降级)
- 🔒 **unauthed** - 工具已装但未登录
- ❌ **not_installed** - CLI 未安装
- ⏱ **timeout** - 超时

### Step 4: 给用户建议

根据检测结果, 提供:
- 若有 unauthed → 提示 `opencode auth login` 或 `codex login`
- 若有 not_installed → 提示 npm 安装命令
- 若有 ok_empty → 提示升级到付费模型
- 若全部 ok → 告诉用户"全部 5 worker 原生可用!"

## 5 个 Worker 检测维度对照

| Worker | 工具+模型 | 检测项 |
|--------|---------|--------|
| 🛡 security | Claude Code + Haiku 4.5 | Claude Code 本机自带, 永远 ✅ |
| 🧹 maintainability | Claude Code + Sonnet 4.6 | 同上 |
| 🧠 logic | OpenCode + DeepSeek-V4 Pro | opencode 装+登录 + 模型 ping |
| ⚡ performance | OpenCode + Qwen3.6 Plus | opencode 装+登录 + 模型 ping (注意 free 版 caching) |
| 😈 adversary | Codex + GPT-5 | codex 装+登录 + 模型 ping |

## ok_empty 状态的特殊说明

当 worker 实测时:
- input_tokens 异常低 (< 50)
- cache_write 异常高 (> 1000)
- 无文本输出

→ 表明 prompt 没有真正传给 LLM (opencode 的 caching bug 或限流)
→ 表面"调通"实则没干活
→ 实际跑 /bee-review 时会被 ok_empty 检测捕获 → 自动降级

## 何时使用 /bee-workers

| 场景 | 推荐用法 |
|------|--------|
| 第一次安装 BeeReview 想确认环境 | `/bee-workers` |
| 怀疑某个 worker 老是降级 | `/bee-workers --worker <name>` |
| 想快速看下状态 (不要等 ping) | `/bee-workers --quick` |
| 程序化对接 (CI / 监控) | `/bee-workers --json` |

## 严格要求

- ✅ 直接调 worker_check.py, 把输出原样展示给用户
- ✅ 解析 worker_check.py 的退出码, 给后续操作建议
- ❌ 不要自己实现可用性检测逻辑
- ❌ 不要重复运行 (worker_check.py 已经做了所有事)

## 输出后的话术

如果发现降级:
"🛡 X 个 worker 需要降级到 Claude Agent. 修复后能获得完整跨厂商异构能力。"

如果全部可用:
"🎉 全部 5 个 worker 原生可用, 可享受最佳跨厂商异构审查。"
