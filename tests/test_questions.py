from __future__ import annotations

from jinja2 import Environment

from sprout import (
    author_questions,
    description_question,
    git_questions,
    github_context,
    kebab_case,
    license_question,
    pascal_case,
    repository_url_question,
    sanitize_project_name,
    skip_workflows,
    snake_case,
    title_case,
    workflow_question,
)


def test_identifier_helpers_normalize_names() -> None:
    assert kebab_case("MyCoolApp") == "my-cool-app"
    assert kebab_case("123app", digit_prefix="pi") == "pi-123app"
    assert snake_case("MyCoolApp") == "my_cool_app"
    assert pascal_case("my-cool_app") == "MyCoolApp"
    assert title_case("pi-cool_ext") == "Pi Cool Ext"
    assert sanitize_project_name(" My App! ", lowercase=True) == "my-app"


def test_github_context_handles_github_non_github_and_empty() -> None:
    gh = github_context("git@github.com:example/demo.git")
    assert gh["is_github_repository"] is True
    assert gh["repository_url"] == "https://github.com/example/demo"
    assert gh["repository_slug"] == "example/demo"
    assert gh["repository_clone_url"] == "https://github.com/example/demo.git"
    assert gh["github_pages_url"] == "https://example.github.io/demo/"

    gitlab = github_context("https://gitlab.com/group/demo/")
    assert gitlab["is_github_repository"] is False
    assert gitlab["repository_web_url"] == "https://gitlab.com/group/demo"

    empty = github_context("")
    assert empty["repository_git_url"] == ""
    assert empty["repository_web_url"] == ""


def test_question_builders_and_workflow_skipping(monkeypatch) -> None:
    monkeypatch.setattr("sprout.helpers.github._query_gh_username", lambda: "octocat")
    env = Environment()
    env.globals["git_user_name"] = "Octo Cat"
    env.globals["git_user_email"] = "octo@example.com"

    authors = author_questions(env)
    assert [q.key for q in authors] == ["author_name", "author_email"]
    assert authors[0].default == "Octo Cat"

    desc = description_question()
    assert desc.parser is not None
    assert desc.parser("  hello  ", {}) == "hello"

    repo_q = repository_url_question(env, fallback_repo_name="demo")
    assert repo_q.resolve_default({"repo_name": "demo"}) == "https://github.com/octocat/demo"

    git_qs = git_questions()
    create_q, vis_q, init_q = git_qs
    assert create_q.should_ask({"repository_url": "https://github.com/octocat/demo"}) is True
    assert create_q.should_ask({"repository_url": "https://gitlab.com/octocat/demo"}) is False
    assert (
        vis_q.should_ask(
            {"repository_url": "https://github.com/octocat/demo", "create_github_repo": True}
        )
        is True
    )
    assert init_q.should_ask({"repository_url": "https://gitlab.com/octocat/demo"}) is True

    lic_q = license_question()
    assert lic_q.default == "None"

    wf_q = workflow_question([("tests", "Tests")], default=["tests"])
    assert wf_q.multiselect is True
    mapping = {".github/workflows/test.yml.jinja": "tests"}
    assert (
        skip_workflows(".github/workflows/test.yml.jinja", {"github_actions": []}, mapping) is True
    )
    assert (
        skip_workflows(".github/workflows/test.yml.jinja", {"github_actions": ["tests"]}, mapping)
        is False
    )
