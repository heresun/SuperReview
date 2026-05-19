# 🐝 BeeReview 自然语言使用示例 (v1.6+)

不再需要记参数, 直接用人话即可。

---

## 1. 基础文件审查

| 你说 | 系统理解为 |
|------|------|
| `PhotoController.java` | 审查这个文件 |
| `看看 PhotoController.java` | 同上 |
| `review PhotoController.java` | 同上 |
| `审查 PhotoController.java` | 同上 |
| `帮我看下 PhotoController.java` | 同上 |
| `PhotoController.java 有 bug 吗` | 同上 |

## 2. 方法级审查

| 你说 | 系统理解为 |
|------|------|
| `PaymentService.processOrder` | 审查这个方法 |
| `PaymentService.refund()` | 同上 |
| `看下 OrderService.calculate` | 同上 |
| `PaymentService.processOrder 这个方法有问题吗` | 同上 |

## 3. 目录审查

| 你说 | 系统理解为 |
|------|------|
| `审查 src/payment 目录` | 审查整个目录 |
| `看看 src/payment 文件夹` | 同上 |
| `review src/payment/` | 同上 |

## 4. PR/MR 审查

| 你说 | 系统理解为 |
|------|------|
| `PR 123` | 审查 PR #123 |
| `MR #456` | 审查 MR #456 |
| `这次的 PR 帮我看下` | (问号澄清要哪个) |

## 5. 变更审查

| 你说 | 系统理解为 |
|------|------|
| `我刚改的代码` | git diff HEAD |
| `未提交的变更` | 同上 |
| `(不带参数)` | 同上 (默认) |
| `main..HEAD` | git revision range |
| `v1.0.0..v1.1.0` | 两个 tag 之间 |

## 6. 修饰词组合

### 快速模式

| 你说 | 应用 |
|------|------|
| `快速看下 Util.java` | skip L5 + workers=security,logic |
| `quick review Foo.java` | 同上 |
| `过一下 Bar.java` | 同上 |
| `扫一眼 Helper.java` | 同上 |

### 深度模式

| 你说 | 应用 |
|------|------|
| `深度审查 OrderService.java` | deps=2 + 启用 L5 |
| `详细看下 Payment.java` | 同上 |
| `彻底审查 Login.java` | 同上 |

### 维度聚焦

| 你说 | 应用 |
|------|------|
| `只看安全 Login.java` | workers=security,adversary |
| `性能审查 Service.java` | workers=performance |
| `看下逻辑 OrderService.java` | workers=logic,maintainability |
| `仅安全 PaymentService.java` | workers=security,adversary |

### 隐私模式

| 你说 | 应用 |
|------|------|
| `Secrets.java 别外发` | privacy=internal |
| `内网模式 Config.java` | 同上 |
| `private 看 Token.java` | 同上 |
| `敏感代码 PaymentDao.java` | 同上 |

## 7. 控制流修饰

| 你说 | 应用 |
|------|------|
| `直接开始 X` | 跳过反向确认 |
| `别问了, review X` | 同上 |
| `先看看 X` | dry-run (不实际执行) |
| `dry-run X` | 同上 |

## 8. 组合表达

```
快速看下 PhotoController.java 别外发
→ 文件审查 + 快速模式 + internal 隐私

深度审查 PaymentService.refund, 只看安全
→ 方法审查 + 深度 + 仅安全 worker

我刚改的代码, 别问了直接来
→ git diff + 跳过确认
```

## 9. 模糊匹配 (路径不精确)

### 单个匹配 → 自动用

```
$ /bee-review PaymentService
[模糊匹配] 找到 PaymentService.java, 路径: src/main/java/payment/PaymentService.java
[自动用]
```

### 多个匹配 → 反问

```
$ /bee-review PhotoController

焦小糖找到 3 个候选:
  1. media-site/src/.../PhotoController.java
  2. portal/src/.../PhotoController.java
  3. admin/src/.../PhotoController.java

请选哪个? [1/2/3] 或输入更精确路径:
```

### 方法模糊匹配

```
$ /bee-review PaymentService.refun

焦小糖找到 2 个方法:
  1. PaymentService.refund() at line 42
  2. PaymentService.refundPartial() at line 88

请选哪个? [1/2]
```

## 10. Skill 自动触发 (无 /bee-review 前缀)

```
焦小糖, 帮我看下 PhotoController.java
→ skill 自动触发 /bee-review

OrderService.refund() 有没有问题
→ 同上

review 一下我刚改的代码
→ 同上
```

## 11. 反向确认面板

执行前展示:

```
╔══════════════════════════════════════════════════════════════╗
║  🐝  焦小糖即将审查                                            ║
╠══════════════════════════════════════════════════════════════╣

  📁 模式:      file
  🎯 目标:      PhotoController.java
  📋 类型:      controller
  🔗 依赖追踪:  1 层 (最多 15 个文件)
  🎭 Worker:   🛡  🧹  🧠  ⚡  😈  (5/5)
  🔒 隐私级别:  public
  🚥 风险等级:  normal
  ⚖  L5 复审:   跳过
  💰 成本预估:  ~$0.45 / 上限 $0.50

  操作:
    [Y] 开始审查        [N] 取消
    [E] 微调参数        [?] 解释默认值

╚══════════════════════════════════════════════════════════════╝
```

### 微调示例

```
用户: E
焦小糖: 想调整什么? (可多个)
  常见: "深度 2"/"加 L5"/"只看安全"/"内网模式"/"成本 0.2"

用户: 深度 2 + 加 L5

焦小糖: 已调整:
  🔗 依赖: 2 层 (预计 12 个文件)
  ⚖  L5 复审: ✓ 启用
  💰 新成本: ~$0.85
  继续? [Y/n/重新调]
```

## 12. 偏好学习

```
第 1 次审查 Controller: skip_l5=true (用户在 E 模式选择)
第 2 次审查 Controller: skip_l5=true (用户在 E 模式选择)
第 3 次审查 Controller: skip_l5=true
   ↓
之后审查 Controller 时, skip_l5=true 自动应用为默认
```

## 13. 兼容老语法

```
/bee-review --file Foo.java --with-deps 2 --workers security,logic
→ 检测到 -- 开头, 走严格参数解析 (向后兼容)
```

## 14. 不识别时的反问

```
$ /bee-review 审查 X 那个东西

焦小糖没理解您的意思 😅

您说的是: "审查 X 那个东西"

可能想做的:
  1. 审查文件 (告诉我具体文件路径)
  2. 审查方法 (Class.method 形式)
  3. 审查目录 (dir/ 形式)
  4. 审查未提交变更 (直接说 "我刚改的")

请明确一下? 或者直接 /bee-doctor 检查环境。
```

---

## 🎓 总结: 5 个核心原则

1. **没有"必须"的参数** - 一切都有智能默认
2. **没有"严格"的语法** - 自然语言 + 兼容老式参数
3. **没有"沉默"的执行** - 关键决策反向确认
4. **没有"重复"的设置** - 偏好自动学习
5. **没有"死板"的匹配** - 模糊路径智能搜索
