from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

import pytest

from sprout.errors import SproutGenerationError
from sprout.helpers import (
    ProjectPostActionOptions,
    ProjectPostActions,
    create_initial_commit,
    run_git_post_actions,
)
from tests.support.fake_executables import prepend_to_path, write_python_executable


class FakeConsole:
    def __init__(self) -> None:
        self.messages: list[object] = []

    def print(self, message: object) -> None:
        self.messages.append(message)


def test_run_git_post_actions_creates_initial_commit_and_github_repo(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    (tmp_path / ".git").mkdir()
    commands: list[list[str]] = []

    def fake_which(name: str) -> str | None:
        if name in {"gh", "git"}:
            return f"/usr/bin/{name}"

        return None

    def fake_run(
        command: list[str],
        *,
        cwd: Path | None = None,
        check: bool = False,
        capture_output: bool = False,
        text: bool = False,
        timeout: float | None = None,
        input: str | None = None,
    ) -> subprocess.CompletedProcess[str]:
        del timeout, input
        assert cwd == (None if command[1:3] == ["var", "GIT_DEFAULT_BRANCH"] else tmp_path)
        assert check is False
        commands.append(command)

        if command[0] == "/usr/bin/gh":
            if command[1:3] == ["config", "get"]:
                return subprocess.CompletedProcess(command, 0, "https\n", "")

            output = (
                json.dumps(
                    {
                        "id": 1234,
                        "html_url": "https://github.com/example/sample",
                        "clone_url": "https://github.com/example/sample.git",
                        "default_branch": "main",
                    }
                )
                if "POST" in command
                else ("Organization" if command[2].startswith("users/") else "")
            )
            return subprocess.CompletedProcess(command, 0, output, "")

        if command[:3] == ["/usr/bin/git", "remote", "get-url"]:
            return subprocess.CompletedProcess(command, 2, "", "No such remote")

        returncode = 1 if command[:4] == ["/usr/bin/git", "diff", "--cached", "--quiet"] else 0

        output = (
            "main\n"
            if command[1:3] in (["var", "GIT_DEFAULT_BRANCH"], ["symbolic-ref", "--short"])
            else ""
        )

        return subprocess.CompletedProcess(command, returncode, output, "")

    monkeypatch.setattr("sprout.helpers.post_actions.shutil.which", fake_which)
    monkeypatch.setattr("sprout.helpers.post_actions.subprocess.run", fake_run)
    console = FakeConsole()

    result = ProjectPostActions(
        tmp_path,
        {
            "author_name": "Zig Author",
            "author_email": "zig@example.com",
            "create_github_repo": True,
            "description": "Demo project.",
            "github_repo_visibility": "private",
            "repository_url": "https://github.com/zigai/demo",
            "repo_name": "ignored",
        },
        console=console,
    ).run()

    assert result.initial_commit_ready is True
    assert result.github_repository_created is True
    assert ["/usr/bin/git", "add", "--all"] in commands
    assert [
        "/usr/bin/git",
        "-c",
        "user.name=Zig Author",
        "-c",
        "user.email=zig@example.com",
        "commit",
        "-m",
        "chore: initialize project",
    ] in commands
    assert [
        "/usr/bin/gh",
        "api",
        "--method",
        "POST",
        "orgs/zigai/repos",
        "-f",
        "name=demo",
        "-F",
        "private=true",
        "-f",
        "description=Demo project.",
    ] in commands
    assert [
        "/usr/bin/git",
        "-c",
        "credential.helper=",
        "-c",
        "credential.helper=!/usr/bin/gh auth git-credential",
        "push",
        "--set-upstream",
        "origin",
        "HEAD",
    ] in commands
    assert not any(command[:3] == ["/usr/bin/git", "branch", "-M"] for command in commands)
    assert console.messages == []


def test_create_github_repo_passes_option_like_name_as_argument(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    commands: list[list[str]] = []

    def fake_run(command: list[str], **kwargs) -> subprocess.CompletedProcess[str]:
        commands.append(command)

        return subprocess.CompletedProcess(
            command,
            0,
            json.dumps(
                {
                    "id": 1234,
                    "html_url": "https://github.com/example/sample",
                    "clone_url": "https://github.com/example/sample.git",
                    "default_branch": "trunk",
                }
            ),
            "",
        )

    monkeypatch.setattr(
        "sprout.helpers.post_actions.shutil.which",
        lambda name: "/usr/bin/gh" if name == "gh" else None,
    )
    monkeypatch.setattr("sprout.helpers.post_actions.subprocess.run", fake_run)

    ProjectPostActions(
        tmp_path,
        {"repo_name": "--help"},
        console=FakeConsole(),
    ).create_github_repo()

    assert commands[0][-4:] == ["-f", "name=--help", "-F", "private=true"]


def _fake_github_response(command: list[str], *, default_branch: str) -> str:
    if "POST" in command:
        return json.dumps(
            {
                "id": 1234,
                "html_url": "https://github.com/example/sample",
                "clone_url": "https://github.com/example/sample.git",
                "default_branch": default_branch,
            }
        )
    if "PATCH" in command:
        return json.dumps({"default_branch": "development"})

    return "Organization"


def test_run_git_post_actions_keeps_local_default_branch_and_updates_github_default(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    commands: list[list[str]] = []

    def fake_which(name: str) -> str | None:
        return f"/usr/bin/{name}" if name in {"gh", "git"} else None

    def fake_run(
        command: list[str],
        *,
        cwd: Path | None = None,
        check: bool = False,
        capture_output: bool = False,
        text: bool = False,
        timeout: float | None = None,
        input: str | None = None,
    ) -> subprocess.CompletedProcess[str]:
        del timeout, input
        assert cwd == (None if command[1:3] == ["var", "GIT_DEFAULT_BRANCH"] else tmp_path)
        assert check is False
        commands.append(command)

        if command[:3] == ["/usr/bin/git", "init", "-b"]:
            (tmp_path / ".git").mkdir()
        if command[:3] == ["/usr/bin/git", "remote", "get-url"]:
            return subprocess.CompletedProcess(command, 2, "", "No such remote")
        if command[:4] == ["/usr/bin/git", "diff", "--cached", "--quiet"]:
            return subprocess.CompletedProcess(command, 1, "", "")
        if command[0] == "/usr/bin/gh":
            if command[1:3] == ["config", "get"]:
                return subprocess.CompletedProcess(command, 0, "https\n", "")

            return subprocess.CompletedProcess(
                command, 0, _fake_github_response(command, default_branch="trunk"), ""
            )

        output = (
            "development\n"
            if command[1:3] in (["var", "GIT_DEFAULT_BRANCH"], ["symbolic-ref", "--short"])
            else ""
        )
        return subprocess.CompletedProcess(command, 0, output, "")

    monkeypatch.setattr("sprout.helpers.post_actions.shutil.which", fake_which)
    monkeypatch.setattr("sprout.helpers.post_actions.subprocess.run", fake_run)
    console = FakeConsole()

    result = ProjectPostActions(
        tmp_path,
        {
            "create_github_repo": True,
            "github_repo_visibility": "public",
            "repo_name": "demo",
            "repository_url": "https://github.com/zigai/demo",
        },
        console=console,
    ).run()

    assert result.initial_commit_ready is True
    assert result.github_repository_created is True
    assert not any(command[:3] == ["/usr/bin/git", "branch", "-M"] for command in commands)
    assert [
        "/usr/bin/git",
        "-c",
        "credential.helper=",
        "-c",
        "credential.helper=!/usr/bin/gh auth git-credential",
        "push",
        "--set-upstream",
        "origin",
        "HEAD",
    ] in commands
    assert [
        "/usr/bin/gh",
        "api",
        "--method",
        "PATCH",
        "repositories/1234",
        "-f",
        "default_branch=development",
    ] in commands
    assert console.messages == []


def test_run_git_post_actions_does_not_create_github_repo_when_initial_commit_fails(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    commands: list[list[str]] = []

    def fake_which(name: str) -> str | None:
        return f"/usr/bin/{name}" if name in {"gh", "git"} else None

    def fake_run(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        if command[:3] == ["/usr/bin/git", "init", "-b"]:
            (tmp_path / ".git").mkdir()
        if command[1:3] == ["var", "GIT_DEFAULT_BRANCH"]:
            return subprocess.CompletedProcess(command, 0, "master\n", "")
        if command[1:3] == ["symbolic-ref", "--short"]:
            return subprocess.CompletedProcess(command, 0, "master\n", "")
        if command[:4] == ["/usr/bin/git", "diff", "--cached", "--quiet"]:
            return subprocess.CompletedProcess(command, 1, "", "")
        if "commit" in command:
            return subprocess.CompletedProcess(command, 1, "", "hook rejected commit")
        if command[:3] == ["/usr/bin/git", "rev-parse", "--verify"]:
            return subprocess.CompletedProcess(command, 1, "", "")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr("sprout.helpers.post_actions.shutil.which", fake_which)
    monkeypatch.setattr("sprout.helpers.post_actions.subprocess.run", fake_run)

    with pytest.raises(Exception, match="Could not create the initial Git commit"):
        ProjectPostActions(
            tmp_path,
            {
                "create_github_repo": True,
                "github_repo_visibility": "private",
                "repository_url": "https://github.com/zigai/demo",
            },
            console=FakeConsole(),
        ).run()

    assert not any(command[0] == "/usr/bin/gh" for command in commands)


def test_run_git_post_actions_initializes_git_without_github(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    (tmp_path / ".git").mkdir()
    commands: list[list[str]] = []

    def fake_run(
        command: list[str],
        *,
        cwd: Path | None = None,
        check: bool = False,
        capture_output: bool = False,
        text: bool = False,
        timeout: float | None = None,
    ) -> subprocess.CompletedProcess[str]:
        del timeout
        assert cwd == (None if command[1:3] == ["var", "GIT_DEFAULT_BRANCH"] else tmp_path)
        assert check is False
        commands.append(command)
        returncode = 1 if command[:4] == ["/usr/bin/git", "diff", "--cached", "--quiet"] else 0

        output = (
            "main\n"
            if command[1:3] in (["var", "GIT_DEFAULT_BRANCH"], ["symbolic-ref", "--short"])
            else ""
        )

        return subprocess.CompletedProcess(command, returncode, output, "")

    monkeypatch.setattr("sprout.helpers.post_actions.shutil.which", lambda name: "/usr/bin/git")
    monkeypatch.setattr("sprout.helpers.post_actions.subprocess.run", fake_run)

    result = run_git_post_actions(tmp_path, {"git_init": True}, console=FakeConsole())

    assert result.initial_commit_ready is True
    assert result.github_repository_created is False
    assert ["/usr/bin/git", "commit", "-m", "chore: initialize project"] in commands


def test_create_initial_commit_returns_false_when_hook_rejects_with_prior_commit(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    (tmp_path / ".git").mkdir()

    def fake_run(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if command[1:4] == ["diff", "--cached", "--quiet"]:
            return subprocess.CompletedProcess(command, 1, "", "")
        if "commit" in command:
            return subprocess.CompletedProcess(command, 1, "", "pre-commit hook failed")
        if command[1:3] == ["rev-parse", "--verify"]:
            return subprocess.CompletedProcess(command, 0, "abc123\n", "")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr("sprout.helpers.post_actions.shutil.which", lambda name: "/usr/bin/git")
    monkeypatch.setattr("sprout.helpers.post_actions.subprocess.run", fake_run)

    assert create_initial_commit(tmp_path, console=FakeConsole()) is False


def test_create_initial_commit_returns_false_when_git_add_fails_with_prior_commit(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    (tmp_path / ".git").mkdir()

    def fake_run(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if command[1:3] == ["add", "--all"]:
            return subprocess.CompletedProcess(command, 128, "", "fatal: index locked")
        if command[1:3] == ["rev-parse", "--verify"]:
            return subprocess.CompletedProcess(command, 0, "abc123\n", "")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr("sprout.helpers.post_actions.shutil.which", lambda name: "/usr/bin/git")
    monkeypatch.setattr("sprout.helpers.post_actions.subprocess.run", fake_run)

    assert create_initial_commit(tmp_path, console=FakeConsole()) is False


def test_ensure_git_repo_respects_configured_timeout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fakebin = tmp_path / "bin"
    write_python_executable(fakebin, "git", "import time\ntime.sleep(10)\n")
    prepend_to_path(monkeypatch, fakebin)
    dest = tmp_path / "proj"
    dest.mkdir()
    actions = ProjectPostActions(
        dest,
        options=ProjectPostActionOptions(initial_branch="main", timeout=0.2),
    )

    start = time.monotonic()
    with pytest.raises(SproutGenerationError, match="timed out"):
        actions.ensure_git_repo()
    assert time.monotonic() - start < 2.0


def test_run_command_timeout_kills_grandchild_processes(tmp_path: Path) -> None:
    heartbeat = tmp_path / "grandchild.heartbeat"
    grandchild_source = (
        "import time\n"
        f"with open({str(heartbeat)!r}, 'a', encoding='utf-8') as file:\n"
        "    for _ in range(500):\n"
        "        file.write('.')\n"
        "        file.flush()\n"
        "        time.sleep(0.02)\n"
    )
    tool = write_python_executable(
        tmp_path / "bin",
        "fake-tool",
        f"""
        import subprocess
        import sys
        import time

        subprocess.Popen(
            [sys.executable, "-c", {grandchild_source!r}],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        time.sleep(30)
        """,
    )
    dest = tmp_path / "proj"
    dest.mkdir()
    actions = ProjectPostActions(dest, options=ProjectPostActionOptions(timeout=2.0))

    with pytest.raises(SproutGenerationError, match="timed out"):
        actions._run_command([str(tool), "push"])

    assert heartbeat.exists()
    time.sleep(0.2)
    beats_after_timeout = heartbeat.stat().st_size
    time.sleep(0.3)

    assert heartbeat.stat().st_size == beats_after_timeout


@pytest.mark.parametrize(
    "reply",
    [
        '{"id":' + "9" * 6000 + "}",
        "[" * 20000 + "]" * 20000,
    ],
    ids=["oversized-id", "deep-nesting"],
)
def test_record_github_repository_handles_oversized_or_deep_json_replies(
    tmp_path: Path,
    reply: str,
) -> None:
    actions = ProjectPostActions(tmp_path, console=FakeConsole())

    with pytest.raises(SproutGenerationError, match="creation may have succeeded"):
        actions._record_github_repository(reply, "owner/repo")
