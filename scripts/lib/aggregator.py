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
import hashlib
from pathlib import Path
from typing import Any
from datetime import datetime, timezone
from collections import defaultdict

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.json"


SEVERITY_ORDER = {"critical": 4, "major": 3, "minor": 2, "nit": 1}
ROLE_SPECIALIST = {
    "security": "critical",
    "logic": "major",
    "performance": "major",
    "maintainability": "minor",
    "adversary": "major",
    "business-flow": "critical",
}


# ============================================================
# R2-1 / R1-3: 零依赖 schema 校验 (jsonschema 库未安装, 用纯 Python; schema 来自 schema.json)
# ============================================================

def load_schema() -> dict:
    try:
        return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    except Exception as e:  # 缺 schema 不致命, 退化为不强校验
        print(f"  [WARN] 无法加载 {SCHEMA_PATH.name} ({e}), 跳过强 schema 校验", file=sys.stderr)
        return {}


def _coerce_int(v) -> int | None:
    try:
        return int(v)
    except Exception:
        try:
            return int(float(v))
        except Exception:
            return None


def check_investigation(data: dict, raw_meta: dict, schema: dict) -> bool:
    """R1-3: investigation 强制. 缺失/空 = 未真正审查 (schema_violation)。
    宽松判定: investigation 为 dict 且 reasoning_chain 或 files_read 或 symbols_searched 至少一项非空。"""
    inv = data.get("investigation") or raw_meta.get("investigation")
    if not isinstance(inv, dict):
        return False
    return bool(
        (inv.get("reasoning_chain") or "").strip()
        or inv.get("files_read")
        or inv.get("symbols_searched")
    )


def normalize_finding(f: dict, schema: dict) -> tuple[dict | None, list[str]]:
    """三层处理 (Q2-A, 绝不静默丢真问题):
      ① 真空壳 (无 title/description/file/line_range) → (None, ['empty_shell']) 表示丢弃 (纯噪声)
      ② 字段违规但有实质 → 能归一化的归一化; 归一化不了的置 null + needs_human; 原值入 _schema_violations
    返回 (finding 或 None, 违规说明列表)。"""
    if not schema:
        return f, []
    violations: list[str] = []
    raw_bad: dict = {}

    # ① 空壳判定
    signal_fields = schema.get("empty_shell_signal_fields", ["title", "description", "file", "line_range"])
    if not any(f.get(k) not in (None, "", [], {}) for k in signal_fields):
        return None, ["empty_shell"]

    # severity 归一化 (如 'high'→'major')
    sev = f.get("severity")
    sev_enum = schema.get("severity_enum", [])
    if sev_enum and sev not in sev_enum:
        norm = schema.get("severity_aliases", {}).get(str(sev).strip().lower()) if sev is not None else None
        raw_bad["severity"] = sev
        if norm:
            f["severity"] = norm
            violations.append(f"severity '{sev}'→'{norm}'")
        else:
            f["severity"] = "minor"  # 保守降级而非丢弃
            f["needs_human"] = True
            violations.append(f"severity '{sev}' 无法识别→保守置 minor + needs_human")

    # category 归一化 (兜底 other)
    cat = f.get("category")
    cat_enum = schema.get("category_enum", [])
    if cat_enum and cat not in cat_enum:
        raw_bad["category"] = cat
        f["category"] = schema.get("category_fallback", "other")
        violations.append(f"category '{cat}'→'{f['category']}'")

    # confidence 强制 float + 截断到 [min,max]
    conf = f.get("confidence", schema.get("confidence_default", 1.0))
    if not isinstance(conf, (int, float)) or isinstance(conf, bool):
        raw_bad["confidence"] = f.get("confidence")
        try:
            conf = float(conf)
            violations.append("confidence 非数值→已转 float")
        except Exception:
            conf = schema.get("confidence_default", 1.0)
            violations.append("confidence 非法→默认值")
    conf = max(schema.get("confidence_min", 0.0), min(schema.get("confidence_max", 1.0), float(conf)))
    f["confidence"] = conf

    # line_range 形态归一化
    lr = f.get("line_range")
    fixed = None
    if isinstance(lr, list) and len(lr) >= 2:
        a, b = _coerce_int(lr[0]), _coerce_int(lr[1])
        if a is not None and b is not None:
            fixed = [a, b] if a <= b else [b, a]
    elif isinstance(lr, (int, float, str)) and not isinstance(lr, bool):
        a = _coerce_int(lr)
        if a is not None:
            fixed = [a, a]
    if fixed is not None:
        if fixed != lr:
            violations.append(f"line_range 归一化为 {fixed}")
        f["line_range"] = fixed
    elif lr is not None:
        raw_bad["line_range"] = lr
        f["line_range"] = None
        f["needs_human"] = True
        violations.append("line_range 非法形态→null + needs_human")

    # 必填字段缺失 → needs_human (不丢, 交人工)
    for req in schema.get("finding_required", []):
        if f.get(req) in (None, "", []):
            f["needs_human"] = True
            violations.append(f"必填字段 '{req}' 缺失→needs_human")

    if raw_bad:
        f.setdefault("_schema_violations", {})["raw_bad"] = raw_bad
    if violations:
        f.setdefault("_schema_violations", {})["notes"] = violations
    return f, violations


# ============================================================
# R1-4 / R2-2: evidence 接地校验 (模型层之外的事实闸门)
# ============================================================

def resolve_base_dir(run_dir: Path, cli_base: str | None) -> Path | None:
    """被审项目根: meta.json.project_root → --base-dir → cwd 兜底。"""
    meta_f = run_dir / "context" / "meta.json"
    if meta_f.exists():
        try:
            pr = json.loads(meta_f.read_text(encoding="utf-8")).get("project_root")
            if pr and Path(pr).expanduser().exists():
                return Path(pr).expanduser().resolve()
        except Exception:
            pass
    if cli_base and Path(cli_base).expanduser().exists():
        return Path(cli_base).expanduser().resolve()
    return Path.cwd()


def _read_changed_files(run_dir: Path) -> list[str]:
    meta_f = run_dir / "context" / "meta.json"
    if meta_f.exists():
        try:
            return json.loads(meta_f.read_text(encoding="utf-8")).get("changed_files", []) or []
        except Exception:
            return []
    return []


def _resolve_file(base_dir: Path | None, fpath: str, changed_files: list[str]) -> Path | None:
    if not fpath:
        return None
    p = Path(fpath)
    if p.is_absolute() and p.exists():
        return p
    if base_dir:
        cand = base_dir / fpath
        if cand.exists():
            return cand
        base = os.path.basename(fpath)
        for cf in changed_files:
            if os.path.basename(cf) == base:
                cand2 = base_dir / cf
                if cand2.exists():
                    return cand2
    if Path(fpath).exists():
        return Path(fpath)
    return None


def ground_evidence(f: dict, base_dir: Path | None, changed_files: list[str]) -> list[str]:
    """返回 evidence 校验失败原因 (空列表=通过)。失败时调用方标 needs_human, 绝不丢/降级 (Q1-C)。"""
    fpath = f.get("file")
    if not fpath:
        return ["evidence: 无 file 字段"]
    resolved = _resolve_file(base_dir, fpath, changed_files)
    if resolved is None:
        return [f"evidence: 文件无法定位 ({fpath})"]
    try:
        lines = resolved.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception as e:
        return [f"evidence: 文件读取失败 ({e})"]
    total = len(lines)
    problems: list[str] = []
    lr = f.get("line_range")
    valid_lr = isinstance(lr, list) and len(lr) == 2 and all(isinstance(x, int) for x in lr)
    if valid_lr:
        a, b = lr
        if a < 1 or b > total:
            problems.append(f"evidence: line_range {lr} 超出文件行数 (1~{total})")
    else:
        problems.append("evidence: line_range 缺失/非法, 无法定位")
    # evidence 引用片段是否能在指定行附近找到 (±3 行容差, 去空白比对)
    ev = f.get("evidence")
    if ev and isinstance(ev, str) and valid_lr:
        a = max(1, lr[0])
        b = min(total, lr[1])
        window = "\n".join(lines[max(0, a - 1 - 3): min(total, b + 3)])
        ev_anchor = next((ln.strip() for ln in ev.splitlines() if ln.strip()), "")
        if ev_anchor:
            if re.sub(r"\s+", "", ev_anchor) not in re.sub(r"\s+", "", window):
                problems.append("evidence: 引用代码在指定行附近未找到 (疑似幻觉行号或编造证据)")
    return problems


# ============================================================
# R1-7 / R1-8: manifest 总账 + 留痕文件 SHA256 (防篡改 tamper-evident)
# ============================================================

def _sha256_file(p: Path) -> str:
    try:
        h = hashlib.sha256()
        with p.open("rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except Exception:
        return "unavailable"


_CONFIG_BASENAMES = {
    "pom.xml", "package.json", "go.mod", "build.gradle", "build.gradle.kts", "cargo.toml",
    "requirements.txt", "pyproject.toml", "composer.json", "gemfile", "tsconfig.json",
    "claude.md", "agents.md", "readme.md", "readme",
}


def check_allowlist(files_read: list, changed_files: list) -> list[str]:
    """R2-5 (Q2-C 选项A): 反查 worker 读了哪些范围外文件 (仅提示)。
    allowlist = 变更文件 + 项目配置 + 文档; 其余记为越权读 (不拦截, 供审计)。"""
    changed_base = {os.path.basename(c).lower() for c in (changed_files or [])}
    out: list[str] = []
    for f in files_read or []:
        if not isinstance(f, str) or not f.strip():
            continue
        base = os.path.basename(f).lower()
        if base in _CONFIG_BASENAMES:
            continue
        if re.match(r"application.*\.(yml|yaml|properties)$", base):
            continue
        if base in changed_base:
            continue
        out.append(f)
    return out


def detect_suspicious(latency, status, findings_raw: list, schema: dict) -> list[str]:
    """R2-4 输出配额检查: finding 数量异常 → 返回 suspicious 原因 (空=正常)。仅提示, 不删 finding。"""
    reasons: list[str] = []
    n = len(findings_raw or [])
    if n == 0 and isinstance(latency, (int, float)) and latency < 5 and status in ("ok", "ok_empty"):
        reasons.append(f"0 findings 且 latency={latency}s(<5s), 疑似未真正审查")
    if n > 50:
        aliases = schema.get("severity_aliases", {}) if schema else {}

        def _norm(s):
            s = str(s).strip().lower()
            return s if s in ("critical", "major", "minor", "nit") else aliases.get(s, s)

        if all(_norm(f.get("severity")) in ("minor", "nit") for f in findings_raw):
            reasons.append(f">50 findings({n}) 且全为 minor/nit, 疑似刷量/低质")
    return reasons


def write_manifest(run_dir: Path, workers_meta: dict, base_dir: Path | None) -> Path:
    """生成 run_dir/manifest.json: role→worker/model/tool/各留痕文件路径+SHA256, 作总账与防篡改外锚基础。"""
    findings_dir = run_dir / "findings"
    prompts_dir = run_dir / "prompts"
    raw_dir = run_dir / "raw"

    def entry(d: Path, name: str) -> dict | None:
        p = d / name
        if not p.exists():
            return None
        return {"path": str(p.relative_to(run_dir)), "sha256": _sha256_file(p), "bytes": p.stat().st_size}

    roles: dict[str, dict] = {}
    for wid, meta in workers_meta.items():
        role = meta.get("role") or wid
        roles[role] = {
            "worker_id": wid,
            "model": meta.get("model"),
            "tool": meta.get("tool"),
            "status": meta.get("status"),
            "latency_seconds": meta.get("latency_seconds"),
            "worker_mode": meta.get("worker_mode"),
            "investigation_ok": meta.get("investigation_ok"),
            "prompt_file": entry(prompts_dir, f"{role}.prompt.txt"),
            "raw_file": entry(raw_dir, f"{role}.stdout"),
            "findings_file": entry(findings_dir, f"{role}.json"),
        }

    manifest = {
        "run_id": run_dir.name,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "projects": [str(base_dir)] if base_dir else [],
        "roles": roles,
        "tamper_evidence": {
            "scheme": "L1+L2 (SHA256 + 建议对 run 目录做一次 git commit 作外锚, 见 orchestrator)",
            "note": "以本 manifest 记录的 SHA256 为准; 留痕文件被改可对账查出。",
        },
    }
    out = run_dir / "manifest.json"
    out.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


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

    for gi, g in enumerate(groups):
        max_sev = max_severity(g["findings"])
        reporters_count = len(g["reporters"])
        has_specialist = any(
            ROLE_SPECIALIST.get(role) == max_sev for role in g["roles"]
        )
        group_needs_human = any(f.get("needs_human") for f in g["findings"])

        # 选最佳描述（confidence 最高）
        best = max(g["findings"], key=lambda f: f.get("confidence", 0))
        merged = {
            "id": best.get("id") or f"auto-{gi + 1}",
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
            "needs_human": group_needs_human,
            "_quality": {
                "schema_violations": [f["_schema_violations"] for f in g["findings"] if f.get("_schema_violations")],
                "evidence_check": [f["_evidence_check"] for f in g["findings"] if f.get("_evidence_check")],
            },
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
        placed = True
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
            else:
                placed = False
        else:
            placed = False

        # needs_human 绝不静默丢弃 (Q1-C/Q2-A): 未入任何桶则补入 consider, 并必列入 needs_arbitration 交 arbiter 复核
        if group_needs_human:
            if not placed:
                consider.append(merged)
            if merged["id"] not in needs_arbitration:
                needs_arbitration.append(merged["id"])

    return {
        "must_fix": must_fix,
        "should_fix": should_fix,
        "consider": consider,
        "needs_arbitration": needs_arbitration,
    }


def collect_findings(
    findings_dir: Path,
    schema: dict,
    base_dir: Path | None,
    changed_files: list[str],
) -> tuple[list[dict], dict, dict]:
    """读取所有 worker 输出，返回 (扁平化 findings, worker 元信息, 质量统计)。
    Phase 1 闸门: ① 顶层崩→worker skip (repair-retry 属 Phase 3); ② investigation 强校验 (R1-3);
    ③ 三层 schema 归一化 (R2-1); ④ evidence 接地 (R1-4/R2-2)。绝不静默丢真问题。"""
    all_findings: list[dict] = []
    workers_meta: dict[str, dict] = {}
    quality = {
        "schema_violation_workers": [],   # 顶层崩或 investigation 缺失的 worker
        "dropped_empty_shell": 0,          # 纯空壳被丢弃数
        "schema_normalized": 0,            # 发生字段归一化的 finding 数
        "needs_human": 0,                  # 被标 needs_human 的 finding 数
        "evidence_failed": 0,              # evidence 接地失败的 finding 数
        "suspicious_workers": [],          # R2-4 配额异常 worker (供 arbiter 重点复核)
        "allowlist_flags": [],             # R2-5 读了变更范围外文件的 worker (仅提示)
    }

    for jsonf in sorted(findings_dir.glob("*.json")):
        if jsonf.name.startswith("_"):
            continue
        try:
            data = json.loads(jsonf.read_text(encoding="utf-8"))
        except Exception as e:
            # ① 顶层 JSON 崩 → 整 worker 丢 (repair-retry 在 call_*.sh, 属 Phase 3); 记录, 不静默
            print(f"  [WARN] {jsonf.name} 顶层 JSON 解析失败 (schema_violation): {e}", file=sys.stderr)
            quality["schema_violation_workers"].append({"file": jsonf.name, "reason": f"top_level_json_crash: {e}"})
            continue

        worker_id = data.get("worker_id", jsonf.stem)
        # role 优先从 JSON 字段取; fallback: 整个 stem (兼容 business-flow.json 这种含 - 的命名)
        role = data.get("role") or jsonf.stem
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

        inv_ok = check_investigation(data, raw_meta, schema)

        workers_meta[worker_id] = {
            "model": model,
            "tool": tool,
            "role": role,
            "status": data.get("status"),
            "latency_seconds": data.get("latency_seconds"),
            "finding_count": len(data.get("findings", [])),
            "worker_mode": worker_mode,
            "fallback_used": was_fallback,
            "investigation_ok": inv_ok,
            "repair_attempts": data.get("repair_attempts", 0),
            "prompt_hash": data.get("prompt_hash"),
            "original_tool": raw_meta.get("original_tool") or data.get("original_tool"),
            "original_model": raw_meta.get("original_model") or data.get("original_model"),
            "fallback_reason": raw_meta.get("fallback_reason") or data.get("fallback_reason"),
        }

        # R2-4: 输出配额检查 (finding 数量异常 → suspicious, 仅提示供 arbiter 复核)
        susp = detect_suspicious(data.get("latency_seconds"), data.get("status"), data.get("findings", []), schema)
        workers_meta[worker_id]["suspicious"] = bool(susp)
        if susp:
            workers_meta[worker_id]["suspicious_reasons"] = susp
            quality["suspicious_workers"].append({"worker_id": worker_id, "role": role, "reasons": susp})

        # R2-5: 文件读 allowlist 反查 (仅提示, 不拦截、不计入健康分, 避免误伤认真读关联代码)
        inv = data.get("investigation") or raw_meta.get("investigation") or {}
        oob = check_allowlist(inv.get("files_read") if isinstance(inv, dict) else [], changed_files)
        if oob:
            workers_meta[worker_id]["out_of_allowlist_reads"] = oob
            quality["allowlist_flags"].append({"worker_id": worker_id, "role": role, "files": oob})

        # R1-3: investigation 缺失 = 未真正审查; 但不丢其 findings (绝不静默丢真问题), 改为全部标 needs_human
        if not inv_ok and data.get("findings"):
            quality["schema_violation_workers"].append(
                {"file": jsonf.name, "worker_id": worker_id, "reason": "investigation_missing"}
            )

        conf_threshold = schema.get("confidence_submit_threshold", 0.6) if schema else 0.6
        for f in data.get("findings", []):
            # ② 三层 schema 归一化
            f, viols = normalize_finding(f, schema)
            if f is None:
                quality["dropped_empty_shell"] += 1
                continue  # 纯空壳噪声, 才丢
            if viols:
                quality["schema_normalized"] += 1

            # investigation 缺失 → 本 worker 所有 finding 标 needs_human
            if not inv_ok:
                f["needs_human"] = True
                f.setdefault("_schema_violations", {}).setdefault("notes", []).append(
                    "worker 未提交 investigation, 工作量存疑→needs_human"
                )

            # ④ evidence 接地校验 (R1-4/R2-2)
            ev_problems = ground_evidence(f, base_dir, changed_files)
            if ev_problems:
                f["needs_human"] = True
                f["_evidence_check"] = {"passed": False, "problems": ev_problems}
                quality["evidence_failed"] += 1
            else:
                f["_evidence_check"] = {"passed": True}

            # ③ confidence 自评闸门: 低置信度且未标 needs_human 才过滤; needs_human 一律保留 (Q1-C)
            if not f.get("needs_human") and float(f.get("confidence", 1.0)) < conf_threshold:
                continue

            if f.get("needs_human"):
                quality["needs_human"] += 1
            f["_worker_id"] = worker_id
            f["_role"] = role
            f["_prompt_hash"] = data.get("prompt_hash")   # R1-5 盖戳
            all_findings.append(f)

    return all_findings, workers_meta, quality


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


def load_app_config(cli_config: str | None) -> dict:
    """读 config.json (健康分权重等); --config → ~/.bee-review/config.json → 插件模板兜底。"""
    candidates: list[Path] = []
    if cli_config:
        candidates.append(Path(cli_config).expanduser())
    candidates.append(Path.home() / ".bee-review" / "config.json")
    candidates.append(Path(__file__).resolve().parent.parent / "config.json.template")
    for c in candidates:
        try:
            if c.exists():
                return json.loads(c.read_text(encoding="utf-8"))
        except Exception:
            continue
    return {}


def compute_worker_health(workers_meta: dict, all_findings: list[dict], config: dict) -> dict:
    """R1-5 工作量审计 + R2-6 健康分 (0-1)。硬信号加权, 权重 config 可调; 代码产出非 worker 自报。"""
    hcfg = config.get("health", {}) if config else {}
    w = hcfg.get("weights", {})
    we, ws, wi, wn, wo = (w.get("evidence_pass", 0.35), w.get("schema_clean", 0.2),
                          w.get("investigation", 0.2), w.get("not_suspicious", 0.15),
                          w.get("status_ok", 0.1))
    penalty = hcfg.get("repair_penalty_per_attempt", 0.05)

    by_worker: dict[str, list] = defaultdict(list)
    for f in all_findings:
        by_worker[f["_worker_id"]].append(f)

    audit: dict[str, dict] = {}
    for wid, meta in workers_meta.items():
        wf = by_worker.get(wid, [])
        n = len(wf)
        ev_pass = sum(1 for f in wf if (f.get("_evidence_check") or {}).get("passed"))
        ev_rate = (ev_pass / n) if n else 1.0  # 无 finding 不惩罚 evidence
        schema_viol = sum(1 for f in wf if f.get("_schema_violations"))
        schema_clean = 1.0 - (schema_viol / n if n else 0.0)
        inv = 1.0 if meta.get("investigation_ok") else 0.0
        not_susp = 0.0 if meta.get("suspicious") else 1.0
        st = meta.get("status")
        status_ok = 1.0 if st == "ok" else (0.5 if st == "ok_empty" else 0.0)
        avg_conf = round(sum(f.get("confidence", 0) for f in wf) / n, 2) if n else None
        score = we * ev_rate + ws * schema_clean + wi * inv + wn * not_susp + wo * status_ok
        score = max(0.0, score - penalty * (meta.get("repair_attempts") or 0))
        audit[wid] = {
            "role": meta.get("role"),
            "model": meta.get("model"),
            "tool": meta.get("tool"),
            "findings": n,
            "evidence_pass_rate": round(ev_rate, 2),
            "schema_clean_rate": round(schema_clean, 2),
            "avg_confidence": avg_conf,
            "investigation_ok": meta.get("investigation_ok"),
            "suspicious": meta.get("suspicious", False),
            "repair_attempts": meta.get("repair_attempts", 0),
            "latency_seconds": meta.get("latency_seconds"),
            "prompt_hash": meta.get("prompt_hash"),
            "health_score": round(min(1.0, score), 2),
        }
    return audit


def main():
    args = sys.argv[1:]
    cli_base = None
    cli_config = None
    positional = []
    i = 0
    while i < len(args):
        if args[i] == "--base-dir" and i + 1 < len(args):
            cli_base = args[i + 1]
            i += 2
        elif args[i] == "--config" and i + 1 < len(args):
            cli_config = args[i + 1]
            i += 2
        else:
            positional.append(args[i])
            i += 1
    if not positional:
        print("Usage: aggregator.py <run-dir> [--base-dir <被审项目根>] [--config <config.json>]", file=sys.stderr)
        sys.exit(1)

    run_dir = Path(positional[0]).expanduser().resolve()
    findings_dir = run_dir / "findings"
    report_dir = run_dir / "report"
    report_dir.mkdir(parents=True, exist_ok=True)

    if not findings_dir.exists():
        print(f"[ERROR] {findings_dir} 不存在", file=sys.stderr)
        sys.exit(1)

    schema = load_schema()
    config = load_app_config(cli_config)
    base_dir = resolve_base_dir(run_dir, cli_base)
    changed_files = _read_changed_files(run_dir)
    print(f"📥 读取 findings: {findings_dir}")
    print(f"   evidence 接地基准目录: {base_dir}")

    all_findings, workers_meta, quality = collect_findings(findings_dir, schema, base_dir, changed_files)
    print(f"  → 共 {len(all_findings)} 个有效 finding (来自 {len(workers_meta)} 个 worker); "
          f"空壳丢弃 {quality['dropped_empty_shell']}, 归一化 {quality['schema_normalized']}, "
          f"needs_human {quality['needs_human']} (其中 evidence 失败 {quality['evidence_failed']})")
    if quality["schema_violation_workers"]:
        print(f"  ⚠️  schema_violation worker: {quality['schema_violation_workers']}", file=sys.stderr)

    print("🔗 聚类去重...")
    groups = cluster_findings(all_findings)
    print(f"  → 聚合后 {len(groups)} 个独立 finding")

    print("📊 应用 Severity 分层规则...")
    result = apply_severity_rules(groups, total_workers=len(workers_meta))

    print("📈 计算模型贡献度 + 健康分...")
    contribution = compute_worker_contribution(groups, workers_meta)
    worker_audit = compute_worker_health(workers_meta, all_findings, config)  # R1-5 + R2-6

    aggregated = {
        "run_id": run_dir.name,
        "aggregated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "workers": workers_meta,
        "worker_contribution": contribution,
        "worker_audit": worker_audit,
        "quality_gate": quality,
        "stats": {
            "raw_findings": len(all_findings),
            "after_dedup": len(groups),
            "must_fix": len(result["must_fix"]),
            "should_fix": len(result["should_fix"]),
            "consider": len(result["consider"]),
            "needs_arbitration": len(result["needs_arbitration"]),
            "needs_human": quality["needs_human"],
        },
        **result,
    }

    output_file = report_dir / "aggregated.json"
    output_file.write_text(json.dumps(aggregated, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"✅ 聚合完成 → {output_file}")

    # R1-7 / R1-8: 生成 manifest 总账 + 留痕文件 SHA256
    manifest_file = write_manifest(run_dir, workers_meta, base_dir)
    print(f"🔏 留痕总账 → {manifest_file}")
    print(f"   must_fix={len(result['must_fix'])} should_fix={len(result['should_fix'])} "
          f"consider={len(result['consider'])} needs_arbitration={len(result['needs_arbitration'])} "
          f"needs_human={quality['needs_human']}")


if __name__ == "__main__":
    main()
