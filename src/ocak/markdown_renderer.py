from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path

from ocak.comment_parser import ParsedDocumentation, parse_documentation
from ocak.diagnostics import Diagnostic
from ocak.models import ExportResult, FileDoc, ParameterDoc, SkippedFile, SymbolDoc


class MarkdownRenderer:
    def render(
        self,
        result: ExportResult,
        doc_type: str = "classic",
        preserve_nesting: bool = False,
        max_expansion_ratio: float | None = None,
    ) -> None:
        result.output_path.mkdir(parents=True, exist_ok=True)
        if doc_type == "json":
            if preserve_nesting:
                self._render_nested_json(result, max_expansion_ratio)
            else:
                self._render_json(result, max_expansion_ratio)
            return
        if doc_type == "compact":
            self._render_compact(result, max_expansion_ratio)
            return
        if doc_type != "classic":
            raise ValueError(f"Unsupported doc_type: {doc_type}")
        self._render_file_pages(result, max_expansion_ratio)
        self._render_directory_indexes(result)
        self._render_readme(result)
        self._render_coverage(result)
        self._render_languages(result)
        self._render_symbol_reports(result)

    def _render_file_pages(self, result: ExportResult, max_expansion_ratio: float | None) -> None:
        for file_doc in result.files:
            target = result.output_path / f"{file_doc.relative_path}.md"
            target.parent.mkdir(parents=True, exist_ok=True)
            page = self._file_page(file_doc)
            if self._should_use_source(file_doc, page, max_expansion_ratio):
                page = self._source_page(file_doc)
            target.write_text(page, encoding="utf-8")

    def _file_page(self, file_doc: FileDoc) -> str:
        status = "Partial" if file_doc.parse_error_count else "Complete"
        lines = [
            f"# `{file_doc.relative_path}`",
            "",
            f"- Language: {file_doc.language}",
            f"- Parse status: {status}",
            f"- Source lines: {file_doc.source_line_count}",
            "",
        ]
        if file_doc.imports:
            lines.extend(["## Imports", ""])
            lines.extend(f"- `{item}`" for item in file_doc.imports)
            lines.append("")
        if file_doc.exports:
            lines.extend(["## Exports", ""])
            lines.extend(f"- `{item}`" for item in file_doc.exports)
            lines.append("")
        lines.extend(["## Symbols", ""])
        if not file_doc.symbols:
            lines.extend(["No symbols extracted.", ""])
        for symbol in file_doc.symbols:
            self._append_symbol(lines, symbol, file_doc.language, depth=3)
        return "\n".join(lines).rstrip() + "\n"

    def _source_page(self, file_doc: FileDoc) -> str:
        return "\n".join(
            [
                f"# `{file_doc.relative_path}`",
                "",
                f"- Language: {file_doc.language}",
                "- Representation: Source fallback",
                f"- Source lines: {file_doc.source_line_count}",
                "",
                "```" + file_doc.language,
                file_doc.source_text.rstrip(),
                "```",
                "",
            ]
        )

    def _append_symbol(self, lines: list[str], symbol: SymbolDoc, language: str, depth: int) -> None:
        heading = "#" * depth
        lines.extend(
            [
                f"{heading} `{symbol.name}`",
                "",
                f"**Kind:** {symbol.kind.title()}  ",
                f"**Source:** Lines {symbol.start_line}-{symbol.end_line}",
                "",
            ]
        )
        if symbol.visibility:
            lines.extend([f"**Visibility:** {symbol.visibility.title()}", ""])
        if symbol.modifiers:
            lines.extend([f"**Modifiers:** {', '.join(symbol.modifiers)}", ""])
        if symbol.annotations:
            lines.extend([f"**Annotations:** {', '.join(symbol.annotations)}", ""])
        doc = parse_documentation(symbol.documentation)
        if symbol.documentation and doc.description:
            lines.extend([doc.description, ""])
            self._append_doc_fields(lines, doc)
        if symbol.signature:
            subheading = "#### Signature" if depth <= 3 else f"{'#' * min(depth + 1, 6)} Signature"
            lines.extend(
                [
                    subheading,
                    "",
                    f"```{language}",
                    symbol.signature.strip(),
                    "```",
                    "",
                ]
            )
        if symbol.parameters:
            subheading = "#### Parameters" if depth <= 3 else f"{'#' * min(depth + 1, 6)} Parameters"
            lines.extend([subheading, ""])
            lines.extend(["| Parameter | Type | Description |", "| --- | --- | --- |"])
            for param in symbol.parameters:
                description = doc.parameters.get(param.name, "")
                lines.append(f"| `{param.name}` | `{param.type or ''}` | {description} |")
            lines.append("")
        for child in symbol.children:
            self._append_symbol(lines, child, language, depth=min(depth + 1, 6))

    def _append_doc_fields(self, lines: list[str], doc: ParsedDocumentation) -> None:
        if doc.returns:
            lines.extend([f"**Returns:** {doc.returns}", ""])
        if doc.throws:
            lines.extend([f"**Throws:** {', '.join(doc.throws)}", ""])
        if doc.deprecated:
            lines.extend([f"**Deprecated:** {doc.deprecated}", ""])
        if doc.since:
            lines.extend([f"**Since:** {doc.since}", ""])
        if doc.author:
            lines.extend([f"**Author:** {doc.author}", ""])
        if doc.see_also:
            lines.extend([f"**See also:** {', '.join(doc.see_also)}", ""])

    def _render_directory_indexes(self, result: ExportResult) -> None:
        dirs: set[Path] = {Path(".")}
        files_by_dir: dict[Path, list[FileDoc]] = defaultdict(list)
        for file_doc in result.files:
            rel = Path(file_doc.relative_path)
            files_by_dir[rel.parent].append(file_doc)
            current = rel.parent
            dirs.add(current)
            while current != Path("."):
                current = current.parent
                dirs.add(current)

        for directory in dirs:
            target_dir = result.output_path if directory == Path(".") else result.output_path / directory
            target_dir.mkdir(parents=True, exist_ok=True)
            child_dirs = sorted(d for d in dirs if d.parent == directory and d != directory)
            lines = [f"# `{'.' if directory == Path('.') else directory.as_posix()}`", ""]
            if child_dirs:
                lines.extend(["## Directories", ""])
                lines.extend(f"- [`{d.name}`]({d.name}/_index.md)" for d in child_dirs)
                lines.append("")
            if files_by_dir.get(directory):
                lines.extend(["## Files", ""])
                for file_doc in sorted(files_by_dir[directory], key=lambda item: item.relative_path):
                    name = Path(file_doc.relative_path).name
                    lines.append(f"- [`{name}`]({name}.md)")
                    for symbol in file_doc.symbols:
                        lines.append(f"  - `{symbol.qualified_name}` ({symbol.kind})")
                lines.append("")
            (target_dir / "_index.md").write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")

    def _render_readme(self, result: ExportResult) -> None:
        language_counts = Counter(file.language for file in result.files)
        symbol_counts = Counter(symbol.kind for file in result.files for symbol in file.all_symbols())
        lines = [
            f"# {result.repository_path.name} Documentation",
            "",
            f"- Export timestamp: {result.exported_at.isoformat()}",
            f"- Parsed files: {result.parsed_file_count}",
            f"- Partially parsed files: {result.partially_parsed_file_count}",
            f"- Skipped files: {result.skipped_file_count}",
            "",
            "## Languages",
            "",
        ]
        lines.extend(f"- {language}: {count}" for language, count in sorted(language_counts.items()))
        lines.extend(["", "## Symbol Counts", ""])
        lines.extend(f"- {kind}: {count}" for kind, count in sorted(symbol_counts.items()))
        lines.extend(["", "## Navigation", "", "- [Coverage](coverage.md)", "- [Languages](languages.md)", "- [Source index](_index.md)"])
        (result.output_path / "README.md").write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")

    def _render_coverage(self, result: ExportResult) -> None:
        documented = sum(1 for file in result.files for symbol in file.all_symbols() if symbol.documentation)
        undocumented = sum(1 for file in result.files for symbol in file.all_symbols() if not symbol.documentation)
        lines = [
            "# Coverage",
            "",
            f"- Supported files: {len(result.files)}",
            f"- Unsupported/skipped files: {result.skipped_file_count}",
            f"- Parsed files: {result.parsed_file_count}",
            f"- Partially parsed files: {result.partially_parsed_file_count}",
            f"- Documented symbols: {documented}",
            f"- Undocumented symbols: {undocumented}",
            f"- Parse error totals: {sum(file.parse_error_count for file in result.files)}",
            "",
            "## Skipped Files",
            "",
        ]
        if result.skipped_files:
            lines.extend(f"- `{item.relative_path}` [{item.reason_code}]: {item.reason}" for item in result.skipped_files)
        else:
            lines.append("None.")
        lines.extend(["", "## Diagnostics", ""])
        if result.diagnostics:
            lines.extend(
                f"- {diag.severity.upper()} [{diag.code}] `{diag.relative_path}`{self._diagnostic_location(diag)}: {diag.message}"
                for diag in result.diagnostics
            )
        else:
            lines.append("None.")
        (result.output_path / "coverage.md").write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")

    def _render_languages(self, result: ExportResult) -> None:
        counts = Counter(file.language for file in result.files)
        lines = ["# Languages", ""]
        for pack in result.language_packs:
            lines.extend(
                [
                    f"## {pack.display_name}",
                    "",
                    f"- Language key: `{pack.language}`",
                    f"- Grammar version: {pack.grammar_version}",
                    f"- Query-pack version: {pack.query_pack_version}",
                    f"- Documentation grammar: {pack.documentation_grammar or 'plain'}",
                    f"- File count: {counts.get(pack.language, 0)}",
                    "- Limitation: syntactic extraction only; no type checking or dependency resolution.",
                    "",
                ]
            )
        (result.output_path / "languages.md").write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")

    def _render_symbol_reports(self, result: ExportResult) -> None:
        symbol_dir = result.output_path / "symbols"
        symbol_dir.mkdir(parents=True, exist_ok=True)
        groups = {
            "classes.md": {"class", "struct"},
            "interfaces.md": {"interface"},
            "functions.md": {"function", "method", "constructor"},
            "types.md": {"enum", "type", "variable", "constant", "field"},
        }
        all_symbols = [symbol for file in result.files for symbol in file.all_symbols()]
        for filename, kinds in groups.items():
            lines = [f"# {filename.removesuffix('.md').title()}", ""]
            matches = [symbol for symbol in all_symbols if symbol.kind in kinds]
            if matches:
                lines.extend(
                    f"- `{symbol.qualified_name}` in `{symbol.relative_path}` lines {symbol.start_line}-{symbol.end_line}"
                    for symbol in sorted(matches, key=lambda item: item.qualified_name)
                )
            else:
                lines.append("None.")
            (symbol_dir / filename).write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")

    def _render_json(self, result: ExportResult, max_expansion_ratio: float | None) -> None:
        payload = {
            "schema": "ocak-json-v1",
            "repository": result.repository_path.name,
            "repository_path": result.repository_path.as_posix(),
            "exported_at": result.exported_at.isoformat(),
            "summary": {
                "supported_files": len(result.files),
                "parsed_files": result.parsed_file_count,
                "partially_parsed_files": result.partially_parsed_file_count,
                "skipped_files": result.skipped_file_count,
                "documented_symbols": sum(
                    1 for file in result.files for symbol in file.all_symbols() if symbol.documentation
                ),
                "undocumented_symbols": sum(
                    1 for file in result.files for symbol in file.all_symbols() if not symbol.documentation
                ),
                "parse_error_total": sum(file.parse_error_count for file in result.files),
            },
            "files": [self._file_to_json(file_doc, max_expansion_ratio) for file_doc in result.files],
            "skipped_files": [
                self._skipped_file_to_json(skipped)
                for skipped in result.skipped_files
            ],
            "diagnostics": [self._diagnostic_to_json(diagnostic, include_path=True) for diagnostic in result.diagnostics],
            "language_packs": [
                {
                    "language": pack.language,
                    "display_name": pack.display_name,
                    "extensions": list(pack.extensions),
                    "grammar_version": pack.grammar_version,
                    "query_pack_version": pack.query_pack_version,
                    "documentation_grammar": pack.documentation_grammar,
                }
                for pack in result.language_packs
            ],
        }
        (result.output_path / "documentation.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def _render_nested_json(self, result: ExportResult, max_expansion_ratio: float | None) -> None:
        for file_doc in result.files:
            target = result.output_path / f"{file_doc.relative_path}.json"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                json.dumps(self._file_to_json(file_doc, max_expansion_ratio), ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        self._render_json_directory_indexes(result)
        root_payload = {
            "schema": "ocak-json-nested-v1",
            "repository": result.repository_path.name,
            "repository_path": result.repository_path.as_posix(),
            "exported_at": result.exported_at.isoformat(),
            "summary": {
                "supported_files": len(result.files),
                "parsed_files": result.parsed_file_count,
                "partially_parsed_files": result.partially_parsed_file_count,
                "skipped_files": result.skipped_file_count,
                "documented_symbols": sum(
                    1 for file in result.files for symbol in file.all_symbols() if symbol.documentation
                ),
                "undocumented_symbols": sum(
                    1 for file in result.files for symbol in file.all_symbols() if not symbol.documentation
                ),
                "parse_error_total": sum(file.parse_error_count for file in result.files),
            },
            "root_index": "_index.json",
            "files": [
                {
                    "path": file_doc.relative_path,
                    "json_path": f"{file_doc.relative_path}.json",
                    "language": file_doc.language,
                    "parse_error_count": file_doc.parse_error_count,
                    "symbol_count": len(file_doc.all_symbols()),
                }
                for file_doc in result.files
            ],
            "skipped_files": [
                self._skipped_file_to_json(skipped)
                for skipped in result.skipped_files
            ],
            "diagnostics": [self._diagnostic_to_json(diagnostic, include_path=True) for diagnostic in result.diagnostics],
            "language_packs": [
                {
                    "language": pack.language,
                    "display_name": pack.display_name,
                    "extensions": list(pack.extensions),
                    "grammar_version": pack.grammar_version,
                    "query_pack_version": pack.query_pack_version,
                    "documentation_grammar": pack.documentation_grammar,
                }
                for pack in result.language_packs
            ],
        }
        (result.output_path / "documentation.json").write_text(
            json.dumps(root_payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def _render_json_directory_indexes(self, result: ExportResult) -> None:
        dirs: set[Path] = {Path(".")}
        files_by_dir: dict[Path, list[FileDoc]] = defaultdict(list)
        for file_doc in result.files:
            rel = Path(file_doc.relative_path)
            files_by_dir[rel.parent].append(file_doc)
            current = rel.parent
            dirs.add(current)
            while current != Path("."):
                current = current.parent
                dirs.add(current)

        for directory in dirs:
            target_dir = result.output_path if directory == Path(".") else result.output_path / directory
            target_dir.mkdir(parents=True, exist_ok=True)
            child_dirs = sorted(d for d in dirs if d.parent == directory and d != directory)
            payload = {
                "schema": "ocak-json-index-v1",
                "path": "." if directory == Path(".") else directory.as_posix(),
                "directories": [
                    {
                        "name": child.name,
                        "path": child.as_posix(),
                        "index_path": f"{child.as_posix()}/_index.json",
                    }
                    for child in child_dirs
                ],
                "files": [
                    {
                        "name": Path(file_doc.relative_path).name,
                        "path": file_doc.relative_path,
                        "json_path": f"{file_doc.relative_path}.json",
                        "language": file_doc.language,
                        "parse_error_count": file_doc.parse_error_count,
                        "symbols": [
                            {
                                "name": symbol.name,
                                "qualified_name": symbol.qualified_name,
                                "kind": symbol.kind,
                                "start_line": symbol.start_line,
                                "end_line": symbol.end_line,
                            }
                            for symbol in file_doc.symbols
                        ],
                    }
                    for file_doc in sorted(files_by_dir[directory], key=lambda item: item.relative_path)
                ],
            }
            (target_dir / "_index.json").write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )

    def _file_to_json(self, file_doc: FileDoc, max_expansion_ratio: float | None = None) -> dict[str, object]:
        payload: dict[str, object] = {
            "path": file_doc.relative_path,
            "language": file_doc.language,
            "line_count": file_doc.source_line_count,
            "parse_error_count": file_doc.parse_error_count,
            "source_byte_count": file_doc.source_byte_count,
            "representation": "documentation",
            "imports": file_doc.imports,
            "exports": file_doc.exports,
            "symbols": [self._symbol_to_json(symbol) for symbol in file_doc.symbols],
            "diagnostics": [
                self._diagnostic_to_json(diagnostic, include_path=True)
                for diagnostic in file_doc.diagnostics
            ],
        }
        rendered = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        if self._should_use_source(file_doc, rendered, max_expansion_ratio):
            return {
                "path": file_doc.relative_path,
                "language": file_doc.language,
                "line_count": file_doc.source_line_count,
                "parse_error_count": file_doc.parse_error_count,
                "source_byte_count": file_doc.source_byte_count,
                "representation": "source",
                "reason": "generated documentation exceeded max expansion ratio",
                "source": file_doc.source_text,
                "diagnostics": [
                    self._diagnostic_to_json(diagnostic, include_path=True)
                    for diagnostic in file_doc.diagnostics
                ],
            }
        return payload

    def _diagnostic_to_json(self, diagnostic: Diagnostic, include_path: bool) -> dict[str, object]:
        payload: dict[str, object] = {
            "code": diagnostic.code,
            "severity": diagnostic.severity,
            "message": diagnostic.message,
        }
        if include_path:
            payload["path"] = diagnostic.relative_path
        if diagnostic.line is not None:
            payload["line"] = diagnostic.line
        if diagnostic.column is not None:
            payload["column"] = diagnostic.column
        return payload

    def _skipped_file_to_json(self, skipped: SkippedFile) -> dict[str, str]:
        return {
            "path": skipped.relative_path,
            "reason_code": skipped.reason_code,
            "reason": skipped.reason,
        }

    def _symbol_to_json(self, symbol: SymbolDoc) -> dict[str, object]:
        return {
            "id": symbol.id,
            "name": symbol.name,
            "qualified_name": symbol.qualified_name,
            "kind": symbol.kind,
            "language": symbol.language,
            "path": symbol.relative_path,
            "start_line": symbol.start_line,
            "end_line": symbol.end_line,
            "signature": symbol.signature,
            "documentation": symbol.documentation,
            "visibility": symbol.visibility,
            "modifiers": symbol.modifiers,
            "annotations": symbol.annotations,
            "parameters": [self._parameter_to_json(parameter) for parameter in symbol.parameters],
            "return_type": symbol.return_type,
            "parse_warnings": symbol.parse_warnings,
            "children": [self._symbol_to_json(child) for child in symbol.children],
        }

    def _parameter_to_json(self, parameter: ParameterDoc) -> dict[str, str | None]:
        return {
            "name": parameter.name,
            "type": parameter.type,
            "default": parameter.default,
        }

    def _render_compact(self, result: ExportResult, max_expansion_ratio: float | None) -> None:
        lines = [
            "ocak-compact-v1",
            "\t".join(
                [
                    "R",
                    result.repository_path.name,
                    f"parsed={result.parsed_file_count}",
                    f"partial={result.partially_parsed_file_count}",
                    f"skipped={result.skipped_file_count}",
                    f"errors={sum(file.parse_error_count for file in result.files)}",
                ]
            ),
        ]
        for file_doc in sorted(result.files, key=lambda item: item.relative_path):
            status = "partial" if file_doc.parse_error_count else "ok"
            lines.append(
                "\t".join(
                    [
                        "F",
                        file_doc.relative_path,
                        file_doc.language,
                        f"l={file_doc.source_line_count}",
                        status,
                    ]
                )
            )
            file_lines: list[str] = []
            if file_doc.imports:
                file_lines.append("\t".join(["I", self._compact_value(file_doc.imports)]))
            for symbol in file_doc.symbols:
                self._append_compact_symbol(file_lines, symbol, depth=0)
            compact_doc = "\n".join(file_lines)
            if self._should_use_source(file_doc, compact_doc, max_expansion_ratio):
                lines.append("\t".join(["O", "source", "generated documentation exceeded max expansion ratio"]))
                lines.append("\t".join(["C", self._compact_value(file_doc.source_text)]))
            else:
                lines.extend(file_lines)
        if result.skipped_files:
            for skipped in result.skipped_files:
                lines.append("\t".join(["K", skipped.relative_path, skipped.reason_code, skipped.reason]))
        if result.diagnostics:
            for diagnostic in result.diagnostics:
                parts = ["X", diagnostic.relative_path, diagnostic.code, diagnostic.severity, diagnostic.message]
                if diagnostic.line is not None:
                    parts.append(f"line={diagnostic.line}")
                if diagnostic.column is not None:
                    parts.append(f"column={diagnostic.column}")
                lines.append("\t".join(parts))
        (result.output_path / "compact.txt").write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")

    def _append_compact_symbol(self, lines: list[str], symbol: SymbolDoc, depth: int) -> None:
        lines.append(
            "\t".join(
                [
                    "S",
                    str(depth),
                    symbol.kind,
                    symbol.qualified_name,
                    f"{symbol.start_line}-{symbol.end_line}",
                    self._compact_value(symbol.signature),
                ]
            )
        )
        metadata = []
        if symbol.visibility:
            metadata.append(f"vis={symbol.visibility}")
        if symbol.return_type:
            metadata.append(f"ret={symbol.return_type}")
        if symbol.modifiers:
            metadata.append("mod=" + ",".join(symbol.modifiers))
        if symbol.annotations:
            metadata.append("ann=" + ",".join(symbol.annotations))
        if metadata:
            lines.append("\t".join(["M", str(depth), symbol.qualified_name, ";".join(metadata)]))
        if symbol.documentation:
            lines.append("\t".join(["D", str(depth), symbol.qualified_name, self._compact_value(symbol.documentation)]))
        for parameter in symbol.parameters:
            parts = ["P", str(depth), symbol.qualified_name, parameter.name]
            if parameter.type:
                parts.append(parameter.type)
            if parameter.default:
                parts.append(f"={parameter.default}")
            lines.append("\t".join(parts))
        for child in symbol.children:
            self._append_compact_symbol(lines, child, depth + 1)

    def _compact_value(self, value: object) -> str:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

    def _diagnostic_location(self, diagnostic: Diagnostic) -> str:
        if diagnostic.line is None:
            return ""
        if diagnostic.column is None:
            return f":{diagnostic.line}"
        return f":{diagnostic.line}:{diagnostic.column}"

    def _should_use_source(
        self,
        file_doc: FileDoc,
        generated: str,
        max_expansion_ratio: float | None,
    ) -> bool:
        if max_expansion_ratio is None or file_doc.source_byte_count <= 0:
            return False
        generated_size = len(generated.encode("utf-8"))
        return generated_size > file_doc.source_byte_count * max_expansion_ratio
