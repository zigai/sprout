from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path, PurePosixPath
from types import TracebackType
from typing import Self

from sprout.errors import SproutTemplateSourceError
from sprout.process import run_subprocess

_CLONE_TIMEOUT_SECONDS = 30.0


class TemplateSource:
    """Own a resolved local template root and any temporary clone behind it."""

    def __init__(
        self,
        root: Path,
        temporary_directory: tempfile.TemporaryDirectory[str] | None = None,
    ) -> None:
        self.root = root
        self._temporary_directory = temporary_directory

    @classmethod
    def from_source(cls, template_src: str) -> TemplateSource:
        try:
            candidate = Path(template_src).expanduser()
        except RuntimeError as e:
            raise SproutTemplateSourceError(
                f"cannot determine home directory for template source '{template_src}'."
            ) from e

        if candidate.exists():
            if not candidate.is_dir():
                raise SproutTemplateSourceError(
                    f"template source {template_src} must be a directory."
                )

            return cls(candidate.resolve())

        url, subdirectory = _parse_remote_source(template_src)
        git_executable = _resolve_git_executable()
        try:
            temporary_directory = tempfile.TemporaryDirectory(prefix="sprout-template-")
        except OSError as e:
            raise SproutTemplateSourceError(
                "failed to create temporary directory for template clone."
            ) from e

        clone_dir = Path(temporary_directory.name) / "template"

        try:
            _clone(git_executable, url, clone_dir, subdirectory)
            root = _resolve_subdirectory(clone_dir, subdirectory)
        except BaseException as error:
            _cleanup_failed_clone(temporary_directory, error)
            raise

        return cls(root, temporary_directory)

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exception_type: type[BaseException] | None,
        e: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        del exception_type, e, traceback
        self.close()

    def close(self) -> None:
        temporary_directory = self._temporary_directory
        if temporary_directory is None:
            return

        self._temporary_directory = None
        temporary_directory.cleanup()


def _cleanup_failed_clone(
    temporary_directory: tempfile.TemporaryDirectory[str],
    error: BaseException,
) -> None:
    try:
        temporary_directory.cleanup()
    except OSError:
        error.add_note("failed to clean up temporary template directory.")


def _resolve_git_executable() -> str:
    git_executable = shutil.which("git")
    if git_executable is None:
        raise SproutTemplateSourceError("git is required to clone remote templates.")

    return git_executable


def _clone(
    git_executable: str,
    url: str,
    target_dir: Path,
    subdirectory: PurePosixPath | None,
) -> None:
    clone_args = ["clone", "--depth", "1"]
    if subdirectory is not None:
        clone_args += ["--filter=blob:none", "--sparse"]

    steps: list[tuple[str, list[str]]] = [
        ("clone", [git_executable, *clone_args, "--", url, str(target_dir)])
    ]
    if subdirectory is not None:
        steps.append(
            (
                "sparse checkout",
                [
                    git_executable,
                    "-C",
                    str(target_dir),
                    "sparse-checkout",
                    "set",
                    "--skip-checks",
                    "--",
                    subdirectory.as_posix(),
                ],
            )
        )

    for step_label, command in steps:
        try:
            run_subprocess(
                command,
                check=True,
                timeout=_CLONE_TIMEOUT_SECONDS,
                subprocess_run=subprocess.run,
            )
        except subprocess.TimeoutExpired as e:
            raise SproutTemplateSourceError(
                f"timed out during git {step_label} after {_CLONE_TIMEOUT_SECONDS:g}s."
            ) from e
        except subprocess.CalledProcessError as e:
            stderr = e.stderr if isinstance(e.stderr, str) else ""
            raise SproutTemplateSourceError(_diagnose_git_failure(step_label, stderr)) from e
        except OSError as e:
            raise SproutTemplateSourceError(
                f"failed to launch git {step_label} for remote template."
            ) from e


def _diagnose_git_failure(step_label: str, stderr: str) -> str:
    base = (
        "failed to clone remote template"
        if step_label == "clone"
        else "failed to check out template subdirectory from remote repository"
    )
    reason = _classify_git_error(stderr)
    if reason is None:
        return f"{base}."

    return f"{base}: {reason}."


def _classify_git_error(stderr: str) -> str | None:
    lowered = stderr.lower()
    if not lowered.strip():
        return None
    if any(
        token in lowered
        for token in (
            "authentication failed",
            "could not read username",
            "terminal prompts disabled",
            "permission denied",
            "access denied",
            "returned error: 401",
            "returned error: 403",
        )
    ):
        return "authentication failed"
    if any(
        token in lowered
        for token in (
            "not found",
            "does not exist",
            "does not appear to be a git repository",
            "returned error: 404",
        )
    ):
        return "repository not found"
    if any(
        token in lowered
        for token in (
            "could not resolve host",
            "connection refused",
            "connection timed out",
            "network is unreachable",
            "failed to connect",
            "unable to access",
        )
    ):
        return "could not reach remote host"
    if any(
        token in lowered
        for token in (
            "remote branch",
            "did not match any file",
            "pathspec",
        )
    ):
        return "requested branch or path was not found"

    return None


def _resolve_subdirectory(clone_dir: Path, subdirectory: PurePosixPath | None) -> Path:
    if subdirectory is None:
        return clone_dir

    repository_root = clone_dir.resolve()
    root = (clone_dir / subdirectory).resolve()
    if not root.is_relative_to(repository_root):
        raise SproutTemplateSourceError(
            f"template path {subdirectory} resolves outside the repository."
        )
    if not root.is_dir():
        raise SproutTemplateSourceError(
            f"template path {subdirectory} is not a directory in the repository."
        )
    if not (root / "sprout.py").is_file():
        raise SproutTemplateSourceError(f"template path {subdirectory} has no sprout.py.")

    return root


def _parse_remote_source(template_src: str) -> tuple[str, PurePosixPath | None]:
    cleaned = template_src.strip()
    shorthand = _parse_github_shorthand(cleaned)
    if shorthand is not None:
        return shorthand

    url, separator, path = cleaned.partition("#")
    if not separator:
        return url, None

    return url, _parse_subdirectory(path, template_src)


def _parse_github_shorthand(source: str) -> tuple[str, PurePosixPath | None] | None:
    if any(character in source for character in " :#\\") or source.startswith(("/", ".", "~")):
        return None

    owner, _, rest = source.partition("/")
    repo, _, path = rest.partition("/")
    if not owner or not repo:
        return None

    repo_name = repo if repo.endswith(".git") else f"{repo}.git"
    url = f"https://github.com/{owner}/{repo_name}"
    if not path:
        return url, None

    return url, _parse_subdirectory(path, source)


def _parse_subdirectory(path: str, template_src: str) -> PurePosixPath:
    subdirectory = PurePosixPath(path.strip().strip("/"))
    if subdirectory.parts in {(), (".",)}:
        raise SproutTemplateSourceError(
            f"template source {template_src} has an empty template path."
        )
    if ".." in subdirectory.parts:
        raise SproutTemplateSourceError(
            f"template path {path} in {template_src} escapes the repository."
        )

    return subdirectory


__all__ = ["TemplateSource"]
