# 通用 JSON 输出 Schema (所有 Worker 必须遵守)

## 输出格式要求

**严格按照以下 JSON 格式输出**，**禁止**输出 markdown 代码块以外的任何文字（不要解释、不要寒暄、不要总结）。

```json
{
  "role": "security | maintainability | logic | performance | adversary",
  "findings": [
    {
      "id": "f-001",
      "severity": "critical | major | minor | nit",
      "category": "security | logic | performance | maintainability | testing | other",
      "file": "相对路径 (从 PR 根目录)",
      "line_range": [起始行, 结束行],
      "title": "一句话标题 (≤80 字符)",
      "description": "问题的具体描述 (3~5 句)",
      "evidence": "引用相关代码片段 (≤10 行)",
      "impact": "如果不修复会发生什么",
      "suggestion": "建议的修复方式 (可选)",
      "confidence": 0.0,
      "cwe": "CWE-XXX (仅 security 类需要, 否则 null)",
      "tags": ["可选标签", "比如 sql-injection"]
    }
  ]
}
```

## 字段说明

- **severity**:
  - `critical`: 数据丢失/泄漏、安全漏洞、生产宕机、不可逆错误
  - `major`: 业务逻辑错误、明显性能瓶颈、可能引发故障
  - `minor`: 代码异味、可改进的设计
  - `nit`: 风格、命名、注释建议
- **confidence**: 0.0~1.0，你对此发现的把握程度
  - 0.9+: 确定无疑
  - 0.7~0.9: 高度怀疑
  - 0.5~0.7: 可能存在
  - <0.5: 不要提交此 finding

## 严格约束

1. **如果没有发现问题**：返回 `{"role": "...", "findings": []}`
2. **不要重复发现**：同一行同一问题只报告一次
3. **不要超出角色范围**：只关注你被分配的维度
4. **confidence < 0.6 的发现不要提交**，避免噪音
5. **必须是合法 JSON**：不要在 JSON 之外添加任何文字
