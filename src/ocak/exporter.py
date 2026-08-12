from __future__ import annotations

from pathlib import Path

from ocak.diagnostics import Diagnostic
from ocak.exceptions import OcakConfigError, OcakStrictModeError
from ocak.language_registry import LanguageRegistry
from ocak.markdown_renderer import MarkdownRenderer
from ocak.models import ExportConfig, ExportResult, SkippedFile
from ocak.parser_pool import ParserPool, ParserUnavailableError
from ocak.query_engine import QueryEngine
from ocak.scanner import SourceScanner


class DocumentationExporter:
    def export(
        self,
        repository_path: str | Path,
        output_path: str | Path,
        config: ExportConfig | None = None,
    ) -> ExportResult:
        config = config or ExportConfig()
        if config.preserve_nesting and config.doc_type != "json":
            raise OcakConfigError("preserve_nesting is only valid when doc_type is 'json'")
        repository_path = Path(repository_path).resolve()
        output_path = Path(output_path).resolve()

        registry = LanguageRegistry()
        scanner = SourceScanner(registry)
        scan = scanner.scan(repository_path, config)
        parser_pool = ParserPool(config)
        query_engine = QueryEngine(parser_pool)

        files = []
        diagnostics = list(scan.diagnostics)
        skipped_files = list(scan.skipped_files)
        for source_file in scan.files:
            try:
                file_doc = query_engine.extract(repository_path, source_file)
            except ParserUnavailableError as error:
                reason = str(error)
                skipped_files.append(SkippedFile(source_file.relative_path, reason, "parser_unavailable"))
                diagnostics.append(
                    Diagnostic(
                        code="parser_unavailable",
                        severity="warning",
                        message=reason,
                        relative_path=source_file.relative_path,
                    )
                )
                continue
            files.append(file_doc)
            diagnostics.extend(file_doc.diagnostics)

        result = ExportResult(
            repository_path=repository_path,
            output_path=output_path,
            files=files,
            skipped_files=skipped_files,
            diagnostics=diagnostics,
            language_packs=registry.packs,
        )
        MarkdownRenderer().render(
            result,
            config.doc_type,
            preserve_nesting=config.preserve_nesting,
            max_expansion_ratio=config.max_expansion_ratio,
        )
        if config.strict and result.has_strict_failures:
            raise OcakStrictModeError(_strict_failure_message(result), result)
        return result


def export_documentation(
    repository_path: str | Path,
    output_path: str | Path,
    config: ExportConfig | None = None,
) -> ExportResult:
    return DocumentationExporter().export(repository_path, output_path, config)


def _strict_failure_message(result: ExportResult) -> str:
    return result.strict_failure_message
