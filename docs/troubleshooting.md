# 🛠 BeeReview 故障排查指南

## 1. 插件加载问题

### Q: `/bee-review` 命令找不到
```bash
# 检查插件是否已加载
/plugin list | grep bee-review

# 重新加载
/plugin reload bee-review

# 或重启 Claude Code
```

### Q: `CLAUDE_PLUGIN_ROOT` 未设置
说明插件没有被 CC 正确识别。请确认：
1. 插件目录有 `.claude-plugin/plugin.json`
2. 通过 `/plugin install` 安装，而非手动 cp 文件

## 2. OpenCode 相关

### Q: `opencode: command not found`
```bash
npm install -g opencode
opencode --version
```

### Q: `opencode run` 报 "not authenticated"
```bash
opencode auth login    # 选择 provider 登录
opencode providers ls  # 检查已配置 providers
```

### Q: 模型 ID 错误 (Model not found)
```bash
opencode models | grep -iE "(qwen|deepseek)"
# 修改 ~/.bee-review/config.json 中的 model 字段
```

## 3. Codex 相关

### Q: `codex: command not found`
```bash
npm install -g @anthropic-ai/codex
# 或参考 https://codex.example.com/install
```

### Q: `codex exec` 报 401
```bash
codex login
codex --version
```

## 4. Worker 失败排查

### Q: 某个 Worker 一直失败
```bash
# 查看 worker 的原始日志
ls ~/.bee-review/runs/<RUN_ID>/findings/
cat ~/.bee-review/runs/<RUN_ID>/findings/_<role>.log

# 查看 raw 输出（解析失败时保存）
cat ~/.bee-review/runs/<RUN_ID>/findings/<role>.raw
```

### Q: 所有 Worker 都失败
1. 检查环境变量 / 网络
2. 手动跑一次 worker:
```bash
echo "审查这段代码: $(cat /tmp/test.diff)" | codex exec -m gpt-5
```

### Q: JSON 解析失败
查看 `<role>.json` 中的 `status` 字段：
- `parse_failed` → 模型输出不是合法 JSON，查看 `.raw` 文件
- `timeout` → 增大 `config.json` 中的 `timeout_seconds`
- `failed` → 退出码非零，查看 `.log`

## 5. 聚合层问题

### Q: 聚合结果为空
```bash
# 检查每个 worker 是否输出了 findings
for f in ~/.bee-review/runs/<RUN_ID>/findings/*.json; do
  jq -r ".worker_id + \": \" + (.findings | length | tostring)" "$f"
done
```

### Q: 去重过激（不同问题被合并）
调整 `config.json` 的 `aggregation.dedup_overlap_threshold` 从默认 0.5 提高到 0.7

## 6. 成本超支

### Q: 单次 review 成本过高
```bash
# 查看 stats
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/lib/stats.py --window 7

# 临时降级 (减少 worker)
/bee-review --workers security,maintainability
```

### Q: 高频小 PR 成本累积
设置 `config.json`:
```json
"budget": {
  "max_cost_usd_per_run": 0.30,
  "downgrade_on_overrun": true
}
```

## 7. 数据隐私

### Q: 敏感代码不能发到外部模型
```bash
/bee-review --privacy confidential
# 或在 config.json 中设置默认值
"privacy": {
  "block_external_workers_when": ["internal", "confidential", "public"]
}
```

## 8. 性能优化

### Q: 单次 review 太慢
- 减少 Worker (`--workers` 参数)
- 缩小 diff 大小 (review 单 commit 而非整个 feature 分支)
- 缩短超时 (`config.json` `timeout_seconds`)

## 9. 集成问题

### Q: CI/CD 中无法跑
- 用 Docker 镜像（待发布）
- 或在 CI 脚本中直接调用 `dispatcher.sh` + `aggregator.py`

## 10. 获取帮助

- GitHub Issues
- 查看 logs: `~/.bee-review/runs/<RUN_ID>/`
- 跑 dry-run: `/bee-review --dry-run`（仅展示要执行的步骤）
