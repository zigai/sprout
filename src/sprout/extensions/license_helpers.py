from __future__ import annotations

from jinja2 import Environment
from jinja2.ext import Extension

from sprout.helpers.licenses import render_license_text, spdx_license_expression


class LicenseExtension(Extension):
    """Jinja extension that exposes bundled SPDX license helpers."""

    def __init__(self, environment: Environment) -> None:
        super().__init__(environment)

        environment.globals["render_license_text"] = render_license_text  # pyrefly: ignore[unsupported-operation]
        environment.globals["spdx_license_expression"] = spdx_license_expression  # pyrefly: ignore[unsupported-operation]


__all__ = ["LicenseExtension"]
