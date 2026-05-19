#!/usr/bin/env python3
"""
smart_defaults.py - BeeReview 智能默认引擎

根据文件类型/路径/项目类型/用户历史偏好, 自动计算所有 review 参数的合理默认值。

用法:
  smart_defaults.py --target <file/dir/method> [--mode file|method|dir|diff|pr] [--explain]
  smart_defaults.py --explain                   # 仅显示默认规则说明

输出: JSON, 含所有参数默认值 + 解释 (origin/applied_user_pref/etc)
"""
from __future__ import annotations
import argparse
import json
import sys
import re
import os
from pathlib import Path
from typing import Optional


# ─────────────────────────────────────────────────────────────
# 文件类型分类
# ─────────────────────────────────────────────────────────────
FILE_CATEGORIES = {
    "controller": {
        "patterns": [r"Controller\.(java|kt|ts|js|py|go)$", r"Handler\.", r"/controllers?/", r"/api/", r"/web/"],
        "default_with_deps": 1,
        "default_workers": ["security", "maintainability", "logic", "performance", "adversary"],
        "explain": "Controller 是入口, 依赖多, 全 worker 覆盖",
    },
    "service": {
        "patterns": [r"Service\.(java|kt|ts|js|py|go)$", r"/services?/", r"ServiceImpl\.", r"Facade\."],
        "default_with_deps": 1,
        "default_workers": ["security", "maintainability", "logic", "performance"],
        "explain": "Service 是核心业务, 跳过 adversary 节省成本",
    },
    "dao_repo": {
        "patterns": [r"(Dao|Repository|Mapper)\.(java|kt|py)$", r"/(dao|repository|mapper)s?/"],
        "default_with_deps": 0,
        "default_workers": ["security", "logic", "performance"],
        "explain": "DAO 主要看 SQL 安全和性能",
    },
    "dto_vo_entity": {
        "patterns": [r"(Dto|Vo|Entity|Model|Schema)\.(java|kt|ts|py)$", r"/(dto|vo|entity|models?)/"],
        "default_with_deps": 0,
        "default_workers": ["maintainability"],
        "explain": "数据对象主要看命名和字段设计",
    },
    "util_helper": {
        "patterns": [r"(Util|Utils|Helper|Common)\.(java|kt|ts|js|py)$", r"/utils?/", r"/helpers?/"],
        "default_with_deps": 0,
        "default_workers": ["maintainability", "logic"],
        "explain": "工具类聚焦可维护性和正确性",
    },
    "test": {
        "patterns": [r"Test\.(java|kt|ts|js|py)$", r"_test\.(go|py)$", r"\.test\.", r"\.spec\.", r"/tests?/", r"/__tests__/"],
        "default_with_deps": 0,
        "default_workers": ["maintainability", "adversary"],
        "explain": "测试代码看覆盖完整性",
    },
    "config": {
        "patterns": [r"Config\.(java|kt|ts|py)$", r"/config(s)?/", r"\.properties$", r"\.yml$", r"\.yaml$"],
        "default_with_deps": 0,
        "default_workers": ["security", "maintainability"],
        "explain": "配置文件聚焦敏感信息泄漏",
    },
    "generic": {
        "patterns": [],
        "default_with_deps": 1,
        "default_workers": ["security", "maintainability", "logic", "performance", "adversary"],
        "explain": "未识别类型, 用全 worker 覆盖",
    },
}


# 敏感路径关键字 → 自动 internal
SENSITIVE_PATH_KEYWORDS = [
    "internal", "private", "secret", "credentials", "password", "auth",
    "/admin/", "/security/", "config/prod", ".env",
]


# Critical 业务关键字 → 启用 L5
CRITICAL_BIZ_KEYWORDS = [
    "auth", "login", "oauth", "sso", "token", "jwt",
    "payment", "order", "refund", "transaction", "settle",
    "migration", "schema", "alter", "drop", "truncate",
    "crypto", "encrypt", "decrypt", "password", "hash",
]


# ─────────────────────────────────────────────────────────────
# 项目类型识别
# ─────────────────────────────────────────────────────────────
def detect_project_type(start: Path) -> tuple[str, Optional[Path]]:
    """向上找项目根 + 类型"""
    current = start.resolve().parent if start.is_file() else start.resolve()
    while current != current.parent:
        if (current / "pom.xml").exists():
            return "maven-java", current
        if (current / "build.gradle").exists() or (current / "build.gradle.kts").exists():
            return "gradle", current
        if (current / "package.json").exists():
            return "node", current
        if (current / "pyproject.toml").exists() or (current / "setup.py").exists():
            return "python", current
        if (current / "Cargo.toml").exists():
            return "rust", current
        if (current / "go.mod").exists():
            return "go", current
        if (current / ".git").exists():
            return "git-generic", current
        current = current.parent
    return "unknown", None


# ─────────────────────────────────────────────────────────────
# 文件分类
# ─────────────────────────────────────────────────────────────
def classify_file(path_str: str) -> tuple[str, dict]:
    """根据路径返回 (category, category_info)"""
    p_lower = path_str.lower()
    for cat, info in FILE_CATEGORIES.items():
        for pattern in info["patterns"]:
            if re.search(pattern, path_str, re.IGNORECASE):
                return cat, info
    return "generic", FILE_CATEGORIES["generic"]


# ─────────────────────────────────────────────────────────────
# 隐私级别检测
# ─────────────────────────────────────────────────────────────
def detect_privacy(path_str: str) -> str:
    p_lower = path_str.lower()
    for kw in SENSITIVE_PATH_KEYWORDS:
        if kw in p_lower:
            return "internal"
    return "public"


# ─────────────────────────────────────────────────────────────
# 风险等级检测
# ─────────────────────────────────────────────────────────────
def detect_risk_level(path_str: str, content: str = "") -> str:
    p_lower = path_str.lower()
    c_lower = content.lower() if content else ""
    for kw in CRITICAL_BIZ_KEYWORDS:
        if kw in p_lower or (c_lower and kw in c_lower):
            return "critical"
    return "normal"


# ─────────────────────────────────────────────────────────────
# 成本估算
# ─────────────────────────────────────────────────────────────
def estimate_cost(file_size_lines: int, num_workers: int, with_deps: int, include_l5: bool) -> float:
    """估算成本 (USD)"""
    base = 0.05  # 基础开销
    if file_size_lines < 100:
        per_worker = 0.04
    elif file_size_lines < 500:
        per_worker = 0.08
    elif file_size_lines < 2000:
        per_worker = 0.15
    else:
        per_worker = 0.25

    # 依赖追踪会增加 prompt 长度
    dep_multiplier = 1.0 + (with_deps * 0.4)

    worker_cost = num_workers * per_worker * dep_multiplier
    l5_cost = 0.15 if include_l5 else 0.0

    return round(base + worker_cost + l5_cost, 2)


# ─────────────────────────────────────────────────────────────
# 成本控制策略
# ─────────────────────────────────────────────────────────────
def compute_max_cost(file_size_lines: int) -> float:
    if file_size_lines < 500:
        return 0.30
    if file_size_lines < 2000:
        return 0.60
    if file_size_lines < 5000:
        return 1.00
    return 2.00


# ─────────────────────────────────────────────────────────────
# 用户偏好加载
# ─────────────────────────────────────────────────────────────
def load_user_preferences() -> dict:
    pref_file = Path.home() / ".bee-review" / "user-preferences.json"
    if not pref_file.exists():
        return {}
    try:
        return json.loads(pref_file.read_text(encoding="utf-8"))
    except Exception:
        return {}


def apply_user_preferences(defaults: dict, category: str, target_path: str) -> tuple[dict, list]:
    """应用用户偏好, 返回 (updated_defaults, applied_notes)"""
    prefs = load_user_preferences()
    applied = []
    if not prefs:
        return defaults, applied

    by_type = prefs.get("patterns", {}).get("by_file_type", {}).get(category, {})
    if by_type:
        if "preferred_workers" in by_type:
            defaults["workers"] = by_type["preferred_workers"]
            applied.append(f"workers ← 用户偏好 ({category})")
        if "preferred_with_deps" in by_type:
            defaults["with_deps"] = by_type["preferred_with_deps"]
            applied.append(f"with_deps={by_type['preferred_with_deps']} ← 用户偏好")
        if "skip_l5_rate" in by_type and by_type["skip_l5_rate"] > 0.5:
            defaults["skip_l5"] = True
            applied.append(f"skip_l5=true ← 用户偏好 ({category}: {by_type['skip_l5_rate']*100:.0f}%)")

    # 目录级偏好
    by_dir = prefs.get("patterns", {}).get("by_directory", {})
    for dir_pattern, dir_prefs in by_dir.items():
        if dir_pattern in target_path:
            for k, v in dir_prefs.items():
                if k.startswith("always_"):
                    real_key = k.replace("always_", "")
                    defaults[real_key] = v
                    applied.append(f"{real_key}={v} ← 目录偏好 ({dir_pattern})")

    return defaults, applied


# ─────────────────────────────────────────────────────────────
# 主入口
# ─────────────────────────────────────────────────────────────
def compute_defaults(target: str, mode: str = "auto") -> dict:
    """计算所有参数默认值, 返回带 explain 的 dict"""
    p = Path(target) if target else None
    file_size_lines = 0
    content = ""

    # 读取文件信息
    if p and p.exists() and p.is_file():
        try:
            content = p.read_text(encoding="utf-8", errors="replace")
            file_size_lines = content.count("\n") + 1
        except Exception:
            pass

    # 分类
    category, cat_info = classify_file(target or "")

    # 自动判 mode
    if mode == "auto":
        if not target:
            mode = "diff"
        elif p and p.is_dir():
            mode = "dir"
        elif "." in (target.split("/")[-1] or "") and not target.endswith((".java", ".kt", ".py", ".ts", ".js", ".go")):
            # 含 . 但不是文件后缀 → 可能是 Class.method
            mode = "method"
        else:
            mode = "file"

    # 默认计算
    with_deps = cat_info["default_with_deps"]
    workers = list(cat_info["default_workers"])

    # 目录模式 / diff 模式: with_deps=0
    if mode in ("dir", "diff", "pr"):
        with_deps = 0

    privacy = detect_privacy(target or "")
    risk_level = detect_risk_level(target or "", content)
    skip_l5 = risk_level == "normal"

    max_cost = compute_max_cost(file_size_lines)
    estimated_cost = estimate_cost(file_size_lines, len(workers), with_deps, not skip_l5)

    # 项目类型
    project_type, project_root = (detect_project_type(p) if p else ("unknown", None))

    # 形式化 defaults dict
    defaults = {
        "mode": mode,
        "target": target,
        "file_category": category,
        "project_type": project_type,
        "project_root": str(project_root) if project_root else None,
        "with_deps": with_deps,
        "max_deps_files": 15 if len(workers) >= 3 else 20,
        "workers": workers,
        "privacy": privacy,
        "risk_level": risk_level,
        "skip_l5": skip_l5,
        "max_cost_usd": max_cost,
        "estimated_cost_usd": estimated_cost,
        "format": "code" if mode in ("file", "method", "dir") else "diff",
        "file_size_lines": file_size_lines,
        "_explain": {
            "file_category": cat_info["explain"],
            "with_deps": f"{category} 类型默认 deps={with_deps}",
            "workers": f"{category} 默认 worker: {','.join(workers)}",
            "privacy": "敏感关键字检测" if privacy == "internal" else "默认 public",
            "risk_level": "命中 critical 关键字" if risk_level == "critical" else "无 critical 关键字",
            "skip_l5": "normal 风险跳过 L5" if skip_l5 else "critical 风险含 L5",
        },
    }

    # 应用用户偏好
    defaults, applied_prefs = apply_user_preferences(defaults, category, target or "")
    if applied_prefs:
        defaults["_applied_preferences"] = applied_prefs

    return defaults


def explain_rules() -> str:
    """打印所有默认规则的可读说明"""
    lines = ["# BeeReview 智能默认规则\n"]
    lines.append("## 文件类型识别\n")
    for cat, info in FILE_CATEGORIES.items():
        if cat == "generic":
            continue
        lines.append(f"### {cat}")
        lines.append(f"- 识别模式: {', '.join(info['patterns'][:3])}")
        lines.append(f"- 默认 with_deps: {info['default_with_deps']}")
        lines.append(f"- 默认 worker: {', '.join(info['default_workers'])}")
        lines.append(f"- 理由: {info['explain']}")
        lines.append("")
    lines.append("## 隐私检测\n")
    lines.append(f"路径含 {', '.join(SENSITIVE_PATH_KEYWORDS[:5])} 等关键字 → 自动 internal\n")
    lines.append("## 风险评级\n")
    lines.append(f"路径或内容含 {', '.join(CRITICAL_BIZ_KEYWORDS[:5])} 等 → critical (启用 L5)\n")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", help="文件/方法/目录路径")
    parser.add_argument("--mode", choices=["auto", "file", "method", "dir", "diff", "pr"], default="auto")
    parser.add_argument("--explain", action="store_true", help="仅打印规则说明")
    args = parser.parse_args()

    if args.explain and not args.target:
        print(explain_rules())
        return

    if not args.target:
        parser.error("必须指定 --target")

    defaults = compute_defaults(args.target, args.mode)
    print(json.dumps(defaults, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
