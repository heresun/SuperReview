#!/usr/bin/env python3
"""
call_graph.py - Java 调用链提取器 (SuperReview v1.8+)

从入口方法出发, 基于 javalang AST + Spring DI 启发式, 递归构建方法调用链树。
专为 Spring + MyBatis 项目设计, 支持:
  - @Autowired / @Resource / 构造器注入字段类型解析
  - 接口 → @Service/@Component 实现类定位
  - MyBatis Mapper 接口 → XML SQL 关联
  - 跨层调用追踪 (Controller → Service → Mapper)

用法:
  call_graph.py --entry com.xxx.PhotoController.uploadPhoto --project-root /path/to/proj \\
                --depth 3 --output-dir /tmp/sr-review/run-xxx/context

输出:
  - call_graph.json: 调用链树状结构
  - code-input.md:   拼接后的代码上下文 (供 worker prompt 注入)
"""
from __future__ import annotations
import argparse
import json
import re
import sys
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Optional

try:
    import javalang
    from javalang.tree import (
        ClassDeclaration, InterfaceDeclaration, MethodDeclaration,
        ConstructorDeclaration, FieldDeclaration, MethodInvocation,
        FormalParameter, Annotation, MemberReference, This,
    )
except ImportError:
    print("[ERROR] 缺少 javalang 依赖, 请运行: pip3 install --user --break-system-packages javalang", file=sys.stderr)
    sys.exit(127)


# ─────────────────────────────────────────────────────────────
# 常量 & 配置
# ─────────────────────────────────────────────────────────────
SPRING_DI_ANNOTATIONS = {"Autowired", "Resource", "Inject"}
SPRING_BEAN_ANNOTATIONS = {"Service", "Component", "Repository", "Controller", "RestController"}
MYBATIS_ANNOTATIONS = {"Mapper", "Repository"}
SKIP_DIRS = {".git", "target", "build", "out", "node_modules", ".idea", ".vscode", "test"}

# JDK / 三方库前缀, 不追进去
EXTERNAL_PKG_PREFIXES = (
    "java.", "javax.", "jakarta.", "kotlin.", "scala.",
    "org.springframework.", "org.apache.", "org.junit.",
    "org.mockito.", "org.slf4j.", "org.hibernate.",
    "com.fasterxml.", "com.google.", "io.swagger.",
    "lombok.", "com.alibaba.fastjson", "com.baomidou", "org.mybatis",
)

# 已知"噪音"调用 (logger / 工具类 / POJO getter/setter), 不算作 unresolved
NOISE_QUALIFIERS = {
    "log", "logger", "LOG", "LOGGER", "Log",
    "Objects", "Optional", "Arrays", "Collections", "Collectors",
    "StringUtils", "ObjectUtils", "CollectionUtils", "BeanUtils", "MapUtils",
    "List", "Map", "Set", "Lists", "Maps", "Sets",
    "Math", "System", "Integer", "Long", "String", "Double", "Float", "Boolean",
    "ImmutableList", "ImmutableMap", "ImmutableSet",
    "DateUtils", "DateTimeUtils", "LocalDate", "LocalDateTime", "Instant",
    "Files", "Paths", "Path",
    "BigDecimal", "BigInteger",
}

# POJO getter/setter 启发式 (避免噪音; 链式调用 obj.setX() / obj.getX() 频繁出现)
POJO_METHOD_PREFIXES = ("get", "set", "is", "has", "with")


# ─────────────────────────────────────────────────────────────
# 数据结构
# ─────────────────────────────────────────────────────────────
@dataclass
class MethodNode:
    """调用链中的一个节点 (一个具体方法)"""
    fqn: str                              # 全限定名: com.xxx.FooService.bar
    class_name: str                       # 类名: FooService
    method_name: str                      # 方法名: bar
    file_path: str                        # 源文件绝对路径
    start_line: int = 0
    end_line: int = 0
    code: str = ""                        # 方法体源码 (含签名)
    layer: str = "unknown"                # controller | service | mapper | dao | other
    sql_refs: list[str] = field(default_factory=list)   # 关联的 mapper XML SQL 片段
    callees: list[str] = field(default_factory=list)    # 下游调用的 fqn 列表
    callers: list[str] = field(default_factory=list)    # (v1.9+) 上游调用此节点的 fqn 列表
    entry_origins: list[str] = field(default_factory=list)  # (v1.9+) 此节点可被哪些入口到达
    notes: list[str] = field(default_factory=list)      # 解析过程的提示信息


@dataclass
class CallGraph:
    """完整调用链 (v1.9+ 支持多入口)"""
    entries: list[str] = field(default_factory=list)             # (v1.9+) 多入口 list (单入口时长度为1)
    project_root: str = ""
    depth: int = 3
    nodes: dict[str, MethodNode] = field(default_factory=dict)   # fqn → MethodNode
    edges: list[tuple[str, str]] = field(default_factory=list)   # (caller_fqn, callee_fqn) 去重
    unresolved: list[str] = field(default_factory=list)          # 无法解析的调用
    shared_nodes: list[str] = field(default_factory=list)        # (v1.9+) 被2+入口共享的节点
    per_entry_subgraphs: dict = field(default_factory=dict)      # (v1.9+) entry → {nodes, edges}
    stats: dict = field(default_factory=dict)

    @property
    def entry(self) -> str:
        """向后兼容: 返回第一个入口 (主 target)"""
        return self.entries[0] if self.entries else ""


# ─────────────────────────────────────────────────────────────
# 项目索引: 类名 → 文件路径 / 接口 → 实现类
# ─────────────────────────────────────────────────────────────
class ProjectIndex:
    """项目级索引, 一次扫描多次复用"""

    def __init__(self, project_root: Path):
        self.root = project_root.resolve()
        self.class_to_file: dict[str, Path] = {}           # SimpleName → file
        self.fqn_to_file: dict[str, Path] = {}             # com.xxx.Foo → file
        self.interface_to_impls: dict[str, list[str]] = {} # 接口 FQN → 实现类 FQN list
        self.mapper_xml: dict[str, Path] = {}              # mapper namespace → xml file
        self.indexed = False

    def build(self):
        if self.indexed:
            return
        java_files = self._find_java_files()
        xml_files = self._find_mapper_xmls()

        for jf in java_files:
            try:
                content = jf.read_text(encoding="utf-8", errors="replace")
                pkg = self._extract_package(content)
                # 提取所有 type declarations (class/interface)
                for type_name, is_interface, implements in self._extract_type_signatures(content):
                    fqn = f"{pkg}.{type_name}" if pkg else type_name
                    self.class_to_file.setdefault(type_name, jf)
                    self.fqn_to_file[fqn] = jf
                    if not is_interface:
                        for iface in implements:
                            self.interface_to_impls.setdefault(iface, []).append(fqn)
            except Exception:
                continue

        for xf in xml_files:
            try:
                content = xf.read_text(encoding="utf-8", errors="replace")
                m = re.search(r'<mapper\s+namespace\s*=\s*"([^"]+)"', content)
                if m:
                    self.mapper_xml[m.group(1)] = xf
            except Exception:
                continue

        self.indexed = True

    def _find_java_files(self) -> list[Path]:
        result = []
        for p in self.root.rglob("*.java"):
            if any(skip in p.parts for skip in SKIP_DIRS):
                continue
            result.append(p)
        return result

    def _find_mapper_xmls(self) -> list[Path]:
        result = []
        for p in self.root.rglob("*.xml"):
            if any(skip in p.parts for skip in SKIP_DIRS):
                continue
            # 快速预筛: 含 mapper namespace
            try:
                head = p.read_text(encoding="utf-8", errors="replace")[:2048]
                if "<mapper" in head and "namespace" in head:
                    result.append(p)
            except Exception:
                continue
        return result

    @staticmethod
    def _extract_package(content: str) -> str:
        m = re.search(r"^\s*package\s+([\w\.]+)\s*;", content, re.MULTILINE)
        return m.group(1) if m else ""

    @staticmethod
    def _extract_type_signatures(content: str) -> list[tuple[str, bool, list[str]]]:
        """轻量级提取所有 class/interface 声明: [(name, is_interface, implements_list)]"""
        results = []
        # 匹配 class / interface (公开或包私有)
        for m in re.finditer(
            r"(?:public\s+|abstract\s+|final\s+|static\s+)*"
            r"(class|interface)\s+(\w+)(?:<[^>]+>)?"
            r"(?:\s+extends\s+([\w<>,\s\.]+?))?"
            r"(?:\s+implements\s+([\w<>,\s\.]+?))?"
            r"\s*\{",
            content,
        ):
            kind = m.group(1)
            name = m.group(2)
            implements_raw = m.group(4) or ""
            extends_raw = m.group(3) or ""
            implements = []
            for tok in re.split(r",", implements_raw):
                tok = re.sub(r"<[^>]+>", "", tok).strip()
                if tok:
                    implements.append(tok)
            # interface 继承的也算
            if kind == "interface" and extends_raw:
                for tok in re.split(r",", extends_raw):
                    tok = re.sub(r"<[^>]+>", "", tok).strip()
                    if tok:
                        implements.append(tok)
            results.append((name, kind == "interface", implements))
        return results

    def find_impl(self, interface_name: str) -> Optional[Path]:
        """接口 SimpleName 或 FQN → 实现类文件"""
        # 策略 1: 命名约定 InterfaceName + Impl
        candidates = [f"{interface_name}Impl", f"Default{interface_name}"]
        for c in candidates:
            if c in self.class_to_file:
                return self.class_to_file[c]

        # 策略 2: 通过 implements 关系反查
        # 先尝试 SimpleName
        impls_by_simple = self.interface_to_impls.get(interface_name, [])
        if impls_by_simple:
            return self.fqn_to_file.get(impls_by_simple[0])

        # 尝试 FQN 的 SimpleName
        simple = interface_name.split(".")[-1]
        impls_by_simple = self.interface_to_impls.get(simple, [])
        if impls_by_simple:
            return self.fqn_to_file.get(impls_by_simple[0])

        # 策略 3: 接口本身就是实现 (没有单独 Impl)
        if interface_name in self.class_to_file:
            return self.class_to_file[interface_name]
        if "." in interface_name and interface_name in self.fqn_to_file:
            return self.fqn_to_file[interface_name]

        return None


# ─────────────────────────────────────────────────────────────
# Java 文件解析
# ─────────────────────────────────────────────────────────────
@dataclass
class ParsedClass:
    fqn: str
    name: str
    package: str
    file_path: Path
    is_interface: bool
    extends: list[str]
    implements: list[str]
    annotations: set[str]
    fields: dict[str, str]                  # field_name → type_simple_name
    methods: dict[str, "ParsedMethod"]      # method_name → ParsedMethod (overload 取第一个)
    imports: dict[str, str]                 # SimpleName → FQN
    raw_content: str


@dataclass
class ParsedMethod:
    name: str
    declaring_class: str
    parameters: list[tuple[str, str]]       # [(type, name)]
    annotations: list[str]
    start_line: int
    end_line: int
    code: str
    invocations: list[tuple[str, str, int]] # [(qualifier, method, line)]


def parse_java_file(file_path: Path) -> Optional[ParsedClass]:
    """解析 Java 文件, 返回主类信息 (取第一个 public class/interface)"""
    try:
        content = file_path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return None

    try:
        tree = javalang.parse.parse(content)
    except Exception as e:
        # 解析失败, 返回轻量级解析结果
        return _fallback_parse(file_path, content, error=str(e))

    package = tree.package.name if tree.package else ""

    # 收集 import 映射 SimpleName → FQN
    imports: dict[str, str] = {}
    for imp in tree.imports:
        if imp.wildcard:
            continue
        fqn = imp.path
        simple = fqn.split(".")[-1]
        imports[simple] = fqn

    # 取第一个 public type
    target_type = None
    for t in tree.types:
        if "public" in t.modifiers or target_type is None:
            target_type = t
            if "public" in t.modifiers:
                break
    if target_type is None:
        return None

    is_interface = isinstance(target_type, InterfaceDeclaration)
    fqn = f"{package}.{target_type.name}" if package else target_type.name

    extends = []
    implements = []
    if hasattr(target_type, "extends") and target_type.extends:
        ext = target_type.extends
        if isinstance(ext, list):
            extends = [e.name for e in ext if hasattr(e, "name")]
        elif hasattr(ext, "name"):
            extends = [ext.name]
    if hasattr(target_type, "implements") and target_type.implements:
        implements = [i.name for i in target_type.implements if hasattr(i, "name")]

    annotations = set()
    if hasattr(target_type, "annotations") and target_type.annotations:
        annotations = {a.name for a in target_type.annotations if hasattr(a, "name")}

    # 字段
    fields: dict[str, str] = {}
    for member in target_type.body or []:
        if isinstance(member, FieldDeclaration):
            type_name = _type_simple_name(member.type)
            for declarator in member.declarators:
                fields[declarator.name] = type_name

    # 方法
    methods: dict[str, ParsedMethod] = {}
    lines = content.split("\n")
    for member in target_type.body or []:
        if isinstance(member, (MethodDeclaration, ConstructorDeclaration)):
            pmethod = _parse_method(member, content, lines, target_type.name)
            if pmethod and pmethod.name not in methods:
                methods[pmethod.name] = pmethod

    return ParsedClass(
        fqn=fqn,
        name=target_type.name,
        package=package,
        file_path=file_path,
        is_interface=is_interface,
        extends=extends,
        implements=implements,
        annotations=annotations,
        fields=fields,
        methods=methods,
        imports=imports,
        raw_content=content,
    )


def _fallback_parse(file_path: Path, content: str, error: str = "") -> Optional[ParsedClass]:
    """javalang 解析失败时的兜底 (正则提取关键信息)"""
    package = ""
    m = re.search(r"^\s*package\s+([\w\.]+)\s*;", content, re.MULTILINE)
    if m:
        package = m.group(1)

    m = re.search(r"\b(class|interface)\s+(\w+)", content)
    if not m:
        return None
    is_interface = m.group(1) == "interface"
    name = m.group(2)
    fqn = f"{package}.{name}" if package else name

    return ParsedClass(
        fqn=fqn, name=name, package=package, file_path=file_path,
        is_interface=is_interface, extends=[], implements=[],
        annotations=set(), fields={}, methods={}, imports={},
        raw_content=content,
    )


def _type_simple_name(node) -> str:
    """从 javalang Type 节点提取 SimpleName"""
    if node is None:
        return "void"
    if hasattr(node, "name"):
        return node.name
    return str(node)


def _parse_method(node, content: str, lines: list[str], declaring_class: str) -> Optional[ParsedMethod]:
    """解析方法体, 提取所在位置和所有 method invocations"""
    if not node.name or not node.body:
        # interface method (无方法体) 也保留
        if not node.name:
            return None

    annotations = []
    if node.annotations:
        annotations = [a.name for a in node.annotations if hasattr(a, "name")]

    parameters = []
    for p in node.parameters or []:
        parameters.append((_type_simple_name(p.type), p.name))

    # 通过 position 拿行号
    start_line = node.position.line if node.position else 0
    end_line = _estimate_method_end(lines, start_line) if start_line else 0
    code = "\n".join(lines[start_line - 1:end_line]) if start_line else ""

    # 提取方法体内的所有 MethodInvocation
    invocations: list[tuple[str, str, int]] = []
    if node.body:
        for path, mi in node.filter(MethodInvocation):
            line = mi.position.line if mi.position else 0
            qualifier = mi.qualifier or ""
            method = mi.member
            invocations.append((qualifier, method, line))

    return ParsedMethod(
        name=node.name,
        declaring_class=declaring_class,
        parameters=parameters,
        annotations=annotations,
        start_line=start_line,
        end_line=end_line,
        code=code,
        invocations=invocations,
    )


def _estimate_method_end(lines: list[str], start_line: int) -> int:
    """基于花括号配对估算方法结束行号"""
    if start_line < 1 or start_line > len(lines):
        return start_line
    depth = 0
    found_open = False
    for i in range(start_line - 1, len(lines)):
        for ch in lines[i]:
            if ch == "{":
                depth += 1
                found_open = True
            elif ch == "}":
                depth -= 1
                if found_open and depth == 0:
                    return i + 1
    return min(start_line + 50, len(lines))


# ─────────────────────────────────────────────────────────────
# 调用链构建
# ─────────────────────────────────────────────────────────────
class CallGraphBuilder:
    def __init__(self, project_root: Path, max_depth: int, max_nodes: int = 100):
        self.project_root = project_root
        self.max_depth = max_depth
        self.max_nodes = max_nodes
        self.index = ProjectIndex(project_root)
        self.graph = CallGraph(
            entries=[], project_root=str(project_root), depth=max_depth
        )
        self._class_cache: dict[Path, Optional[ParsedClass]] = {}
        self._visited: set[str] = set()
        self._edge_set: set[tuple[str, str]] = set()   # (v1.9+) 边去重

    def _load_class(self, file_path: Path) -> Optional[ParsedClass]:
        if file_path in self._class_cache:
            return self._class_cache[file_path]
        pc = parse_java_file(file_path)
        self._class_cache[file_path] = pc
        return pc

    def build(self, entry_fqn: str) -> CallGraph:
        """单入口便捷入口 (v1.8 兼容) - 内部走 build_multi"""
        return self.build_multi([entry_fqn])

    def build_multi(self, entries: list[str]) -> CallGraph:
        """(v1.9+) 从多个入口 FQN 出发, 共享 visited 集 BFS 构建合并调用链"""
        if not entries:
            raise ValueError("至少需要 1 个入口")
        if len(entries) > 10:
            raise ValueError(f"入口数量超出上限 (10), 当前 {len(entries)} 个; 请拆分多次审查")

        self.graph.entries = list(entries)
        self.index.build()

        # 解析每个入口为 (class, method) 并入队
        # 队列项: (ParsedClass, ParsedMethod, depth, origin_entry_fqn)
        queue: list[tuple[ParsedClass, ParsedMethod, int, str]] = []
        errors: list[str] = []
        for entry_fqn in entries:
            try:
                cls, mth = self._resolve_entry(entry_fqn)
                queue.append((cls, mth, 0, entry_fqn))
            except Exception as e:
                errors.append(f"{entry_fqn}: {e}")

        if not queue:
            raise RuntimeError("所有入口都无法解析:\n  " + "\n  ".join(errors))
        if errors:
            # 部分入口失败, 记录但继续
            for err in errors:
                self.graph.unresolved.append(f"[entry-resolve-failed] {err}")

        # BFS, 共享 visited
        while queue and len(self.graph.nodes) < self.max_nodes:
            cls, mth, depth, origin = queue.pop(0)
            node_fqn = f"{cls.fqn}.{mth.name}"

            # 共享节点: 已访问过, 仅累加 origin (不重复展开下游, 由 propagate_origins 兜底)
            if node_fqn in self._visited:
                existing = self.graph.nodes.get(node_fqn)
                if existing and origin not in existing.entry_origins:
                    existing.entry_origins.append(origin)
                continue
            self._visited.add(node_fqn)

            layer = self._infer_layer(cls)
            node = MethodNode(
                fqn=node_fqn,
                class_name=cls.name,
                method_name=mth.name,
                file_path=str(cls.file_path),
                start_line=mth.start_line,
                end_line=mth.end_line,
                code=mth.code,
                layer=layer,
                entry_origins=[origin],
            )

            # Mapper 关联 SQL
            if layer in ("mapper", "dao"):
                xml = self.index.mapper_xml.get(cls.fqn)
                if xml:
                    sql_snippet = _extract_mapper_sql(xml, mth.name)
                    if sql_snippet:
                        node.sql_refs.append(sql_snippet)
                        node.notes.append(f"SQL 来源: {xml}")

            # 解析 invocation, 找下游
            if depth < self.max_depth:
                for qualifier, called_method, call_line in mth.invocations:
                    # 过滤噪音: logger / Utils / POJO getter/setter
                    if self._is_noise(qualifier, called_method):
                        continue
                    callee = self._resolve_invocation(cls, qualifier, called_method)
                    if callee is None:
                        if qualifier:
                            self.graph.unresolved.append(f"{node_fqn} → {qualifier}.{called_method}()")
                        continue
                    callee_cls, callee_method = callee
                    callee_fqn = f"{callee_cls.fqn}.{callee_method.name}"
                    if callee_fqn not in node.callees:
                        node.callees.append(callee_fqn)
                    edge = (node_fqn, callee_fqn)
                    if edge not in self._edge_set:
                        self._edge_set.add(edge)
                        self.graph.edges.append(edge)
                    queue.append((callee_cls, callee_method, depth + 1, origin))

            self.graph.nodes[node_fqn] = node

        # 反向: 填充 callers (从 edges 反推)
        self._fill_callers()

        # 关键: 反向传播 entry_origins (确保闭包完整)
        self._propagate_origins()

        # 计算共享节点
        self.graph.shared_nodes = sorted(
            fqn for fqn, n in self.graph.nodes.items()
            if len(n.entry_origins) >= 2
        )

        # 计算 per_entry_subgraphs
        self.graph.per_entry_subgraphs = self._compute_per_entry_subgraphs()

        # 统计
        per_entry_count = {
            entry: len(self.graph.per_entry_subgraphs.get(entry, {}).get("nodes", []))
            for entry in entries
        }
        self.graph.stats = {
            "total_methods": len(self.graph.nodes),
            "total_edges": len(self.graph.edges),
            "unresolved_count": len(self.graph.unresolved),
            "entry_count": len(entries),
            "shared_method_count": len(self.graph.shared_nodes),
            "by_entry_node_count": per_entry_count,
            "by_layer": {
                layer: sum(1 for n in self.graph.nodes.values() if n.layer == layer)
                for layer in ("controller", "service", "mapper", "dao", "other")
            },
        }
        return self.graph

    def _resolve_entry(self, entry_fqn: str) -> tuple[ParsedClass, ParsedMethod]:
        """把 com.xxx.Foo.bar 解析为 (ParsedClass, ParsedMethod)"""
        class_fqn, method_name = self._split_entry(entry_fqn)
        if not class_fqn or not method_name:
            raise ValueError(f"入口格式错误: {entry_fqn}, 期望 com.xxx.Class.method")

        entry_file = (
            self.index.fqn_to_file.get(class_fqn)
            or self.index.class_to_file.get(class_fqn.split(".")[-1])
        )
        if entry_file is None:
            raise FileNotFoundError(f"未找到类 {class_fqn} 的源文件")

        entry_class = self._load_class(entry_file)
        if not entry_class:
            raise RuntimeError(f"无法解析入口类: {entry_file}")

        # entry 是接口时切到实现
        if entry_class.is_interface:
            impl_file = self.index.find_impl(entry_class.name)
            if impl_file:
                entry_class = self._load_class(impl_file) or entry_class

        entry_method = entry_class.methods.get(method_name)
        if not entry_method:
            for k, v in entry_class.methods.items():
                if k.lower() == method_name.lower():
                    entry_method = v
                    break
        if not entry_method:
            raise RuntimeError(
                f"在 {entry_class.fqn} 中未找到方法 {method_name}; 已知方法: {list(entry_class.methods)}"
            )
        return entry_class, entry_method

    def _fill_callers(self):
        """根据 edges 反推每个节点的 callers"""
        for caller, callee in self.graph.edges:
            node = self.graph.nodes.get(callee)
            if node and caller not in node.callers:
                node.callers.append(caller)

    def _propagate_origins(self):
        """(v1.9+) 反向传播 entry_origins: 从每个入口 BFS, 把 origin 标到所有可达节点"""
        # 构建 fqn → callees 邻接表 (用 nodes.callees, 已含本图所有边)
        adj: dict[str, list[str]] = {fqn: list(n.callees) for fqn, n in self.graph.nodes.items()}
        for entry_fqn in self.graph.entries:
            if entry_fqn not in self.graph.nodes:
                continue
            visited: set[str] = set()
            queue = [entry_fqn]
            while queue:
                cur = queue.pop(0)
                if cur in visited:
                    continue
                visited.add(cur)
                node = self.graph.nodes.get(cur)
                if not node:
                    continue
                if entry_fqn not in node.entry_origins:
                    node.entry_origins.append(entry_fqn)
                for callee in adj.get(cur, []):
                    queue.append(callee)

    def _compute_per_entry_subgraphs(self) -> dict:
        """(v1.9+) 对每个 entry 单独 BFS 截取子图 (nodes + edges)"""
        adj: dict[str, list[str]] = {fqn: list(n.callees) for fqn, n in self.graph.nodes.items()}
        result: dict = {}
        for entry_fqn in self.graph.entries:
            if entry_fqn not in self.graph.nodes:
                result[entry_fqn] = {"nodes": [], "edges": []}
                continue
            sub_nodes: list[str] = []
            sub_edges: list[tuple[str, str]] = []
            visited: set[str] = set()
            queue = [entry_fqn]
            while queue:
                cur = queue.pop(0)
                if cur in visited:
                    continue
                visited.add(cur)
                sub_nodes.append(cur)
                for callee in adj.get(cur, []):
                    sub_edges.append((cur, callee))
                    queue.append(callee)
            result[entry_fqn] = {
                "nodes": sub_nodes,
                "edges": sub_edges,
            }
        return result

    @staticmethod
    def _split_entry(entry: str) -> tuple[str, str]:
        """com.xxx.Foo.bar → (com.xxx.Foo, bar)"""
        parts = entry.split(".")
        if len(parts) < 2:
            return "", ""
        # 最后一段必然是方法名 (小写开头) 或一律取最后一段
        method = parts[-1]
        cls = ".".join(parts[:-1])
        return cls, method

    @staticmethod
    def _is_noise(qualifier: str, method: str) -> bool:
        """过滤噪音调用: logger / 工具类 / POJO getter/setter"""
        if qualifier in NOISE_QUALIFIERS:
            return True
        # POJO setter (set 后跟大写) — 但保留 set + 没大写 (可能是 Set.of 之类)
        if method.startswith("set") and len(method) > 3 and method[3].isupper():
            return True
        # POJO getter (get/is/has 后跟大写) — 链式取值, 不算调用关系
        for prefix in ("get", "is", "has"):
            if method.startswith(prefix) and len(method) > len(prefix) and method[len(prefix)].isupper():
                return True
        return False

    @staticmethod
    def _infer_layer(cls: ParsedClass) -> str:
        anns = cls.annotations
        name_lower = cls.name.lower()
        if "RestController" in anns or "Controller" in anns or name_lower.endswith("controller"):
            return "controller"
        if "Service" in anns or name_lower.endswith("service") or name_lower.endswith("serviceimpl"):
            return "service"
        if "Mapper" in anns or name_lower.endswith("mapper"):
            return "mapper"
        if "Repository" in anns or name_lower.endswith("dao") or name_lower.endswith("repository"):
            return "dao"
        return "other"

    def _resolve_invocation(
        self, caller_cls: ParsedClass, qualifier: str, method: str
    ) -> Optional[tuple[ParsedClass, ParsedMethod]]:
        """解析 qualifier.method() 的目标类和方法"""
        # 跳过 static / utility 调用 (Math.max, Objects.equals 等无意义追踪)
        if not qualifier:
            # 本类调用 this.foo() 或 直接 foo()
            if method in caller_cls.methods:
                return (caller_cls, caller_cls.methods[method])
            return None

        # 1. qualifier 是字段名 → 用字段类型
        if qualifier in caller_cls.fields:
            field_type = caller_cls.fields[qualifier]
            return self._lookup_class_method(caller_cls, field_type, method)

        # 2. qualifier 是 import 的类 (静态方法) → 跳过 (噪音)
        if qualifier in caller_cls.imports:
            fqn = caller_cls.imports[qualifier]
            if any(fqn.startswith(p) for p in EXTERNAL_PKG_PREFIXES):
                return None
            # 项目内 static
            return self._lookup_class_method(caller_cls, qualifier, method)

        # 3. qualifier 是参数名 → 暂不解析 (需要类型推断)
        # 4. 链式调用 a.b.c → 取最后一段, 暂不解析

        return None

    def _lookup_class_method(
        self, caller_cls: ParsedClass, type_simple_name: str, method: str
    ) -> Optional[tuple[ParsedClass, ParsedMethod]]:
        """通过类型 SimpleName 找到类 + 方法"""
        # 通过 import 解析 FQN
        target_fqn = caller_cls.imports.get(type_simple_name)
        # 跳过外部库
        if target_fqn and any(target_fqn.startswith(p) for p in EXTERNAL_PKG_PREFIXES):
            return None

        # 找文件
        target_file = None
        if target_fqn:
            target_file = self.index.fqn_to_file.get(target_fqn)
        if not target_file:
            target_file = self.index.class_to_file.get(type_simple_name)
        if not target_file:
            return None

        target_cls = self._load_class(target_file)
        if not target_cls:
            return None

        # 如果是接口, 找实现
        if target_cls.is_interface:
            # mapper 接口本身就是"实现" (有方法签名即可)
            layer = self._infer_layer(target_cls)
            if layer not in ("mapper",):
                impl_file = self.index.find_impl(target_cls.name) or self.index.find_impl(target_cls.fqn)
                if impl_file and impl_file != target_file:
                    impl_cls = self._load_class(impl_file)
                    if impl_cls:
                        target_cls = impl_cls

        # 找方法
        if method in target_cls.methods:
            return (target_cls, target_cls.methods[method])
        # 模糊匹配 (大小写)
        for k, v in target_cls.methods.items():
            if k.lower() == method.lower():
                return (target_cls, v)
        return None


def _extract_mapper_sql(xml_path: Path, method_name: str) -> Optional[str]:
    """从 mapper XML 提取与方法名对应的 SQL 片段"""
    try:
        content = xml_path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return None
    # 匹配 <select id="method_name" ...> ... </select> (支持 insert/update/delete)
    pattern = re.compile(
        rf'<(select|insert|update|delete)\s+[^>]*\bid\s*=\s*"{re.escape(method_name)}"[^>]*>'
        r'(.*?)'
        rf'</\1>',
        re.DOTALL,
    )
    m = pattern.search(content)
    if not m:
        return None
    tag = m.group(1)
    body = m.group(2).strip()
    return f"<{tag} id=\"{method_name}\">\n{body}\n</{tag}>"


# ─────────────────────────────────────────────────────────────
# 输出渲染
# ─────────────────────────────────────────────────────────────
def render_code_input(graph: CallGraph) -> str:
    """把调用链拼成给 worker 的代码输入 (Markdown) - (v1.9+) 支持多入口"""
    out = []
    out.append("# 调用链审查上下文 (call-graph-review)")
    out.append("")
    if len(graph.entries) == 1:
        out.append(f"**入口方法**: `{graph.entries[0]}`")
    else:
        out.append(f"**入口方法 ({len(graph.entries)} 个)**:")
        for e in graph.entries:
            out.append(f"  - `{e}`")
    out.append(f"**追踪深度**: {graph.depth}")
    out.append(f"**项目根**: `{graph.project_root}`")
    out.append("")

    # 统计
    out.append("## 调用链统计")
    out.append("")
    out.append(f"- 总方法数: {graph.stats.get('total_methods', 0)}")
    out.append(f"- 调用边数: {graph.stats.get('total_edges', 0)}")
    if len(graph.entries) > 1:
        out.append(f"- 共享方法数: **{graph.stats.get('shared_method_count', 0)}** "
                   f"(被 2+ 入口共享, 需重点审查跨入口副作用)")
        per_count = graph.stats.get("by_entry_node_count") or {}
        for e, c in per_count.items():
            out.append(f"  - `{e}`: {c} 个方法")
    by_layer = graph.stats.get("by_layer", {})
    layer_summary = ", ".join(f"{k}={v}" for k, v in by_layer.items() if v)
    if layer_summary:
        out.append(f"- 按层级: {layer_summary}")
    if graph.unresolved:
        out.append(f"- 未解析调用: {len(graph.unresolved)} 处 (可能涉及泛型/动态调用/外部库)")
    out.append("")

    # 多入口: 显式列出共享节点
    if len(graph.entries) > 1 and graph.shared_nodes:
        out.append("## ⚠️ 共享节点 (跨入口副作用风险点)")
        out.append("")
        out.append("以下方法被 2+ 入口调用, 业务行为必须同时满足所有入口的预期:")
        out.append("")
        for fqn in graph.shared_nodes:
            node = graph.nodes.get(fqn)
            origins = ", ".join(f"`{o}`" for o in (node.entry_origins if node else []))
            out.append(f"- `{fqn}` ← 来自: {origins}")
        out.append("")

    # 树状概览: 多入口时分别列每条
    out.append("## 调用链树")
    out.append("")
    out.append("```")
    out.extend(_render_tree(graph))
    out.append("```")
    out.append("")

    # 每个方法的代码块
    out.append("## 方法源码 (按调用顺序)")
    out.append("")
    order = _topo_order(graph)
    for fqn in order:
        node = graph.nodes[fqn]
        shared_mark = " ⚠️ 共享节点" if len(node.entry_origins) >= 2 else ""
        out.append(f"### `{node.fqn}`{shared_mark}")
        out.append("")
        out.append(f"- 层级: **{node.layer}**")
        out.append(f"- 文件: `{node.file_path}` (行 {node.start_line}-{node.end_line})")
        if node.callees:
            out.append(f"- 调用: {', '.join('`' + c + '`' for c in node.callees)}")
        if len(node.entry_origins) >= 2:
            out.append(f"- 来源入口: {', '.join('`' + o + '`' for o in node.entry_origins)}")
        if node.callers:
            out.append(f"- 被调用方: {', '.join('`' + c + '`' for c in node.callers)}")
        if node.notes:
            for n in node.notes:
                out.append(f"- {n}")
        out.append("")
        out.append("```java")
        # 带行号
        lines = node.code.split("\n")
        pad = len(str(node.end_line)) if node.end_line else 4
        for i, line in enumerate(lines):
            ln = node.start_line + i if node.start_line else (i + 1)
            out.append(f"{str(ln).rjust(pad)} | {line}")
        out.append("```")
        out.append("")

        # SQL 片段
        for sql in node.sql_refs:
            out.append("**关联 SQL**:")
            out.append("")
            out.append("```xml")
            out.append(sql)
            out.append("```")
            out.append("")

    if graph.unresolved:
        out.append("## 未解析的调用 (供参考)")
        out.append("")
        for u in graph.unresolved[:30]:
            out.append(f"- {u}")
        if len(graph.unresolved) > 30:
            out.append(f"- ... 还有 {len(graph.unresolved) - 30} 处")
        out.append("")

    return "\n".join(out)


def _render_tree(graph: CallGraph) -> list[str]:
    """渲染 ASCII 调用树 - (v1.9+) 多入口时分别列每棵树"""
    children: dict[str, list[str]] = {}
    for caller, callee in graph.edges:
        children.setdefault(caller, []).append(callee)

    lines = []

    def walk(fqn: str, prefix: str, is_last: bool, walk_visited: set[str]):
        if fqn in walk_visited:
            lines.append(f"{prefix}{'└── ' if is_last else '├── '}{fqn} (cyclic)")
            return
        walk_visited.add(fqn)
        connector = "└── " if is_last else "├── "
        node = graph.nodes.get(fqn)
        layer = f"  [{node.layer}]" if node else ""
        shared = " ⚠" if node and len(node.entry_origins) >= 2 else ""
        lines.append(f"{prefix}{connector}{fqn}{layer}{shared}")
        kids = children.get(fqn, [])
        for i, kid in enumerate(kids):
            ext = "    " if is_last else "│   "
            walk(kid, prefix + ext, i == len(kids) - 1, walk_visited)

    if len(graph.entries) <= 1:
        # 单入口模式 (向后兼容): 一棵树
        for entry in graph.entries:
            walk(entry, "", True, set())
    else:
        # 多入口模式: 每个入口独立一棵树
        for idx, entry in enumerate(graph.entries):
            if idx > 0:
                lines.append("")
            lines.append(f"# 入口 {idx + 1}: {entry}")
            walk(entry, "", True, set())

    return lines


def _topo_order(graph: CallGraph) -> list[str]:
    """按 BFS 顺序 (入口优先) 给出方法列表 - (v1.9+) 多入口共享 visited"""
    children: dict[str, list[str]] = {}
    for caller, callee in graph.edges:
        children.setdefault(caller, []).append(callee)

    order = []
    visited: set[str] = set()
    # 把所有入口都先入队 (按 entries 顺序)
    queue = list(graph.entries)
    while queue:
        n = queue.pop(0)
        if n in visited or n not in graph.nodes:
            continue
        visited.add(n)
        order.append(n)
        queue.extend(children.get(n, []))
    # 补上孤立节点
    for fqn in graph.nodes:
        if fqn not in visited:
            order.append(fqn)
    return order


def graph_to_json(graph: CallGraph) -> dict:
    return {
        "entries": graph.entries,
        "entry": graph.entry,                         # (v1.8 兼容) 第一个入口
        "project_root": graph.project_root,
        "depth": graph.depth,
        "stats": graph.stats,
        "nodes": {fqn: asdict(n) for fqn, n in graph.nodes.items()},
        "edges": graph.edges,
        "unresolved": graph.unresolved,
        "shared_nodes": graph.shared_nodes,
        "per_entry_subgraphs": graph.per_entry_subgraphs,
        "mermaid_diagram": graph_to_mermaid(graph),
    }


def graph_to_mermaid(graph: CallGraph) -> str:
    """生成 Mermaid flowchart - (v1.9+) 共享节点红框高亮"""
    lines = ["flowchart TD"]
    layer_color = {
        "controller": "stroke:#0969da,fill:#ddf4ff,stroke-width:2px",
        "service":    "stroke:#1a7f37,fill:#dafbe1,stroke-width:2px",
        "mapper":     "stroke:#bf8700,fill:#fff5d6,stroke-width:2px",
        "dao":        "stroke:#bf8700,fill:#fff5d6,stroke-width:2px",
        "other":      "stroke:#6e7681,fill:#eff1f3,stroke-width:2px",
    }
    # 共享节点用红粗框覆盖层级颜色
    shared_style = "stroke:#cf222e,stroke-width:4px,fill:#ffebe9"

    id_map = {}
    for i, fqn in enumerate(graph.nodes):
        id_map[fqn] = f"N{i}"

    is_multi_entry = len(graph.entries) > 1

    for fqn, node in graph.nodes.items():
        label = f"{node.class_name}.{node.method_name}"
        if node.layer in ("mapper", "dao") and node.sql_refs:
            label += " 📄"
        if is_multi_entry and len(node.entry_origins) >= 2:
            label += f" ⚠×{len(node.entry_origins)}"
        nid = id_map[fqn]
        # 入口节点用矩形, 其他用圆角
        if fqn in graph.entries:
            lines.append(f'    {nid}[/"{label}"\\]')
        else:
            lines.append(f'    {nid}["{label}"]')
        # 样式: 共享节点优先红框
        if is_multi_entry and len(node.entry_origins) >= 2:
            lines.append(f"    style {nid} {shared_style}")
        else:
            lines.append(f"    style {nid} {layer_color.get(node.layer, layer_color['other'])}")

    for caller, callee in graph.edges:
        ca = id_map.get(caller)
        ce = id_map.get(callee)
        if ca and ce:
            lines.append(f"    {ca} --> {ce}")

    return "\n".join(lines)


# ─────────────────────────────────────────────────────────────
# 入口
# ─────────────────────────────────────────────────────────────
def auto_detect_project_root(start: Path) -> Path:
    """从入口文件向上找项目根 (pom.xml / build.gradle / .git)"""
    current = start.resolve()
    if current.is_file():
        current = current.parent
    while current != current.parent:
        for marker in ("pom.xml", "build.gradle", "build.gradle.kts", ".git"):
            if (current / marker).exists():
                return current
        current = current.parent
    return start.parent if start.is_file() else start


def resolve_entry_from_file(file_path: Path, method_name: str) -> Optional[str]:
    """从文件路径 + 方法名 反推 FQN"""
    pc = parse_java_file(file_path)
    if not pc:
        return None
    return f"{pc.fqn}.{method_name}"


def main():
    parser = argparse.ArgumentParser(
        description="Java 调用链提取器 (Spring + MyBatis, v1.9+ 多入口)"
    )
    parser.add_argument("--entry", action="append", default=[],
                        help="入口方法 FQN, 如 com.xxx.PhotoController.uploadPhoto; "
                             "可重复指定多个 (上限 10), 多入口时构建合并调用链")
    parser.add_argument("--entries", default=None,
                        help="多入口便捷写法, 逗号分隔: A,B,C (与 --entry 互斥)")
    parser.add_argument("--project-root", type=Path,
                        help="项目根 (含 pom.xml/build.gradle), 不指定则自动探测")
    parser.add_argument("--entry-file", type=Path,
                        help="入口文件路径 (辅助探测 project root)")
    parser.add_argument("--depth", type=int, default=3,
                        help="追踪深度 (默认 3)")
    parser.add_argument("--max-nodes", type=int, default=100,
                        help="最大节点数 (默认 100, 多入口建议提高)")
    parser.add_argument("--output-dir", type=Path, required=True,
                        help="输出目录, 写入 call_graph.json + code-input.md")
    args = parser.parse_args()

    # 解析 entries: 支持 --entry (可重复) 或 --entries A,B,C
    if args.entry and args.entries:
        print("[ERROR] --entry 和 --entries 互斥, 请只用一种", file=sys.stderr)
        sys.exit(2)
    entries: list[str] = []
    if args.entries:
        entries = [e.strip() for e in args.entries.split(",") if e.strip()]
    elif args.entry:
        entries = list(args.entry)
    else:
        print("[ERROR] 必须指定至少一个入口: --entry com.xxx.Foo.bar", file=sys.stderr)
        sys.exit(2)

    # 去重保序
    seen = set()
    entries = [e for e in entries if not (e in seen or seen.add(e))]

    if len(entries) > 10:
        print(f"[ERROR] 入口数量超出上限 (10), 当前 {len(entries)} 个; 请拆分多次审查",
              file=sys.stderr)
        sys.exit(2)

    # 探测 project root
    project_root = args.project_root
    if not project_root:
        if args.entry_file:
            project_root = auto_detect_project_root(args.entry_file)
        else:
            project_root = Path.cwd()
    project_root = project_root.resolve()
    if not project_root.exists():
        print(f"[ERROR] 项目根不存在: {project_root}", file=sys.stderr)
        sys.exit(2)

    print(f"[INFO] 项目根: {project_root}", file=sys.stderr)
    print(f"[INFO] 入口 ({len(entries)} 个):", file=sys.stderr)
    for e in entries:
        print(f"  - {e}", file=sys.stderr)
    print(f"[INFO] 深度: {args.depth}, max-nodes: {args.max_nodes}", file=sys.stderr)

    builder = CallGraphBuilder(project_root, max_depth=args.depth, max_nodes=args.max_nodes)
    try:
        graph = builder.build_multi(entries)
    except (FileNotFoundError, RuntimeError, ValueError) as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        sys.exit(3)

    print(
        f"[INFO] 构建完成: {graph.stats['total_methods']} 方法 / "
        f"{graph.stats['total_edges']} 调用边 / "
        f"{graph.stats['unresolved_count']} 未解析 / "
        f"{graph.stats.get('shared_method_count', 0)} 共享节点",
        file=sys.stderr,
    )

    # 输出
    args.output_dir.mkdir(parents=True, exist_ok=True)
    json_path = args.output_dir / "call_graph.json"
    md_path = args.output_dir / "code-input.md"
    json_path.write_text(json.dumps(graph_to_json(graph), ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_code_input(graph), encoding="utf-8")

    print(f"[OK] 调用链: {json_path}", file=sys.stderr)
    print(f"[OK] 代码包: {md_path}", file=sys.stderr)


if __name__ == "__main__":
    main()
