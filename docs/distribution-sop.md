# 🚀 BeeReview 团队分发 SOP

## 📋 概览

本文档说明如何将 BeeReview 推广到团队/公司/社区，包含 **4 个分发渠道** + **完整推广 SOP**。

---

## 🎯 分发场景路径选择

| 场景 | 推荐路径 | 见章节 |
|------|---------|--------|
| **小团队试用** (3-10 人) | 本地路径分发 | §1 |
| **公司内部全员** | 内部 GitLab Marketplace | §2 |
| **跨公司协作** | 私有 npm/tarball | §3 |
| **开源社区** | GitHub 公开 Marketplace | §4 |

---

## §1. 小团队试用（本地路径）

### 适用场景
- 3~10 个种子用户
- 临时验证 / 内部 POC
- 不需要 Git Server

### 步骤

#### Step 1：准备分发包
```bash
# 在你的工作机上
cd ~/AIProjects/bee-review
git archive --format=tar.gz --prefix=bee-review/ -o /tmp/bee-review-1.0.0.tar.gz HEAD

# 校验和
shasum -a 256 /tmp/bee-review-1.0.0.tar.gz > /tmp/bee-review-1.0.0.tar.gz.sha256
```

#### Step 2：分发给用户（任选）
- 公司 IM (飞书/钉钉/Slack) 文件传输
- 公司共享网盘 (NAS / OneDrive / 坚果云)
- USB 拷贝（最原始但有效）

#### Step 3：用户侧安装
```bash
# 用户接收文件后
cd ~
tar -xzf bee-review-1.0.0.tar.gz
mv bee-review ~/AIProjects/

# 在 Claude Code 中
/plugin marketplace add ~/AIProjects/bee-review
/plugin install bee-review@bee-review
```

#### Step 4：用户配置
```bash
# 复制配置模板
mkdir -p ~/.bee-review
cp ~/AIProjects/bee-review/scripts/config.json.template ~/.bee-review/config.json

# 编辑配置（按需关闭某些 worker）
vim ~/.bee-review/config.json
```

#### Step 5：验证安装
```
# 在 CC 中执行
/plugin list                   # 应看到 bee-review@bee-review
/bee-review --help             # 命令可用
```

---

## §2. 公司内部 GitLab Marketplace（推荐）

### 适用场景
- 公司全员（10~1000+ 人）
- 需要版本管理 + 自动更新
- 公司有内部 GitLab/Gitea

### 步骤

#### Step 1：创建公司 GitLab 仓库
```bash
# 公司 GitLab 上创建项目: focus/bee-review (或类似)
cd ~/AIProjects/bee-review
git remote add origin git@gitlab.focuschina.com:focus/bee-review.git
git push -u origin main
git push --tags
```

#### Step 2：建立公司 marketplace 命名空间
- 在公司 Wiki 写明: `gitlab.focuschina.com/focus/bee-review` 是官方源
- (可选) 提供企业内部域名 `marketplace.focus.internal`

#### Step 3：批量推送给用户
**邮件/IM 公告模板**:
```
【新工具发布】BeeReview AI 蜂群代码 Review 系统

📌 一句话: 跨厂商多模型协同代码审查，比单模型显著降低漏报率

🔧 安装 (在 Claude Code 中执行):
   /plugin marketplace add https://gitlab.focuschina.com/focus/bee-review
   /plugin install bee-review@bee-review

📚 文档: https://wiki.focuschina.com/x/bee-review
💬 反馈: gitlab issue 或 #bee-review-feedback 频道
```

#### Step 4：版本升级流程
```bash
# 维护者侧
cd ~/AIProjects/bee-review
# 修改代码、更新 CHANGELOG、提升版本号
vim CHANGELOG.md
# 编辑 .claude-plugin/plugin.json 修改 version

git add -A
git commit -m "feat: v1.1.0 - 新增 xxx 功能"
git tag v1.1.0
git push && git push --tags

# 用户侧
/plugin update bee-review@bee-review
```

#### Step 5：建立 SLA + Oncall
- **响应时间**: P0 bug 24h, P1 bug 1 周, P2/P3 月度迭代
- **Oncall 轮值**: 团队内 2-3 人轮值
- **反馈渠道**: GitLab Issue + IM 频道

---

## §3. 跨公司协作（私有 npm / tarball CDN）

### 适用场景
- 多公司联合项目
- 不能用 GitHub 但有 npm registry
- 商业付费场景

### 步骤

#### Step 1：发布 npm 包
```bash
# 在 package.json 添加 (如果作为 npm 包发布)
{
  "name": "@focus-tech/bee-review",
  "version": "1.0.0",
  "files": [".claude-plugin", "agents", "commands", "scripts", "skills", "README.md", "LICENSE"],
  "publishConfig": { "registry": "https://npm.internal/" }
}

npm publish --access restricted
```

#### Step 2：用户安装
```bash
npm install -g @focus-tech/bee-review
# 安装脚本会自动复制到 ~/.claude/plugins/marketplaces/
```

---

## §4. 开源社区（GitHub 公开）

### 适用场景
- 真的想开源分享
- 接收社区贡献
- 建立品牌影响力

### 步骤

#### Step 1：准备开源
- [ ] **法务审查**: 确认无公司机密、无第三方代码侵权
- [ ] **去除内部信息**: 移除内部 URL、邮箱、配置示例
- [ ] **添加 CONTRIBUTING.md** + **CODE_OF_CONDUCT.md**
- [ ] **完善 README**: 加 demo GIF, 加 badge

#### Step 2：GitHub 仓库设置
```bash
# 创建 https://github.com/focus-tech/bee-review
cd ~/AIProjects/bee-review
git remote add github git@github.com:focus-tech/bee-review.git
git push -u github main

# 创建 Release
gh release create v1.0.0 --title "v1.0.0 Initial Release" --notes-file CHANGELOG.md
```

#### Step 3：发布到 CC Marketplace 索引
- 提交到 [awesome-claude-code](https://github.com/...) 列表
- 发推/发帖宣传

#### Step 4：维护社区
- 每周回应 issue
- 接受 PR (有清晰的 PR 模板)
- 季度版本发布

---

## 🎓 用户培训 SOP

### 培训内容大纲（30 分钟）

#### Module 1: 概念 (5min)
- 为什么需要多模型 review
- 角色化分工 vs 一刀切
- Severity 分层聚合的优势

#### Module 2: 安装 (5min)
- 依赖检查 (OpenCode / Codex)
- /plugin install
- 配置文件 ~/.bee-review/config.json

#### Module 3: 使用 (10min)
- /bee-review 基本用法
- --workers / --privacy / --max-cost 参数
- 查看报告 (final.md)

#### Module 4: 故障排查 (5min)
- Worker 失败定位
- 成本超支处理
- 反馈渠道

#### Module 5: 进阶 (5min)
- 自定义 Worker
- 数据集构建
- 回测分析

### 培训形式
- 🎥 录屏视频 (15min, 上传到公司视频平台)
- 📝 Wiki 图文教程
- 🎓 现场培训会 (大版本发布时)
- 💬 IM 群答疑

---

## 📊 推广效果指标

### 周指标
- 新增用户数
- 周活跃用户数 (跑过至少 1 次 /bee-review)
- 平均每用户跑过的 review 次数

### 月指标
- Bug 检出率 (发现的真 bug / PR 总数)
- 用户净推荐值 NPS
- Issue 关闭率

### 季度指标
- Ground Truth 数据集扩充情况
- 模型贡献度变化（哪个 worker 被频繁淘汰/添加）
- 单次 review 成本趋势

---

## 🚨 风险与应对

### 风险 1: 数据泄漏
**风险**: 用户审查涉密代码时，外部 worker (DeepSeek/Qwen/GPT) 看到敏感信息
**应对**:
- 默认 `--privacy internal` (跳过外部 worker)
- Wiki 明确标注"哪些模型会看到代码"
- 提供本地 Ollama 模式 (远期)

### 风险 2: API 成本失控
**风险**: 用户频繁审查大 PR，成本飙升
**应对**:
- 默认单次预算上限 $1.0
- 月度成本看板 (stats.py)
- 财务对账机制

### 风险 3: 用户产生依赖
**风险**: 用户跳过自己审查代码的训练
**应对**:
- 文档强调"BeeReview 是辅助，不替代人工 review"
- Verdict 永远是 advisory 不是 blocking
- L6 人工终审是必经步骤

### 风险 4: 假阳性疲劳
**风险**: 误报多导致用户忽略真问题
**应对**:
- Severity 分层聚合 (而非多数投票)
- confidence < 0.6 自动过滤
- 用户可以 mark "false positive" 反馈给系统

---

## 🎁 推广模板包

### 模板 1: 公司 Wiki 公告
```markdown
# 🐝 BeeReview - AI 蜂群代码 Review 上线啦！

## 这是什么？
跨厂商多模型协同代码审查工具。一次审查，5 个 AI 同时帮你看：
🛡 安全 / 🧹 可维护性 / 🧠 业务逻辑 / ⚡ 性能 / 😈 红队找茬

## 怎么用？
1. 安装: `/plugin install bee-review@bee-review`
2. 配置: 编辑 `~/.bee-review/config.json`
3. 使用: `/bee-review` (审查当前未提交变更)

## 反馈
- [IM 频道] #bee-review-feedback
- [GitLab Issue]

## 培训
[预约 30 分钟培训](报名链接)
```

### 模板 2: 邮件公告
```
Subject: 【内部工具】BeeReview AI 蜂群代码 Review 系统上线

各位同事:

我们发布了一个新工具 BeeReview，用于辅助代码 review。
它能调用 5 个不同模型并行审查代码，比单模型显著降低漏报率。

🚀 立即试用:
  /plugin install bee-review@bee-review

📖 文档: [Wiki 链接]
💬 反馈: [IM 频道]
🎓 培训: 每周三下午 4 点，9 号楼 305

期待反馈～
```

### 模板 3: 培训会日程
```
14:00-14:05  欢迎 + 介绍背景
14:05-14:10  概念演示
14:10-14:20  现场安装 + 配置
14:20-14:40  实战演示（拿真实 bug case 演示）
14:40-14:50  常见问题 + 故障排查
14:50-15:00  Q&A
```

---

## ✅ 推广成功标志

- 🎯 1 个月内 ≥ 20 人安装
- 🎯 3 个月内 ≥ 100 次真实 review
- 🎯 6 个月内积累 ≥ 50 个 Ground Truth case
- 🎯 用户主动反馈 ≥ 5 个改进建议
- 🎯 至少 1 个用户成为代码贡献者

---

## 📞 联系维护者

- **作者**: David / 焦小糖
- **邮箱**: yxzdev2@homebasic101.com
- **IM**: 飞书/钉钉 @David
- **GitHub**: focus-tech
