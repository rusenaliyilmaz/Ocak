# Ocak

Ocak is a deterministic Tree-Sitter documentation exporter. It scans source code without building, importing, or executing the target project, extracts syntactic declarations and nearby documentation comments, and writes machine-readable or human-readable documentation artifacts.

It is useful when you need a repeatable source overview for a repository, package archive, or exact Git ref, especially for indexing, review, and AI context generation.

## Supported Languages

Ocak currently scans these extensions:

| Language | Extensions | Documentation comments |
| --- | --- | --- |
| Java | `.java` | Javadoc-style comments |
| Python | `.py` | Python docstrings |
| JavaScript | `.js`, `.jsx` | JSDoc-style comments |
| TypeScript | `.ts`, `.tsx` | JSDoc-style comments |
| Dart | `.dart` | Dartdoc-style comments |
| C | `.c` | Doxygen-style comments |
| C++ | `.cc`, `.cpp`, `.cxx`, `.hpp`, `.hh`, `.hxx` | Doxygen-style comments |
| Go | `.go` | Go comments |

Extraction is syntactic. Ocak records declarations, signatures, imports, exports where available, parse diagnostics, skipped files, and documentation comment fields such as parameters and returns.

## Installation And Development

Ocak requires Python 3.12 or newer.

Using `uv`:

```bash
uv sync --dev
uv run ocak --help
```

Using `venv` and `pip`:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e .
pip install pytest
ocak --help
```

The first run may populate the Tree-Sitter language-pack cache.

## CLI Usage

```bash
ocak REPOSITORY [OUTPUT_PATH] [options]
ocak --git-repo URL_OR_PATH --repo-ref REF [options]
ocak --archive-file PACKAGE.tar.gz [options]
ocak --version
```

`OUTPUT_PATH` is still accepted positionally for compatibility, but `--output` is preferred.

Current options:

| Option | Description |
| --- | --- |
| `--version` | Print the installed Ocak version and exit. |
| `--output PATH` | Documentation output directory. If omitted, Ocak writes to its default docset cache. |
| `--package-coordinate ECO:NAME@VERSION` | Package coordinate used to build a stable default cache path. The shape is `<ecosystem>:<package>@<version>`. |
| `--git-repo URL_OR_PATH` | Clone a Git repository URL or local repository path into a temporary directory and document it. |
| `--repo-ref REF` | Commit SHA, tag, or branch to fetch and check out from `--git-repo`. Required for Git input unless `--repo-branch` is used. |
| `--repo-branch BRANCH` | Branch to fetch from `--git-repo`. Kept as a branch-specific alternative to `--repo-ref`. |
| `--repo-subdir PATH` | Document only a relative subdirectory. For Git input, Ocak configures sparse checkout before materializing files. |
| `--archive-file PATH` | Extract a local tar archive into a temporary directory and document it. Supports tar formats accepted by Python `tarfile` in `r:*` mode. |
| `--archive-sha256 DIGEST` | Require a matching SHA-256 digest before extracting `--archive-file`. |
| `--ignore NAME` | Directory name to ignore in addition to defaults. Can be passed multiple times. |
| `--no-default-ignores` | Disable Ocak's default ignored directories; only explicitly supplied `--ignore` names are ignored. |
| `--include GLOB` | Relative path glob to include. Can be passed multiple times. Files must match at least one include when supplied. |
| `--exclude GLOB` | Relative path glob to exclude. Can be passed multiple times. Excludes win over includes. |
| `--max-file-size BYTES` | Maximum source file size to parse. Default: `1000000`. |
| `--max-file-count COUNT` | Maximum supported source files to parse. Must be greater than zero. Default: `50000`. |
| `--grammar-cache PATH` | Tree-Sitter language-pack cache directory. |
| `--format classic\|json\|compact` | Output format. Default: `classic`. Preferred spelling. |
| `--doc-type classic\|json\|compact` | Compatibility alias for `--format`. |
| `--preserve-nesting` | With `--format json`, mirror the source tree with one JSON file per source file plus JSON indexes. |
| `--max-expansion-ratio FLOAT` | Use source fallback when generated documentation for a file is larger than `source_size * FLOAT`. Must be greater than zero. |
| `--strict` | Return non-zero after writing output when skipped files, parser failures, parse errors, or scanner error diagnostics are present. |

Git command timeout is controlled by `OCAK_GIT_COMMAND_TIMEOUT_SECONDS` and defaults to `300` seconds.

Glob filters use repository-relative POSIX paths such as `src/**/*.py` or `tests/*`. A glob without `/` may match any path segment. `**/` matches zero or more path segments. Directory ignores match directory names, not full paths.

## Inputs

Ocak accepts exactly one input source per run:

| Input | Example | Notes |
| --- | --- | --- |
| Local repository or directory | `ocak /path/to/repo --output docs` | Scans files below the directory. |
| Git repository | `ocak --git-repo https://github.com/example/project.git --repo-ref v1.2.3 --output docs` | Fetches one ref with depth 1, checks out a detached commit, does not recurse submodules, and cleans up the temporary clone. |
| Tar archive | `ocak --archive-file package.tar.gz --archive-sha256 <digest> --output docs` | Validates member paths before extraction and rejects archive traversal and escaping links. |

Use `--repo-subdir` with any input source to document only part of a repository or archive.

## Output Formats

### Classic Markdown

```bash
ocak /path/to/repo --output docs
```

Classic output writes a mirrored Markdown documentation tree:

| Path | Contents |
| --- | --- |
| `README.md` | Export summary, language counts, symbol counts, and navigation. |
| `_index.md` and nested `_index.md` files | Directory and file indexes. |
| `<source-path>.md` | Per-source documentation page with imports, exports, symbols, signatures, parsed comment fields, and parse status. |
| `coverage.md` | Supported/skipped file counts, parse status, documented/undocumented symbol counts, and diagnostics. |
| `languages.md` | Supported language pack metadata and per-language file counts. |
| `symbols/*.md` | Symbol reports grouped by classes, interfaces, functions, and types. |

### JSON

```bash
ocak /path/to/repo --output docs --format json
```

JSON output writes `documentation.json` using schema `ocak-json-v1`. It contains repository metadata, summary counts, files, imports, exports, symbols, skipped files with reason codes, diagnostics with stable codes, and language-pack metadata.

Nested JSON output mirrors the source tree:

```bash
ocak /path/to/repo --output docs --format json --preserve-nesting
```

This writes root `documentation.json` with schema `ocak-json-nested-v1`, `_index.json` files for directories, and `<source-path>.json` files for source files.

### Compact

```bash
ocak /path/to/repo --output docs --format compact
```

Compact output writes `compact.txt`, a terse line-oriented format beginning with `ocak-compact-v1`. It is designed for low-overhead downstream processing and AI context while preserving signatures, documentation strings, parameters, diagnostics, and skipped-file records. `K` records include skipped-file reason codes and `X` records include diagnostic codes.

See [docs/diagnostics-schema.md](docs/diagnostics-schema.md) for the stable JSON and compact diagnostic schema.

## Examples

Document a local repository as Markdown:

```bash
uv run ocak ~/src/project --output ./project-docs
```

Document an exact Git tag as JSON:

```bash
uv run ocak --git-repo https://github.com/example/project.git --repo-ref v1.0.0 --output ./project-json --format json
```

Document a package inside a monorepo using sparse checkout:

```bash
uv run ocak --git-repo https://github.com/example/monorepo.git --repo-ref main --repo-subdir packages/widget --output ./widget-docs
```

Document a tar archive after verifying its digest:

```bash
uv run ocak --archive-file ./package.tar.gz --archive-sha256 0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef --repo-subdir package-root --output ./package-docs --format compact
```

Limit generated output expansion:

```bash
uv run ocak /path/to/repo --output ./docs --max-expansion-ratio 1.0
```

Fail CI on skipped files or parse diagnostics while still keeping generated output:

```bash
uv run ocak /path/to/repo --output ./docs --strict
```

Document only selected paths:

```bash
uv run ocak /path/to/repo --output ./docs --include 'src/**/*.py' --exclude 'src/generated/**'
```

## Python Library Usage

Ocak is also a Python library. Import stable public names from `ocak`:

```python
from ocak import ExportConfig, OcakError, export_documentation

config = ExportConfig(doc_type="json", include_globs=("src/**/*.py",))

try:
    result = export_documentation("/path/to/repo", "docs", config)
except OcakError as error:
    raise SystemExit(str(error))

print(result.parsed_file_count, result.skipped_file_count)
```

For class-based usage, call `DocumentationExporter().export(repository_path, output_path, config)`. Both APIs accept `str` or `pathlib.Path` paths and return `ExportResult`.

Stable public exports are documented in [docs/public-contract.md](docs/public-contract.md). Public exception types are `OcakError`, `OcakConfigError`, and `OcakStrictModeError`.

## Cache And Output Behavior

When `--output` and positional `OUTPUT_PATH` are omitted, Ocak writes to its default docset cache:

```text
<cache-root>/v1/docsets/<ecosystem>/<package>/<version>/docs
<cache-root>/v1/docsets/local/<repository-name>/latest/docs
```

The package path is used when `--package-coordinate` is provided. Otherwise local directory input uses the repository directory name, and Git/archive input uses `repository`.

The cache root can be overridden with `OCAK_CACHE_DIR`. Without an override, Ocak uses:

| Platform | Default cache root |
| --- | --- |
| macOS | `~/Library/Caches/dev.rusenaliyilmaz.ocak` |
| Linux and other POSIX systems | `${XDG_CACHE_HOME:-~/.cache}/ocak` |
| Windows | `%LOCALAPPDATA%\\Ocak\\Cache`, or `~/AppData/Local/Ocak/Cache` when `LOCALAPPDATA` is unset |

Tree-Sitter grammars are cached under `<cache-root>/v1/grammars/tree-sitter-language-pack` by default. Override this with `--grammar-cache` or `OCAK_TREE_SITTER_CACHE`.

Classic, JSON, nested JSON, and compact output directories are created if needed. Existing files at generated paths are overwritten; unrelated files in the output directory are not cleaned automatically.

## Testing

Run the test suite with:

```bash
uv run pytest
```

or, inside an activated virtual environment:

```bash
pytest
```

The tests cover supported-language extraction, syntax-error handling, parser-unavailable handling, output formats, expansion fallback, CLI validation, Git refs/tags/branches/subdirectories, submodule avoidance, and archive safety checks.

## Limitations And Security Notes

- Ocak does not build projects, import code, execute source files, resolve dependencies, type-check, or run language-specific tooling.
- Extraction is based on Tree-Sitter syntax and language-specific heuristics, so complex declarations, generated code patterns, macros, overloads, re-exports, and type inference may be incomplete.
- Unsupported extensions, files above `--max-file-size`, supported files above `--max-file-count`, binary-looking files, and unsafe symlink escapes are skipped or reported.
- Passing `--ignore` adds directory names to the default ignored-directory set. Use `--no-default-ignores` to disable defaults.
- `--include` and `--exclude` filters are path globs, not security boundaries. Archive and symlink safety checks still apply.
- Git input fetches a single ref at depth 1, checks out a detached commit, disables submodule recursion, and removes the temporary clone after export.
- Archive input validates member paths and escaping links before extraction. For untrusted archives, provide `--archive-sha256` and run Ocak in a constrained environment.
- Generated documentation may include source text or comments from the input repository, especially when `--max-expansion-ratio` triggers source fallback. Treat outputs according to the sensitivity of the scanned code.
