from __future__ import annotations

import argparse
import hashlib
import hmac
import os
import signal
import subprocess
import tarfile
import tempfile
import sys
from pathlib import Path

from ocak._version import __version__
from ocak.exceptions import OcakConfigError
from ocak.exporter import DocumentationExporter
from ocak.exporter import strict_failure_message
from ocak.models import ExportConfig
from ocak.paths import docset_output_path, parse_package_coordinate

GIT_COMMAND_TIMEOUT_SECONDS = int(os.environ.get("OCAK_GIT_COMMAND_TIMEOUT_SECONDS", "300"))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ocak",
        description="Export deterministic documentation from source files.",
    )
    parser.add_argument("repository", type=Path, nargs="?", help="Repository to scan")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "output_path",
        type=Path,
        nargs="?",
        help="Documentation output directory. Kept for backwards compatibility; prefer --output.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Documentation output directory. Defaults to Ocak's cache when omitted.",
    )
    parser.add_argument(
        "--package-coordinate",
        default=None,
        help="Package coordinate used for the default cache path, shaped as <ecosystem>:<package>@<version>.",
    )
    parser.add_argument(
        "--git-repo",
        default=None,
        help="Git repository URL or path to clone and document.",
    )
    parser.add_argument(
        "--repo-branch",
        default=None,
        help="Branch to clone from --git-repo. Only valid with --git-repo.",
    )
    parser.add_argument(
        "--repo-ref",
        default=None,
        help="Commit SHA, tag, or branch to check out from --git-repo.",
    )
    parser.add_argument(
        "--repo-subdir",
        default=None,
        help="Relative repository subdirectory to document.",
    )
    parser.add_argument(
        "--archive-file",
        type=Path,
        default=None,
        help="Local tar archive to extract and document.",
    )
    parser.add_argument(
        "--archive-sha256",
        default=None,
        help="Expected SHA-256 digest for --archive-file, checked before extraction.",
    )
    parser.add_argument(
        "--ignore",
        action="append",
        default=[],
        help="Directory name to ignore in addition to defaults. Can be passed multiple times.",
    )
    parser.add_argument(
        "--no-default-ignores",
        action="store_true",
        help="Disable Ocak's default ignored directories; only explicitly supplied --ignore names are ignored.",
    )
    parser.add_argument(
        "--include",
        action="append",
        default=[],
        metavar="GLOB",
        help="Relative path glob to include. Can be passed multiple times.",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="GLOB",
        help="Relative path glob to exclude. Can be passed multiple times.",
    )
    parser.add_argument(
        "--max-file-size",
        type=int,
        default=1_000_000,
        help="Maximum source file size in bytes.",
    )
    parser.add_argument(
        "--max-file-count",
        type=int,
        default=50_000,
        help="Maximum supported source files to parse.",
    )
    parser.add_argument(
        "--grammar-cache",
        type=Path,
        default=None,
        help="Tree-Sitter language-pack cache directory.",
    )
    parser.add_argument(
        "--doc-type",
        choices=("classic", "json", "compact"),
        default="classic",
        help="Output format: classic Markdown tree, structured JSON, or compact AI-oriented text.",
    )
    parser.add_argument(
        "--format",
        choices=("classic", "json", "compact"),
        dest="doc_type",
        help="Preferred alias for --doc-type.",
    )
    parser.add_argument(
        "--preserve-nesting",
        action="store_true",
        help="For --doc-type json, mirror the source tree with one JSON file per source file.",
    )
    parser.add_argument(
        "--max-expansion-ratio",
        type=float,
        default=None,
        help="Use source fallback for files whose generated documentation exceeds this source-size ratio.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Return non-zero if export has skipped files, parser failures, parse errors, or scanner error diagnostics.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    source_count = sum(source is not None for source in (args.repository, args.git_repo, args.archive_file))
    if source_count > 1:
        parser.error("provide exactly one source: positional repository, --git-repo, or --archive-file")
    if source_count == 0:
        parser.error("a repository path is required unless --git-repo or --archive-file is provided")
    if args.repo_branch is not None and args.repo_ref is not None:
        parser.error("provide either --repo-ref or --repo-branch, not both")
    if (args.repo_branch is not None or args.repo_ref is not None) and args.git_repo is None:
        parser.error("--repo-ref and --repo-branch are only valid with --git-repo")
    if args.git_repo is not None and args.repo_ref is None and args.repo_branch is None:
        parser.error("--repo-ref is required with --git-repo")
    if args.archive_sha256 is not None and args.archive_file is None:
        parser.error("--archive-sha256 is only valid with --archive-file")
    if args.output_path is not None and args.output is not None:
        parser.error("provide the output path either positionally or with --output, not both")
    output_path = args.output or args.output_path
    if args.package_coordinate is not None:
        try:
            parse_package_coordinate(args.package_coordinate)
        except ValueError as error:
            parser.error(str(error))
    if output_path is None:
        output_path = docset_output_path(args.package_coordinate, args.repository)
    if args.preserve_nesting and args.doc_type != "json":
        parser.error("--preserve-nesting is only valid with --format json")
    if args.max_file_count <= 0:
        parser.error("--max-file-count must be greater than 0")
    if args.max_expansion_ratio is not None and args.max_expansion_ratio <= 0:
        parser.error("--max-expansion-ratio must be greater than 0")
    try:
        config = ExportConfig(
            ignored_directories=set(args.ignore) if args.ignore else None,
            use_default_ignores=not args.no_default_ignores,
            include_globs=tuple(args.include),
            exclude_globs=tuple(args.exclude),
            max_file_size=args.max_file_size,
            max_file_count=args.max_file_count,
            grammar_cache_dir=args.grammar_cache,
            doc_type=args.doc_type,
            preserve_nesting=args.preserve_nesting,
            max_expansion_ratio=args.max_expansion_ratio,
            strict=False,
        )
    except OcakConfigError as error:
        parser.error(str(error))
    prepared_source: PreparedSource | None = None
    repository_path = args.repository
    if args.git_repo is not None:
        _progress(f"Preparing Git source: {args.git_repo}")
        repository_path, prepared_source = _clone_git_repository(
            args.git_repo,
            args.repo_ref or args.repo_branch,
            args.repo_subdir,
            parser,
        )
    elif args.archive_file is not None:
        _progress(f"Preparing archive source: {args.archive_file}")
        repository_path, prepared_source = _extract_archive(args.archive_file, args.archive_sha256, parser)
    try:
        if args.repo_subdir is not None:
            _progress(f"Resolving repository subdirectory: {args.repo_subdir}")
            repository_path = _resolve_repo_subdir(repository_path, args.repo_subdir, parser)
        _progress(f"Exporting documentation from: {repository_path}")
        _progress(f"Documentation output: {output_path}")
        result = DocumentationExporter().export(repository_path, output_path, config)
    finally:
        if prepared_source is not None:
            _progress("Cleaning up prepared source")
            prepared_source.cleanup()
    print(
        f"Exported {result.parsed_file_count} parsed files, "
        f"{result.partially_parsed_file_count} partial files, "
        f"{result.skipped_file_count} skipped files to {output_path}"
    )
    if args.strict and result.has_strict_failures:
        print(f"[ocak] {strict_failure_message(result)}", file=sys.stderr)
        return 1
    return 0


def _progress(message: str) -> None:
    print(f"[ocak] {message}", file=sys.stderr, flush=True)


def _clone_git_repository(
    git_repo: str,
    repo_ref: str | None,
    repo_subdir: str | None,
    parser: argparse.ArgumentParser,
) -> tuple[Path, "PreparedSource"]:
    clone_dir = tempfile.TemporaryDirectory(prefix="ocak-git-")
    target = Path(clone_dir.name) / "repo"
    target.mkdir()
    _progress(f"Git temp directory: {target}")
    _progress("Initializing Git repository")
    init = _run_git_command(["git", "-C", str(target), "init", "--quiet"], clone_dir, parser)
    if init.returncode != 0:
        clone_dir.cleanup()
        message = init.stderr.strip() or init.stdout.strip() or "git init failed"
        parser.error(message)
    _progress("Adding Git remote")
    remote = _run_git_command(["git", "-C", str(target), "remote", "add", "origin", git_repo], clone_dir, parser)
    if remote.returncode != 0:
        clone_dir.cleanup()
        message = remote.stderr.strip() or remote.stdout.strip() or "git remote add failed"
        parser.error(message)

    if repo_subdir is not None:
        _validate_repo_subdir_argument(repo_subdir, parser)
        _progress(f"Initializing sparse checkout for: {repo_subdir}")
        sparse_init = _run_git_command(
            ["git", "-C", str(target), "sparse-checkout", "init", "--cone"],
            clone_dir,
            parser,
        )
        if sparse_init.returncode != 0:
            clone_dir.cleanup()
            message = sparse_init.stderr.strip() or sparse_init.stdout.strip() or "failed to initialize sparse checkout"
            parser.error(message)
        _progress("Configuring sparse checkout paths")
        sparse_set = _run_git_command(
            ["git", "-C", str(target), "sparse-checkout", "set", "--", repo_subdir],
            clone_dir,
            parser,
        )
        if sparse_set.returncode != 0:
            clone_dir.cleanup()
            message = sparse_set.stderr.strip() or sparse_set.stdout.strip() or "failed to configure sparse checkout"
            parser.error(message)

    _progress(f"Fetching Git ref: {repo_ref or 'HEAD'}")
    commit_sha = _fetch_git_ref(target, repo_ref or "HEAD", clone_dir, parser)
    if commit_sha is None:
        clone_dir.cleanup()
        parser.error(f"ref '{repo_ref}' is unavailable in {git_repo}")

    _progress(f"Checking out commit: {commit_sha}")
    checkout = _run_git_command(
        ["git", "-C", str(target), "-c", "submodule.recurse=false", "checkout", "--quiet", "--detach", commit_sha],
        clone_dir,
        parser,
    )
    if checkout.returncode != 0:
        clone_dir.cleanup()
        message = checkout.stderr.strip() or checkout.stdout.strip() or f"failed to check out ref '{repo_ref}'"
        parser.error(message)
    _progress("Git source is ready")
    return target, PreparedSource(clone_dir)


def _fetch_git_ref(
    repository_path: Path,
    repo_ref: str,
    prepared_directory: tempfile.TemporaryDirectory[str],
    parser: argparse.ArgumentParser,
) -> str | None:
    candidates = [
        repo_ref,
        f"refs/heads/{repo_ref}",
        f"refs/tags/{repo_ref}",
    ]
    for candidate in candidates:
        _progress(f"Trying Git fetch candidate: {candidate}")
        fetch = _run_git_command(
            [
                "git",
                "-C",
                str(repository_path),
                "-c",
                "filter.lfs.required=false",
                "-c",
                "submodule.recurse=false",
                "fetch",
                "--depth",
                "1",
                "--no-tags",
                "origin",
                candidate,
            ],
            prepared_directory,
            parser,
        )
        if fetch.returncode != 0:
            _progress(f"Git fetch candidate unavailable: {candidate}")
            continue
        _progress("Resolving fetched commit")
        resolved = _run_git_command(
            [
                "git",
                "-C",
                str(repository_path),
                "rev-parse",
                "--verify",
                "--quiet",
                "--end-of-options",
                "FETCH_HEAD^{commit}",
            ],
            prepared_directory,
            parser,
        )
        if resolved.returncode == 0:
            _progress(f"Resolved Git commit: {resolved.stdout.strip()}")
            return resolved.stdout.strip()
    return None


def _run_git_command(
    command: list[str],
    prepared_directory: tempfile.TemporaryDirectory[str],
    parser: argparse.ArgumentParser,
) -> subprocess.CompletedProcess[str]:
    process: subprocess.Popen[str] | None = None
    try:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        stdout, stderr = process.communicate(timeout=GIT_COMMAND_TIMEOUT_SECONDS)
        return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)
    except subprocess.TimeoutExpired:
        if process is not None:
            os.killpg(process.pid, signal.SIGKILL)
            process.communicate()
        prepared_directory.cleanup()
        parser.error(f"git command timed out after {GIT_COMMAND_TIMEOUT_SECONDS} seconds: {' '.join(command[:4])} ...")


def _extract_archive(
    archive_file: Path,
    archive_sha256: str | None,
    parser: argparse.ArgumentParser,
) -> tuple[Path, "PreparedSource"]:
    archive_file = archive_file.expanduser()
    if not archive_file.is_file():
        parser.error(f"archive file '{archive_file}' does not exist")
    if archive_sha256 is not None:
        _progress("Verifying archive SHA-256")
        _verify_archive_sha256(archive_file, archive_sha256, parser)

    extract_dir = tempfile.TemporaryDirectory(prefix="ocak-archive-")
    target = Path(extract_dir.name) / "repo"
    target.mkdir()
    _progress(f"Archive temp directory: {target}")
    try:
        with tarfile.open(archive_file, mode="r:*") as archive:
            _progress("Validating archive members")
            _validate_tar_members(archive, target, parser)
            _progress("Extracting archive")
            archive.extractall(target, filter="fully_trusted")
    except SystemExit:
        extract_dir.cleanup()
        raise
    except tarfile.TarError as exc:
        extract_dir.cleanup()
        parser.error(f"invalid archive '{archive_file}': {exc}")
    except OSError as exc:
        extract_dir.cleanup()
        parser.error(f"could not extract archive '{archive_file}': {exc}")
    _progress("Archive source is ready")
    return target, PreparedSource(extract_dir)


def _verify_archive_sha256(archive_file: Path, expected_sha256: str, parser: argparse.ArgumentParser) -> None:
    expected = expected_sha256.lower()
    if len(expected) != 64 or any(character not in "0123456789abcdef" for character in expected):
        parser.error("--archive-sha256 must be a 64-character hexadecimal digest")
    digest = hashlib.sha256()
    with archive_file.open("rb") as archive:
        for chunk in iter(lambda: archive.read(1024 * 1024), b""):
            digest.update(chunk)
    actual = digest.hexdigest()
    if not hmac.compare_digest(actual, expected):
        parser.error(f"archive SHA-256 mismatch: expected {expected}, got {actual}")


def _validate_tar_members(
    archive: tarfile.TarFile,
    extraction_root: Path,
    parser: argparse.ArgumentParser,
) -> None:
    members = archive.getmembers()
    root = extraction_root.resolve()
    for member in members:
        member_path = _safe_member_target(root, member.name, parser)
        if member.isdir() or member.isfile():
            continue
        if member.issym() or member.islnk():
            link_path = Path(member.linkname)
            link_target = link_path if link_path.is_absolute() else member_path.parent / link_path
            if not _is_relative_to(link_target.resolve(strict=False), root):
                parser.error(f"archive link '{member.name}' escapes extraction root")
            continue
        parser.error(f"archive member '{member.name}' has unsupported file type")


def _safe_member_target(root: Path, member_name: str, parser: argparse.ArgumentParser) -> Path:
    member_path = Path(member_name)
    if member_path.is_absolute() or ".." in member_path.parts:
        parser.error(f"archive member '{member_name}' escapes extraction root")
    target = (root / member_path).resolve(strict=False)
    if not _is_relative_to(target, root):
        parser.error(f"archive member '{member_name}' escapes extraction root")
    return target


def _resolve_repo_subdir(
    repository_path: Path | None,
    repo_subdir: str,
    parser: argparse.ArgumentParser,
) -> Path:
    if repository_path is None:
        parser.error("internal error: repository path was not prepared")
    _validate_repo_subdir_argument(repo_subdir, parser)
    root = repository_path.resolve()
    target = (root / repo_subdir).resolve(strict=True)
    if not _is_relative_to(target, root):
        parser.error("--repo-subdir must remain inside the repository")
    if not target.is_dir():
        parser.error(f"--repo-subdir '{repo_subdir}' is not a directory")
    return target


def _validate_repo_subdir_argument(repo_subdir: str, parser: argparse.ArgumentParser) -> None:
    subdir_path = Path(repo_subdir)
    if subdir_path.is_absolute() or ".." in subdir_path.parts:
        parser.error("--repo-subdir must be a relative path without '..'")


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


class PreparedSource:
    def __init__(self, temporary_directory: tempfile.TemporaryDirectory[str]) -> None:
        self.temporary_directory = temporary_directory

    def cleanup(self) -> None:
        self.temporary_directory.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())
