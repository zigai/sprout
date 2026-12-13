from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import unicodedata
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

from platformdirs import user_config_path

from sprout.errors import SproutRegistryError

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

CONFIG_VERSION = 1
type JsonScalar = bool | int | float | str | None
type JsonValue = JsonScalar | list[JsonValue] | dict[str, JsonValue]


@dataclass(frozen=True)
class TrustedTemplate:
    name: str
    source: str

    def __post_init__(self) -> None:
        if not self.name or self.name != self.name.strip():
            raise ValueError("template name must be a non-empty trimmed string")
        if not self.source or self.source != self.source.strip():
            raise ValueError("template source must be a non-empty trimmed string")

        for field_name, value in (("name", self.name), ("source", self.source)):
            try:
                value.encode("utf-8")
            except UnicodeEncodeError as e:
                raise ValueError(
                    f"template {field_name} must be valid UTF-8 without surrogate characters"
                ) from e

        normalized_name = unicodedata.normalize("NFC", self.name)
        if normalized_name != self.name:
            object.__setattr__(self, "name", normalized_name)


class TemplateRegistry:
    """Persist and resolve user-trusted template aliases."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or default_registry_path()

    def entries(self) -> tuple[TrustedTemplate, ...]:
        return tuple(sorted(self._load(), key=lambda entry: entry.name.casefold()))

    def find(self, name: str) -> TrustedTemplate | None:
        target = unicodedata.normalize("NFC", name)

        return next((entry for entry in self._load() if entry.name == target), None)

    def save(self, entry: TrustedTemplate, *, replacing: TrustedTemplate | None = None) -> None:
        try:
            with _lock_registry(self.path):
                entries_by_name = {item.name: item for item in self._load()}
                if entries_by_name.get(entry.name) != replacing:
                    raise SproutRegistryError(
                        f"trusted template '{entry.name}' changed before saving; retry the add command."
                    )

                entries_by_name[entry.name] = entry
                entries = sorted(entries_by_name.values(), key=lambda item: item.name.casefold())
                self._write(entries)
        except OSError as e:
            raise SproutRegistryError(f"failed to write template registry {self.path}.") from e

    def _load(self) -> list[TrustedTemplate]:
        try:
            file_stat = self.path.stat()
        except FileNotFoundError:
            return []
        except OSError as e:
            raise SproutRegistryError(f"failed to read template registry {self.path}: {e}") from e

        if not stat.S_ISREG(file_stat.st_mode):
            raise SproutRegistryError(
                f"failed to read template registry {self.path}: path is not a regular file."
            )

        flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)
        try:
            fd = os.open(self.path, flags)
        except FileNotFoundError:
            return []
        except OSError as e:
            raise SproutRegistryError(f"failed to read template registry {self.path}: {e}") from e

        try:
            fd_stat = os.fstat(fd)
            if not stat.S_ISREG(fd_stat.st_mode):
                raise SproutRegistryError(
                    f"failed to read template registry {self.path}: path is not a regular file."
                )

            with os.fdopen(fd, "r", encoding="utf-8") as file:
                fd = -1
                raw_config: JsonValue = json.loads(file.read())
        except (
            OSError,
            UnicodeDecodeError,
            json.JSONDecodeError,
            ValueError,
            RecursionError,
        ) as e:
            raise SproutRegistryError(f"failed to read template registry {self.path}: {e}") from e
        finally:
            if fd != -1:
                os.close(fd)

        return _parse_config(raw_config, self.path)

    def _write(self, entries: list[TrustedTemplate]) -> None:
        config = {
            "version": CONFIG_VERSION,
            "templates": [{"name": entry.name, "source": entry.source} for entry in entries],
        }
        temp_path: Path | None = None
        write_error: OSError | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.path.parent,
                prefix=f".{self.path.name}.",
                delete=False,
            ) as file:
                temp_path = Path(file.name)
                json.dump(config, file, indent=2)
                file.write("\n")

            temp_path.replace(self.path)
        except OSError as e:
            write_error = e
        finally:
            if temp_path is not None:
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError as cleanup_error:
                    if write_error is None:
                        write_error = cleanup_error
                    else:
                        write_error.add_note("failed to clean up temporary registry file.")

        if write_error is not None:
            raise SproutRegistryError(
                f"failed to write template registry {self.path}."
            ) from write_error


@contextmanager
def _lock_registry(path: Path) -> Generator[None, None, None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(f"{path.name}.lock")
    with lock_path.open("a+b") as file:
        if sys.platform == "win32":
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_LOCK, 1)
        else:
            fcntl.flock(file.fileno(), fcntl.LOCK_EX)

        try:
            yield
        finally:
            if sys.platform == "win32":
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(file.fileno(), fcntl.LOCK_UN)


def default_registry_path() -> Path:
    return user_config_path("sprout", appauthor=False) / "templates.json"


def _ensure_valid_utf8(value: str, label: str) -> None:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as e:
        raise SproutRegistryError(
            f"{label} must be valid UTF-8 without surrogate characters."
        ) from e


def normalize_template_name(name: str) -> str:
    normalized = unicodedata.normalize("NFC", name.strip())
    if not normalized:
        raise SproutRegistryError("template name must not be empty.")

    _ensure_valid_utf8(normalized, "template name")

    return normalized


def normalize_template_source(source: str) -> str:
    normalized = source.strip()
    if not normalized:
        raise SproutRegistryError("template source must not be empty.")

    _ensure_valid_utf8(normalized, "template source")

    try:
        candidate = Path(normalized).expanduser()
    except RuntimeError as e:
        raise SproutRegistryError(
            f"cannot determine home directory for template source '{source}'."
        ) from e

    is_explicit_local = candidate.is_absolute() or normalized.startswith(("./", "../", "~/"))
    if candidate.exists() or is_explicit_local:
        return str(candidate.resolve())

    return normalized


def derive_template_name(source: str) -> str:
    cleaned = source.strip().rstrip("/\\")
    if cleaned.startswith("git@") or "://" in cleaned:
        location, _, template_path = cleaned.partition("#")
        location = location.split("?", maxsplit=1)[0]
        if template_path.strip("/"):
            cleaned = template_path.rstrip("/")
        elif location.startswith("git@") and ":" in location:
            cleaned = location.rsplit(":", maxsplit=1)[1]
        else:
            cleaned = location.rstrip("/")

    source_path = PureWindowsPath(cleaned) if "\\" in cleaned else Path(cleaned)
    name = source_path.name.removesuffix(".git").strip()
    if not name:
        raise SproutRegistryError("could not derive a template name; provide --name.")

    return name


def _parse_config(raw_config: JsonValue, path: Path) -> list[TrustedTemplate]:
    if not isinstance(raw_config, dict):
        raise SproutRegistryError(f"template registry {path} must contain a JSON object.")

    version = raw_config.get("version")
    if type(version) is not int or version != CONFIG_VERSION:
        raise SproutRegistryError(
            f"template registry {path} uses unsupported version {version!r}; "
            f"expected {CONFIG_VERSION}."
        )

    raw_entries = raw_config.get("templates")
    if not isinstance(raw_entries, list):
        raise SproutRegistryError(f"template registry {path} must contain a templates list.")

    entries: list[TrustedTemplate] = []
    names: set[str] = set()

    for index, raw_entry in enumerate(raw_entries):
        if not isinstance(raw_entry, dict):
            raise SproutRegistryError(
                f"template registry entry {index} in {path} must be an object."
            )

        name = raw_entry.get("name")
        source = raw_entry.get("source")
        if not isinstance(name, str) or not isinstance(source, str):
            raise SproutRegistryError(
                f"template registry entry {index} in {path} must contain string name and source fields."
            )

        try:
            entry = TrustedTemplate(name=name, source=source)
        except ValueError as e:
            raise SproutRegistryError(
                f"invalid template registry entry {index} in {path}: {e}"
            ) from e

        if entry.name in names:
            raise SproutRegistryError(
                f"template registry {path} contains duplicate name {entry.name!r}."
            )

        names.add(entry.name)
        entries.append(entry)

    return entries


__all__ = [
    "TemplateRegistry",
    "TrustedTemplate",
    "default_registry_path",
    "derive_template_name",
    "normalize_template_name",
    "normalize_template_source",
]
