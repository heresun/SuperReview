#!/usr/bin/env python3
"""
extract.py - 从文件/方法/目录提取代码并包装为 unified diff 格式

为 /bee-review 支持 --file / --method / --dir 三种新输入方式提供基础。

用法:
  # 整个文件 → diff
  extract.py --file path/to/MyClass.java --output /tmp/review.patch

  # 多个文件
  extract.py --files a.java,b.java --output /tmp/review.patch

  # 提取单个方法 (含上下文注释)
  extract.py --file MyClass.java --method processOrder --output /tmp/review.patch

  # 整个目录 (递归找代码文件)
  extract.py --dir src/main/java/payment --output /tmp/review.patch

  # 输出到 stdout (不指定 --output)
  extract.py --file MyClass.java

输出: unified diff 格式, 把目标代码当作 "新增的文件"
"""
from __future__ import annotations
import argparse
import re
import sys
from pathlib import Path
from typing import Optional


# ─────────────────────────────────────────────────────────────
# 语言识别 + 文件后缀映射
# ─────────────────────────────────────────────────────────────
LANG_BY_EXT = {
    ".java": "java", ".kt": "kotlin", ".scala": "scala",
    ".py": "python", ".pyx": "python",
    ".js": "javascript", ".jsx": "javascript",
    ".ts": "typescript", ".tsx": "typescript",
    ".go": "go", ".rs": "rust", ".rb": "ruby",
    ".cpp": "cpp", ".cc": "cpp", ".cxx": "cpp",
    ".c": "c", ".h": "c", ".hpp": "cpp",
    ".cs": "csharp", ".php": "php", ".swift": "swift",
    ".m": "objc", ".mm": "objc",
}

# 适合 review 的源文件后缀（过滤目录扫描）
SOURCE_EXTS = set(LANG_BY_EXT.keys())

# 跳过的目录/文件模式
SKIP_DIRS = {
    ".git", "node_modules", "target", "build", "dist", "out",
    "__pycache__", ".venv", ".mypy_cache", ".pytest_cache",
    "vendor", ".idea", ".vscode",
}
SKIP_FILES_PATTERNS = [
    re.compile(r"\.test\."),     # *.test.*
    re.compile(r"\.spec\."),     # *.spec.*
    re.compile(r"_test\."),      # *_test.*
    re.compile(r"\.min\.js$"),
]


def detect_language(path: Path) -> str:
    return LANG_BY_EXT.get(path.suffix.lower(), "text")


# ─────────────────────────────────────────────────────────────
# 方法提取 (按语言)
# ─────────────────────────────────────────────────────────────
def extract_method(content: str, method_name: str, lang: str) -> Optional[tuple[str, int, int]]:
    """从源文件内容中提取指定方法。返回 (extracted_code, start_line, end_line) 或 None。"""
    if lang in ("java", "kotlin", "scala", "javascript", "typescript", "csharp", "cpp", "c", "go", "rust"):
        return _extract_braced(content, method_name, lang)
    elif lang == "python":
        return _extract_python(content, method_name)
    else:
        # 通用 fallback: 匹配 "name(" 后面的代码块
        return _extract_braced(content, method_name, "generic")


def _extract_braced(content: str, method_name: str, lang: str) -> Optional[tuple[str, int, int]]:
    """基于花括号配对的方法提取 (Java/JS/Go/etc)"""
    lines = content.split("\n")

    # Go 函数: func [(receiver)] name(...)
    # Java/JS: <modifiers> [returnType] name(...) {
    # Rust: fn name(...) -> ... {
    # 通用正则: 匹配 "name(" 出现在行内, 且该行有 { 或下一行是 {
    patterns = []
    if lang == "go":
        patterns.append(re.compile(rf"^\s*func\s+(?:\([^)]+\)\s+)?{re.escape(method_name)}\s*\("))
    elif lang == "rust":
        patterns.append(re.compile(rf"^\s*(?:pub\s+)?fn\s+{re.escape(method_name)}\s*[<(]"))
    else:
        # Java/JS/TS/C++ 等: 修饰符 + 返回类型 + name(
        patterns.append(re.compile(rf"\b{re.escape(method_name)}\s*\("))

    start_line = None
    for i, line in enumerate(lines):
        for p in patterns:
            if p.search(line):
                # 排除注释行
                stripped = line.strip()
                if stripped.startswith("//") or stripped.startswith("*") or stripped.startswith("#"):
                    continue
                # 排除明显的调用 (如 foo.method())
                if "." in stripped[:stripped.find(method_name)]:
                    pre = stripped[:stripped.find(method_name)]
                    if "." in pre.rstrip()[-3:]:
                        continue
                start_line = i
                break
        if start_line is not None:
            break

    if start_line is None:
        return None

    # 找到方法体的开始 {
    brace_start = None
    for j in range(start_line, min(start_line + 10, len(lines))):
        if "{" in lines[j]:
            brace_start = j
            break

    if brace_start is None:
        return None

    # 配对花括号
    depth = 0
    end_line = brace_start
    for k in range(brace_start, len(lines)):
        for ch in lines[k]:
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    end_line = k
                    extracted = "\n".join(lines[start_line:end_line + 1])
                    return (extracted, start_line + 1, end_line + 1)

    return None


def _extract_python(content: str, method_name: str) -> Optional[tuple[str, int, int]]:
    """基于缩进的 Python 方法提取"""
    lines = content.split("\n")
    pattern = re.compile(rf"^(\s*)def\s+{re.escape(method_name)}\s*\(")

    start_line = None
    base_indent = 0
    for i, line in enumerate(lines):
        m = pattern.match(line)
        if m:
            start_line = i
            base_indent = len(m.group(1))
            break

    if start_line is None:
        return None

    # 找方法结束: 第一个回到 base_indent 或更低层级的非空行
    end_line = len(lines) - 1
    for j in range(start_line + 1, len(lines)):
        line = lines[j]
        if not line.strip():
            continue
        stripped = line.lstrip()
        indent = len(line) - len(stripped)
        if indent <= base_indent and stripped:
            end_line = j - 1
            break

    extracted = "\n".join(lines[start_line:end_line + 1])
    return (extracted, start_line + 1, end_line + 1)


# ─────────────────────────────────────────────────────────────
# 提取类成员上下文 (字段/import 等, 用于方法 review 时给上下文)
# ─────────────────────────────────────────────────────────────
def extract_class_context(content: str, lang: str) -> str:
    """提取类/文件级别的关键上下文 (字段声明, import, 类签名)"""
    lines = content.split("\n")
    context_lines = []

    if lang == "java" or lang == "kotlin":
        # 提取 import (前 30 行)
        for line in lines[:30]:
            s = line.strip()
            if s.startswith("import ") or s.startswith("package "):
                context_lines.append(line)
        # 提取类签名 + 字段 (扫前 80 行, 遇到第一个方法停)
        in_class = False
        for line in lines[:80]:
            s = line.strip()
            if not in_class and ("class " in s or "interface " in s):
                in_class = True
                context_lines.append(line)
                continue
            if in_class:
                # 字段: 通常单行结尾分号, 不含 (
                if (s.startswith("private ") or s.startswith("protected ") or s.startswith("public ") or s.startswith("static ")) and "(" not in s and s.endswith(";"):
                    context_lines.append(line)
                # 注解
                if s.startswith("@"):
                    context_lines.append(line)
    elif lang == "python":
        for line in lines[:50]:
            s = line.strip()
            if s.startswith("import ") or s.startswith("from "):
                context_lines.append(line)
            elif s.startswith("class "):
                context_lines.append(line)
    elif lang in ("typescript", "javascript"):
        for line in lines[:30]:
            s = line.strip()
            if s.startswith("import ") or s.startswith("export class") or s.startswith("class "):
                context_lines.append(line)

    return "\n".join(context_lines).strip()


# ─────────────────────────────────────────────────────────────
# diff 包装
# ─────────────────────────────────────────────────────────────

def wrap_as_code(file_path: str, content: str, header_comment: str = "", language: str = "") -> str:
    """把代码内容包装为'代码审查输入'格式 (非 diff, 带行号 + 文件元数据)"""
    lines = content.split("\n")
    line_count = len(lines)
    lang_hint = language or detect_language(Path(file_path)) or ""

    output = []
    output.append(f"## 文件: {file_path}")
    if lang_hint:
        output.append(f"## 语言: {lang_hint}")
    output.append(f"## 行数: 1-{line_count}")
    if header_comment:
        output.append("")
        output.append("### 上下文")
        for line in header_comment.split("\n"):
            if line.strip():
                output.append(f"- {line}")
    output.append("")
    output.append("### 代码内容")
    output.append("")
    fence_lang = lang_hint or ""
    output.append(f"```{fence_lang}")
    # 带行号
    pad = len(str(line_count))
    for i, line in enumerate(lines, 1):
        output.append(f"{str(i).rjust(pad)} | {line}")
    output.append("```")
    output.append("")
    return "\n".join(output)


def wrap_as_diff(file_path: str, content: str, header_comment: str = "") -> str:
    """把代码内容包装为 unified diff 格式 (作为新增文件)"""
    lines = content.split("\n")
    if header_comment:
        content_with_header = f"// === BeeReview Context ===\n{header_comment}\n// === Code to Review ===\n{content}"
        lines = content_with_header.split("\n")

    line_count = len(lines)
    diff_lines = [
        f"diff --git a/{file_path} b/{file_path}",
        "new file mode 100644",
        "--- /dev/null",
        f"+++ b/{file_path}",
        f"@@ -0,0 +1,{line_count} @@",
    ]
    for line in lines:
        diff_lines.append(f"+{line}")
    return "\n".join(diff_lines) + "\n"


# ─────────────────────────────────────────────────────────────
# 目录扫描
# ─────────────────────────────────────────────────────────────
def find_source_files(root: Path, max_files: int = 50) -> list[Path]:
    """递归扫描目录, 找出适合 review 的源文件"""
    found = []
    for p in root.rglob("*"):
        if p.is_dir():
            continue
        if any(skip in p.parts for skip in SKIP_DIRS):
            continue
        if any(pattern.search(p.name) for pattern in SKIP_FILES_PATTERNS):
            continue
        if p.suffix.lower() not in SOURCE_EXTS:
            continue
        found.append(p)
        if len(found) >= max_files:
            break
    return sorted(found)


# ─────────────────────────────────────────────────────────────
# 主入口
# ─────────────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(description="提取代码并包装为 BeeReview 可用的 diff 格式")
    parser.add_argument("--file", type=Path, help="单个文件路径")
    parser.add_argument("--files", help="多个文件路径, 逗号分隔")
    parser.add_argument("--method", help="方法名 (需配合 --file)")
    parser.add_argument("--dir", type=Path, help="目录路径 (递归扫描)")
    parser.add_argument("--max-files", type=int, default=20, help="目录扫描最大文件数 (默认 20)")
    parser.add_argument("--output", "-o", type=Path, help="输出文件路径 (不指定则输出到 stdout)")
    parser.add_argument("--with-context", action="store_true", default=True,
                        help="提取方法时附带类上下文 (默认 True)")
    parser.add_argument("--format", choices=["code", "diff"], default="code",
                        help="输出格式: code (代码审查, 带行号, 默认) / diff (变更审查, unified diff)")
    args = parser.parse_args()

    # 校验参数互斥
    input_modes = sum([bool(args.file), bool(args.files), bool(args.dir)])
    if input_modes == 0:
        parser.error("必须指定 --file / --files / --dir 之一")
    if input_modes > 1:
        parser.error("--file / --files / --dir 互斥")
    if args.method and not args.file:
        parser.error("--method 必须配合 --file 使用")

    diff_blocks = []

    # 处理 --file (单文件 / 方法提取)
    if args.file:
        if not args.file.exists():
            print(f"[ERROR] 文件不存在: {args.file}", file=sys.stderr)
            sys.exit(1)
        content = args.file.read_text(encoding="utf-8", errors="replace")
        lang = detect_language(args.file)

        wrap_fn = wrap_as_code if args.format == "code" else wrap_as_diff
        if args.method:
            # 方法模式
            result = extract_method(content, args.method, lang)
            if result is None:
                print(f"[ERROR] 在 {args.file} 中未找到方法 {args.method}", file=sys.stderr)
                sys.exit(2)
            extracted, start_ln, end_ln = result
            header = ""
            if args.with_context:
                ctx = extract_class_context(content, lang)
                if ctx:
                    header = f"来源文件: {args.file}\n方法范围: 第 {start_ln}~{end_ln} 行\n--- 文件上下文 (字段/import) ---\n{ctx}"
                else:
                    header = f"来源文件: {args.file}\n方法范围: 第 {start_ln}~{end_ln} 行"
            diff_blocks.append(wrap_fn(str(args.file), extracted, header_comment=header))
        else:
            # 完整文件模式
            diff_blocks.append(wrap_fn(str(args.file), content))

    # 处理 --files
    elif args.files:
        paths = [Path(p.strip()) for p in args.files.split(",") if p.strip()]
        wrap_fn = wrap_as_code if args.format == "code" else wrap_as_diff
        for p in paths:
            if not p.exists():
                print(f"[WARN] 跳过不存在的文件: {p}", file=sys.stderr)
                continue
            content = p.read_text(encoding="utf-8", errors="replace")
            diff_blocks.append(wrap_fn(str(p), content))

    # 处理 --dir
    elif args.dir:
        if not args.dir.exists() or not args.dir.is_dir():
            print(f"[ERROR] 目录不存在或不是目录: {args.dir}", file=sys.stderr)
            sys.exit(1)
        files = find_source_files(args.dir, max_files=args.max_files)
        if not files:
            print(f"[ERROR] 在 {args.dir} 未找到源文件", file=sys.stderr)
            sys.exit(2)
        print(f"[INFO] 找到 {len(files)} 个文件待 review", file=sys.stderr)
        wrap_fn = wrap_as_code if args.format == "code" else wrap_as_diff
        for p in files:
            content = p.read_text(encoding="utf-8", errors="replace")
            rel_path = str(p.relative_to(args.dir.parent if args.dir.parent.exists() else args.dir))
            diff_blocks.append(wrap_fn(rel_path, content))

    output = "\n".join(diff_blocks)

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(output, encoding="utf-8")
        print(f"✅ 已写入: {args.output} ({len(output.splitlines())} 行)", file=sys.stderr)
    else:
        sys.stdout.write(output)


if __name__ == "__main__":
    main()
