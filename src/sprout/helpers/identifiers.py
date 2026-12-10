from __future__ import annotations

import re


def kebab_case(
    value: str,
    *,
    fallback: str = "project",
    digit_prefix: str = "project",
) -> str:
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1-\2", value)
    text = re.sub(r"[^0-9A-Za-z]+", "-", text)
    text = re.sub(r"-+", "-", text).strip("-").lower()
    if not text:
        return fallback

    if text[0].isdigit():
        return f"{digit_prefix}-{text}"

    return text


def snake_case(
    value: str,
    *,
    fallback: str = "project",
    digit_prefix: str = "project",
) -> str:
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", value)
    text = re.sub(r"[^0-9A-Za-z]+", "_", text)
    text = re.sub(r"_+", "_", text).strip("_").lower()
    if not text:
        return fallback

    if text[0].isdigit():
        return f"{digit_prefix}_{text}"

    return text


def pascal_case(
    value: str,
    *,
    fallback: str = "Project",
    digit_prefix: str = "Project",
) -> str:
    words = [word for word in re.split(r"[^0-9A-Za-z]+", value) if word]
    if not words:
        return fallback

    text = "".join(word[:1].upper() + word[1:] for word in words)
    if text[0].isdigit():
        return f"{digit_prefix}{text}"

    return text


def title_case(value: str) -> str:
    words = re.split(r"[^0-9A-Za-z]+", value)

    return " ".join(word.capitalize() for word in words if word)


def sanitize_project_name(
    value: str,
    *,
    fallback: str = "project",
    lowercase: bool = False,
) -> str:
    source = value.lower() if lowercase else value
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", source).strip("-._")

    return cleaned or fallback


__all__ = [
    "kebab_case",
    "pascal_case",
    "sanitize_project_name",
    "snake_case",
    "title_case",
]
