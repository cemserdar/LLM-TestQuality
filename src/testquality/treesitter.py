"""C#, Java, JavaScript ve TypeScript için tree-sitter tabanlı karmaşıklık ölçümü ve mutantlar.

Python için `ast` modülü kullanılır (bkz. `static.py`, `mutation.py`); diğer diller burada,
tek bir dil bağımsız sözdizimi ağacı gezgini ile işlenir.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from pathlib import Path

import tree_sitter_c_sharp
import tree_sitter_java
import tree_sitter_javascript
import tree_sitter_typescript
from tree_sitter import Language, Node, Parser, Tree

from .languages import Lang
from .mutation import Mutant
from .static import FunctionMetric


@cache
def _parser(lang: Lang, tsx: bool = False) -> Parser:
    capsule: object
    if lang is Lang.csharp:
        capsule = tree_sitter_c_sharp.language()
    elif lang is Lang.java:
        capsule = tree_sitter_java.language()
    elif lang is Lang.javascript:
        capsule = tree_sitter_javascript.language()
    elif lang is Lang.typescript:
        capsule = (
            tree_sitter_typescript.language_tsx()
            if tsx
            else tree_sitter_typescript.language_typescript()
        )
    else:
        raise ValueError(f"tree-sitter bu dili işlemiyor: {lang}")
    return Parser(Language(capsule))


def parse(source: str, lang: Lang, path: Path | None = None) -> Tree:
    tsx = path is not None and path.suffix.lower() == ".tsx"
    return _parser(lang, tsx).parse(source.encode("utf-8"))


def first_error(tree: Tree) -> str | None:
    if not tree.root_node.has_error:
        return None
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        if node.type == "ERROR" or node.is_missing:
            return f"çözümlenemeyen sözdizimi (satır {node.start_point[0] + 1})"
        stack.extend(reversed([c for c in node.children if c.has_error or c.is_missing]))
    return "çözümlenemeyen sözdizimi"  # pragma: no cover - has_error her zaman bir düğüm gösterir


# --- karmaşıklık ---------------------------------------------------------------

_FUNCTIONS = {
    "method_declaration",
    "constructor_declaration",
    "local_function_statement",
    "operator_declaration",
    "accessor_declaration",
    "function_declaration",
    "generator_function_declaration",
    "method_definition",
}
# İsimsiz fonksiyonlar yalnızca bir değişkene atanmışsa ayrı ölçülür (`const f = () => ...`);
# aksi halde (LINQ lambda'ları, callback'ler) içinde bulundukları fonksiyona sayılır.
_ANONYMOUS = {"arrow_function", "function_expression", "function"}

_BRANCHES = {
    "if_statement",
    "for_statement",
    "for_in_statement",
    "foreach_statement",
    "enhanced_for_statement",
    "while_statement",
    "do_statement",
    "catch_clause",
    "conditional_expression",
    "ternary_expression",
    "switch_case",
    "switch_expression_arm",
    "case_switch_label",
}
_BOOL_OPS = {"&&", "||", "??"}


def _is_function(node: Node) -> bool:
    if node.type in _FUNCTIONS:
        return True
    return (
        node.type in _ANONYMOUS
        and node.parent is not None
        and (node.parent.type in ("variable_declarator", "public_field_definition", "pair"))
    )


def _name(node: Node) -> str:
    name = node.child_by_field_name("name")
    if name is None and node.parent is not None:
        name = node.parent.child_by_field_name("name") or node.parent.child_by_field_name("key")
    return name.text.decode() if name is not None and name.text else "<anonim>"


def _is_branch(node: Node) -> bool:
    if node.type in _BRANCHES:
        return True
    if node.type == "switch_section":  # C#: `default:` dalı sayılmaz
        return not any(
            c.type == "default_switch_label" or c.type == "default" for c in node.children
        )
    if node.type == "switch_label":  # Java
        return not any(c.type == "default" for c in node.children)
    if node.type == "binary_expression":
        op = node.child_by_field_name("operator")
        return op is not None and op.type in _BOOL_OPS
    return False


def _complexity(func: Node) -> int:
    value = 1
    stack = list(func.children)
    while stack:
        node = stack.pop()
        if _is_function(node):
            continue  # iç içe fonksiyonlar ayrı ölçülür
        if _is_branch(node):
            value += 1
        stack.extend(node.children)
    return value


def function_metrics(tree: Tree) -> list[FunctionMetric]:
    metrics: list[FunctionMetric] = []
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        if _is_function(node):
            start, end = node.start_point[0] + 1, node.end_point[0] + 1
            metrics.append(FunctionMetric(_name(node), start, _complexity(node), end - start + 1))
        stack.extend(node.children)
    return sorted(metrics, key=lambda m: m.line)


def count_loc(source: str) -> int:
    count, in_block = 0, False
    for raw in source.splitlines():
        line = raw.strip()
        if in_block:
            in_block = "*/" not in line
            continue
        if not line or line.startswith("//"):
            continue
        if line.startswith("/*"):
            in_block = "*/" not in line
            continue
        count += 1
    return count


# --- mutantlar -----------------------------------------------------------------

_OP_SWAP = {
    "+": "-",
    "-": "+",
    "*": "/",
    "/": "*",
    "%": "*",
    "<": "<=",
    "<=": "<",
    ">": ">=",
    ">=": ">",
    "==": "!=",
    "!=": "==",
    "===": "!==",
    "!==": "===",
    "&&": "||",
    "||": "&&",
    "+=": "-=",
    "-=": "+=",
    "*=": "/=",
    "/=": "*=",
}
_STRINGS = {
    "string",
    "string_literal",
    "template_string",
    "interpolated_string_expression",
    "verbatim_string_literal",
    "raw_string_literal",
    "character_literal",
    "text_block",
}
_INTEGERS = {"integer_literal", "decimal_integer_literal", "number"}
_SKIP_PARENTS = {
    "attribute",
    "attribute_list",
    "annotation",
    "marker_annotation",
    "enum_member_declaration",
    "enum_constant",
    "case_switch_label",
    "switch_label",
    "switch_case",
    "constant_pattern",
    "import_statement",
    "using_directive",
    "array_rank_specifier",
}


@dataclass(frozen=True)
class Edit:
    start: int
    end: int
    replacement: bytes


def _in_skipped_context(node: Node) -> bool:
    parent = node.parent
    while parent is not None:
        if parent.type in _SKIP_PARENTS:
            return True
        parent = parent.parent
    return False


def _string_operand(node: Node) -> bool:
    return any(
        c.type in _STRINGS
        for c in (node.child_by_field_name("left"), node.child_by_field_name("right"))
        if c is not None
    )


def _sites(tree: Tree) -> list[tuple[Edit, int, str]]:
    sites: list[tuple[Edit, int, str]] = []
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        stack.extend(reversed(node.children))
        line = node.start_point[0] + 1
        op = node.child_by_field_name("operator")
        if (
            op is not None
            and node.type
            in ("binary_expression", "assignment_expression", "augmented_assignment_expression")
            and op.type in _OP_SWAP
            and not (op.type in ("+", "+=") and _string_operand(node))
        ):
            new = _OP_SWAP[op.type]
            sites.append(
                (Edit(op.start_byte, op.end_byte, new.encode()), line, f"`{op.type}` -> `{new}`")
            )
            continue
        if node.type in ("unary_expression", "prefix_unary_expression"):
            first = node.children[0] if node.children else None
            operand = node.child_by_field_name("operand") or (
                node.children[1] if len(node.children) > 1 else None
            )
            if first is not None and first.type == "!" and operand is not None and operand.text:
                sites.append(
                    (Edit(node.start_byte, node.end_byte, operand.text), line, "`!` kaldırıldı")
                )
            continue
        if node.type in ("true", "false", "boolean_literal") and node.is_named:
            text = (node.text or b"").decode()
            if text in ("true", "false"):
                new = "false" if text == "true" else "true"
                sites.append(
                    (
                        Edit(node.start_byte, node.end_byte, new.encode()),
                        line,
                        f"`{text}` -> `{new}`",
                    )
                )
            continue
        if node.type in _INTEGERS and not _in_skipped_context(node):
            text = (node.text or b"").decode()
            if text.isdigit():
                new = str(int(text) + 1)
                sites.append(
                    (
                        Edit(node.start_byte, node.end_byte, new.encode()),
                        line,
                        f"`{text}` -> `{new}`",
                    )
                )
    return sites


def find_mutants(source: str, lang: Lang, path: Path | None = None) -> list[Mutant]:
    sites = _sites(parse(source, lang, path))
    return [Mutant(i, line, desc) for i, (_, line, desc) in enumerate(sites)]


def mutate(source: str, index: int, lang: Lang, path: Path | None = None) -> str:
    sites = _sites(parse(source, lang, path))
    if not 0 <= index < len(sites):
        raise IndexError(index)
    edit = sites[index][0]
    data = source.encode("utf-8")
    return (data[: edit.start] + edit.replacement + data[edit.end :]).decode("utf-8")
