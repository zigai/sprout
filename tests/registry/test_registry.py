from __future__ import annotations

import json
import os
import unicodedata
from pathlib import Path

import pytest
from platformdirs import user_config_path

from sprout.cli.app import main
from sprout.errors import SproutRegistryError
from sprout.registry import (
    TemplateRegistry,
    TrustedTemplate,
    default_registry_path,
    derive_template_name,
    normalize_template_source,
)


def test_default_registry_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    target_config = tmp_path / "custom-config"
    recorded_calls: list[tuple[tuple[object, ...], dict[str, object]]] = []

    def fake_user_config_path(*args: object, **kwargs: object) -> Path:
        recorded_calls.append((args, kwargs))
        return target_config

    monkeypatch.setattr("sprout.registry.user_config_path", fake_user_config_path)

    assert default_registry_path() == target_config / "templates.json"
    assert recorded_calls == [(("sprout",), {"appauthor": False})]


def test_default_registry_path_matches_platform_config(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.undo()

    assert default_registry_path() == user_config_path("sprout", appauthor=False) / "templates.json"


def test_registry_round_trips_entries_in_name_order(tmp_path: Path) -> None:
    path = tmp_path / "config" / "templates.json"
    registry = TemplateRegistry(path)

    registry.save(TrustedTemplate(name="zulu", source="owner/zulu"))
    registry.save(TrustedTemplate(name="Alpha", source="owner/alpha"))

    assert registry.entries() == (
        TrustedTemplate(name="Alpha", source="owner/alpha"),
        TrustedTemplate(name="zulu", source="owner/zulu"),
    )
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "version": 1,
        "templates": [
            {"name": "Alpha", "source": "owner/alpha"},
            {"name": "zulu", "source": "owner/zulu"},
        ],
    }
    assert list(path.parent.glob(f".{path.name}.*")) == []


def test_registry_translates_write_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    path = tmp_path / "config" / "templates.json"
    cause = OSError("platform-specific detail")

    def fail_mkdir(self: Path, parents: bool = False, exist_ok: bool = False) -> None:
        del self, parents, exist_ok
        raise cause

    monkeypatch.setattr(Path, "mkdir", fail_mkdir)

    with pytest.raises(SproutRegistryError) as raised:
        TemplateRegistry(path).save(TrustedTemplate(name="demo", source="owner/demo"))

    assert str(raised.value) == f"failed to write template registry {path}."
    assert raised.value.__cause__ is cause


def test_registry_removes_temporary_file_after_write_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    path = tmp_path / "config" / "templates.json"
    cause = OSError("platform-specific detail")

    def fail_dump(value: object, file: object, indent: int | None = None) -> None:
        del value, file, indent
        raise cause

    monkeypatch.setattr(json, "dump", fail_dump)

    with pytest.raises(SproutRegistryError) as raised:
        TemplateRegistry(path).save(TrustedTemplate(name="demo", source="owner/demo"))

    assert raised.value.__cause__ is cause
    assert list(path.parent.glob(f".{path.name}.*")) == []


@pytest.mark.parametrize(
    "config",
    [
        [],
        {"version": 2, "templates": []},
        {"version": 1, "templates": "invalid"},
        {"version": 1, "templates": [{"name": "demo"}]},
        {
            "version": 1,
            "templates": [
                {"name": "demo", "source": "one"},
                {"name": "demo", "source": "two"},
            ],
        },
    ],
)
def test_registry_rejects_invalid_persisted_config(tmp_path: Path, config: object) -> None:
    path = tmp_path / "templates.json"
    path.write_text(json.dumps(config), encoding="utf-8")

    with pytest.raises(SproutRegistryError):
        TemplateRegistry(path).entries()


@pytest.mark.parametrize("version", [True, 1.0], ids=["boolean", "float"])
def test_list_rejects_non_integer_registry_version(version: object) -> None:
    path = default_registry_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": version, "templates": []}), encoding="utf-8")

    with pytest.raises(SystemExit, match="unsupported version"):
        main(["list"])


def test_registry_rejects_malformed_json(tmp_path: Path) -> None:
    path = tmp_path / "templates.json"
    path.write_text("{invalid", encoding="utf-8")

    with pytest.raises(SproutRegistryError, match="failed to read template registry"):
        TemplateRegistry(path).entries()


def test_template_source_normalization_and_name_derivation(tmp_path: Path) -> None:
    local = tmp_path / "local-template"
    local.mkdir()

    assert normalize_template_source(str(local)) == str(local.resolve())
    assert normalize_template_source("owner/repo") == "owner/repo"
    assert derive_template_name(str(local)) == "local-template"
    assert derive_template_name("owner/repo") == "repo"
    assert derive_template_name("https://github.com/owner/repo.git") == "repo"
    assert derive_template_name("git@github.com:owner/repo.git") == "repo"


@pytest.mark.parametrize(
    "source",
    [
        "owner/repo/templates/game",
        "https://github.com/owner/repo.git#templates/game/",
        "https://github.com/owner/repo.git?ref=main#templates/game",
        "git@github.com:owner/repo.git#templates/game",
        "file:///srv/repo.git#templates/game",
    ],
)
def test_template_subdirectory_source_is_stored_and_named_by_last_segment(
    tmp_path: Path, source: str
) -> None:
    normalized = normalize_template_source(source)
    registry = TemplateRegistry(tmp_path / "templates.json")
    registry.save(TrustedTemplate(name=derive_template_name(normalized), source=normalized))

    assert registry.entries() == (TrustedTemplate(name="game", source=source),)


def test_template_name_derivation_supports_windows_paths() -> None:
    assert derive_template_name(r"C:\templates\local-template") == "local-template"


def test_registry_normalizes_unicode_template_names(tmp_path: Path) -> None:
    nfc = unicodedata.normalize("NFC", "café")
    nfd = unicodedata.normalize("NFD", "café")
    registry = TemplateRegistry(tmp_path / "templates.json")

    registry.save(TrustedTemplate(name=nfc, source="/tmp/nfc"))
    found = registry.find(nfd)
    assert found is not None
    assert found.name == nfc

    with pytest.raises(SproutRegistryError, match="changed before saving"):
        registry.save(TrustedTemplate(name=nfd, source="/tmp/nfd"))

    registry.save(TrustedTemplate(name=nfd, source="/tmp/nfd"), replacing=found)
    assert registry.entries() == (TrustedTemplate(name=nfc, source="/tmp/nfd"),)


@pytest.mark.parametrize(
    "payload",
    [
        "[" * 20000 + "]" * 20000,
        '{"version":1,"templates":[],"big":' + "9" * 6000 + "}",
        '{"version":1,"templates":[{"name":"\\ud800x","source":"s"}]}',
    ],
    ids=["deep-json", "huge-integer", "surrogate-name"],
)
def test_registry_rejects_deep_huge_or_surrogate_json(tmp_path: Path, payload: str) -> None:
    path = tmp_path / "templates.json"
    path.write_text(payload, encoding="utf-8")

    with pytest.raises(SproutRegistryError):
        TemplateRegistry(path).entries()


def test_trusted_template_and_normalize_reject_surrogates(unknown_home_user: str) -> None:
    with pytest.raises(ValueError, match="surrogate"):
        TrustedTemplate(name="\ud800x", source="owner/repo")

    with pytest.raises(SproutRegistryError, match="home directory"):
        normalize_template_source(f"~{unknown_home_user}/tpl")


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFOs do not exist on this platform")
def test_registry_rejects_fifo_without_hanging(tmp_path: Path) -> None:
    path = tmp_path / "templates.json"
    os.mkfifo(path)
    registry = TemplateRegistry(path)

    with pytest.raises(SproutRegistryError, match="not a regular file"):
        registry.entries()

    with pytest.raises(SproutRegistryError, match="not a regular file"):
        registry.save(TrustedTemplate(name="demo", source="owner/repo"))
