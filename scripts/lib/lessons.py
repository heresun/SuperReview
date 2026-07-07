#!/usr/bin/env python3
"""
lessons.py - SuperReview 领域经验库 (R3-6 / R3-7)

复利学习闭环: arbiter 裁决 → 蒸馏"确认为真"的 finding 成经验 → 复现加权 / 误报反向衰减
→ 下次 review 高权重经验注入 L1「重点关注清单」(仅提示, 不抑制新发现)。

存储 (Q4-C): ~/.sr/<project_key>/domain_lessons/<role>.json (不进被审项目仓库)
项目归属 (Q4-E): 按 finding 的 file 最近 git 根 fan-out。
相似判定 (Q3-G): 精确签名 = cwe + category + 归一化关键词。
价值闸门 (Q3-F): 只记 arbiter_decision==confirmed; needs_human 不入库。

用法:
  lessons.py distill --run-dir <run> [--base-dir <root>] [--config <config.json>]
  lessons.py inject  --base-dir <project_root> --role <role> [--config <config.json>]
"""
from __future__ import annotations
import json
import sys
import re
import hashlib
from pathlib import Path
from datetime import datetime, timezone

SR_HOME = Path.home() / ".sr"
_LEGACY_HOME = Path.home() / ".bee-review"
if _LEGACY_HOME.is_dir() and not SR_HOME.exists():  # 改名迁移兜底 (bee-review → SuperReview)
    try:
        _LEGACY_HOME.rename(SR_HOME)
    except OSError:
        pass
_STOPWORDS = {
    "the", "a", "an", "of", "to", "in", "on", "is", "are", "and", "or", "for", "with",
    "可能", "导致", "存在", "问题", "一个", "进行", "使用", "没有", "如果", "时候", "这个",
}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _days_since(iso_str: str | None) -> float | None:
    """距 iso_str (last_seen) 至今的天数; 解析失败返回 None。"""
    if not iso_str:
        return None
    try:
        dt = datetime.strptime(iso_str, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - dt).total_seconds() / 86400.0
    except Exception:
        return None


def _effective_weight(rec: dict, halflife_days: float) -> float:
    """时间衰减后的有效权重 (R3-7): weight * 0.5^(days/halflife)。halflife<=0 关闭衰减。"""
    w = rec.get("weight", 0) or 0
    if not halflife_days or halflife_days <= 0:
        return float(w)
    days = _days_since(rec.get("last_seen"))
    if days is None or days <= 0:
        return float(w)
    return float(w) * (0.5 ** (days / halflife_days))


# ---------------- 签名 (Q3-G 精确签名) ----------------

def normalize_keywords(title: str, top: int = 6) -> list[str]:
    if not title:
        return []
    toks = re.findall(r"[A-Za-z0-9_]+|[一-鿿]+", title.lower())
    out = []
    for t in toks:
        if len(t) <= 1 or t in _STOPWORDS:
            continue
        if t not in out:
            out.append(t)
    out.sort()
    return out[:top]


def signature(finding: dict) -> str:
    cwe = (finding.get("cwe") or "-")
    cat = (finding.get("category") or "-")
    kws = ",".join(normalize_keywords(finding.get("title", "")))
    return f"{cwe}|{cat}|{kws}"


def finding_role(finding: dict) -> str:
    if finding.get("_role"):
        return finding["_role"]
    if finding.get("role"):
        return finding["role"]
    roles = (finding.get("_meta") or {}).get("roles")
    if roles:
        return roles[0]
    return "unknown"


# ---------------- 项目归属 (Q4-E) ----------------

def git_root(path: Path) -> Path | None:
    p = path if path.is_dir() else path.parent
    for cur in [p, *p.parents]:
        if (cur / ".git").exists():
            return cur
    return None


def project_key(some_path: Path, fallback_root: Path | None) -> str:
    root = git_root(some_path) or fallback_root or some_path
    root = root.resolve()
    h = hashlib.sha1(str(root).encode("utf-8")).hexdigest()[:8]
    return f"{root.name}-{h}"


def lessons_file(pkey: str, role: str) -> Path:
    return SR_HOME / pkey / "domain_lessons" / f"{role}.json"


def load_lessons(path: Path) -> dict:
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"_processed_runs": [], "lessons": {}}


def save_lessons(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------------- 蒸馏 (R3-7) ----------------

def _iter_final_findings(final: dict):
    for bucket in ("must_fix", "should_fix", "consider"):
        for f in final.get(bucket, []) or []:
            yield f


def distill(run_dir: Path, base_dir: Path | None, config: dict) -> dict:
    lcfg = config.get("lessons", {}) if config else {}
    inc = lcfg.get("weight_increment", 1.0)
    dec = lcfg.get("decay_decrement", 1.0)
    floor = lcfg.get("retire_floor", 0.0)
    age_retire_days = lcfg.get("age_retire_days", 90)

    final_f = run_dir / "report" / "final.json"
    if not final_f.exists():
        print(f"[WARN] 无 {final_f}, 跳过蒸馏", file=sys.stderr)
        return {"distilled": 0, "decayed": 0, "skipped_runs": 0}
    final = json.loads(final_f.read_text(encoding="utf-8"))
    run_id = final.get("run_id") or run_dir.name

    # 按 (pkey, role) 缓存已加载的经验库, 末尾统一写盘
    cache: dict[tuple[str, str], dict] = {}
    touched: set[tuple[str, str]] = set()
    stats = {"distilled": 0, "decayed": 0, "skipped_runs": 0, "aged_retired": 0}
    # 本次变化集 (供 render_html 渲染 "经验库本次变化")
    diff: dict[str, list] = {"new": [], "reinforced": [], "decayed": [], "retired": []}

    def get_ledger(pkey: str, role: str) -> dict:
        key = (pkey, role)
        if key not in cache:
            led = load_lessons(lessons_file(pkey, role))
            # 时间衰减扫描 (R3-7): 超 age_retire_days 未复现的 active 经验自动 retired
            if age_retire_days and age_retire_days > 0:
                for sig, rec in led.get("lessons", {}).items():
                    if rec.get("status") != "active":
                        continue
                    days = _days_since(rec.get("last_seen"))
                    if days is not None and days > age_retire_days:
                        rec["status"] = "retired"
                        rec["retired_reason"] = f"aged_out ({int(days)}d > {age_retire_days}d 未复现)"
                        stats["aged_retired"] += 1
                        diff["retired"].append({"signature": sig, "title": rec.get("title"),
                                                "role": role, "project": pkey,
                                                "weight_before": rec.get("weight"),
                                                "weight_after": rec.get("weight"),
                                                "cwe": rec.get("cwe"),
                                                "status_after": "retired", "reason": "aged_out"})
                        touched.add(key)
            cache[key] = led
        return cache[key]

    for f in _iter_final_findings(final):
        decision = f.get("arbiter_decision")
        if decision not in ("confirmed", "false_positive"):
            continue  # Q3-F: needs_human 不入库
        role = finding_role(f)
        fpath = f.get("file") or ""
        anchor = (base_dir / fpath) if (base_dir and fpath and not Path(fpath).is_absolute()) else Path(fpath or (base_dir or Path.cwd()))
        pkey = project_key(anchor, base_dir)
        ledger = get_ledger(pkey, role)

        # 幂等: 该 run 已蒸馏过则跳过该 (pkey,role)
        if run_id in ledger.get("_processed_runs", []):
            stats["skipped_runs"] += 1
            continue

        sig = signature(f)
        lessons = ledger.setdefault("lessons", {})
        rec = lessons.get(sig)
        if decision == "confirmed":
            if rec is None:
                lessons[sig] = {
                    "signature": sig,
                    "title": f.get("title"),
                    "description": f.get("description"),
                    "example": f.get("evidence"),
                    "cwe": f.get("cwe"),
                    "severity": f.get("severity"),
                    "weight": inc,
                    "hits": 1,
                    "first_seen": _now(),
                    "last_seen": _now(),
                    "status": "active",
                }
                diff["new"].append({"signature": sig, "title": f.get("title"), "role": role,
                                    "project": pkey, "weight": inc, "hits": 1,
                                    "cwe": f.get("cwe"), "severity": f.get("severity")})
            else:
                w_before = rec.get("weight", 0)
                rec["hits"] = rec.get("hits", 0) + 1
                rec["weight"] = round(w_before + inc, 2)
                rec["last_seen"] = _now()
                rec["status"] = "active"  # 复现可复活
                diff["reinforced"].append({"signature": sig, "title": rec.get("title"), "role": role,
                                            "project": pkey, "weight_before": w_before,
                                            "weight_after": rec["weight"], "hits": rec["hits"],
                                            "cwe": rec.get("cwe")})
            stats["distilled"] += 1
            touched.add((pkey, role))
        elif decision == "false_positive":
            if rec is not None:
                w_before = rec.get("weight", 0)
                rec["weight"] = round(w_before - dec, 2)
                rec["last_seen"] = _now()
                became_retired = rec["weight"] <= floor
                if became_retired:
                    rec["status"] = "retired"  # 反向衰减到底
                entry = {"signature": sig, "title": rec.get("title"), "role": role,
                         "project": pkey, "weight_before": w_before,
                         "weight_after": rec["weight"], "cwe": rec.get("cwe"),
                         "status_after": rec.get("status", "active")}
                diff["decayed"].append(entry)
                if became_retired:
                    diff["retired"].append(entry)
                stats["decayed"] += 1
                touched.add((pkey, role))

    # 标记 run 已处理 + 写盘
    for (pkey, role) in touched:
        ledger = cache[(pkey, role)]
        runs = ledger.setdefault("_processed_runs", [])
        if run_id not in runs:
            runs.append(run_id)
        save_lessons(lessons_file(pkey, role), ledger)

    # 写本次变化集供 render_html 使用 (失败不阻塞)
    try:
        diff_dir = run_dir / "report"
        diff_dir.mkdir(parents=True, exist_ok=True)
        (diff_dir / "lessons_diff.json").write_text(
            json.dumps({"run_id": run_id, "generated_at": _now(),
                        "stats": stats, **diff},
                       ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception as e:
        print(f"[WARN] 写 lessons_diff.json 失败 (不阻塞): {e}", file=sys.stderr)

    print(f"🧠 经验蒸馏: 确认 {stats['distilled']} / 衰减 {stats['decayed']} / "
          f"超时淘汰 {stats.get('aged_retired', 0)} (写入 {len(touched)} 个 项目×角色 经验库)")
    return stats


# ---------------- 注入 (R3-7 ④) ----------------

def inject(base_dir: Path, role: str, config: dict) -> str:
    lcfg = config.get("lessons", {}) if config else {}
    top_n = lcfg.get("inject_top_n", 8)
    min_w = lcfg.get("min_weight_to_inject", 2.0)
    halflife = lcfg.get("age_halflife_days", 30)
    retire_days = lcfg.get("age_retire_days", 90)
    pkey = project_key(base_dir, base_dir)
    ledger = load_lessons(lessons_file(pkey, role))
    # 时间衰减 (R3-7): 用有效权重过滤+排序; 超 age_retire_days 未复现的视为已淘汰不注入
    candidates: list[tuple[float, dict]] = []
    for r in ledger.get("lessons", {}).values():
        if r.get("status") != "active":
            continue
        days = _days_since(r.get("last_seen"))
        if retire_days and retire_days > 0 and days is not None and days > retire_days:
            continue
        eff = _effective_weight(r, halflife)
        if eff >= min_w:
            candidates.append((eff, r))
    candidates.sort(key=lambda x: x[0], reverse=True)
    candidates = candidates[:top_n]
    if not candidates:
        return ""
    lines = [f"## 历史高频问题 · 重点关注清单 ({role})", "",
             "> 以下是本项目历次 review 中**已确认为真**的高频问题(按时间衰减后的有效权重排序)。",
             "> ⚠ 仅作**提示**: 请优先排查这些模式, 但**绝不能只盯这些、不得因此漏掉任何新问题**。", ""]
    for eff, r in candidates:
        tag = f" [{r['cwe']}]" if r.get("cwe") else ""
        raw_w = r.get("weight")
        eff_note = f"权重 {raw_w}" if abs(eff - (raw_w or 0)) < 0.05 else f"权重 {raw_w}→有效 {eff:.2f}"
        lines.append(f"- ({eff_note}, 命中 {r.get('hits')}次){tag} {r.get('title')}")
    return "\n".join(lines).strip() + "\n"


# ---------------- CLI ----------------

def _parse(args):
    opts = {}
    rest = []
    i = 0
    while i < len(args):
        if args[i].startswith("--") and i + 1 < len(args):
            opts[args[i][2:]] = args[i + 1]
            i += 2
        else:
            rest.append(args[i])
            i += 1
    return opts, rest


def _load_config(cli_config):
    for c in ([Path(cli_config).expanduser()] if cli_config else []) + [
        Path.home() / ".sr" / "config.json",
        Path(__file__).resolve().parent.parent / "config.json.template",
    ]:
        try:
            if c.exists():
                return json.loads(c.read_text(encoding="utf-8"))
        except Exception:
            continue
    return {}


def main():
    if len(sys.argv) < 2:
        print("Usage: lessons.py {distill|inject} ...", file=sys.stderr)
        sys.exit(1)
    cmd = sys.argv[1]
    opts, _ = _parse(sys.argv[2:])
    config = _load_config(opts.get("config"))

    if cmd == "distill":
        run_dir = Path(opts["run-dir"]).expanduser().resolve()
        base = opts.get("base-dir")
        if not base:
            meta_f = run_dir / "context" / "meta.json"
            if meta_f.exists():
                try:
                    base = json.loads(meta_f.read_text(encoding="utf-8")).get("project_root")
                except Exception:
                    base = None
        base_dir = Path(base).expanduser().resolve() if base else None
        distill(run_dir, base_dir, config)
    elif cmd == "inject":
        base_dir = Path(opts["base-dir"]).expanduser().resolve()
        role = opts["role"]
        sys.stdout.write(inject(base_dir, role, config))
    else:
        print(f"未知子命令: {cmd}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
