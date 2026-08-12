from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class LanguagePack:
    language: str
    display_name: str
    extensions: tuple[str, ...]
    grammar_version: str = "tree-sitter-language-pack 1.12.5"
    query_pack_version: str = "ocak-mvp-0.1"
    documentation_grammar: str | None = None


class LanguageRegistry:
    def __init__(self) -> None:
        self.packs: list[LanguagePack] = [
            LanguagePack("java", "Java", (".java",), documentation_grammar="javadoc"),
            LanguagePack("python", "Python", (".py",), documentation_grammar="python-docstring"),
            LanguagePack("javascript", "JavaScript", (".js", ".jsx"), documentation_grammar="jsdoc"),
            LanguagePack("typescript", "TypeScript", (".ts",), documentation_grammar="jsdoc"),
            LanguagePack("tsx", "TypeScript TSX", (".tsx",), documentation_grammar="jsdoc"),
            LanguagePack("dart", "Dart", (".dart",), documentation_grammar="dartdoc"),
            LanguagePack("c", "C", (".c",), documentation_grammar="doxygen"),
            LanguagePack(
                "cpp",
                "C++",
                (".cc", ".cpp", ".cxx", ".hpp", ".hh", ".hxx"),
                documentation_grammar="doxygen",
            ),
            LanguagePack("go", "Go", (".go",), documentation_grammar="godoc"),
        ]
        self._by_extension = {
            extension: pack for pack in self.packs for extension in pack.extensions
        }
        self._by_language = {pack.language: pack for pack in self.packs}

    def detect(self, path: Path) -> LanguagePack | None:
        return self._by_extension.get(path.suffix.lower())

    def by_language(self, language: str) -> LanguagePack:
        return self._by_language[language]
