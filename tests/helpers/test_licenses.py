from __future__ import annotations

import pytest

from sprout.helpers import (
    COMMON_LICENSE_CHOICES,
    SPDX_LICENSE_CHOICES,
    package_license_value,
    render_license_text,
    should_skip_license_file,
    spdx_license_expression,
)


def test_license_helpers_cover_common_template_cases() -> None:
    assert COMMON_LICENSE_CHOICES[0] == ("None", "No license")
    assert package_license_value("None") == "UNLICENSED"
    assert package_license_value("MIT") == "MIT"
    assert spdx_license_expression("GPL-3.0") == "GPL-3.0-only"
    assert spdx_license_expression("MIT") == "MIT"
    assert spdx_license_expression("None") == ""
    assert should_skip_license_file("LICENSE.jinja", {"copyright_license": "None"}) is True
    assert should_skip_license_file("README.md.jinja", {"copyright_license": "None"}) is False

    mit_text = render_license_text("MIT", "Zig Author", year=2026)

    assert "MIT License" in mit_text
    assert "Copyright (c) 2026 Zig Author" in mit_text

    apache_text = render_license_text("Apache-2.0", "Zig Author", year=2026)

    assert "Apache License" in apache_text
    assert "Copyright 2026 Zig Author" in apache_text

    ncsa_text = render_license_text(
        "NCSA",
        "Zig Author",
        year=2026,
        project="demo",
        repository_url="https://github.com/example/demo",
    )
    assert "Developed by: demo" in ncsa_text
    assert "https://github.com/example/demo" in ncsa_text

    ofl_text = render_license_text("OFL-1.1", "Zig Author", year=2026, email="a@example.com")
    assert "Copyright (c) 2026 Zig Author (a@example.com)" in ofl_text

    for license_id, _label in SPDX_LICENSE_CHOICES:
        if license_id == "None":
            continue

        rendered = render_license_text(license_id, "Zig Author", year=2026)
        assert rendered.strip()

    with pytest.raises(ValueError, match="not bundled"):
        render_license_text("Custom-Unknown-1.0", "Zig Author", year=2026)
