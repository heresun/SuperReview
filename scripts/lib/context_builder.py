#!/usr/bin/env python3
"""
context_builder.py - BeeReview ContextBundle 构建器 (R3-1)

派发前生成 L0「项目指纹」, 供所有 worker 共享 (Q3-A: 默认全加载)。
输出:
  <run-dir>/context/bundle.json   机读 (L0/L1/L2 结构, 当前仅 L0; L1/L2 由后续阶段补)
  <run-dir>/context/bundle.l0.md  prompt 即用块 (≈500 token, orchestrator 直接拼进各 worker prompt 头)

零依赖纯 Python (regex 探测), 不引第三方库, 便于在任意用户机运行。
用法: context_builder.py <run-dir> [--base-dir <被审项目根>]
"""
from __future__ import annotations
import json
import sys
import re
from pathlib import Path
from datetime import datetime, timezone

MAX_SUMMARY_LINES = 40    # CLAUDE.md / AGENTS.md 摘要行数
MAX_README_LINES = 25     # README 首屏行数
MAX_SCAN_FILES = 60       # 配置文件扫描上限 (防大仓库爆扫)
MAX_FILE_BYTES = 200_000  # 单文件读取上限
L0_CHAR_BUDGET = 2200     # bundle.l0.md 字符预算 (≈500 token)
L2_CHAR_BUDGET = 40000    # bundle.l2.md 字符预算 (防小文件全文堆积)
DEFAULT_L2_THRESHOLD = 300  # L2 完整文件行数阈值 (Q3-D, config 可调)
DEFAULT_L1_MAX_FILES = 15   # 每角色 L1 领域文件清单上限

# ---- L1.5 业务契约 (Lv2: 读 docs/req·prd 结构化 FR 注入) ----
BIZ_CHAR_BUDGET = 6000          # bundle 业务契约块字符预算
DEFAULT_BIZ_DIRS = ["docs/req", "docs/prd", "docs/works/prd"]  # FR 需求文档默认扫描目录
DEFAULT_BIZ_ROLES = ["logic", "business-flow"]  # 默认注入业务契约的角色
DEFAULT_BIZ_MAX_FRS = 8         # 单次注入 FR 上限
# 业务规则/验收/约束/状态机 等关键章节标题关键词 (从 FR md 提取契约要点)
_BIZ_SECTION_KEYS = ("业务规则", "规则", "验收", "acceptance", "ac", "约束",
                     "constraint", "状态机", "state", "不变量", "invariant",
                     "前置", "后置", "边界", "限制")


def _read_text(p: Path, max_bytes: int = MAX_FILE_BYTES) -> str:
    try:
        if p.stat().st_size > max_bytes:
            with p.open("r", encoding="utf-8", errors="replace") as f:
                return f.read(max_bytes)
        return p.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return ""


def _head_lines(p: Path, n: int) -> str:
    txt = _read_text(p)
    if not txt:
        return ""
    return "\n".join(txt.splitlines()[:n]).strip()


def _bounded_glob(root: Path, pattern: str) -> list[Path]:
    out: list[Path] = []
    try:
        for p in root.rglob(pattern):
            # 跳过常见无关目录, 控制规模
            parts = set(p.parts)
            if parts & {"node_modules", ".git", "target", "build", "dist", ".idea", "venv", ".venv"}:
                continue
            out.append(p)
            if len(out) >= MAX_SCAN_FILES:
                break
    except Exception:
        pass
    return out


# ---------------- 技术栈 / 构建文件 ----------------

def detect_build_files(root: Path) -> tuple[list[str], list[str]]:
    """返回 (build_files, languages)。"""
    markers = {
        "pom.xml": ("Maven", "Java"),
        "build.gradle": ("Gradle", "Java/Kotlin"),
        "build.gradle.kts": ("Gradle(KTS)", "Kotlin"),
        "package.json": ("npm/Node", "JavaScript/TypeScript"),
        "go.mod": ("Go modules", "Go"),
        "pyproject.toml": ("Python", "Python"),
        "requirements.txt": ("pip", "Python"),
        "setup.py": ("setuptools", "Python"),
        "Cargo.toml": ("Cargo", "Rust"),
        "composer.json": ("Composer", "PHP"),
        "Gemfile": ("Bundler", "Ruby"),
    }
    build_files: list[str] = []
    languages: list[str] = []
    for fname, (tool, lang) in markers.items():
        if (root / fname).exists():
            build_files.append(fname)
            if lang not in languages:
                languages.append(lang)
    return build_files, languages


# ---------------- 框架 / 版本 ----------------

_VER_UNKNOWN = "(版本随父 POM, 未定位)"


def _maven_frameworks(pom_blob: str) -> dict:
    """按存在性 + 版本识别 (多模块/企业父 POM 场景下版本常不在本仓, 仅报存在性)。"""
    out: dict[str, str] = {}
    # Spring Boot (含 springboot / spring-boot / 父 artifactId 如 mic-springboot-parent)
    if re.search(r"spring[-_]?boot", pom_blob, re.I):
        ver = None
        for pat in (
            r"spring[._-]?boot[._-]?version>\s*([0-9][^<\s]*)",
            r"spring-boot[^<]*</artifactId>\s*<version>\s*([0-9][^<]+)</version>",
        ):
            m = re.search(pat, pom_blob, re.I)
            if m:
                ver = m.group(1).strip()
                break
        out["Spring Boot"] = ver or _VER_UNKNOWN
    # MyBatis
    if re.search(r"mybatis", pom_blob, re.I):
        m = re.search(r"mybatis[._-]?(?:spring[._-]?boot[._-]?starter[._-]?)?version>\s*([0-9][^<\s]*)", pom_blob, re.I)
        if not m:
            m = re.search(r"mybatis[^<]*</artifactId>\s*<version>\s*([0-9][^<]+)</version>", pom_blob, re.I)
        out["MyBatis"] = m.group(1).strip() if m else _VER_UNKNOWN
    # JDK
    for prop in ("maven.compiler.release", "maven.compiler.target", "maven.compiler.source", "java.version"):
        m = re.search(rf"<{re.escape(prop)}>\s*([^<]+?)\s*</{re.escape(prop)}>", pom_blob)
        if m:
            out["JDK"] = m.group(1).strip()
            break
    return out


def _node_frameworks(pkg_text: str) -> dict:
    out: dict[str, str] = {}
    try:
        pkg = json.loads(pkg_text)
    except Exception:
        return out
    deps = {}
    deps.update(pkg.get("dependencies", {}) or {})
    deps.update(pkg.get("devDependencies", {}) or {})
    known = ["next", "react", "vue", "@angular/core", "svelte", "express",
             "@nestjs/core", "koa", "fastify", "typescript"]
    label = {"@angular/core": "Angular", "@nestjs/core": "NestJS", "next": "Next.js"}
    for k in known:
        if k in deps:
            out[label.get(k, k.capitalize() if "/" not in k else k)] = str(deps[k])
    return out


def _go_version(gomod_text: str) -> dict:
    out: dict[str, str] = {}
    m = re.search(r"^go\s+([0-9.]+)", gomod_text, re.MULTILINE)
    if m:
        out["Go"] = m.group(1)
    m = re.search(r"^module\s+(\S+)", gomod_text, re.MULTILINE)
    if m:
        out["module"] = m.group(1)
    return out


def detect_frameworks(root: Path) -> dict:
    fw: dict[str, str] = {}
    # 扫 root + 有界子模块 pom, 合并文本后识别 (企业父 POM 多模块场景)
    pom_paths = _bounded_glob(root, "pom.xml")[:12]
    if (root / "pom.xml").exists():
        pom_paths = [root / "pom.xml"] + [p for p in pom_paths if p != root / "pom.xml"]
    pom_blob = "\n".join(_read_text(p) for p in dict.fromkeys(pom_paths))
    if pom_blob.strip():
        fw.update(_maven_frameworks(pom_blob))
    pkg = root / "package.json"
    if pkg.exists():
        fw.update(_node_frameworks(_read_text(pkg)))
    gomod = root / "go.mod"
    if gomod.exists():
        fw.update(_go_version(_read_text(gomod)))
    return fw


# ---------------- 数据库类型 ----------------

DB_SIGNATURES = [
    ("Oracle", [r"ojdbc", r"jdbc:oracle", r"oracle\.jdbc", r"mapper-oracle"]),
    ("MySQL", [r"mysql-connector", r"jdbc:mysql", r"com\.mysql", r"mapper-mysql"]),
    ("PostgreSQL", [r"postgresql", r"jdbc:postgresql"]),
    ("MariaDB", [r"mariadb", r"jdbc:mariadb"]),
    ("SQLite", [r"sqlite", r"jdbc:sqlite"]),
    ("MongoDB", [r"mongodb", r"spring-boot-starter-data-mongodb"]),
]


def detect_database(root: Path) -> list[str]:
    haystacks: list[str] = []
    for fname in ("pom.xml", "build.gradle", "build.gradle.kts", "package.json", "go.mod"):
        p = root / fname
        if p.exists():
            haystacks.append(_read_text(p).lower())
    # application 配置 + mapper 目录约定
    for pat in ("application*.yml", "application*.yaml", "application*.properties"):
        for p in _bounded_glob(root, pat):
            haystacks.append(_read_text(p).lower())
    # mapper-mysql / mapper-oracle 目录约定 (用户项目惯例)
    for p in _bounded_glob(root, "mapper-*"):
        if p.is_dir():
            haystacks.append(p.name.lower())
    blob = "\n".join(haystacks)
    found: list[str] = []
    for db, pats in DB_SIGNATURES:
        if any(re.search(pat, blob) for pat in pats):
            found.append(db)
    return found


# ---------------- 文档摘要 ----------------

def _first_existing(root: Path, names: list[str]) -> Path | None:
    # 大小写不敏感地找
    lower_map = {}
    try:
        for child in root.iterdir():
            lower_map[child.name.lower()] = child
    except Exception:
        return None
    for n in names:
        hit = lower_map.get(n.lower())
        if hit and hit.is_file():
            return hit
    return None


def build_l0(root: Path) -> dict:
    build_files, languages = detect_build_files(root)
    frameworks = detect_frameworks(root)
    database = detect_database(root)

    conv_file = _first_existing(root, ["CLAUDE.md", "AGENTS.md"])
    readme_file = _first_existing(root, ["README.md", "README.rst", "README.txt", "README"])

    return {
        "project_root": str(root),
        "languages": languages,
        "build_files": build_files,
        "frameworks": frameworks,
        "database": database,
        "conventions_summary": {
            "source": conv_file.name if conv_file else None,
            "text": _head_lines(conv_file, MAX_SUMMARY_LINES) if conv_file else "",
        },
        "readme_head": {
            "source": readme_file.name if readme_file else None,
            "text": _head_lines(readme_file, MAX_README_LINES) if readme_file else "",
        },
    }


def render_l0_md(l0: dict) -> str:
    lines: list[str] = ["# 项目背景指纹 (L0 · 所有 worker 共享)", ""]
    langs = ", ".join(l0["languages"]) or "未识别"
    lines.append(f"- 语言/技术栈: {langs}")
    if l0["build_files"]:
        lines.append(f"- 构建文件: {', '.join(l0['build_files'])}")
    if l0["frameworks"]:
        fw = "; ".join(f"{k} {v}" for k, v in l0["frameworks"].items())
        lines.append(f"- 框架/版本: {fw}")
    if l0["database"]:
        dbs = ", ".join(l0["database"])
        hint = " (⚠ 多数据库, 注意 SQL 方言区分)" if len(l0["database"]) > 1 else ""
        lines.append(f"- 数据库: {dbs}{hint}")
    conv = l0["conventions_summary"]
    if conv["text"]:
        lines += ["", f"## 项目约定摘要 ({conv['source']})", "```", conv["text"], "```"]
    rd = l0["readme_head"]
    if rd["text"]:
        lines += ["", f"## README 首屏 ({rd['source']})", "```", rd["text"], "```"]
    md = "\n".join(lines).strip()
    if len(md) > L0_CHAR_BUDGET:
        md = md[:L0_CHAR_BUDGET].rstrip() + "\n…(L0 已按预算截断)"
    return md + "\n"


# ---------------- L1 角色定制 (R3-4, Q3-B 选项 C: 静态 glob) ----------------

_SRC_EXTS = {".java", ".py", ".ts", ".tsx", ".js", ".jsx", ".go", ".kt",
             ".rs", ".xml", ".yml", ".yaml", ".sql", ".properties", ".php", ".rb"}


def load_config(cli_config: str | None) -> dict:
    """优先 --config, 再 ~/.bee-review/config.json, 最后插件模板兜底。"""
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


def _collect_source_files(root: Path, cap: int = 800) -> list[str]:
    out: list[str] = []
    try:
        for p in root.rglob("*"):
            if set(p.parts) & {"node_modules", ".git", "target", "build", "dist", ".idea", "venv", ".venv"}:
                continue
            if p.is_file() and p.suffix.lower() in _SRC_EXTS:
                try:
                    out.append(str(p.relative_to(root)))
                except Exception:
                    continue
                if len(out) >= cap:
                    break
    except Exception:
        pass
    return out


def build_l1(root: Path, config: dict, changed_files: list[str], max_files: int) -> dict:
    """每个角色按 extra_context_hints 静态 glob 出"领域重点文件清单"。
    优先 changed_files 内匹配, 再补项目内匹配; 路径相对 root, 有界。"""
    l1: dict[str, dict] = {}
    project_files = _collect_source_files(root)
    for role, w in config.get("workers", {}).items():
        hints = [h.lower() for h in (w.get("extra_context_hints") or [])]
        if not hints:
            continue
        matched: list[str] = []
        seen: set[str] = set()
        for cf in changed_files:  # ① changed_files 最相关
            if any(h in cf.lower() for h in hints) and cf not in seen:
                matched.append(cf)
                seen.add(cf)
        for rel in project_files:  # ② 项目内补充
            if len(matched) >= max_files:
                break
            if any(h in rel.lower() for h in hints) and rel not in seen:
                matched.append(rel)
                seen.add(rel)
        if matched:
            l1[role] = {"hints": hints, "files": matched[:max_files]}
    return l1


def render_l1_md(role: str, l1_role: dict) -> str:
    lines = [f"# L1 角色定制 · {role} 领域重点文件", "",
             f"(按关键词 {l1_role['hints']} 静态匹配命中; 审查时这些文件优先重点关注)", ""]
    for f in l1_role["files"]:
        lines.append(f"- {f}")
    return "\n".join(lines).strip() + "\n"


# ---------------- L1.5 业务契约 (Lv2: docs/req·prd FR 注入) ----------------

def _find_fr_files(base_dir: Path, dirs: list[str]) -> list[Path]:
    """在被审项目的需求目录下收集 FR/需求 markdown (有界)。"""
    files: list[Path] = []
    for d in dirs:
        root = base_dir / d
        if not root.exists() or not root.is_dir():
            continue
        try:
            for p in sorted(root.rglob("*.md")):
                if set(p.parts) & {".git", "node_modules"}:
                    continue
                if p.is_file():
                    files.append(p)
                if len(files) >= 100:
                    return files
        except Exception:
            continue
    return files


def _extract_fr(p: Path) -> dict | None:
    """从单个需求 md 提取 {file,title,rules_text,blob}: 标题 + 业务规则/验收/约束等关键章节。"""
    txt = _read_text(p)
    if not txt.strip():
        return None
    lines = txt.splitlines()
    title = p.stem
    for ln in lines:
        s = ln.strip()
        if s.startswith("#"):
            title = s.lstrip("#").strip() or title
            break
    picked: list[str] = []
    capture = False
    for ln in lines:
        s = ln.strip()
        if s.startswith("#"):
            head = s.lstrip("#").strip().lower()
            capture = any(k in head for k in _BIZ_SECTION_KEYS)
            if capture:
                picked.append(s)            # 保留命中的小节标题
            continue
        if capture and s:
            picked.append(ln.rstrip())
    return {"file": str(p), "title": title,
            "rules_text": "\n".join(picked).strip(), "blob": txt.lower()}


def _fr_relevance(fr: dict, changed_files: list[str], target_hint: str) -> list[str]:
    """相关性: FR 正文是否提到被审文件名/类名主干 (去扩展名, ≥3 字符)。"""
    blob = fr["blob"]
    hits: list[str] = []
    cands = list(changed_files or [])
    if target_hint:
        cands.append(target_hint)
    for cf in cands:
        stem = Path(str(cf).split("(")[0].strip()).stem.lower()
        if len(stem) >= 3 and stem in blob and cf not in hits:
            hits.append(cf)
    return hits


def build_business_spec(base_dir: Path, changed_files: list[str],
                        target_hint: str, biz_cfg: dict) -> dict:
    """扫描需求目录, 提取 FR 业务规则, 标注与被审代码的相关性 (相关优先)。"""
    dirs = biz_cfg.get("dirs", DEFAULT_BIZ_DIRS)
    max_frs = biz_cfg.get("max_frs", DEFAULT_BIZ_MAX_FRS)
    frs: list[dict] = []
    for p in _find_fr_files(base_dir, dirs):
        fr = _extract_fr(p)
        if not fr:
            continue
        fr["relevant"] = _fr_relevance(fr, changed_files, target_hint)
        try:
            fr["file"] = str(p.relative_to(base_dir))
        except Exception:
            pass
        frs.append(fr)
    frs.sort(key=lambda f: 0 if f["relevant"] else 1)  # 相关优先
    return {
        "dirs": dirs,
        "fr_count": len(frs),
        "relevant_count": sum(1 for f in frs if f["relevant"]),
        "frs": frs[:max_frs],
        "has_any": bool(frs),
    }


def render_business_md(biz: dict) -> str:
    """渲染 L1.5 业务契约块; 无 FR 时返回空串 (不注入)。"""
    if not biz.get("has_any"):
        return ""
    lines = [
        "# L1.5 业务契约 (来自需求文档 docs/req·prd)", "",
        f"扫描目录: {', '.join(biz['dirs'])}; 命中 {biz['fr_count']} 份需求, "
        f"其中 {biz['relevant_count']} 份与本次审查代码相关 (⭐标注)。", "",
        "> **审查用法**: 把下列业务规则当作**必须维持的业务不变量**, 逐条对照代码验证",
        "> (提取不变量 → 枚举正常/异常/并发/边界路径 → 找出能违反不变量的路径)。",
        "> 规则与代码冲突时**不要默认文档正确**——报一条 `代码与需求不一致` 的 finding 交人工判断。",
        "",
    ]
    for fr in biz["frs"]:
        tag = "⭐相关" if fr["relevant"] else "参考"
        lines.append(f"## [{tag}] {fr['title']}")
        lines.append(f"_来源: {fr['file']}_")
        if fr["relevant"]:
            lines.append(f"_关联被审代码: {', '.join(fr['relevant'])}_")
        if fr["rules_text"]:
            lines += ["", fr["rules_text"], ""]
        else:
            lines += ["", "_(未识别到结构化业务规则章节, 需要细节请查阅原文件)_", ""]
    md = "\n".join(lines).strip() + "\n"
    if len(md) > BIZ_CHAR_BUDGET:
        md = md[:BIZ_CHAR_BUDGET].rstrip() + "\n…(业务契约已按预算截断, 完整见 docs/req)\n"
    return md


# ---------------- L2 变更上下文自适应 (R3-5) ----------------

def build_l2(root: Path, changed_files: list[str], threshold: int) -> dict:
    """小文件(<threshold 行)给完整内容; 大文件标"见 diff"。"""
    files_info: list[dict] = []
    for cf in changed_files:
        p = root / cf
        if not p.exists() or not p.is_file():
            files_info.append({"file": cf, "mode": "missing", "lines": None})
            continue
        try:
            content = p.read_text(encoding="utf-8", errors="replace")
        except Exception:
            files_info.append({"file": cf, "mode": "unreadable", "lines": None})
            continue
        n = content.count("\n") + 1
        if n < threshold:
            files_info.append({"file": cf, "mode": "full", "lines": n, "content": content})
        else:
            files_info.append({"file": cf, "mode": "diff_only", "lines": n})
    return {"threshold": threshold, "files": files_info}


def render_l2_md(l2: dict, max_full_files: int = 25) -> str:
    lines = ["# L2 变更上下文 (自适应)", "",
             f"小于 {l2['threshold']} 行的变更文件给完整内容(带行号); 超过的仅看 diff.patch。", ""]
    full_used = 0
    for fi in l2["files"]:
        if fi["mode"] == "full":
            if full_used >= max_full_files:
                lines += [f"## {fi['file']} (完整内容超出 L2 上限, 见 diff)", ""]
                continue
            full_used += 1
            lines += [f"## {fi['file']} (完整, {fi['lines']} 行)", "```"]
            for idx, ln in enumerate(fi["content"].splitlines(), 1):
                lines.append(f"{idx:>5}  {ln}")
            lines += ["```", ""]
        elif fi["mode"] == "diff_only":
            lines += [f"## {fi['file']} (大文件 {fi['lines']} 行, 见 diff.patch + 上下文)", ""]
        else:
            lines += [f"## {fi['file']} ({fi['mode']})", ""]
    md = "\n".join(lines).strip() + "\n"
    if len(md) > L2_CHAR_BUDGET:
        md = md[:L2_CHAR_BUDGET].rstrip() + "\n…(L2 已按预算截断, 完整请看 diff.patch)\n"
    return md


def _read_meta(run_dir: Path) -> dict:
    meta_f = run_dir / "context" / "meta.json"
    if meta_f.exists():
        try:
            return json.loads(meta_f.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def resolve_base_dir(run_dir: Path, cli_base: str | None) -> Path:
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
        print("Usage: context_builder.py <run-dir> [--base-dir <被审项目根>] [--config <config.json>]", file=sys.stderr)
        sys.exit(1)

    run_dir = Path(positional[0]).expanduser().resolve()
    context_dir = run_dir / "context"
    context_dir.mkdir(parents=True, exist_ok=True)

    base_dir = resolve_base_dir(run_dir, cli_base)
    config = load_config(cli_config)
    meta = _read_meta(run_dir)
    changed_files = meta.get("changed_files", []) or []
    ctx_cfg = config.get("context", {}) if isinstance(config, dict) else {}
    threshold = ctx_cfg.get("l2_full_file_threshold", DEFAULT_L2_THRESHOLD)
    max_files = ctx_cfg.get("l1_max_files_per_role", DEFAULT_L1_MAX_FILES)

    l0 = build_l0(base_dir)
    l1 = build_l1(base_dir, config, changed_files, max_files)  # R3-4
    l2 = build_l2(base_dir, changed_files, threshold)          # R3-5

    # L1.5 业务契约 (Lv2): 扫 docs/req·prd FR, 蒸馏成"业务不变量"上下文
    biz_cfg = ctx_cfg.get("business_spec", {}) if isinstance(ctx_cfg, dict) else {}
    biz_enabled = biz_cfg.get("enabled", True)
    review_target = meta.get("review_target") or ""
    if biz_enabled:
        biz = build_business_spec(base_dir, changed_files, review_target, biz_cfg)
        business_md = render_business_md(biz)
    else:
        biz = {"dirs": [], "fr_count": 0, "relevant_count": 0, "frs": [], "has_any": False}
        business_md = ""
    biz_inject_roles = biz_cfg.get("inject_roles", DEFAULT_BIZ_ROLES)

    bundle = {
        "schema": "bundle/v1",
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "run_id": run_dir.name,
        "L0": l0,
        "L1": l1,
        "L2": {"threshold": l2["threshold"],
               "files": [{k: v for k, v in fi.items() if k != "content"} for fi in l2["files"]]},
        "BIZ": {"dirs": biz.get("dirs", []), "fr_count": biz.get("fr_count", 0),
                "relevant_count": biz.get("relevant_count", 0),
                "injected_roles": list(biz_inject_roles) if business_md else []},
    }
    (context_dir / "bundle.json").write_text(
        json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    l0_md = render_l0_md(l0)
    (context_dir / "bundle.l0.md").write_text(l0_md, encoding="utf-8")

    # L1: 每角色一份 = 静态 glob 重点文件 + 历史高频经验注入 (R3-7 ④)
    try:
        import lessons as _lessons
    except Exception:
        _lessons = None
    roles = set(l1.keys()) | set((config.get("workers", {}) or {}).keys())
    injected_roles = []
    for role in sorted(roles):
        parts = []
        if business_md and role in biz_inject_roles:  # L1.5 业务契约 (Lv2) 置顶
            parts.append(business_md)
        if role in l1:
            parts.append(render_l1_md(role, l1[role]))
        if _lessons is not None:
            try:
                lm = _lessons.inject(base_dir, role, config)
                if lm:
                    parts.append(lm)
                    injected_roles.append(role)
            except Exception:
                pass
        if parts:
            (context_dir / f"bundle.l1.{role}.md").write_text("\n\n".join(parts), encoding="utf-8")
    # L2: 自适应变更上下文 (有变更文件才写)
    if l2["files"]:
        (context_dir / "bundle.l2.md").write_text(render_l2_md(l2), encoding="utf-8")

    full_n = sum(1 for fi in l2["files"] if fi["mode"] == "full")
    diff_n = sum(1 for fi in l2["files"] if fi["mode"] == "diff_only")
    print(f"🧩 L0 项目指纹 → {context_dir/'bundle.json'} (+ bundle.l0.md, {len(l0_md)} 字符)")
    print(f"   语言={l0['languages']} 框架={list(l0['frameworks'].keys())} 数据库={l0['database']}")
    print(f"   L1 角色定制: {list(l1.keys())}; L1 经验注入: {injected_roles}; "
          f"L2 自适应: {full_n} 全文 / {diff_n} 见diff (阈值 {threshold})")
    print(f"   L1.5 业务契约: 命中 {biz.get('fr_count', 0)} FR "
          f"(相关 {biz.get('relevant_count', 0)}); 注入角色={list(biz_inject_roles) if business_md else []}")


if __name__ == "__main__":
    main()
