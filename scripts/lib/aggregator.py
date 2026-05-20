#!/usr/bin/env python3
"""
aggregator.py - BeeReview L3 聚合层

读取 <run-dir>/findings/*.json，按 Severity 分层聚合 + 位置去重 + 模型贡献度统计，
输出 <run-dir>/report/aggregated.json。

核心规则:
  - Critical:  任一 worker 报告即升级 (OR)
  - Major:     ≥2 worker 或专家模型报告 (OR_OR_TWO)
  - Minor:     ≥2 worker 报告 (TWO_OR_MORE)
  - Nit:       多数投票 (MAJORITY)
"""
from __future__ import annotations
import json
import sys
import os
import re
from pathlib import Path
from typing import Any
from datetime import datetime
from collections import defaultdict


SEVERITY_ORDER = {"critical": 4, "major": 3, "minor": 2, "nit": 1}
ROLE_SPECIALIST = {
    "security": "critical",
    "logic": "major",
    "performance": "major",
    "maintainability": "minor",
    "adversary": "major",
}


def max_severity(findings: list[dict]) -> str:
    if not findings:
        return "nit"
    return max(findings, key=lambda f: SEVERITY_ORDER.get(f.get("severity", "nit"), 0))["severity"]


def overlap_ratio(r1: list[int], r2: list[int]) -> float:
    a1, a2 = sorted(r1)
    b1, b2 = sorted(r2)
    overlap = max(0, min(a2, b2) - max(a1, b1) + 1)
    span = max(a2 - a1, b2 - b1, 1) + 1
    return overlap / span


def title_similarity(t1: str, t2: str) -> float:
    """简化版语义相似度：基于关键词 Jaccard"""
    tokens1 = set(re.findall(r"\w+", t1.lower()))
    tokens2 = set(re.findall(r"\w+", t2.lower()))
    if not tokens1 or not tokens2:
        return 0.0
    return len(tokens1 & tokens2) / len(tokens1 | tokens2)


def is_same_finding(f1: dict, f2: dict, threshold: float = 0.5) -> bool:
    """判断两个 finding 是否描述同一问题。
    需满足 file 相同 + (位置重叠 OR 标题相似)。"""
    if f1.get("file") != f2.get("file"):
        return False

    r1 = f1.get("line_range", [0, 0])
    r2 = f2.get("line_range", [0, 0])
    location_match = overlap_ratio(r1, r2) >= threshold
    semantic_match = title_similarity(f1.get("title", ""), f2.get("title", "")) >= 0.4
    category_match = f1.get("category") == f2.get("category")

    return sum([location_match, semantic_match, category_match]) >= 2


def cluster_findings(all_findings: list[dict]) -> list[dict]:
    """聚类同一问题。"""
    groups: list[dict] = []
    for f in all_findings:
        matched = False
        for g in groups:
            if any(is_same_finding(f, gf, threshold=0.5) for gf in g["findings"]):
                g["findings"].append(f)
                g["reporters"].add(f["_worker_id"])
                g["roles"].add(f["_role"])
                matched = True
                break
        if not matched:
            groups.append({
                "findings": [f],
                "reporters": {f["_worker_id"]},
                "roles": {f["_role"]},
            })
    return groups


def apply_severity_rules(groups: list[dict], total_workers: int) -> dict:
    """按 severity 分层聚合规则分配 finding 到 must/should/consider。"""
    must_fix = []
    should_fix = []
    consider = []
    needs_arbitration = []

    for g in groups:
        max_sev = max_severity(g["findings"])
        reporters_count = len(g["reporters"])
        has_specialist = any(
            ROLE_SPECIALIST.get(role) == max_sev for role in g["roles"]
        )

        # 选最佳描述（confidence 最高）
        best = max(g["findings"], key=lambda f: f.get("confidence", 0))
        merged = {
            "id": best.get("id"),
            "severity": max_sev,
            "category": best.get("category"),
            "file": best.get("file"),
            "line_range": best.get("line_range"),
            "title": best.get("title"),
            "description": best.get("description"),
            "evidence": best.get("evidence"),
            "impact": best.get("impact"),
            "suggestion": best.get("suggestion"),
            "confidence_max": max(f.get("confidence", 0) for f in g["findings"]),
            "confidence_avg": round(
                sum(f.get("confidence", 0) for f in g["findings"]) / len(g["findings"]), 2
            ),
            "cwe": best.get("cwe"),
            "tags": list({t for f in g["findings"] for t in (f.get("tags") or [])}),
            "_meta": {
                "reporters": sorted(g["reporters"]),
                "roles": sorted(g["roles"]),
                "reporter_count": reporters_count,
                "agreement_ratio": round(reporters_count / max(total_workers, 1), 2),
                "all_descriptions": [
                    {"worker": f["_worker_id"], "description": f.get("description")}
                    for f in g["findings"]
                ],
            },
        }

        # 分层规则
        if max_sev == "critical":
            must_fix.append(merged)
            if reporters_count == 1:
                needs_arbitration.append(merged["id"])
        elif max_sev == "major":
            if reporters_count >= 2 or has_specialist:
                must_fix.append(merged)
            else:
                should_fix.append(merged)
                needs_arbitration.append(merged["id"])
        elif max_sev == "minor":
            if reporters_count >= 2:
                should_fix.append(merged)
            else:
                consider.append(merged)
        elif max_sev == "nit":
            if reporters_count > total_workers / 2:
                consider.append(merged)

    return {
        "must_fix": must_fix,
        "should_fix": should_fix,
        "consider": consider,
        "needs_arbitration": needs_arbitration,
    }


def collect_findings(findings_dir: Path) -> tuple[list[dict], dict]:
    """读取所有 worker 输出，返回扁平化的 findings 列表 + 每个 worker 元信息。"""
    all_findings: list[dict] = []
    workers_meta: dict[str, dict] = {}

    for jsonf in sorted(findings_dir.glob("*.json")):
        if jsonf.name.startswith("_"):
            continue
        try:
            data = json.loads(jsonf.read_text(encoding="utf-8"))
        except Exception as e:
            print(f"  [WARN] {jsonf.name} 解析失败: {e}", file=sys.stderr)
            continue

        worker_id = data.get("worker_id", jsonf.stem)
        role = data.get("role") or jsonf.stem.split("-")[0]
        tool = data.get("tool", "")
        model = data.get("model", "")

        # 推断 worker_mode (v1.6.1+):
        #   external           = 调外部 CLI (opencode/codex), 正常完成
        #   cc-native          = 一开始就配为 cc-agent (如 security/maintainability)
        #   cc-fallback        = 原本是外部 worker, 因失败/不可用降级到 cc-agent
        raw_meta = data.get("raw_meta") or {}
        was_fallback = (
            raw_meta.get("fallback_used") is True
            or data.get("fallback_used") is True
            or data.get("status") == "fallback"
        )
        if tool == "cc-agent":
            if was_fallback or "降级" in str(raw_meta.get("origin", "")):
                worker_mode = "cc-fallback"
            else:
                # 看 worker_id 是否暗示是原生 cc-agent
                worker_mode = "cc-native"
        elif tool in ("opencode", "codex"):
            worker_mode = "external"
        else:
            worker_mode = "unknown"

        workers_meta[worker_id] = {
            "model": model,
            "tool": tool,
            "role": role,
            "status": data.get("status"),
            "latency_seconds": data.get("latency_seconds"),
            "finding_count": len(data.get("findings", [])),
            "worker_mode": worker_mode,
            "fallback_used": was_fallback,
            "original_tool": raw_meta.get("original_tool") or data.get("original_tool"),
            "original_model": raw_meta.get("original_model") or data.get("original_model"),
            "fallback_reason": raw_meta.get("fallback_reason") or data.get("fallback_reason"),
        }

        for f in data.get("findings", []):
            if f.get("confidence", 1.0) < 0.6:
                continue  # 过滤低置信度
            f["_worker_id"] = worker_id
            f["_role"] = role
            all_findings.append(f)

    return all_findings, workers_meta


def compute_worker_contribution(groups: list[dict], workers_meta: dict) -> dict:
    """计算每个 worker 的'独有发现率': 仅由该 worker 提出的 finding 数 / 该 worker 总 finding 数"""
    contribution = {}
    for worker_id in workers_meta:
        total_by_worker = workers_meta[worker_id]["finding_count"]
        unique = sum(1 for g in groups if g["reporters"] == {worker_id})
        contribution[worker_id] = {
            "total_findings": total_by_worker,
            "unique_findings": unique,
            "unique_ratio": round(unique / max(total_by_worker, 1), 2),
        }
    return contribution


def main():
    if len(sys.argv) < 2:
        print("Usage: aggregator.py <run-dir>", file=sys.stderr)
        sys.exit(1)
    run_dir = Path(sys.argv[1]).expanduser().resolve()
    findings_dir = run_dir / "findings"
    report_dir = run_dir / "report"
    report_dir.mkdir(parents=True, exist_ok=True)

    if not findings_dir.exists():
        print(f"[ERROR] {findings_dir} 不存在", file=sys.stderr)
        sys.exit(1)

    print(f"📥 读取 findings: {findings_dir}")
    all_findings, workers_meta = collect_findings(findings_dir)
    print(f"  → 共 {len(all_findings)} 个原始 finding (来自 {len(workers_meta)} 个 worker)")

    print("🔗 聚类去重...")
    groups = cluster_findings(all_findings)
    print(f"  → 聚合后 {len(groups)} 个独立 finding")

    print("📊 应用 Severity 分层规则...")
    result = apply_severity_rules(groups, total_workers=len(workers_meta))

    print("📈 计算模型贡献度...")
    contribution = compute_worker_contribution(groups, workers_meta)

    aggregated = {
        "run_id": run_dir.name,
        "aggregated_at": datetime.utcnow().isoformat() + "Z",
        "workers": workers_meta,
        "worker_contribution": contribution,
        "stats": {
            "raw_findings": len(all_findings),
            "after_dedup": len(groups),
            "must_fix": len(result["must_fix"]),
            "should_fix": len(result["should_fix"]),
            "consider": len(result["consider"]),
            "needs_arbitration": len(result["needs_arbitration"]),
        },
        **result,
    }

    output_file = report_dir / "aggregated.json"
    output_file.write_text(json.dumps(aggregated, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"✅ 聚合完成 → {output_file}")
    print(f"   must_fix={len(result['must_fix'])} should_fix={len(result['should_fix'])} "
          f"consider={len(result['consider'])} needs_arbitration={len(result['needs_arbitration'])}")


if __name__ == "__main__":
    main()
