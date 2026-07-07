#!/usr/bin/env python3
"""
preference_store.py - SuperReview 用户偏好学习存储

记录用户每次 review 实际使用的参数, 逐步学习用户习惯。
持久化在 ~/.sr/user-preferences.json

用法:
  preference_store.py learn --target X --params '{...}' [--verdict V]
  preference_store.py show
  preference_store.py reset
  preference_store.py applicable --target X --category controller
"""
from __future__ import annotations
import argparse
import json
import sys
import re
from pathlib import Path
from datetime import datetime, timezone
from typing import Optional


_SR_HOME = Path.home() / ".sr"
_LEGACY_HOME = Path.home() / ".bee-review"
if _LEGACY_HOME.is_dir() and not _SR_HOME.exists():  # 改名迁移兜底 (bee-review → SuperReview)
    try:
        _LEGACY_HOME.rename(_SR_HOME)
    except OSError:
        pass

PREF_FILE = Path.home() / ".sr" / "user-preferences.json"
MAX_RECENT = 50


def load_preferences() -> dict:
    if not PREF_FILE.exists():
        return _empty_prefs()
    try:
        return json.loads(PREF_FILE.read_text(encoding="utf-8"))
    except Exception:
        return _empty_prefs()


def _empty_prefs() -> dict:
    return {
        "version": "1.0",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "stats": {"total_reviews": 0},
        "patterns": {
            "by_file_type": {},
            "by_directory": {},
            "global": {
                "skip_l5_count": 0,
                "include_l5_count": 0,
                "preferred_max_cost_sum": 0.0,
                "preferred_max_cost_count": 0,
            },
        },
        "recent_reviews": [],
    }


def save_preferences(prefs: dict) -> None:
    PREF_FILE.parent.mkdir(parents=True, exist_ok=True)
    PREF_FILE.write_text(json.dumps(prefs, ensure_ascii=False, indent=2), encoding="utf-8")


def classify_file_simple(path: str) -> str:
    """简化版分类 (避免依赖 smart_defaults)"""
    p_lower = path.lower()
    if "controller" in p_lower or "/api/" in p_lower:
        return "controller"
    if "service" in p_lower:
        return "service"
    if "dao" in p_lower or "repository" in p_lower or "mapper" in p_lower:
        return "dao_repo"
    if "test" in p_lower or "spec" in p_lower:
        return "test"
    if "dto" in p_lower or "vo" in p_lower or "entity" in p_lower:
        return "dto_vo_entity"
    if "util" in p_lower or "helper" in p_lower:
        return "util_helper"
    if "config" in p_lower:
        return "config"
    return "generic"


def extract_dir_pattern(path: str) -> Optional[str]:
    """从路径提取目录模式"""
    # 取倒数第二级目录作为模式 (例如 .../payment/PaymentService.java → "payment/")
    parts = path.replace("\\", "/").split("/")
    if len(parts) >= 2:
        dir_name = parts[-2]
        # 忽略过于通用的目录
        if dir_name in {"main", "java", "src", "test", "controller", "service", "dao"}:
            if len(parts) >= 3:
                return parts[-3] + "/"
        return dir_name + "/"
    return None


def learn(target: str, params: dict, verdict: Optional[str] = None) -> dict:
    """记录一次 review 后更新偏好"""
    prefs = load_preferences()
    prefs["stats"]["total_reviews"] = prefs["stats"].get("total_reviews", 0) + 1

    category = classify_file_simple(target)
    dir_pattern = extract_dir_pattern(target)

    # 1. 文件类型偏好
    by_type = prefs["patterns"]["by_file_type"].setdefault(category, {
        "review_count": 0,
        "worker_usage": {},      # {worker_name: count}
        "with_deps_usage": {},   # {depth: count}
        "skip_l5_count": 0,
        "include_l5_count": 0,
    })
    by_type["review_count"] += 1

    # 记录 workers
    for w in params.get("workers", []):
        by_type["worker_usage"][w] = by_type["worker_usage"].get(w, 0) + 1

    # 记录 with_deps
    depth = str(params.get("with_deps", 0))
    by_type["with_deps_usage"][depth] = by_type["with_deps_usage"].get(depth, 0) + 1

    # 记录 L5
    if params.get("skip_l5"):
        by_type["skip_l5_count"] += 1
    else:
        by_type["include_l5_count"] += 1

    # 计算偏好值 (高频项)
    total = by_type["review_count"]
    if total >= 3:
        # 至少 3 次才生成偏好
        # workers: 出现频次 > 50% 的算偏好
        preferred_workers = [w for w, c in by_type["worker_usage"].items() if c / total > 0.5]
        if preferred_workers:
            by_type["preferred_workers"] = preferred_workers

        # with_deps: 用众数
        most_common_depth = max(by_type["with_deps_usage"].items(), key=lambda x: x[1])
        by_type["preferred_with_deps"] = int(most_common_depth[0])

        # skip_l5 rate
        by_type["skip_l5_rate"] = round(by_type["skip_l5_count"] / total, 2)

    # 2. 目录偏好
    if dir_pattern:
        by_dir = prefs["patterns"]["by_directory"].setdefault(dir_pattern, {
            "review_count": 0,
            "always_skip_l5": None,
            "always_with_deps": None,
        })
        by_dir["review_count"] += 1
        # 简单逻辑: 连续 3 次都 skip → always_skip
        if by_dir.get("_last_skips") is None:
            by_dir["_last_skips"] = []
        by_dir["_last_skips"].append(bool(params.get("skip_l5")))
        by_dir["_last_skips"] = by_dir["_last_skips"][-3:]
        if len(by_dir["_last_skips"]) == 3 and all(by_dir["_last_skips"]):
            by_dir["always_skip_l5"] = True

    # 3. 全局偏好
    gl = prefs["patterns"]["global"]
    if params.get("skip_l5"):
        gl["skip_l5_count"] += 1
    else:
        gl["include_l5_count"] += 1
    if params.get("max_cost_usd"):
        gl["preferred_max_cost_sum"] += float(params["max_cost_usd"])
        gl["preferred_max_cost_count"] += 1

    # 4. 最近 review 记录
    prefs["recent_reviews"].insert(0, {
        "date": datetime.now(timezone.utc).isoformat(),
        "target": target,
        "category": category,
        "params": {k: v for k, v in params.items() if not k.startswith("_")},
        "verdict": verdict,
    })
    prefs["recent_reviews"] = prefs["recent_reviews"][:MAX_RECENT]

    save_preferences(prefs)
    return prefs


def get_applicable(target: str, category: str = None) -> dict:
    """获取适用于该目标的偏好建议"""
    prefs = load_preferences()
    if prefs["stats"]["total_reviews"] < 3:
        return {}  # 数据不够, 不建议

    suggestions = {}
    cat = category or classify_file_simple(target)
    by_type = prefs["patterns"]["by_file_type"].get(cat, {})

    if by_type.get("preferred_workers"):
        suggestions["workers"] = by_type["preferred_workers"]
    if by_type.get("preferred_with_deps") is not None:
        suggestions["with_deps"] = by_type["preferred_with_deps"]
    if by_type.get("skip_l5_rate") is not None and by_type["skip_l5_rate"] > 0.6:
        suggestions["skip_l5"] = True

    # 目录偏好
    dir_pattern = extract_dir_pattern(target)
    if dir_pattern:
        by_dir = prefs["patterns"]["by_directory"].get(dir_pattern, {})
        if by_dir.get("always_skip_l5"):
            suggestions["skip_l5"] = True

    return suggestions


def show_preferences() -> None:
    prefs = load_preferences()
    print(f"📊 SuperReview 用户偏好 (总计 {prefs['stats']['total_reviews']} 次 review)")
    print()
    print("=== 按文件类型 ===")
    for cat, data in prefs["patterns"]["by_file_type"].items():
        print(f"  {cat} ({data['review_count']} 次):")
        if "preferred_workers" in data:
            print(f"    偏好 worker: {', '.join(data['preferred_workers'])}")
        if "preferred_with_deps" in data:
            print(f"    偏好 with_deps: {data['preferred_with_deps']}")
        if "skip_l5_rate" in data:
            print(f"    skip_l5 比率: {data['skip_l5_rate']*100:.0f}%")
    print()
    print("=== 按目录 ===")
    for dp, data in prefs["patterns"]["by_directory"].items():
        if data.get("always_skip_l5"):
            print(f"  {dp}: always skip_l5")


def reset_preferences() -> None:
    if PREF_FILE.exists():
        backup = PREF_FILE.with_suffix(f".json.bak.{datetime.now().strftime('%Y%m%d_%H%M%S')}")
        PREF_FILE.rename(backup)
        print(f"✅ 已重置, 旧偏好备份到: {backup}")
    else:
        print("ℹ️  没有偏好数据可重置")


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_learn = sub.add_parser("learn")
    p_learn.add_argument("--target", required=True)
    p_learn.add_argument("--params", required=True, help="JSON 字符串")
    p_learn.add_argument("--verdict")

    sub.add_parser("show")
    sub.add_parser("reset")

    p_apply = sub.add_parser("applicable")
    p_apply.add_argument("--target", required=True)
    p_apply.add_argument("--category")

    args = parser.parse_args()

    if args.cmd == "learn":
        params = json.loads(args.params)
        prefs = learn(args.target, params, args.verdict)
        print(json.dumps({"ok": True, "total_reviews": prefs["stats"]["total_reviews"]}, ensure_ascii=False))
    elif args.cmd == "show":
        show_preferences()
    elif args.cmd == "reset":
        reset_preferences()
    elif args.cmd == "applicable":
        s = get_applicable(args.target, args.category)
        print(json.dumps(s, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
