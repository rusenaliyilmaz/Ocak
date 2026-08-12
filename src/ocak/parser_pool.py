from __future__ import annotations

import os
from pathlib import Path

import tree_sitter_language_pack as language_pack
from tree_sitter import Parser
from tree_sitter_language_pack import PackConfig

from ocak.models import ExportConfig
from ocak.paths import default_grammar_cache_dir


class ParserUnavailableError(RuntimeError):
    def __init__(self, language: str, cause: Exception) -> None:
        self.language = language
        self.cause = cause
        super().__init__(f"parser unavailable for {language}: {cause}")


class ParserPool:
    def __init__(self, config: ExportConfig) -> None:
        cache_dir = config.grammar_cache_dir
        if cache_dir is None:
            cache_dir = Path(os.environ.get("OCAK_TREE_SITTER_CACHE") or default_grammar_cache_dir())
        cache_dir = cache_dir.resolve()
        cache_dir.mkdir(parents=True, exist_ok=True)
        language_pack.configure(PackConfig(cache_dir=str(cache_dir)))
        self._parsers: dict[str, Parser] = {}

    def parser_for(self, language: str) -> Parser:
        if language not in self._parsers:
            try:
                self._parsers[language] = language_pack.get_parser(language)
            except Exception as exc:
                raise ParserUnavailableError(language, exc) from exc
        return self._parsers[language]
