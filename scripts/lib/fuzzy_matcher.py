#!/usr/bin/env python3
"""
fuzzy_matcher.py - SuperReview 模糊路径/类名/方法名匹配

用户输入不精确时, 智能搜索 + 反问澄清。

用法:
  fuzzy_matcher.py find-file <pattern> [--cwd DIR] [--max N]
  fuzzy_matcher.py find-method <class> <method-pattern> [--cwd DIR]
  fuzzy_matcher.py find-class <pattern> [--cwd DIR]
"""
from __future__ import annotations
import argparse
import json
import sys
import re
import subprocess
from pathlib import Path
from typing import Optional


SKIP_DIRS = {".git", "node_modules", "target", "build", "dist", "out", "__pycache__", ".venv", "vendor"}


def find_project_root(start: Path) -> Path:
    """向上找 git 根, 找不到就用 CWD"""
    current = start.resolve()
    while current != current.parent:
        if (current / ".git").exists():
            return current
        current = current.parent
    return start.resolve()


def find_file(pattern: str, cwd: Path = None, max_results: int = 10) -> list[Path]:
    """根据文件名(可含路径片段)模糊查找"""
    cwd = cwd or Path.cwd()
    root = find_project_root(cwd)

    # 精确路径
    p = Path(pattern)
    if p.is_absolute() and p.exists():
        return [p.resolve()]
    candidate = cwd / pattern
    if candidate.exists() and candidate.is_file():
        return [candidate.resolve()]
    candidate = root / pattern
    if candidate.exists() and candidate.is_file():
        return [candidate.resolve()]

    # 提取纯文件名 (去掉路径片段)
    file_name = Path(pattern).name

    # 如果没有扩展名, 尝试加常见扩展名
    if "." not in file_name:
        candidates_ext = [".java", ".kt", ".py", ".ts", ".tsx", ".js", ".jsx", ".go", ".rs"]
        names_to_try = [file_name + ext for ext in candidates_ext]
    else:
        names_to_try = [file_name]

    matches: list[Path] = []
    seen: set[str] = set()
    for name in names_to_try:
        for found in root.rglob(name):
            if any(skip in found.parts for skip in SKIP_DIRS):
                continue
            if not found.is_file():
                continue
            key = str(found.resolve())
            if key in seen:
                continue
            seen.add(key)
            # 检查路径片段是否匹配 (如果 pattern 含 /)
            if "/" in pattern:
                normalized = str(found).replace("\\", "/")
                if pattern.replace("\\", "/") not in normalized:
                    continue
            matches.append(found)
            if len(matches) >= max_results:
                break
        if len(matches) >= max_results:
            break

    return matches


def find_class(class_name: str, cwd: Path = None) -> list[Path]:
    """根据类名查找文件 (基于内容)"""
    cwd = cwd or Path.cwd()
    root = find_project_root(cwd)
    matches: list[Path] = []

    # 先按文件名精确匹配
    file_matches = find_file(class_name, cwd, max_results=10)
    matches.extend(file_matches)

    # 内容匹配 (找 "class ClassName" / "interface ClassName")
    if not matches:
        try:
            # 用 grep 加速
            result = subprocess.run(
                ["grep", "-rl", "-E", f"(class|interface|object|trait)\\s+{re.escape(class_name)}\\b", str(root),
                 "--include=*.java", "--include=*.kt", "--include=*.scala", "--include=*.py",
                 "--include=*.ts", "--include=*.tsx"],
                capture_output=True, text=True, timeout=30
            )
            if result.returncode in (0, 1):
                for line in result.stdout.split("\n"):
                    if line.strip():
                        p = Path(line.strip())
                        if p.exists() and not any(s in p.parts for s in SKIP_DIRS):
                            matches.append(p)
        except Exception:
            pass

    return matches[:10]


def find_method(class_pattern: str, method_pattern: str, cwd: Path = None) -> list[dict]:
    """在指定类中查找方法 (返回 [{file, class_name, method_name, line}])"""
    # 1. 找类对应的文件
    class_files = find_class(class_pattern, cwd)
    if not class_files:
        return []

    results = []
    for f in class_files:
        try:
            content = f.read_text(encoding="utf-8", errors="replace")
            lang = f.suffix.lower()
            method_re = _method_regex(method_pattern, lang)
            for m in method_re.finditer(content):
                line_no = content[:m.start()].count("\n") + 1
                method_name = m.group("name") if "name" in m.groupdict() else method_pattern
                results.append({
                    "file": str(f),
                    "class_name": class_pattern,
                    "method_name": method_name,
                    "line": line_no,
                })
        except Exception:
            continue
    return results


def _method_regex(method_pattern: str, lang: str) -> re.Pattern:
    """构造方法名匹配正则 (支持模糊前缀)"""
    name_re = re.escape(method_pattern)
    if not method_pattern.endswith("*"):
        # 允许任意后缀
        name_re = name_re + r"\w*"
    else:
        name_re = re.escape(method_pattern[:-1]) + r"\w*"

    if lang in (".java", ".kt", ".cs", ".cpp", ".c", ".scala"):
        # 修饰符 + 返回类型 + name + (
        return re.compile(rf"(?:public|private|protected|static|final|\s)+\s*[\w<>\[\],\s]+\s+(?P<name>{name_re})\s*\(")
    elif lang == ".py":
        return re.compile(rf"^\s*def\s+(?P<name>{name_re})\s*\(", re.MULTILINE)
    elif lang in (".ts", ".tsx", ".js", ".jsx"):
        return re.compile(rf"(?:function\s+|const\s+|let\s+)?(?P<name>{name_re})\s*[=:]?\s*(?:\(|async)")
    elif lang == ".go":
        return re.compile(rf"^\s*func\s+(?:\([^)]+\)\s+)?(?P<name>{name_re})\s*\(", re.MULTILINE)
    elif lang == ".rs":
        return re.compile(rf"^\s*(?:pub\s+)?fn\s+(?P<name>{name_re})\s*[<(]", re.MULTILINE)
    else:
        return re.compile(rf"\b(?P<name>{name_re})\s*\(")


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)

    pf = sub.add_parser("find-file")
    pf.add_argument("pattern")
    pf.add_argument("--cwd", type=Path)
    pf.add_argument("--max", type=int, default=10)

    pc = sub.add_parser("find-class")
    pc.add_argument("pattern")
    pc.add_argument("--cwd", type=Path)

    pm = sub.add_parser("find-method")
    pm.add_argument("class_pattern")
    pm.add_argument("method_pattern")
    pm.add_argument("--cwd", type=Path)

    args = parser.parse_args()

    if args.cmd == "find-file":
        results = find_file(args.pattern, args.cwd, args.max)
        print(json.dumps({
            "count": len(results),
            "matches": [str(p) for p in results],
        }, ensure_ascii=False, indent=2))
    elif args.cmd == "find-class":
        results = find_class(args.pattern, args.cwd)
        print(json.dumps({
            "count": len(results),
            "matches": [str(p) for p in results],
        }, ensure_ascii=False, indent=2))
    elif args.cmd == "find-method":
        results = find_method(args.class_pattern, args.method_pattern, args.cwd)
        print(json.dumps({"count": len(results), "matches": results}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
