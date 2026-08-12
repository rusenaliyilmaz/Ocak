from __future__ import annotations

import hashlib
import io
import json
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

import ocak
from ocak import DocumentationExporter, ExportConfig, ExportResult, LanguagePack, OcakConfigError, OcakStrictModeError
from ocak.cli import _clone_git_repository, build_parser, main
from ocak.parser_pool import ParserUnavailableError


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_exports_mvp_languages(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "docs"
    repo.mkdir()
    write(
        repo / "src" / "Service.java",
        """
package demo;
import java.util.List;
/** Service docs.
 * @param config service configuration
 */
public final class Service {
  /** Starts service.
   * @param config service configuration
   */
  public void start(String config) {}
}
""".strip(),
    )
    write(
        repo / "src" / "greeter.py",
        '''
import os

class Greeter:
    """Greeter docs."""
    def hello(self, name: str) -> str:
        """Say hi.

        @param name person name
        @return greeting
        """
        return name
'''.strip(),
    )
    write(repo / "src" / "math.js", "/** Adds. */\nexport function add(a, b) { return a + b; }\n")
    write(repo / "src" / "types.ts", "export interface User { name: string }\nexport type Id = string;\n")
    write(repo / "src" / "Button.tsx", "export const Button = ({label}: {label: string}) => <button>{label}</button>;\n")
    write(repo / "src" / "service.dart", "/// Service docs.\nclass Service { /// start docs\n void start(String name) {} }\n")
    write(repo / "src" / "add.c", "/** Adds. */\nint add(int a, int b) { return a + b; }\n")
    write(repo / "src" / "thing.cpp", "/** Thing docs. */\nclass Thing { public: void run(int x); };\n")
    write(repo / "src" / "main.go", 'package main\n\n// Hello docs.\nfunc Hello(name string) string { return name }\n')
    write(repo / "src" / "README.txt", "unsupported")

    result = DocumentationExporter().export(
        repo,
        out,
        ExportConfig(grammar_cache_dir=Path(".ocak-cache/tree-sitter-language-pack")),
    )

    assert result.skipped_file_count == 1
    assert {file.language for file in result.files} == {
        "java",
        "python",
        "javascript",
        "typescript",
        "tsx",
        "dart",
        "c",
        "cpp",
        "go",
    }
    all_symbols = [symbol for file in result.files for symbol in file.all_symbols()]
    assert any(symbol.qualified_name == "Service.start" for symbol in all_symbols)
    assert any(symbol.name == "Greeter" and symbol.documentation == "Greeter docs." for symbol in all_symbols)
    assert any(symbol.name == "Hello" and symbol.documentation == "Hello docs." for symbol in all_symbols)
    assert (out / "src" / "Service.java.md").exists()
    assert (out / "coverage.md").read_text(encoding="utf-8").count("unsupported extension") == 1
    java_page = (out / "src" / "Service.java.md").read_text(encoding="utf-8")
    assert "public final class Service" in java_page
    assert "Starts service." in java_page


def test_syntax_errors_are_partial_not_fatal(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "docs"
    repo.mkdir()
    write(repo / "broken.py", "def ok():\n    return 1\n\ndef broken(:\n")

    result = DocumentationExporter().export(
        repo,
        out,
        ExportConfig(grammar_cache_dir=Path(".ocak-cache/tree-sitter-language-pack")),
    )

    assert result.partially_parsed_file_count == 1
    assert result.diagnostics[0].code == "parse_error"
    assert result.diagnostics[0].line is not None
    assert (out / "broken.py.md").exists()
    assert "parse error" in (out / "coverage.md").read_text(encoding="utf-8")
    assert "[parse_error]" in (out / "coverage.md").read_text(encoding="utf-8")


def test_unavailable_parser_skips_file_not_export(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "docs"
    repo.mkdir()
    write(repo / "ok.py", "def ok():\n    return 1\n")

    def fail_parser_for(self, language: str):
        raise ParserUnavailableError(language, RuntimeError("download timed out"))

    monkeypatch.setattr("ocak.parser_pool.ParserPool.parser_for", fail_parser_for)

    result = DocumentationExporter().export(
        repo,
        out,
        ExportConfig(grammar_cache_dir=tmp_path / "grammar-cache"),
    )

    assert result.parsed_file_count == 0
    assert result.skipped_file_count == 1
    assert result.skipped_files[0].reason_code == "parser_unavailable"
    assert result.diagnostics[0].code == "parser_unavailable"
    assert "parser unavailable for python" in result.skipped_files[0].reason
    assert "parser unavailable for python" in (out / "coverage.md").read_text(encoding="utf-8")


def test_json_doc_type_writes_structured_ir(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "json_docs"
    repo.mkdir()
    write(
        repo / "service.ts",
        """/** Start service. */
export function start(name: string): string {
  return name;
}
""",
    )

    DocumentationExporter().export(
        repo,
        out,
        ExportConfig(
            grammar_cache_dir=Path(".ocak-cache/tree-sitter-language-pack"),
            doc_type="json",
        ),
    )

    payload = json.loads((out / "documentation.json").read_text(encoding="utf-8"))
    assert payload["schema"] == "ocak-json-v1"
    assert payload["summary"]["parsed_files"] == 1
    symbol = payload["files"][0]["symbols"][0]
    assert symbol["qualified_name"] == "start"
    assert symbol["signature"] == "export function start(name: string): string"
    assert symbol["documentation"] == "Start service."
    assert symbol["parameters"] == [{"name": "name", "type": "string", "default": None}]
    assert not (out / "README.md").exists()


def test_json_output_includes_diagnostic_and_skipped_codes(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "json_docs"
    repo.mkdir()
    write(repo / "broken.py", "def broken(:\n")
    write(repo / "README.txt", "unsupported")

    result = DocumentationExporter().export(
        repo,
        out,
        ExportConfig(
            grammar_cache_dir=Path(".ocak-cache/tree-sitter-language-pack"),
            doc_type="json",
        ),
    )

    payload = json.loads((out / "documentation.json").read_text(encoding="utf-8"))
    assert {item.reason_code for item in result.skipped_files} == {"unsupported_extension"}
    assert payload["skipped_files"] == [
        {"path": "README.txt", "reason_code": "unsupported_extension", "reason": "unsupported extension"}
    ]
    diagnostic_by_code = {item["code"]: item for item in payload["diagnostics"]}
    assert diagnostic_by_code["unsupported_extension"]["path"] == "README.txt"
    assert diagnostic_by_code["parse_error"]["path"] == "broken.py"
    assert "line" in diagnostic_by_code["parse_error"]


def test_compact_doc_type_writes_token_lean_records(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "compact_docs"
    repo.mkdir()
    write(
        repo / "calc.py",
        '''
class Calculator:
    """Performs calculations."""
    def add(self, left: int, right: int) -> int:
        """Add values.

        @param left first value
        @param right second value
        """
        return left + right
'''.strip(),
    )

    DocumentationExporter().export(
        repo,
        out,
        ExportConfig(
            grammar_cache_dir=Path(".ocak-cache/tree-sitter-language-pack"),
            doc_type="compact",
        ),
    )

    compact = (out / "compact.txt").read_text(encoding="utf-8")
    assert compact.startswith("ocak-compact-v1\n")
    assert "F\tcalc.py\tpython" in compact
    assert "S\t0\tclass\tCalculator" in compact
    assert "S\t1\tmethod\tCalculator.add" in compact
    assert '"Add values.\\n\\n        @param left first value\\n        @param right second value"' in compact
    assert not (out / "README.md").exists()


def test_compact_output_includes_diagnostic_and_skipped_codes(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "compact_docs"
    repo.mkdir()
    write(repo / "broken.py", "def broken(:\n")
    write(repo / "README.txt", "unsupported")

    DocumentationExporter().export(
        repo,
        out,
        ExportConfig(
            grammar_cache_dir=Path(".ocak-cache/tree-sitter-language-pack"),
            doc_type="compact",
        ),
    )

    compact = (out / "compact.txt").read_text(encoding="utf-8")
    assert compact.startswith("ocak-compact-v1\n")
    assert "K\tREADME.txt\tunsupported_extension\tunsupported extension" in compact
    assert "X\tbroken.py\tparse_error\twarning" in compact


def test_json_preserve_nesting_writes_mirrored_json_tree(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "nested_json_docs"
    repo.mkdir()
    write(
        repo / "src" / "service.py",
        '''
class Service:
    """Service docs."""
    def start(self) -> None:
        """Start service."""
        return None
'''.strip(),
    )

    DocumentationExporter().export(
        repo,
        out,
        ExportConfig(
            grammar_cache_dir=Path(".ocak-cache/tree-sitter-language-pack"),
            doc_type="json",
            preserve_nesting=True,
        ),
    )

    root = json.loads((out / "documentation.json").read_text(encoding="utf-8"))
    index = json.loads((out / "src" / "_index.json").read_text(encoding="utf-8"))
    file_payload = json.loads((out / "src" / "service.py.json").read_text(encoding="utf-8"))
    assert root["schema"] == "ocak-json-nested-v1"
    assert root["files"][0]["json_path"] == "src/service.py.json"
    assert index["files"][0]["path"] == "src/service.py"
    assert file_payload["path"] == "src/service.py"
    assert file_payload["symbols"][0]["qualified_name"] == "Service"
    assert file_payload["symbols"][0]["children"][0]["documentation"] == "Start service."
    assert not (out / "src" / "service.py.md").exists()


def test_preserve_nesting_is_json_only(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "docs"
    repo.mkdir()
    write(repo / "calc.py", "def add(a, b):\n    return a + b\n")

    with pytest.raises(OcakConfigError, match="preserve_nesting"):
        DocumentationExporter().export(
            repo,
            out,
            ExportConfig(
                grammar_cache_dir=Path(".ocak-cache/tree-sitter-language-pack"),
                doc_type="compact",
                preserve_nesting=True,
            ),
        )


def test_max_expansion_ratio_falls_back_to_source_for_classic(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "docs"
    repo.mkdir()
    write(repo / "tiny.py", 'def add(a: int, b: int) -> int:\n    """Add."""\n    return a + b\n')

    DocumentationExporter().export(
        repo,
        out,
        ExportConfig(
            grammar_cache_dir=Path(".ocak-cache/tree-sitter-language-pack"),
            max_expansion_ratio=0.1,
        ),
    )

    page = (out / "tiny.py.md").read_text(encoding="utf-8")
    assert "Representation: Source fallback" in page
    assert "def add(a: int, b: int) -> int:" in page
    assert "## Symbols" not in page


def test_dart_named_optional_parameter_type_is_clean(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "docs"
    repo.mkdir()
    write(repo / "controller.dart", "class Controller { void stop({bool clearAllParticles = false}) {} }\n")

    result = DocumentationExporter().export(
        repo,
        out,
        ExportConfig(grammar_cache_dir=Path(".ocak-cache/tree-sitter-language-pack")),
    )

    method = result.files[0].symbols[0].children[0]
    assert method.parameters[0].name == "clearAllParticles"
    assert method.parameters[0].type == "bool"
    assert method.parameters[0].default == "false"


def test_function_api_accepts_str_paths_and_returns_export_result(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "docs"
    repo.mkdir()
    write(repo / "README.txt", "unsupported")

    result = ocak.export_documentation(str(repo), str(out), ExportConfig(doc_type="compact"))

    assert isinstance(result, ExportResult)
    assert result.repository_path == repo.resolve()
    assert result.output_path == out.resolve()
    assert result.skipped_file_count == 1
    assert (out / "compact.txt").exists()


def test_class_api_accepts_str_paths_and_config_filters_without_cli_parsing(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "docs"
    repo.mkdir()
    write(repo / "src" / "keep.txt", "unsupported")
    write(repo / "tests" / "drop.txt", "unsupported")

    result = DocumentationExporter().export(
        str(repo),
        str(out),
        ExportConfig(doc_type="compact", include_globs=("src/**",)),
    )

    assert {item.relative_path for item in result.skipped_files} == {"src/keep.txt", "tests/drop.txt"}
    skipped_by_path = {item.relative_path: item.reason_code for item in result.skipped_files}
    assert skipped_by_path["src/keep.txt"] == "unsupported_extension"
    assert skipped_by_path["tests/drop.txt"] == "excluded_by_glob"


def test_strict_mode_exception_exposes_generated_result(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "docs"
    repo.mkdir()
    write(repo / "README.txt", "unsupported")

    with pytest.raises(OcakStrictModeError, match="strict mode failed") as error:
        ocak.export_documentation(str(repo), str(out), ExportConfig(doc_type="compact", strict=True))

    assert error.value.result is not None
    assert error.value.result.skipped_file_count == 1
    assert error.value.result.strict_failure_message == str(error.value)
    assert (out / "compact.txt").exists()


def test_public_api_exports_function_types_and_language_pack_metadata(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "docs"
    repo.mkdir()
    write(repo / "README.txt", "unsupported")

    result = ocak.export_documentation(repo, out, ExportConfig(doc_type="compact"))

    assert ocak.export_documentation is not None
    assert ocak.OutputFormat is not None
    assert ocak.LanguagePack is LanguagePack
    assert all(isinstance(pack, LanguagePack) for pack in result.language_packs)


def test_max_expansion_ratio_falls_back_to_source_for_json(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "docs"
    repo.mkdir()
    write(repo / "tiny.py", 'def add(a: int, b: int) -> int:\n    """Add."""\n    return a + b\n')

    DocumentationExporter().export(
        repo,
        out,
        ExportConfig(
            grammar_cache_dir=Path(".ocak-cache/tree-sitter-language-pack"),
            doc_type="json",
            max_expansion_ratio=0.1,
        ),
    )

    file_payload = json.loads((out / "documentation.json").read_text(encoding="utf-8"))["files"][0]
    assert file_payload["representation"] == "source"
    assert file_payload["reason"] == "generated documentation exceeded max expansion ratio"
    assert file_payload["source"].startswith("def add")
    assert "symbols" not in file_payload


def test_max_expansion_ratio_falls_back_to_source_for_nested_json(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "docs"
    repo.mkdir()
    write(repo / "src" / "tiny.py", 'def add(a: int, b: int) -> int:\n    """Add."""\n    return a + b\n')

    DocumentationExporter().export(
        repo,
        out,
        ExportConfig(
            grammar_cache_dir=Path(".ocak-cache/tree-sitter-language-pack"),
            doc_type="json",
            preserve_nesting=True,
            max_expansion_ratio=0.1,
        ),
    )

    file_payload = json.loads((out / "src" / "tiny.py.json").read_text(encoding="utf-8"))
    assert file_payload["representation"] == "source"
    assert file_payload["source"].startswith("def add")


def test_max_expansion_ratio_falls_back_to_source_for_compact(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "docs"
    repo.mkdir()
    write(repo / "tiny.py", 'def add(a: int, b: int) -> int:\n    """Add."""\n    return a + b\n')

    DocumentationExporter().export(
        repo,
        out,
        ExportConfig(
            grammar_cache_dir=Path(".ocak-cache/tree-sitter-language-pack"),
            doc_type="compact",
            max_expansion_ratio=0.1,
        ),
    )

    compact = (out / "compact.txt").read_text(encoding="utf-8")
    assert "O\tsource\tgenerated documentation exceeded max expansion ratio" in compact
    assert "C\t\"def add" in compact
    assert "\nS\t" not in compact


def test_cli_output_flag_writes_to_requested_directory(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "flag_docs"
    repo.mkdir()
    write(repo / "calc.py", '"""Module docs."""\n\ndef add(a: int, b: int) -> int:\n    """Add values."""\n    return a + b\n')

    exit_code = main(
        [
            str(repo),
            "--output",
            str(out),
            "--grammar-cache",
            ".ocak-cache/tree-sitter-language-pack",
            "--doc-type",
            "compact",
        ]
    )

    assert exit_code == 0
    assert (out / "compact.txt").exists()


def test_cli_version_prints_package_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as error:
        main(["--version"])

    assert error.value.code == 0
    assert capsys.readouterr().out.strip() == f"ocak {ocak.__version__}"


def test_cli_format_alias_writes_requested_format(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "docs"
    repo.mkdir()
    write(repo / "calc.py", "def add(a, b):\n    return a + b\n")

    exit_code = main(
        [
            str(repo),
            "--output",
            str(out),
            "--grammar-cache",
            ".ocak-cache/tree-sitter-language-pack",
            "--format",
            "json",
        ]
    )

    assert exit_code == 0
    assert json.loads((out / "documentation.json").read_text(encoding="utf-8"))["schema"] == "ocak-json-v1"


def test_include_and_exclude_filters_are_relative_path_globs(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "docs"
    repo.mkdir()
    write(repo / "src" / "keep.py", 'def keep():\n    """Keep."""\n    return 1\n')
    write(repo / "src" / "drop.py", 'def drop():\n    """Drop."""\n    return 2\n')
    write(repo / "tests" / "keep_test.py", 'def test_keep():\n    """Test."""\n    return 3\n')

    exit_code = main(
        [
            str(repo),
            "--output",
            str(out),
            "--grammar-cache",
            ".ocak-cache/tree-sitter-language-pack",
            "--format",
            "compact",
            "--include",
            "src/**/*.py",
            "--exclude",
            "src/drop.py",
        ]
    )

    compact = (out / "compact.txt").read_text(encoding="utf-8")
    assert exit_code == 0
    assert "keep" in compact
    assert "S\t0\tfunction\tdrop" not in compact
    assert "K\tsrc/drop.py\texcluded_by_glob" in compact
    assert "K\ttests/keep_test.py\texcluded_by_glob" in compact


def test_ignore_is_additive_and_preserves_default_ignored_directories(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "docs"
    repo.mkdir()
    write(repo / "keep.py", 'def keep():\n    """Keep."""\n    return 1\n')
    write(repo / "node_modules" / "ignored.py", 'def default_ignored():\n    """Ignored."""\n    return 2\n')
    write(repo / "vendor" / "ignored.py", 'def explicit_ignored():\n    """Ignored."""\n    return 3\n')

    exit_code = main(
        [
            str(repo),
            "--output",
            str(out),
            "--grammar-cache",
            ".ocak-cache/tree-sitter-language-pack",
            "--format",
            "compact",
            "--ignore",
            "vendor",
        ]
    )

    compact = (out / "compact.txt").read_text(encoding="utf-8")
    assert exit_code == 0
    assert "keep" in compact
    assert "default_ignored" not in compact
    assert "explicit_ignored" not in compact


def test_no_default_ignores_uses_only_explicit_ignored_directories(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "docs"
    repo.mkdir()
    write(repo / "node_modules" / "included.py", 'def default_included():\n    """Included."""\n    return 2\n')
    write(repo / "vendor" / "ignored.py", 'def explicit_ignored():\n    """Ignored."""\n    return 3\n')

    exit_code = main(
        [
            str(repo),
            "--output",
            str(out),
            "--grammar-cache",
            ".ocak-cache/tree-sitter-language-pack",
            "--format",
            "compact",
            "--no-default-ignores",
            "--ignore",
            "vendor",
        ]
    )

    compact = (out / "compact.txt").read_text(encoding="utf-8")
    assert exit_code == 0
    assert "default_included" in compact
    assert "explicit_ignored" not in compact


def test_cli_strict_returns_nonzero_after_writing_output_for_skipped_file(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "docs"
    repo.mkdir()
    write(repo / "ok.py", "def ok():\n    return 1\n")
    write(repo / "README.txt", "unsupported")

    exit_code = main(
        [
            str(repo),
            "--output",
            str(out),
            "--grammar-cache",
            ".ocak-cache/tree-sitter-language-pack",
            "--format",
            "compact",
            "--strict",
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 1
    assert (out / "compact.txt").exists()
    assert "strict mode failed" in captured.err
    assert "unsupported_extension" in captured.err


def test_cli_strict_returns_nonzero_after_writing_output_for_parse_error(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "docs"
    repo.mkdir()
    write(repo / "broken.py", "def broken(:\n")

    exit_code = main(
        [
            str(repo),
            "--output",
            str(out),
            "--grammar-cache",
            ".ocak-cache/tree-sitter-language-pack",
            "--format",
            "compact",
            "--strict",
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 1
    assert (out / "compact.txt").exists()
    assert "parse_error" in captured.err


def test_public_api_exports_stable_names() -> None:
    expected = {
        "DocumentationExporter",
        "ExportConfig",
        "ExportResult",
        "FileDoc",
        "LanguagePack",
        "OutputFormat",
        "SymbolDoc",
        "ParameterDoc",
        "SkippedFile",
        "Diagnostic",
        "OcakError",
        "OcakConfigError",
        "OcakStrictModeError",
        "__version__",
        "export_documentation",
    }

    assert expected.issubset(set(ocak.__all__))
    for name in expected:
        assert getattr(ocak, name) is not None
    assert isinstance(ocak.__version__, str)
    with pytest.raises(OcakConfigError):
        ExportConfig(doc_type="xml")  # type: ignore[arg-type]
    assert issubclass(OcakStrictModeError, ocak.OcakError)


def test_cli_defaults_output_to_ocak_cache_package_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    cache = tmp_path / "cache"
    repo.mkdir()
    write(repo / "calc.py", '"""Module docs."""\n\ndef add(a: int, b: int) -> int:\n    """Add values."""\n    return a + b\n')
    monkeypatch.setenv("OCAK_CACHE_DIR", str(cache))

    exit_code = main(
        [
            str(repo),
            "--package-coordinate",
            "pypi:demo-pkg@1.0.0",
            "--grammar-cache",
            str(tmp_path / "grammars"),
            "--doc-type",
            "compact",
        ]
    )

    out = cache / "v1" / "docsets" / "pypi" / "demo-pkg" / "1.0.0" / "docs"
    assert exit_code == 0
    assert (out / "compact.txt").exists()


def test_ocak_cache_dir_takes_precedence_over_legacy_cache_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    ocak_cache = tmp_path / "ocak-cache"
    legacy_cache = tmp_path / "legacy-cache"
    repo.mkdir()
    write(repo / "calc.py", "def add(a, b):\n    return a + b\n")
    monkeypatch.setenv("OCAK_CACHE_DIR", str(ocak_cache))
    monkeypatch.setenv("DEFTER_CACHE_DIR", str(legacy_cache))

    exit_code = main(
        [
            str(repo),
            "--package-coordinate",
            "pypi:demo-pkg@1.0.0",
            "--grammar-cache",
            str(tmp_path / "grammars"),
            "--doc-type",
            "compact",
        ]
    )

    out = ocak_cache / "v1" / "docsets" / "pypi" / "demo-pkg" / "1.0.0" / "docs"
    legacy_out = legacy_cache / "v1" / "docsets" / "pypi" / "demo-pkg" / "1.0.0" / "docs"
    assert exit_code == 0
    assert (out / "compact.txt").exists()
    assert not legacy_out.exists()


def test_cli_rejects_invalid_package_coordinate(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    write(repo / "calc.py", "def add(a, b):\n    return a + b\n")

    with pytest.raises(SystemExit):
        main([str(repo), "--package-coordinate", "not-a-coordinate"])


def test_cli_rejects_positional_and_flag_output(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    write(repo / "calc.py", "def add(a, b):\n    return a + b\n")

    with pytest.raises(SystemExit):
        main([str(repo), str(tmp_path / "positional"), "--output", str(tmp_path / "flag")])


def test_cli_rejects_non_positive_max_expansion_ratio(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    write(repo / "calc.py", "def add(a, b):\n    return a + b\n")

    with pytest.raises(SystemExit):
        main([str(repo), "--output", str(tmp_path / "docs"), "--max-expansion-ratio", "0"])


def test_cli_rejects_non_positive_max_file_count(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    write(repo / "calc.py", "def add(a, b):\n    return a + b\n")

    with pytest.raises(SystemExit):
        main([str(repo), "--output", str(tmp_path / "docs"), "--max-file-count", "0"])


def test_cli_max_file_count_limits_supported_files(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "docs"
    repo.mkdir()
    write(repo / "a.py", 'def first():\n    """First."""\n    return 1\n')
    write(repo / "b.py", 'def second():\n    """Second."""\n    return 2\n')

    exit_code = main(
        [
            str(repo),
            "--output",
            str(out),
            "--grammar-cache",
            ".ocak-cache/tree-sitter-language-pack",
            "--doc-type",
            "compact",
            "--max-file-count",
            "1",
        ]
    )

    compact = (out / "compact.txt").read_text(encoding="utf-8")
    assert exit_code == 0
    assert "first" in compact
    assert "second" not in compact
    assert "File count limit 1 reached" in compact


def test_cli_git_repo_checks_out_commit_sha(tmp_path: Path) -> None:
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    git_repo = tmp_path / "source_repo"
    out = tmp_path / "git_docs"
    git_repo.mkdir()
    run_git(git_repo, "init")
    run_git(git_repo, "config", "user.email", "ocak@example.test")
    run_git(git_repo, "config", "user.name", "Ocak Test")
    write(git_repo / "calc.py", 'def first_value() -> str:\n    """First commit."""\n    return "first"\n')
    run_git(git_repo, "add", "calc.py")
    run_git(git_repo, "commit", "-m", "first")
    first_commit = run_git_output(git_repo, "rev-parse", "HEAD")
    write(git_repo / "calc.py", 'def second_value() -> str:\n    """Second commit."""\n    return "second"\n')
    run_git(git_repo, "add", "calc.py")
    run_git(git_repo, "commit", "-m", "second")

    exit_code = main(
        [
            "--git-repo",
            str(git_repo),
            "--repo-ref",
            first_commit,
            "--output",
            str(out),
            "--grammar-cache",
            ".ocak-cache/tree-sitter-language-pack",
            "--doc-type",
            "compact",
        ]
    )

    compact = (out / "compact.txt").read_text(encoding="utf-8")
    assert exit_code == 0
    assert "first_value" in compact
    assert "First commit." in compact
    assert "second_value" not in compact


def test_cli_git_repo_clones_requested_branch(tmp_path: Path) -> None:
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    git_repo = tmp_path / "source_repo"
    out = tmp_path / "git_docs"
    git_repo.mkdir()
    run_git(git_repo, "init")
    run_git(git_repo, "config", "user.email", "ocak@example.test")
    run_git(git_repo, "config", "user.name", "Ocak Test")
    write(git_repo / "calc.py", 'def main_value() -> str:\n    """Main branch."""\n    return "main"\n')
    run_git(git_repo, "add", "calc.py")
    run_git(git_repo, "commit", "-m", "main")
    run_git(git_repo, "checkout", "-b", "docs")
    write(git_repo / "calc.py", 'def branch_value() -> str:\n    """Docs branch."""\n    return "docs"\n')
    run_git(git_repo, "add", "calc.py")
    run_git(git_repo, "commit", "-m", "docs branch")

    exit_code = main(
        [
            "--git-repo",
            str(git_repo),
            "--repo-ref",
            "docs",
            "--output",
            str(out),
            "--grammar-cache",
            ".ocak-cache/tree-sitter-language-pack",
            "--doc-type",
            "compact",
        ]
    )

    compact = (out / "compact.txt").read_text(encoding="utf-8")
    assert exit_code == 0
    assert "branch_value" in compact
    assert "Docs branch." in compact
    assert "main_value" not in compact


def test_cli_git_repo_checks_out_tag(tmp_path: Path) -> None:
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    git_repo = tmp_path / "source_repo"
    out = tmp_path / "git_docs"
    git_repo.mkdir()
    run_git(git_repo, "init")
    run_git(git_repo, "config", "user.email", "ocak@example.test")
    run_git(git_repo, "config", "user.name", "Ocak Test")
    write(git_repo / "calc.py", 'def tagged_value() -> str:\n    """Tagged commit."""\n    return "tag"\n')
    run_git(git_repo, "add", "calc.py")
    run_git(git_repo, "commit", "-m", "tagged")
    run_git(git_repo, "tag", "v1.0.0")
    write(git_repo / "calc.py", 'def later_value() -> str:\n    """Later commit."""\n    return "later"\n')
    run_git(git_repo, "add", "calc.py")
    run_git(git_repo, "commit", "-m", "later")

    exit_code = main(
        [
            "--git-repo",
            str(git_repo),
            "--repo-ref",
            "v1.0.0",
            "--output",
            str(out),
            "--grammar-cache",
            ".ocak-cache/tree-sitter-language-pack",
            "--doc-type",
            "compact",
        ]
    )

    compact = (out / "compact.txt").read_text(encoding="utf-8")
    assert exit_code == 0
    assert "tagged_value" in compact
    assert "Tagged commit." in compact
    assert "later_value" not in compact


def test_cli_git_repo_checks_out_annotated_tag(tmp_path: Path) -> None:
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    git_repo = tmp_path / "source_repo"
    out = tmp_path / "git_docs"
    git_repo.mkdir()
    run_git(git_repo, "init")
    run_git(git_repo, "config", "user.email", "ocak@example.test")
    run_git(git_repo, "config", "user.name", "Ocak Test")
    write(git_repo / "calc.py", 'def tagged_value() -> str:\n    """Annotated tag."""\n    return "tag"\n')
    run_git(git_repo, "add", "calc.py")
    run_git(git_repo, "commit", "-m", "tagged")
    run_git(git_repo, "tag", "-a", "v1.0.0", "-m", "annotated")
    write(git_repo / "calc.py", 'def later_value() -> str:\n    """Later commit."""\n    return "later"\n')
    run_git(git_repo, "add", "calc.py")
    run_git(git_repo, "commit", "-m", "later")

    exit_code = main(
        [
            "--git-repo",
            str(git_repo),
            "--repo-ref",
            "v1.0.0",
            "--output",
            str(out),
            "--grammar-cache",
            ".ocak-cache/tree-sitter-language-pack",
            "--doc-type",
            "compact",
        ]
    )

    compact = (out / "compact.txt").read_text(encoding="utf-8")
    assert exit_code == 0
    assert "tagged_value" in compact
    assert "Annotated tag." in compact
    assert "later_value" not in compact


def test_cli_git_repo_refuses_missing_ref(tmp_path: Path) -> None:
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    git_repo = tmp_path / "source_repo"
    git_repo.mkdir()
    run_git(git_repo, "init")
    run_git(git_repo, "config", "user.email", "ocak@example.test")
    run_git(git_repo, "config", "user.name", "Ocak Test")
    write(git_repo / "calc.py", "def add(a, b):\n    return a + b\n")
    run_git(git_repo, "add", "calc.py")
    run_git(git_repo, "commit", "-m", "main")

    with pytest.raises(SystemExit):
        main(
            [
                "--git-repo",
                str(git_repo),
                "--repo-ref",
                "missing",
                "--output",
                str(tmp_path / "docs"),
            ]
        )


def test_cli_repo_branch_remains_supported(tmp_path: Path) -> None:
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    git_repo = tmp_path / "source_repo"
    out = tmp_path / "git_docs"
    git_repo.mkdir()
    run_git(git_repo, "init")
    run_git(git_repo, "config", "user.email", "ocak@example.test")
    run_git(git_repo, "config", "user.name", "Ocak Test")
    write(git_repo / "calc.py", "def main_value():\n    return 'main'\n")
    run_git(git_repo, "add", "calc.py")
    run_git(git_repo, "commit", "-m", "main")
    run_git(git_repo, "checkout", "-b", "docs")
    write(git_repo / "calc.py", "def branch_value():\n    return 'docs'\n")
    run_git(git_repo, "add", "calc.py")
    run_git(git_repo, "commit", "-m", "docs branch")

    exit_code = main(
        [
            "--git-repo",
            str(git_repo),
            "--repo-branch",
            "docs",
            "--output",
            str(out),
            "--grammar-cache",
            ".ocak-cache/tree-sitter-language-pack",
            "--doc-type",
            "compact",
        ]
    )

    assert exit_code == 0
    assert "branch_value" in (out / "compact.txt").read_text(encoding="utf-8")


def test_cli_repo_subdir_excludes_unrelated_monorepo_packages(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    out = tmp_path / "docs"
    repo.mkdir()
    write(repo / "packages" / "example" / "calc.py", 'def included():\n    """Included."""\n    return 1\n')
    write(repo / "packages" / "other" / "calc.py", 'def excluded():\n    """Excluded."""\n    return 2\n')

    exit_code = main(
        [
            str(repo),
            "--repo-subdir",
            "packages/example",
            "--output",
            str(out),
            "--grammar-cache",
            ".ocak-cache/tree-sitter-language-pack",
            "--doc-type",
            "compact",
        ]
    )

    compact = (out / "compact.txt").read_text(encoding="utf-8")
    assert exit_code == 0
    assert "included" in compact
    assert "excluded" not in compact
    assert "packages/other" not in compact


def test_cli_git_repo_subdir_uses_sparse_checkout_before_materialization(tmp_path: Path) -> None:
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    git_repo = tmp_path / "source_repo"
    git_repo.mkdir()
    run_git(git_repo, "init")
    run_git(git_repo, "config", "user.email", "ocak@example.test")
    run_git(git_repo, "config", "user.name", "Ocak Test")
    write(git_repo / "packages" / "example" / "calc.py", "def included():\n    return 1\n")
    write(git_repo / "packages" / "other" / "calc.py", "def excluded():\n    return 2\n")
    run_git(git_repo, "add", ".")
    run_git(git_repo, "commit", "-m", "monorepo")
    commit = run_git_output(git_repo, "rev-parse", "HEAD")

    repository_path, prepared_source = _clone_git_repository(
        str(git_repo),
        commit,
        "packages/example",
        build_parser(),
    )
    try:
        assert (repository_path / "packages" / "example" / "calc.py").exists()
        assert not (repository_path / "packages" / "other" / "calc.py").exists()
    finally:
        prepared_source.cleanup()


def test_cli_repo_subdir_rejects_traversal(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    write(repo / "calc.py", "def add(a, b):\n    return a + b\n")

    with pytest.raises(SystemExit):
        main([str(repo), "--repo-subdir", "../repo", "--output", str(tmp_path / "docs")])


def test_cli_repo_subdir_rejects_symlink_escape(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    outside = tmp_path / "outside"
    repo.mkdir()
    outside.mkdir()
    (repo / "linked").symlink_to(outside, target_is_directory=True)

    with pytest.raises(SystemExit):
        main([str(repo), "--repo-subdir", "linked", "--output", str(tmp_path / "docs")])


def test_cli_git_repo_does_not_initialize_submodules(tmp_path: Path) -> None:
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    submodule_repo = tmp_path / "submodule_repo"
    submodule_repo.mkdir()
    run_git(submodule_repo, "init")
    run_git(submodule_repo, "config", "user.email", "ocak@example.test")
    run_git(submodule_repo, "config", "user.name", "Ocak Test")
    write(submodule_repo / "submodule.py", 'def submodule_value():\n    """Submodule."""\n    return 1\n')
    run_git(submodule_repo, "add", "submodule.py")
    run_git(submodule_repo, "commit", "-m", "submodule")

    git_repo = tmp_path / "source_repo"
    out = tmp_path / "git_docs"
    git_repo.mkdir()
    run_git(git_repo, "init")
    run_git(git_repo, "config", "user.email", "ocak@example.test")
    run_git(git_repo, "config", "user.name", "Ocak Test")
    write(git_repo / "calc.py", 'def root_value():\n    """Root."""\n    return 1\n')
    run_git(git_repo, "add", "calc.py")
    run_git(git_repo, "commit", "-m", "root")
    run_git(git_repo, "-c", "protocol.file.allow=always", "submodule", "add", str(submodule_repo), "vendor/submodule")
    run_git(git_repo, "commit", "-am", "add submodule")
    commit = run_git_output(git_repo, "rev-parse", "HEAD")

    exit_code = main(
        [
            "--git-repo",
            str(git_repo),
            "--repo-ref",
            commit,
            "--output",
            str(out),
            "--grammar-cache",
            ".ocak-cache/tree-sitter-language-pack",
            "--doc-type",
            "compact",
        ]
    )

    compact = (out / "compact.txt").read_text(encoding="utf-8")
    assert exit_code == 0
    assert "root_value" in compact
    assert "submodule_value" not in compact


def test_cli_archive_file_extracts_with_matching_hash(tmp_path: Path) -> None:
    archive = tmp_path / "package.tar.gz"
    add_tar_file(archive, "package-root/calc.py", 'def archived():\n    """Archived."""\n    return 1\n')
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    out = tmp_path / "docs"

    exit_code = main(
        [
            "--archive-file",
            str(archive),
            "--archive-sha256",
            digest,
            "--repo-subdir",
            "package-root",
            "--output",
            str(out),
            "--grammar-cache",
            ".ocak-cache/tree-sitter-language-pack",
            "--doc-type",
            "compact",
        ]
    )

    assert exit_code == 0
    assert "archived" in (out / "compact.txt").read_text(encoding="utf-8")


def test_cli_archive_file_rejects_hash_mismatch_before_extraction(tmp_path: Path) -> None:
    archive = tmp_path / "package.tar.gz"
    add_tar_file(archive, "package-root/calc.py", "def archived():\n    return 1\n")

    with pytest.raises(SystemExit):
        main(
            [
                "--archive-file",
                str(archive),
                "--archive-sha256",
                "0" * 64,
                "--output",
                str(tmp_path / "docs"),
            ]
        )


def test_cli_archive_file_rejects_path_traversal(tmp_path: Path) -> None:
    archive = tmp_path / "evil.tar.gz"
    add_tar_file(archive, "../escape.py", "def escaped():\n    return 1\n")

    with pytest.raises(SystemExit):
        main(["--archive-file", str(archive), "--output", str(tmp_path / "docs")])


def test_cli_archive_file_rejects_symlink_escape(tmp_path: Path) -> None:
    archive = tmp_path / "evil.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        info = tarfile.TarInfo("package-root/escape")
        info.type = tarfile.SYMTYPE
        info.linkname = "../../outside"
        tar.addfile(info)

    with pytest.raises(SystemExit):
        main(["--archive-file", str(archive), "--output", str(tmp_path / "docs")])


def test_cli_git_repo_requires_repo_ref(tmp_path: Path) -> None:
    git_repo = tmp_path / "source_repo"
    git_repo.mkdir()

    with pytest.raises(SystemExit):
        main(["--git-repo", str(git_repo), "--output", str(tmp_path / "docs")])


def run_git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)


def run_git_output(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def add_tar_file(archive: Path, name: str, content: str) -> None:
    data = content.encode("utf-8")
    with tarfile.open(archive, "w:gz") as tar:
        info = tarfile.TarInfo(name)
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
