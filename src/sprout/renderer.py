from __future__ import annotations

import errno
import fnmatch
import shutil
import stat
import tempfile
import threading
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

from jinja2 import Environment
from jinja2.ext import Extension

from sprout.errors import SproutError, SproutGenerationError
from sprout.extensions.environment import build_environment
from sprout.manifest import SkipPredicate
from sprout.prompt.question import DefaultValue

_RENDERED_SOURCES: ContextVar[dict[str, str] | None] = ContextVar(
    "sprout_rendered_sources",
    default=None,
)
_DESTINATION_LOCKS_GUARD = threading.Lock()


@dataclass
class DestinationLockEntry:
    lock: threading.RLock
    users: int = 0


_DESTINATION_LOCKS: dict[Path, DestinationLockEntry] = {}


@contextmanager
def _destination_lock(destination: Path) -> Generator[None]:
    try:
        key = destination.resolve()
    except OSError:
        key = destination

    with _DESTINATION_LOCKS_GUARD:
        entry = _DESTINATION_LOCKS.get(key)
        if entry is None:
            entry = DestinationLockEntry(lock=threading.RLock())
            _DESTINATION_LOCKS[key] = entry

        entry.users += 1

    try:
        with entry.lock:
            yield
    finally:
        with _DESTINATION_LOCKS_GUARD:
            entry.users -= 1
            if entry.users == 0 and _DESTINATION_LOCKS.get(key) is entry:
                _DESTINATION_LOCKS.pop(key, None)


def _merge_ignore_patterns(ignore: Sequence[str] | None) -> list[str]:
    patterns = list(ignore or ())
    for pattern in ("*.pyc", "*.pyo", "*.pyd", "*.swp", "*~", ".DS_Store"):
        if pattern not in patterns:
            patterns.append(pattern)

    return patterns


def _should_ignore_path(path: Path, ignore_patterns: Sequence[str]) -> bool:
    if "__pycache__" in path.parts:
        return True

    return any(fnmatch.fnmatch(path.name, pattern) for pattern in ignore_patterns)


def list_template_files(
    template_dir: Path,
    *,
    ignore: Sequence[str] | None = None,
) -> list[Path]:
    ignore_patterns = _merge_ignore_patterns(ignore)
    files: list[Path] = []

    for source in sorted(template_dir.rglob("*")):
        if _should_ignore_path(source, ignore_patterns):
            continue

        try:
            is_dir = source.is_dir()
        except OSError as e:
            relative = source.relative_to(template_dir).as_posix()
            raise SproutGenerationError(f"failed to inspect template path '{relative}': {e}") from e

        if source.is_symlink() and is_dir:
            relative = source.relative_to(template_dir).as_posix()
            raise SproutGenerationError(
                f"template path '{relative}' is a symlinked directory, which is not supported."
            )

        if not is_dir:
            files.append(source)

    return files


@contextmanager
def track_rendered_sources() -> Generator[dict[str, str]]:
    recorded: dict[str, str] = {}
    token = _RENDERED_SOURCES.set(recorded)
    try:
        yield recorded
    finally:
        _RENDERED_SOURCES.reset(token)


class TemplateRenderer:
    """Render files from one template directory into one destination."""

    def __init__(
        self,
        *,
        env: Environment,
        template_dir: Path,
        destination: Path,
        answers: dict[str, DefaultValue],
        skip: SkipPredicate | None = None,
        render_paths: bool = False,
        ignore: Sequence[str] | None = None,
    ) -> None:
        self.env = env
        self.template_dir = template_dir
        self.destination = destination
        self.answers = answers
        self.skip = skip
        self.render_paths = render_paths
        self.ignore_patterns = _merge_ignore_patterns(ignore)

    def render(self, *, prepare: Callable[[], None] | None = None) -> list[Path]:
        with _destination_lock(self.destination):
            if prepare is not None:
                with self._stage():
                    prepare()
                    return self.render()

            with self._stage() as (planned, staging):
                backup_directory = tempfile.TemporaryDirectory(
                    prefix=".sprout-backups-",
                    dir=self.destination,
                    delete=False,
                )
                backups = Path(backup_directory.name)
                restore_failed = False
                written: list[tuple[Path, Path | None]] = []
                try:
                    for index, (source, target_relative, _relative_str) in enumerate(planned):
                        target = self._destination_path(target_relative)

                        target.parent.mkdir(parents=True, exist_ok=True)
                        backup = backups / str(index) if target.exists() else None
                        if backup is not None:
                            shutil.copy2(target, backup)
                            if source.suffix == ".jinja":
                                shutil.copymode(target, staging / target_relative)

                        written.append((target, backup))
                        (staging / target_relative).replace(target)
                except BaseException as e:
                    errors: list[BaseException] = [e, *self._restore_files(written)]
                    restore_failed = len(errors) > 1

                    if len(errors) > 1:
                        raise BaseExceptionGroup(
                            f"Failed to restore generated destination files; backups remain at {backups}.",
                            errors,
                        ) from None

                    raise
                finally:
                    if not restore_failed:
                        backup_directory.cleanup()

            return [target_relative for _source, target_relative, _relative_str in planned]

    def _destination_path(self, relative: Path) -> Path:
        target = (self.destination / relative).resolve()
        if not target.is_relative_to(self.destination.resolve()):
            raise SproutGenerationError(f"'{relative}' must stay within the destination directory.")

        return target

    def _restore_files(self, written: Sequence[tuple[Path, Path | None]]) -> list[OSError]:
        errors: list[OSError] = []
        for target, backup in reversed(written):
            try:
                if backup is None:
                    target.unlink(missing_ok=True)
                else:
                    backup.replace(target)
            except OSError as e:
                errors.append(e)

        return errors

    @contextmanager
    def _stage(self) -> Generator[tuple[list[tuple[Path, Path, str]], Path]]:
        planned: list[tuple[Path, Path, str]] = []
        targets: dict[Path, str] = {}

        for source in list_template_files(self.template_dir, ignore=self.ignore_patterns):
            relative = source.relative_to(self.template_dir)
            relative_str = relative.as_posix()
            if self.skip and self.skip(relative_str, self.answers):
                continue

            target_relative = self._resolve_target_relative(source, relative)
            try:
                target_path = (self.destination / target_relative).resolve()
            except OSError as e:
                raise SproutGenerationError(
                    f"invalid rendered path '{target_relative.as_posix()}': {e.strerror or e}."
                ) from e

            if target_path in targets:
                raise SproutGenerationError(
                    f"'{targets[target_path]}' and '{relative_str}' map to the same destination file."
                )

            targets[target_path] = relative_str
            planned.append((source, target_relative, relative_str))

        recorder = _RENDERED_SOURCES.get()
        if recorder is not None:
            for _source, target_relative, relative_str in planned:
                recorder[target_relative.as_posix()] = relative_str

        try:
            self.destination.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix=".sprout-", dir=self.destination) as directory:
                staging = Path(directory)
                self._stage_files(planned, staging)
                yield planned, staging
        except OSError as e:
            raise SproutGenerationError("failed to write generated files.") from e

    def _stage_files(
        self,
        planned: Sequence[tuple[Path, Path, str]],
        staging: Path,
    ) -> None:
        for source, target_relative, relative_str in planned:
            target = staging / target_relative
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.touch(exist_ok=False)
            except FileExistsError as e:
                raise SproutGenerationError(
                    f"'{relative_str}' conflicts with another destination path."
                ) from e
            except OSError as e:
                if e.errno == errno.ENAMETOOLONG:
                    raise SproutGenerationError(
                        f"invalid rendered path '{target_relative.as_posix()}': {e.strerror or e}."
                    ) from e

                raise

            self._render_source_file(source, target_relative, relative_str, destination=staging)

    def _resolve_target_relative(self, source: Path, relative: Path) -> Path:
        relative_str = relative.as_posix()
        target_relative = self._render_target_relative(source, relative, relative_str)
        self._validate_destination_target(target_relative, relative_str)

        return target_relative

    def _render_target_relative(self, source: Path, relative: Path, relative_str: str) -> Path:
        target_relative = self._render_relative_path(relative, relative_str)
        if target_relative.is_absolute() or ".." in target_relative.parts:
            raise SproutGenerationError(
                f"rendered path for '{relative_str}' must stay within the destination directory."
            )

        if source.suffix == ".jinja":
            stripped_name = target_relative.name.removesuffix(".jinja")
            if stripped_name == "..":
                raise SproutGenerationError(
                    f"rendered path for '{relative_str}' must stay within the destination directory."
                )
            if not stripped_name or stripped_name == ".":
                raise SproutGenerationError(
                    f"rendered path for '{relative_str}' must not be empty."
                )

            try:
                target_relative = target_relative.with_name(stripped_name)
            except ValueError as e:
                raise SproutGenerationError(f"invalid rendered path '{relative_str}': {e}.") from e

        if target_relative == Path() or (
            not relative.name.startswith(".") and target_relative.name.startswith(".")
        ):
            raise SproutGenerationError(f"rendered path for '{relative_str}' must not be empty.")

        return target_relative

    def _render_relative_path(self, relative: Path, relative_str: str) -> Path:
        if not self.render_paths:
            return relative

        try:
            rendered = self.env.from_string(relative_str).render(**self.answers)
        except SproutError:
            raise
        except Exception as e:
            raise SproutGenerationError(
                f"failed to render template path '{relative_str}': {e}"
            ) from e

        if "\x00" in rendered:
            raise SproutGenerationError(
                f"invalid rendered path '{relative_str}': path contains null byte."
            )

        if (
            not rendered
            or (not rendered.startswith("/") and any(part == "" for part in rendered.split("/")))
            or rendered.split("/")[-1] == "."
        ):
            raise SproutGenerationError(f"rendered path for '{relative_str}' must not be empty.")

        return Path(rendered)

    def _validate_destination_target(self, target_relative: Path, relative_str: str) -> None:
        try:
            destination_root = self.destination.resolve()
            resolved_target = (self.destination / target_relative).resolve()
        except OSError as e:
            raise SproutGenerationError(
                f"invalid rendered path '{target_relative.as_posix()}': {e.strerror or e}."
            ) from e

        if not resolved_target.is_relative_to(destination_root):
            raise SproutGenerationError(
                f"rendered path for '{relative_str}' must stay within the destination directory."
            )

        try:
            (self.destination / target_relative).lstat()
        except OSError as e:
            if e.errno not in {errno.ENOENT, errno.ENOTDIR}:
                raise SproutGenerationError(
                    f"invalid rendered path '{target_relative.as_posix()}': {e.strerror or e}."
                ) from e

        try:
            is_dir = (self.destination / target_relative).is_dir()
        except OSError as e:
            raise SproutGenerationError(
                f"invalid rendered path '{target_relative.as_posix()}': {e.strerror or e}."
            ) from e

        if is_dir:
            raise SproutGenerationError(
                f"destination '{target_relative}' is a directory, not a file."
            )

        self._validate_destination_parents(target_relative)

    def _validate_destination_parents(self, target_relative: Path) -> None:
        for parent in (self.destination / target_relative).parents:
            if parent == self.destination:
                break

            try:
                parent_exists = parent.exists()
                parent_is_dir = parent.is_dir() if parent_exists else False
            except OSError as e:
                raise SproutGenerationError(
                    f"invalid rendered path '{target_relative.as_posix()}': {e.strerror or e}."
                ) from e

            if parent_exists and not parent_is_dir:
                raise SproutGenerationError(f"destination parent '{parent}' is not a directory.")

    def _render_source_file(
        self,
        source: Path,
        target_relative: Path,
        relative_str: str,
        *,
        destination: Path,
    ) -> None:
        target_path = destination / target_relative
        if source.suffix == ".jinja":
            try:
                template = self.env.get_template(relative_str)
                rendered = template.render(**self.answers)
            except UnicodeDecodeError as e:
                raise SproutGenerationError(
                    f"template file '{relative_str}' is not valid UTF-8: {e}"
                ) from e
            except SproutError:
                raise
            except Exception as e:
                raise SproutGenerationError(
                    f"failed to render template '{relative_str}': {e}"
                ) from e

            try:
                target_path.write_text(rendered, encoding="utf-8")
                execute_bits = stat.S_IMODE(source.stat().st_mode) & 0o111
                if execute_bits:
                    current_mode = stat.S_IMODE(target_path.stat().st_mode)
                    allowed_execute_bits = (current_mode & 0o444) >> 2
                    target_path.chmod(current_mode | (execute_bits & allowed_execute_bits))
            except OSError as e:
                raise SproutGenerationError(
                    f"failed to write destination file '{target_relative.as_posix()}'."
                ) from e

            return

        try:
            shutil.copy2(source, target_path)
        except OSError as e:
            raise SproutGenerationError(
                f"failed to copy destination file '{target_relative.as_posix()}'."
            ) from e


def render_templates(
    env: Environment | None,
    template_dir: Path,
    destination: Path,
    answers: dict[str, DefaultValue],
    *,
    skip: SkipPredicate | None = None,
    render_paths: bool = False,
    ignore: Sequence[str] | None = None,
    extensions: Sequence[type[Extension]] | None = None,
    prepare: Callable[[], None] | None = None,
) -> list[Path]:
    """
    Render a template directory into ``destination``.

    - If ``render_paths`` is True, treat relative paths as Jinja templates and render them with
      ``answers`` (useful for names like ``"{{ package_name }}"``).
    - ``ignore`` is a list of glob patterns (matched against file name) and special names to skip.
    - ``prepare`` runs after staged validation and before final rendering and writing.
    """
    if env is None:
        env = build_environment(template_dir, extensions=extensions or ())

    renderer = TemplateRenderer(
        env=env,
        template_dir=template_dir,
        destination=destination,
        answers=answers,
        skip=skip,
        render_paths=render_paths,
        ignore=ignore,
    )

    return renderer.render(prepare=prepare)


__all__ = [
    "TemplateRenderer",
    "list_template_files",
    "render_templates",
    "track_rendered_sources",
]
