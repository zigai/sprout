from __future__ import annotations

import re
import shutil
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import urlsplit, urlunsplit

from sprout.process import run_subprocess

GITHUB_USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")
_GITHUB_OWNER_PATTERN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9_-]*[A-Za-z0-9])?$")
_GITHUB_REPO_PATTERN = re.compile(r"^[A-Za-z0-9._-]+$")
GITHUB_REPOSITORY_PATTERN = re.compile(
    r"^https://github\.com/(?P<owner>[^/]+)/(?P<repo>[^/]+?)(?:\.git)?/?$"
)
GITHUB_SSH_REPOSITORY_PATTERN = re.compile(
    r"^git@github\.com:(?P<owner>[^/]+)/(?P<repo>[^/]+?)(?:\.git)?$"
)
GITHUB_SSH_URL_REPOSITORY_PATTERN = re.compile(
    r"^ssh://git@github\.com/(?P<owner>[^/]+)/(?P<repo>[^/]+?)(?:\.git)?/?$"
)


@dataclass(frozen=True)
class GitHubRepository:
    owner: str
    name: str

    @property
    def clone_url(self) -> str:
        return f"{self.url}.git"

    @property
    def git_url(self) -> str:
        return f"git+{self.url}.git"

    @property
    def install_source(self) -> str:
        return f"github.com/{self.owner}/{self.name}"

    @property
    def issues_url(self) -> str:
        return f"{self.url}/issues"

    @property
    def pages_url(self) -> str:
        if self.name.casefold() == f"{self.owner}.github.io".casefold():
            return f"https://{self.owner}.github.io/"

        return f"https://{self.owner}.github.io/{self.name}/"

    @property
    def target(self) -> str:
        return f"{self.owner}/{self.name}"

    @property
    def url(self) -> str:
        return github_repository_url(self.owner, self.name)


def github_repository_url(owner: str, repo: str) -> str:
    return f"https://github.com/{owner}/{repo}"


def parse_github_repository_url(value: str) -> GitHubRepository | None:
    cleaned = value.strip()
    if cleaned.startswith(("https://", "ssh://")):
        try:
            parsed = urlsplit(cleaned)
        except ValueError:
            return None

        cleaned = urlunsplit(parsed._replace(query="", fragment=""))

    for pattern in (
        GITHUB_REPOSITORY_PATTERN,
        GITHUB_SSH_REPOSITORY_PATTERN,
        GITHUB_SSH_URL_REPOSITORY_PATTERN,
    ):
        match = pattern.fullmatch(cleaned)
        if match is None:
            continue

        owner = match.group("owner")
        name = match.group("repo")
        if (
            _GITHUB_OWNER_PATTERN.fullmatch(owner) is None
            or _GITHUB_REPO_PATTERN.fullmatch(name) is None
            or name in {".", ".."}
        ):
            return None

        return GitHubRepository(owner=owner, name=name)

    return None


def is_github_repository_url(value: str | None) -> bool:
    return isinstance(value, str) and parse_github_repository_url(value) is not None


def github_repository_target(
    answers: Mapping[str, object],
    *,
    repository_url_key: str = "repository_url",
    repo_name_key: str = "repo_name",
    fallback_repo_name: str = "project",
) -> str:
    repository_url = str(answers.get(repository_url_key) or "").strip()
    repository = parse_github_repository_url(repository_url)
    if repository is not None:
        return repository.target

    repo_name = str(answers.get(repo_name_key) or "").strip()

    return repo_name or fallback_repo_name


def repository_git_url(url: str) -> str:
    parsed = urlsplit(url)
    parsed = parsed._replace(path=parsed.path.rstrip("/"))
    cleaned = urlunsplit(parsed)
    if cleaned.startswith("git+"):
        return cleaned

    repository = parse_github_repository_url(urlunsplit(parsed._replace(query="", fragment="")))
    if repository is not None:
        git_url = urlsplit(repository.git_url)
        return urlunsplit(git_url._replace(query=parsed.query, fragment=parsed.fragment))

    return f"git+{cleaned}"


def github_install_source(url: str, *, fallback: str | None = None) -> str:
    repository = parse_github_repository_url(url)
    if repository is not None:
        return repository.install_source

    return fallback if fallback is not None else url.strip()


def is_valid_github_username(value: str) -> bool:
    return bool(GITHUB_USERNAME_PATTERN.fullmatch(value.strip()))


def repository_web_url(url: str) -> str:
    repository = parse_github_repository_url(url)
    if repository is not None:
        return repository.url

    cleaned = url.strip().removesuffix(".git").rstrip("/")
    if cleaned.startswith(("http://", "https://")):
        return cleaned

    return ""


def github_context(repository_url: str) -> dict[str, str | bool]:
    cleaned = repository_url.strip().rstrip("/")
    repository = parse_github_repository_url(cleaned)
    if repository is not None:
        return {
            "github_pages_url": repository.pages_url,
            "is_github_repository": True,
            "repository_clone_url": repository.clone_url,
            "repository_git_url": repository.git_url,
            "repository_name": repository.name,
            "repository_owner": repository.owner,
            "repository_slug": repository.target,
            "repository_url": repository.url,
            "repository_web_url": repository.url,
        }

    return {
        "github_pages_url": "",
        "is_github_repository": False,
        "repository_clone_url": cleaned,
        "repository_git_url": repository_git_url(cleaned) if cleaned else "",
        "repository_name": "",
        "repository_owner": "",
        "repository_slug": "",
        "repository_url": cleaned,
        "repository_web_url": repository_web_url(cleaned),
    }


@lru_cache(maxsize=1)
def _query_gh_username() -> str:
    gh_executable = shutil.which("gh")
    if gh_executable is None:
        return ""

    try:
        result = run_subprocess(
            [gh_executable, "api", "user", "--jq", ".login"],
            timeout=5,
            subprocess_run=subprocess.run,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""

    username = result.stdout.strip()
    if result.returncode == 0 and is_valid_github_username(username):
        return username

    return ""


def detect_github_username(
    env_globals: Mapping[str, object] | None = None,
    *,
    fallback: str = "my-user",
) -> str:
    gh_username = _query_gh_username()
    if gh_username:
        return gh_username

    if env_globals is not None:
        candidate = str(env_globals.get("github_username") or "").strip()
        if is_valid_github_username(candidate):
            return candidate

    return fallback


__all__ = [
    "GITHUB_REPOSITORY_PATTERN",
    "GITHUB_SSH_REPOSITORY_PATTERN",
    "GITHUB_SSH_URL_REPOSITORY_PATTERN",
    "GITHUB_USERNAME_PATTERN",
    "GitHubRepository",
    "detect_github_username",
    "github_context",
    "github_install_source",
    "github_repository_target",
    "github_repository_url",
    "is_github_repository_url",
    "is_valid_github_username",
    "parse_github_repository_url",
    "repository_git_url",
    "repository_web_url",
]
