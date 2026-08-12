from __future__ import annotations

import os
import re
import sys
from pathlib import Path


def ocak_cache_dir() -> Path:
    override = os.environ.get("OCAK_CACHE_DIR") or os.environ.get("DEFTER_CACHE_DIR") or os.environ.get("DOCTEXT_CACHE_DIR")
    if override:
        return Path(override).expanduser()

    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "dev.rusenaliyilmaz.ocak"

    if os.name == "nt":
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            return Path(local_app_data) / "Ocak" / "Cache"
        return Path.home() / "AppData" / "Local" / "Ocak" / "Cache"

    xdg_cache_home = os.environ.get("XDG_CACHE_HOME")
    if xdg_cache_home:
        return Path(xdg_cache_home).expanduser() / "ocak"
    return Path.home() / ".cache" / "ocak"


def ocak_cache_path(*parts: str) -> Path:
    return ocak_cache_dir().joinpath(*parts)


def defter_cache_dir() -> Path:
    return ocak_cache_dir()


def defter_cache_path(*parts: str) -> Path:
    return ocak_cache_path(*parts)


def doctext_cache_dir() -> Path:
    return ocak_cache_dir()


def doctext_cache_path(*parts: str) -> Path:
    return ocak_cache_path(*parts)


def default_docsets_dir() -> Path:
    return ocak_cache_path("v1", "docsets")


def default_grammar_cache_dir() -> Path:
    return ocak_cache_path("v1", "grammars", "tree-sitter-language-pack")


def docset_output_path(package_coordinate: str | None, repository: Path | None) -> Path:
    if package_coordinate:
        ecosystem, package, version = parse_package_coordinate(package_coordinate)
        return default_docsets_dir() / ecosystem / safe_path(package) / safe_segment(version) / "docs"

    repository_name = repository.name if repository is not None else "repository"
    return default_docsets_dir() / "local" / safe_segment(repository_name) / "latest" / "docs"


def parse_package_coordinate(package_coordinate: str) -> tuple[str, str, str]:
    if ":" not in package_coordinate or "@" not in package_coordinate:
        raise ValueError("package coordinate must use <ecosystem>:<package>@<version>")
    ecosystem, rest = package_coordinate.split(":", 1)
    package, version = rest.rsplit("@", 1)
    if not ecosystem or not package or not version:
        raise ValueError("package coordinate must use <ecosystem>:<package>@<version>")
    return safe_segment(ecosystem), package, version


def safe_path(value: str) -> Path:
    return Path(*[safe_segment(segment) for segment in value.replace("\\", "/").replace(":", "/").split("/") if segment])


def safe_segment(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value.strip())
    cleaned = cleaned.strip("._")
    return cleaned or "unknown"
