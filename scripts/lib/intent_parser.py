#!/usr/bin/env python3
"""
intent_parser.py - SuperReview 自然语言意图解析器

把用户的自然语言描述转换为结构化参数。
基于规则匹配 + 关键词识别 (Claude 兜底由 slash command 处理)。

用法:
  intent_parser.py "<user input>" [--cwd DIR]

输出: JSON 结构化参数 + 解析过程说明
"""
from __future__ import annotations
import argparse
import json
import sys
import re
from pathlib import Path


# ─────────────────────────────────────────────────────────────
# 关键词识别表 (修饰词)
# ─────────────────────────────────────────────────────────────
MODIFIERS = {
    "fast": {
        "patterns": [r"\b(quick|fast)\b", r"快速", r"过一下", r"扫一眼", r"瞄一眼"],
        "params": {"skip_l5": True, "workers": ["security", "logic"]},
        "desc": "快速模式: 跳过 L5, 仅 security+logic",
    },
    "deep": {
        "patterns": [r"\bdeep\b", r"深度", r"详细", r"彻底", r"全面"],
        "params": {"with_deps": 2, "skip_l5": False},
        "desc": "深度模式: deps=2 + 含 L5",
    },
    "security_only": {
        "patterns": [r"只看安全", r"仅安全", r"\bsecurity\s+only\b", r"安全审查"],
        "params": {"workers": ["security", "adversary"]},
        "desc": "仅安全审查",
    },
    "performance_only": {
        "patterns": [r"性能", r"\bperformance\b", r"\bperf\b", r"看下性能"],
        "params": {"workers": ["performance"]},
        "desc": "仅性能审查",
    },
    "logic_only": {
        "patterns": [r"业务逻辑", r"\blogic\b", r"看逻辑"],
        "params": {"workers": ["logic", "maintainability"]},
        "desc": "仅业务逻辑审查",
    },
    "private": {
        "patterns": [r"别外发", r"私密", r"内网", r"敏感", r"涉密", r"\binternal\b", r"\bprivate\b"],
        "params": {"privacy": "internal"},
        "desc": "内网模式, 跳过外部 worker",
    },
    "no_confirm": {
        "patterns": [r"直接开始", r"直接来", r"别问了", r"\bno[ -]?confirm\b", r"--yes\b", r"\-y\b"],
        "params": {"no_confirm": True},
        "desc": "跳过反向确认",
    },
    "dry_run": {
        "patterns": [r"先看看", r"dry[- ]?run", r"试试", r"模拟"],
        "params": {"dry_run": True},
        "desc": "dry-run 模式, 只展示不执行",
    },
    "call_graph": {
        "patterns": [
            r"调用链", r"链路", r"沿着.+调用", r"跟着.+追", r"一路追到",
            r"端到端", r"\bcall[- ]?graph\b", r"\bcallchain\b", r"\btrace\b",
            r"递归审查", r"入口.*?(?:递归|跟踪|追溯|追踪)",
        ],
        "params": {"trace_call_graph": True, "trace_depth": 3},
        "desc": "调用链模式: 从入口方法递归追踪所有下游调用",
    },
    "call_graph_deep": {
        "patterns": [r"深度调用链", r"全链路", r"完整链路", r"深层追溯"],
        "params": {"trace_call_graph": True, "trace_depth": 5},
        "desc": "深度调用链: 追踪深度 5 层",
    },
}


# (v1.9+) 多入口提取: 识别 / 、 、 、 , 、 + 、 和 等分隔符
def _extract_multi_methods(text: str) -> list[str]:
    """
    从自然语言文本提取多个 Class.method 或 FQN 入口。
    支持模式:
      - "OrderController.create / cancel / refund" → 同 Controller 多方法
      - "OrderController.create、cancel" → 顿号分隔
      - "OrderController.create, UserController.register" → 多 Controller
      - "OrderController.create 和 UserController.register" → 和分隔
      - "OrderController.create + StockController.deduct" → 加号分隔
    返回去重保序的 list, 至少 0 项
    """
    entries: list[str] = []
    seen: set[str] = set()

    # 1. 找所有 FQN (com.xxx.Foo.bar)
    fqn_pattern = r"[a-z][\w]*(?:\.[a-z][\w]*)+\.[A-Z]\w*\.[a-z]\w*"
    for m in re.findall(rf"\b({fqn_pattern})\b", text):
        if m not in seen:
            seen.add(m)
            entries.append(m)

    # 2. 找所有 Class.method (短形式)
    # 但要避免匹配 FQN 内部的 Class.method (已被 1 处理)
    short_pattern = r"\b([A-Z]\w+)\.(\w+)\b"
    short_matches = list(re.finditer(short_pattern, text))

    # 检测"同 Controller 多方法" 模式: ClassA.m1 / m2 / m3 或 ClassA.m1、m2、m3
    # 即一个 Class.method 后跟 / 、 , + 分隔符再跟方法名 (无 Class 前缀)
    pattern_chain = re.compile(
        r"\b([A-Z]\w+)\.(\w+)"               # 基础 Class.method
        r"((?:\s*[/、,+]\s*\w+)+)"           # 后续 / 、 , + 分隔的方法名
    )
    for m in pattern_chain.finditer(text):
        cls = m.group(1)
        first_method = m.group(2)
        tail = m.group(3)
        # 主方法
        full = f"{cls}.{first_method}"
        if full not in seen and not _is_fqn_part(full, entries):
            seen.add(full)
            entries.append(full)
        # 解析尾部方法名 (再用同一个 Class 前缀拼接)
        for mname in re.findall(r"\b(\w+)\b", tail):
            if mname and mname[0].islower() and len(mname) > 1:
                full2 = f"{cls}.{mname}"
                if full2 not in seen and not _is_fqn_part(full2, entries):
                    seen.add(full2)
                    entries.append(full2)

    # (v1.9+) 检测 "ClassName 的 m1 / m2 / m3" 中文自然写法 (类名和方法间有"的/中/里")
    pattern_zh = re.compile(
        r"\b([A-Z]\w+)\s*(?:的|中|里|内)\s*"          # ClassName 的/中/里/内
        r"([a-z]\w*(?:\s*[/、,+和]\s*[a-z]\w*)+)"     # m1 / m2 / m3 (至少 2 个方法)
    )
    for m in pattern_zh.finditer(text):
        cls = m.group(1)
        method_list = m.group(2)
        # 提取所有方法名
        for mname in re.findall(r"\b([a-z]\w+)\b", method_list):
            full = f"{cls}.{mname}"
            if full not in seen and not _is_fqn_part(full, entries):
                seen.add(full)
                entries.append(full)

    # 3. 添加所有独立的 Class.method (不在链式模式里的)
    for m in short_matches:
        full = f"{m.group(1)}.{m.group(2)}"
        # 排除已是 FQN 的一部分 (e.g., 已记录 com.x.Foo.bar 时, 不再加 Foo.bar)
        if full not in seen and not _is_fqn_part(full, entries):
            seen.add(full)
            entries.append(full)

    return entries


def _is_fqn_part(short: str, entries: list[str]) -> bool:
    """short=Foo.bar 时, 如果 entries 里已有 com.x.Foo.bar 则返回 True"""
    for e in entries:
        if e.endswith("." + short):
            return True
    return False


# 模式识别 (文件/方法/目录/PR/diff/entry)
def detect_mode_and_target(text: str) -> tuple[str, str, dict]:
    """
    返回 (mode, target, extra)
    mode: "file" | "method" | "dir" | "diff" | "pr" | "revision" | "entry" | "unknown"
    """
    extra = {}

    # 0. 入口调用链模式 (FQN 形式: com.xxx.Foo.bar) - (v1.9+) 支持多 FQN
    fqn_pattern = r"[a-z][\w]*(?:\.[a-z][\w]*)+\.[A-Z]\w*\.[a-z]\w*"
    fqn_matches = re.findall(rf"\b({fqn_pattern})\b", text)
    if fqn_matches:
        # 去重保序
        seen = set()
        entries = [f for f in fqn_matches if not (f in seen or seen.add(f))]
        first = entries[0]
        parts = first.split(".")
        extra = {
            "class_name": parts[-2],
            "method_name": parts[-1],
            "fqn": first,
        }
        if len(entries) > 1:
            extra["entries"] = entries
            extra["entry_count"] = len(entries)
        return "entry", first, extra

    # 0a. (v1.9+) 多 Class.method 模式 (链式 / "X的m1、m2" / 跨 Controller)
    # 即使没有"入口/调用链"等 hint, 只要识别到 2+ 个方法入口, 也自动切到 entry 模式
    multi_methods = _extract_multi_methods(text)
    if len(multi_methods) >= 2:
        first = multi_methods[0]
        cls, mth = first.rsplit(".", 1) if "." in first else (first, "")
        extra = {
            "class_name": cls,
            "method_name": mth,
            "entries": multi_methods,
            "entry_count": len(multi_methods),
        }
        return "entry", first, extra

    # 0b. 显式"入口" / "entry" / 调用链相关关键词触发, 配合 Class.method 形式
    call_graph_hints = (
        r"入口|entry|端到端|调用链|链路|沿着.+调用|沿着.+追|"
        r"一路追到|跟着.+追|追到\s*(?:dao|mapper|service)|"
        r"\bcall[- ]?graph\b|\btrace\b|递归审查|"
        r"一起审|合在一起|多个方法|批量入口|两个入口|这两个|这三个|三个方法"
    )
    if re.search(call_graph_hints, text, re.IGNORECASE):
        if multi_methods:
            first = multi_methods[0]
            cls, mth = first.rsplit(".", 1) if "." in first else (first, "")
            extra = {"class_name": cls, "method_name": mth}
            return "entry", first, extra

    # 1. PR / MR
    m = re.search(r"\b(?:PR|MR|pull[- ]request|merge[- ]request)\s*#?(\d+)\b", text, re.IGNORECASE)
    if m:
        return "pr", m.group(1), extra

    # 2. git revision range (e.g., main..HEAD)
    m = re.search(r"\b([\w/\-]+)\.\.([\w/\-]+)\b", text)
    if m and "/" not in m.group(0):
        return "revision", m.group(0), extra

    # 3. "我刚改的" / "未提交" → 默认 diff
    if re.search(r"刚改|未提交|未 ?commit|这次的变更|working[ -]?(tree|copy)", text, re.IGNORECASE):
        return "diff", "", extra

    # 4. 文件路径 (含 . 扩展名)
    m = re.search(
        r"([a-zA-Z0-9_\-/.]*[A-Za-z][a-zA-Z0-9_\-]*\.(java|kt|ts|tsx|jsx|js|py|go|rs|cpp|cc|c|h|hpp|cs|rb|php|swift|scala|m|mm))\b",
        text,
    )
    if m:
        return "file", m.group(1), extra

    # 5. Class.method 模式 (含 . 但没 / 也不是文件后缀)
    m = re.search(r"\b([A-Z]\w+)\.(\w+)(?:\(\))?\b", text)
    if m:
        return "method", m.group(0), {"class_name": m.group(1), "method_name": m.group(2)}

    # 6. 目录路径
    # 6a. 显式提到"目录" + 路径
    m = re.search(r"(?:目录|文件夹|directory|dir|folder)\s*[\：:]?\s*([\w\-/.]+/?)", text)
    if m:
        candidate = m.group(1).rstrip("/")
        if not re.search(r"\.\w+$", candidate):
            return "dir", candidate, extra
    # 6b. 路径前出现"目录" / 路径末尾带 /
    m = re.search(r"([\w\-/.]+/?)\s*(?:目录|文件夹|directory|dir|folder)", text)
    if m:
        candidate = m.group(1).rstrip("/")
        if not re.search(r"\.\w+$", candidate):
            return "dir", candidate, extra
    # 6c. 路径末尾带 /
    m = re.search(r"\b([\w\-]+(?:/[\w\-]+)+/)\B", text)
    if m:
        return "dir", m.group(1).rstrip("/"), extra
    # 6d. 路径包含 / 但无扩展名
    m = re.search(r"\b([\w\-]+(?:/[\w\-]+)+)\b", text)
    if m:
        candidate = m.group(1)
        if not re.search(r"\.\w+$", candidate):
            return "dir", candidate, extra

    # 7. 单独的类名 (首字母大写, 含字母)
    m = re.search(r"\b([A-Z]\w+(?:Controller|Service|Dao|Repository|Mapper|Util|Helper|Manager|Handler|Filter|Aspect))\b", text)
    if m:
        return "file", m.group(1), extra  # 用 fuzzy_matcher 后续解析

    return "unknown", "", extra


def detect_modifiers(text: str) -> tuple[dict, list]:
    """识别修饰词, 返回 (合并的 params, 应用的修饰列表)"""
    merged = {}
    applied = []
    for mod_name, mod_info in MODIFIERS.items():
        for pat in mod_info["patterns"]:
            if re.search(pat, text, re.IGNORECASE):
                # 合并参数
                for k, v in mod_info["params"].items():
                    if k == "workers":
                        # workers 用赋值 (覆盖)
                        merged[k] = v
                    else:
                        merged[k] = v
                applied.append({
                    "modifier": mod_name,
                    "desc": mod_info["desc"],
                    "params_applied": mod_info["params"],
                })
                break  # 同一个 modifier 不重复
    return merged, applied


def parse(text: str) -> dict:
    """主解析函数, 返回结构化意图"""
    if not text.strip():
        return {
            "mode": "diff",
            "target": "",
            "params": {},
            "explain": ["空输入, 默认审查 git diff HEAD"],
            "applied_modifiers": [],
        }

    # 兼容: 如果开头是 --, 走严格参数解析路径
    if text.strip().startswith("--"):
        return {
            "mode": "legacy",
            "raw_args": text,
            "explain": ["检测到 -- 开头, 走严格参数解析"],
        }

    mode, target, extra = detect_mode_and_target(text)
    modifier_params, applied = detect_modifiers(text)

    explain = []
    if mode == "unknown":
        explain.append(f"未识别明确目标, 当作 git diff HEAD")
        mode = "diff"
    else:
        explain.append(f"识别为 {mode} 模式: {target}")

    if applied:
        for a in applied:
            explain.append(f"应用修饰: {a['desc']}")

    result = {
        "mode": mode,
        "target": target,
        "params": modifier_params,
        "extra": extra,
        "explain": explain,
        "applied_modifiers": applied,
        "original_input": text,
    }
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("text", nargs="?", default="")
    parser.add_argument("--cwd", type=Path)
    args = parser.parse_args()

    result = parse(args.text)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
