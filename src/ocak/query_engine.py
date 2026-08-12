from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from tree_sitter import Node

from ocak.comment_parser import clean_comment
from ocak.diagnostics import Diagnostic
from ocak.models import FileDoc, ParameterDoc, SourceFile, SymbolDoc
from ocak.parser_pool import ParserPool


IMPORT_TYPES = {"import_declaration", "import_statement", "import_or_export", "preproc_include"}
EXPORT_TYPES = {"export_statement"}
WRAPPER_TYPES = {"decorated_definition", "export_statement", "ambient_declaration"}
COMMENT_TYPES = {"comment", "block_comment", "line_comment", "documentation_comment"}
VISIBILITIES = {"public", "private", "protected", "internal"}
MODIFIER_WORDS = {
    "abstract",
    "async",
    "const",
    "external",
    "final",
    "native",
    "override",
    "readonly",
    "sealed",
    "static",
    "synchronized",
    "volatile",
}

DEFINITION_TYPES = {
    "java": {
        "class_declaration": "class",
        "interface_declaration": "interface",
        "enum_declaration": "enum",
        "method_declaration": "method",
        "constructor_declaration": "constructor",
        "field_declaration": "field",
    },
    "python": {
        "class_definition": "class",
        "function_definition": "function",
    },
    "javascript": {
        "class_declaration": "class",
        "function_declaration": "function",
        "generator_function_declaration": "function",
        "method_definition": "method",
        "lexical_declaration": "variable",
        "variable_declaration": "variable",
    },
    "typescript": {
        "class_declaration": "class",
        "interface_declaration": "interface",
        "enum_declaration": "enum",
        "function_declaration": "function",
        "method_definition": "method",
        "type_alias_declaration": "type",
        "lexical_declaration": "variable",
        "variable_declaration": "variable",
    },
    "tsx": {
        "class_declaration": "class",
        "interface_declaration": "interface",
        "enum_declaration": "enum",
        "function_declaration": "function",
        "method_definition": "method",
        "type_alias_declaration": "type",
        "lexical_declaration": "variable",
        "variable_declaration": "variable",
    },
    "dart": {
        "class_definition": "class",
        "enum_declaration": "enum",
        "mixin_declaration": "type",
        "function_signature": "function",
    },
    "c": {
        "function_definition": "function",
        "declaration": "variable",
        "struct_specifier": "struct",
        "enum_specifier": "enum",
        "union_specifier": "type",
        "field_declaration": "field",
    },
    "cpp": {
        "function_definition": "function",
        "declaration": "variable",
        "class_specifier": "class",
        "struct_specifier": "struct",
        "enum_specifier": "enum",
        "field_declaration": "field",
    },
    "go": {
        "function_declaration": "function",
        "method_declaration": "method",
        "type_spec": "type",
        "var_declaration": "variable",
        "const_declaration": "constant",
    },
}


@dataclass(slots=True)
class Candidate:
    node: Node
    source_node: Node
    kind: str
    name: str


class QueryEngine:
    def __init__(self, parser_pool: ParserPool) -> None:
        self.parser_pool = parser_pool

    def extract(self, repository_path: Path, source_file: SourceFile) -> FileDoc:
        raw = source_file.path.read_bytes()
        text = raw.decode("utf-8", errors="replace")
        parser = self.parser_pool.parser_for(source_file.language)
        tree = parser.parse(raw)
        root = tree.root_node
        diagnostics: list[Diagnostic] = []
        parse_error_count = self._count_error_nodes(root)
        if parse_error_count:
            error_node = self._first_error_node(root)
            line = error_node.start_point[0] + 1 if error_node is not None else None
            column = error_node.start_point[1] + 1 if error_node is not None else None
            diagnostics.append(
                Diagnostic(
                    code="parse_error",
                    severity="warning",
                    message=f"{parse_error_count} parse error node(s)",
                    relative_path=source_file.relative_path,
                    line=line,
                    column=column,
                )
            )

        candidates = self._collect_candidates(root, raw, source_file.language)
        symbols = [
            self._symbol_from_candidate(candidate, raw, source_file)
            for candidate in candidates
        ]
        roots = self._build_hierarchy(symbols)

        return FileDoc(
            relative_path=source_file.relative_path,
            language=source_file.language,
            imports=self._collect_imports(root, raw),
            exports=self._collect_exports(root, raw),
            symbols=roots,
            parse_error_count=parse_error_count,
            source_line_count=max(1, text.count("\n") + (0 if text.endswith("\n") else 1)),
            source_text=text,
            source_byte_count=len(raw),
            diagnostics=diagnostics,
        )

    def _collect_candidates(self, root: Node, raw: bytes, language: str) -> list[Candidate]:
        rules = DEFINITION_TYPES[language]
        candidates: list[Candidate] = []
        for node in self._walk(root):
            if node.type not in rules:
                continue
            if self._is_nested_declarator_noise(node, language):
                continue
            name = self._name_for(node, raw, language)
            if not name:
                continue
            source_node = self._source_node(node)
            kind = self._kind_for(node, rules[node.type], language)
            candidates.append(Candidate(node=node, source_node=source_node, kind=kind, name=name))
        return candidates

    def _is_nested_declarator_noise(self, node: Node, language: str) -> bool:
        if language == "dart" and node.type == "function_signature":
            return node.parent is not None and node.parent.type not in {"program", "class_body", "method_signature"}
        if language in {"c", "cpp"} and node.type in {"declaration", "field_declaration"}:
            return self._contains_child_type(node, {"function_declarator", "pointer_declarator"})
        return False

    def _symbol_from_candidate(self, candidate: Candidate, raw: bytes, source_file: SourceFile) -> SymbolDoc:
        source_node = candidate.source_node
        node = candidate.node
        signature = self._signature_for(source_node, node, raw, source_file.language)
        documentation = self._documentation_for(source_node, node, raw, source_file.language)
        visibility, modifiers, annotations = self._modifiers_for(source_node, raw)
        parameters = self._parameters_for(node, signature or "", raw, source_file.language)
        return_type = self._return_type_for(node, raw, source_file.language)
        symbol_id = hashlib.sha1(
            f"{source_file.relative_path}:{candidate.name}:{source_node.start_byte}:{source_node.end_byte}".encode()
        ).hexdigest()[:16]
        end_node = self._symbol_end_node(source_node, node)
        return SymbolDoc(
            id=symbol_id,
            name=candidate.name,
            qualified_name=candidate.name,
            kind=candidate.kind,
            language=source_file.language,
            relative_path=source_file.relative_path,
            start_line=self._line_for_byte(raw, source_node.start_byte),
            end_line=self._line_for_byte(raw, end_node.end_byte),
            signature=signature,
            documentation=documentation,
            visibility=visibility,
            modifiers=modifiers,
            annotations=annotations,
            parameters=parameters,
            return_type=return_type,
            start_byte=source_node.start_byte,
            end_byte=end_node.end_byte,
        )

    def _build_hierarchy(self, symbols: list[SymbolDoc]) -> list[SymbolDoc]:
        for symbol in symbols:
            symbol.children = []
            symbol.parent_id = None

        for symbol in symbols:
            parents = [
                candidate
                for candidate in symbols
                if candidate is not symbol
                and candidate.start_byte <= symbol.start_byte
                and candidate.end_byte >= symbol.end_byte
            ]
            if parents:
                parent = min(parents, key=lambda item: item.end_byte - item.start_byte)
                symbol.parent_id = parent.id
                parent.children.append(symbol)

        roots = [symbol for symbol in symbols if symbol.parent_id is None]

        def qualify(symbol: SymbolDoc, prefix: str | None = None) -> None:
            symbol.qualified_name = f"{prefix}.{symbol.name}" if prefix else symbol.name
            symbol.children.sort(key=lambda item: (item.start_line, item.name))
            for child in symbol.children:
                qualify(child, symbol.qualified_name)

        for root in sorted(roots, key=lambda item: (item.start_line, item.name)):
            qualify(root)
        return sorted(roots, key=lambda item: (item.start_line, item.name))

    def _collect_imports(self, root: Node, raw: bytes) -> list[str]:
        imports: list[str] = []
        for node in self._walk(root):
            if node.type not in IMPORT_TYPES:
                continue
            text = self._text(node, raw).strip()
            if node.type == "import_or_export" and not text.startswith("import"):
                continue
            imports.append(text)
        return imports

    def _collect_exports(self, root: Node, raw: bytes) -> list[str]:
        return [self._text(node, raw).strip() for node in self._walk(root) if node.type in EXPORT_TYPES]

    def _documentation_for(self, source_node: Node, node: Node, raw: bytes, language: str) -> str | None:
        if language == "python":
            doc = self._python_docstring(node, raw)
            if doc:
                return clean_comment(doc, language)

        docs = self._preceding_doc_nodes(source_node, raw, language)
        if not docs:
            docs = self._leading_doc_inside(node, raw, language)
        if not docs:
            return None
        cleaned = [clean_comment(self._text(doc, raw), language) for doc in docs]
        return "\n".join(item for item in cleaned if item).strip() or None

    def _preceding_doc_nodes(self, node: Node, raw: bytes, language: str) -> list[Node]:
        docs: list[Node] = []
        previous = node.prev_named_sibling
        while previous is not None and self._is_doc_comment(previous, raw, language):
            boundary = docs[-1].start_byte if docs else node.start_byte
            between = raw[previous.end_byte:boundary].decode("utf-8", errors="replace")
            if between.strip():
                break
            docs.append(previous)
            previous = previous.prev_named_sibling
        docs.reverse()
        return docs

    def _leading_doc_inside(self, node: Node, raw: bytes, language: str) -> list[Node]:
        body = node.child_by_field_name("body")
        if body is None:
            return []
        for child in body.named_children:
            if self._is_doc_comment(child, raw, language):
                return [child]
            if child.type not in COMMENT_TYPES:
                return []
        return []

    def _python_docstring(self, node: Node, raw: bytes) -> str | None:
        body = node.child_by_field_name("body")
        if body is None:
            return None
        first = body.named_child(0) if body.named_child_count else None
        if first is not None and first.type == "string":
            return self._text(first, raw)
        if first is not None and first.type == "expression_statement" and first.named_child_count:
            child = first.named_child(0)
            if child.type == "string":
                return self._text(child, raw)
        return None

    def _is_doc_comment(self, node: Node, raw: bytes, language: str) -> bool:
        if node.type not in COMMENT_TYPES:
            return False
        text = self._text(node, raw).lstrip()
        if language == "dart":
            return text.startswith("///") or text.startswith("/**")
        if language == "go":
            return text.startswith("//") or text.startswith("/*")
        return text.startswith("/**") or text.startswith("/*!") or text.startswith("///") or text.startswith("//!")

    def _signature_for(self, source_node: Node, node: Node, raw: bytes, language: str) -> str | None:
        body = node.child_by_field_name("body")
        if body is not None:
            return raw[source_node.start_byte:body.start_byte].decode("utf-8", errors="replace").rstrip(" {:\n")
        if language == "dart" and node.type == "function_signature":
            return self._text(node, raw).strip()
        if node.type in {"field_declaration", "declaration"}:
            return self._text(source_node, raw).strip().rstrip(";")
        return self._text(source_node, raw).strip().rstrip(";")

    def _symbol_end_node(self, source_node: Node, node: Node) -> Node:
        if node.type == "function_signature":
            sibling = node.next_named_sibling
            if sibling is not None and sibling.type == "function_body":
                return sibling
            parent = node.parent
            if parent is not None and parent.type == "method_signature":
                sibling = parent.next_named_sibling
                if sibling is not None and sibling.type == "function_body":
                    return sibling
        return source_node

    def _parameters_for(self, node: Node, signature: str, raw: bytes, language: str) -> list[ParameterDoc]:
        param_node = node.child_by_field_name("parameters")
        if language == "go" and node.type == "method_declaration":
            lists = [child for child in node.children if child.type == "parameter_list"]
            param_node = lists[-1] if lists else param_node
        if param_node is not None:
            raw_params = self._inside_parentheses(self._text(param_node, raw))
        else:
            raw_params = self._inside_parentheses(signature)
        return [self._parse_parameter(part, language) for part in self._split_parameters(raw_params) if part.strip()]

    def _parse_parameter(self, raw_parameter: str, language: str) -> ParameterDoc:
        text = raw_parameter.strip()
        default = None
        if "=" in text:
            text, default = [part.strip() for part in text.split("=", 1)]
            default = default.strip("{}[]").strip()
        text = text.strip("{}[]").strip()
        if ":" in text and language in {"python", "typescript", "tsx", "javascript"}:
            name, type_text = [part.strip() for part in text.split(":", 1)]
            return ParameterDoc(name=name.lstrip("*"), type=type_text or None, default=default)
        tokens = text.replace("&", " & ").replace("*", " * ").split()
        if not tokens:
            return ParameterDoc(name=text, default=default)
        if language == "go" and len(tokens) >= 2:
            type_text = " ".join(tokens[1:]).replace("* ", "*")
            return ParameterDoc(name=tokens[0], type=type_text, default=default)
        if language in {"java", "dart"} and len(tokens) >= 2:
            return ParameterDoc(name=tokens[-1], type=" ".join(tokens[:-1]), default=default)
        if language in {"c", "cpp"} and len(tokens) >= 2:
            type_text = " ".join(tokens[:-1]).replace(" *", "*").replace(" &", "&")
            return ParameterDoc(name=tokens[-1], type=type_text, default=default)
        return ParameterDoc(name=tokens[-1], default=default)

    def _return_type_for(self, node: Node, raw: bytes, language: str) -> str | None:
        return_node = node.child_by_field_name("return_type")
        if return_node is not None:
            return self._text(return_node, raw).lstrip(":").strip() or None
        type_node = node.child_by_field_name("type")
        if type_node is not None and node.type in {"function_definition", "method_declaration", "function_declaration"}:
            return self._text(type_node, raw).strip() or None
        if language == "go":
            body = node.child_by_field_name("body")
            if body is not None:
                before_body = raw[node.start_byte:body.start_byte].decode("utf-8", errors="replace")
                after_params = before_body.rsplit(")", 1)
                if len(after_params) == 2:
                    value = after_params[1].strip()
                    return value or None
        return None

    def _modifiers_for(self, node: Node, raw: bytes) -> tuple[str | None, list[str], list[str]]:
        prefix = raw[node.start_byte:min(node.end_byte, node.start_byte + 300)].decode("utf-8", errors="replace")
        head = prefix.split("{", 1)[0].split("(", 1)[0]
        annotations = re.findall(r"@\w+(?:\([^)]*\))?", head)
        words = set(re.findall(r"\b[A-Za-z_]\w*\b", head))
        visibility = next((item for item in sorted(VISIBILITIES) if item in words), None)
        modifiers = sorted(word for word in words if word in MODIFIER_WORDS)
        return visibility, modifiers, annotations

    def _name_for(self, node: Node, raw: bytes, language: str) -> str | None:
        named = node.child_by_field_name("name")
        if named is not None:
            return self._text(named, raw).strip()

        if node.type in {"function_definition", "declaration", "field_declaration"}:
            declarator = node.child_by_field_name("declarator")
            name = self._name_from_declarator(declarator, raw) if declarator is not None else None
            if name:
                return name

        if node.type in {"lexical_declaration", "variable_declaration", "var_declaration", "const_declaration"}:
            return self._first_identifier(node, raw)
        if node.type == "type_spec":
            return self._first_identifier(node, raw)
        return self._first_identifier(node, raw)

    def _name_from_declarator(self, node: Node | None, raw: bytes) -> str | None:
        if node is None:
            return None
        direct = node.child_by_field_name("declarator")
        if direct is not None:
            nested = self._name_from_declarator(direct, raw)
            if nested:
                return nested
        if node.type in {"identifier", "field_identifier", "type_identifier"}:
            return self._text(node, raw).strip()
        for child in node.named_children:
            if child.type in {"identifier", "field_identifier", "type_identifier"}:
                return self._text(child, raw).strip()
            nested = self._name_from_declarator(child, raw)
            if nested:
                return nested
        return None

    def _first_identifier(self, node: Node, raw: bytes) -> str | None:
        for child in self._walk(node):
            if child.type in {"identifier", "type_identifier", "property_identifier", "field_identifier"}:
                return self._text(child, raw).strip()
        return None

    def _source_node(self, node: Node) -> Node:
        parent = node.parent
        if parent is not None and parent.type in WRAPPER_TYPES:
            return parent
        if node.type == "type_spec" and parent is not None and parent.type == "type_declaration":
            return parent
        return node

    def _kind_for(self, node: Node, default: str, language: str) -> str:
        if language == "python" and node.type == "function_definition" and self._has_ancestor(node, "class_definition"):
            return "method"
        return default

    def _has_ancestor(self, node: Node, ancestor_type: str) -> bool:
        parent = node.parent
        while parent is not None:
            if parent.type == ancestor_type:
                return True
            parent = parent.parent
        return False

    def _count_error_nodes(self, node: Node) -> int:
        count = 0
        stack = [node]
        while stack:
            current = stack.pop()
            count += int(current.is_error or current.is_missing or current.type == "ERROR")
            stack.extend(current.children)
        return count

    def _first_error_node(self, node: Node) -> Node | None:
        for current in self._walk(node):
            if current.is_error or current.is_missing or current.type == "ERROR":
                return current
        return None

    def _walk(self, node: Node) -> Iterable[Node]:
        stack = [node]
        while stack:
            current = stack.pop()
            yield current
            stack.extend(reversed(current.children))

    def _text(self, node: Node, raw: bytes) -> str:
        return raw[node.start_byte:node.end_byte].decode("utf-8", errors="replace")

    def _line_for_byte(self, raw: bytes, byte_offset: int) -> int:
        return raw.count(b"\n", 0, max(0, byte_offset)) + 1

    def _contains_child_type(self, node: Node, types: set[str]) -> bool:
        stack = list(node.named_children)
        while stack:
            current = stack.pop()
            if current.type in types:
                return True
            stack.extend(current.named_children)
        return False

    def _inside_parentheses(self, text: str) -> str:
        start = text.find("(")
        if start < 0:
            return ""
        depth = 0
        for index in range(start, len(text)):
            char = text[index]
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    return text[start + 1:index]
        return text[start + 1:]

    def _split_parameters(self, text: str) -> list[str]:
        parts: list[str] = []
        depth = 0
        current: list[str] = []
        pairs = {"(": ")", "[": "]", "{": "}", "<": ">"}
        closing = set(pairs.values())
        for char in text:
            if char in pairs:
                depth += 1
            elif char in closing and depth:
                depth -= 1
            if char == "," and depth == 0:
                parts.append("".join(current).strip())
                current = []
            else:
                current.append(char)
        if current:
            parts.append("".join(current).strip())
        return parts
