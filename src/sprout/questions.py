from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence

from jinja2 import Environment

from sprout.errors import SproutManifestError
from sprout.helpers.github import (
    detect_github_username,
    github_repository_url,
    is_github_repository_url,
)
from sprout.helpers.licenses import NO_LICENSE, SPDX_LICENSE_CHOICES
from sprout.helpers.post_actions import GitHubVisibility
from sprout.helpers.validators import validate_github_repository_url, validate_repository_url
from sprout.prompt.question import AnswerMap, ChoicesType, DefaultFactory, DefaultValue, Question
from sprout.prompt.validation import ValidatorType


def _strip_text(value: str, answers: AnswerMap) -> str:
    del answers

    return value.strip()


def author_questions(
    env: Environment,
    *,
    allow_empty: bool = False,
) -> list[Question]:
    git_user_name = str(env.globals.get("git_user_name") or "")
    git_user_email = str(env.globals.get("git_user_email") or "")
    empty_default: str | None = "" if allow_empty else None

    return [
        Question(
            key="author_name",
            prompt="Author name",
            default=git_user_name or empty_default,
        ),
        Question(
            key="author_email",
            prompt="Author email",
            default=git_user_email or empty_default,
        ),
    ]


def description_question(
    *,
    prompt: str = "Project description",
    validators: Sequence[ValidatorType] = (),
) -> Question:
    return Question(
        key="description",
        prompt=prompt,
        default="",
        parser=_strip_text,
        validators=list(validators),
    )


def repository_url_question(
    env: Environment,
    *,
    repo_name_key: str = "repo_name",
    fallback_repo_name: str = "project",
    default_repo_name: Callable[[AnswerMap], str] | None = None,
    github_only: bool = False,
) -> Question:
    def default_url(answers: AnswerMap) -> str:
        raw_repo = answers.get(repo_name_key)
        if raw_repo:
            repo_name = str(raw_repo).strip()
        elif default_repo_name is not None:
            repo_name = default_repo_name(answers).strip()
        else:
            repo_name = fallback_repo_name

        username = detect_github_username(env.globals)

        return github_repository_url(username, repo_name or fallback_repo_name)

    validator = validate_github_repository_url if github_only else validate_repository_url

    return Question(
        key="repository_url",
        prompt="Repository URL",
        default=default_url,
        validators=[validator],
    )


def git_questions(
    *,
    default_create_github_repo: bool = False,
    default_visibility: GitHubVisibility = "private",
    require_github_url: bool = True,
    repository_url_key: str = "repository_url",
) -> list[Question]:
    def can_create_github_repo(answers: AnswerMap) -> bool:
        if not require_github_url:
            return True

        raw_url = answers.get(repository_url_key)

        return isinstance(raw_url, str) and is_github_repository_url(raw_url)

    def should_create_github_repo(answers: AnswerMap) -> bool:
        return bool(answers.get("create_github_repo")) and can_create_github_repo(answers)

    def should_init_local_git(answers: AnswerMap) -> bool:
        return not should_create_github_repo(answers)

    visibility_choices = (
        [("public", "Public"), ("private", "Private")]
        if default_visibility == "public"
        else [("private", "Private"), ("public", "Public")]
    )

    return [
        Question.yes_no(
            key="create_github_repo",
            prompt="Create a GitHub repository now?",
            help_text="Creates a GitHub repository via GitHub CLI and pushes the initial commit.",
            default=default_create_github_repo,
            when=can_create_github_repo if require_github_url else True,
        ),
        Question(
            key="github_repo_visibility",
            prompt="GitHub repository visibility",
            choices=visibility_choices,
            default=default_visibility,
            when=should_create_github_repo,
        ),
        Question.yes_no(
            key="git_init",
            prompt="Initialize a local Git repository and create an initial commit?",
            default=True,
            when=should_init_local_git,
        ),
    ]


def license_question(
    *,
    choices: Sequence[tuple[str, str]] | None = None,
    default: str = NO_LICENSE,
    validators: Sequence[ValidatorType] = (),
) -> Question:
    resolved_choices = list(SPDX_LICENSE_CHOICES if choices is None else choices)

    return Question(
        key="copyright_license",
        prompt="Project license",
        choices=resolved_choices,
        default=default,
        validators=list(validators),
    )


def workflow_question(
    choices: ChoicesType,
    *,
    key: str = "github_actions",
    prompt: str = "Select GitHub Actions workflows",
    help_text: str = "Pick any workflows to include. Leave blank for none.",
    default: DefaultValue | DefaultFactory = (),
) -> Question:
    resolved_default: DefaultValue | DefaultFactory = (
        list(default) if isinstance(default, tuple) else default
    )

    return Question(
        key=key,
        prompt=prompt,
        help=help_text,
        choices=choices,
        multiselect=True,
        default=resolved_default,
    )


def skip_workflows(
    relative_path: str,
    answers: Mapping[str, object],
    mapping: Mapping[str, str],
    *,
    key: str = "github_actions",
) -> bool:
    required = mapping.get(relative_path)
    if required is None:
        return False

    raw = answers.get(key)
    if isinstance(raw, str):
        selected = {raw}
    elif isinstance(raw, Sequence):
        selected = {item for item in raw if isinstance(item, str)}
    else:
        selected = set()

    return required not in selected


def sanitize_question_key(key: str) -> str:
    cleaned = re.sub(r"[^0-9a-zA-Z_]", "_", key)
    cleaned = re.sub(r"_+", "_", cleaned)
    if not cleaned:
        cleaned = "question"

    if cleaned[0].isdigit():
        cleaned = f"q_{cleaned}"

    return cleaned


def question_cli_destinations(questions: Sequence[Question]) -> dict[str, str]:
    reserved = {"template", "destination", "force", "help"}
    used_dests: set[str] = set()
    destinations: dict[str, str] = {}

    for question in questions:
        dest = sanitize_question_key(question.key)
        if dest in reserved:
            continue
        if dest in used_dests:
            raise SproutManifestError(
                f"question key {question.key!r} collides with another CLI key."
            )

        used_dests.add(dest)
        destinations[question.key] = dest

    return destinations


__all__ = [
    "author_questions",
    "description_question",
    "git_questions",
    "license_question",
    "question_cli_destinations",
    "repository_url_question",
    "sanitize_question_key",
    "skip_workflows",
    "workflow_question",
]
