from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Protocol

from rich.cells import cell_len
from rich.console import Console
from rich.live import Live
from rich.padding import Padding
from rich.spinner import Spinner
from rich.text import Text

from sprout.display import shorten_home
from sprout.prompt.style import CompactStyle, RailStyle, Style
from sprout.prompt.terminal import console as default_console


class ProgressStep(Protocol):
    def succeed(self, label: str | None = None, *, detail: str | None = None) -> None: ...
    def skip(self) -> None: ...


class ProgressReporter(Protocol):
    @property
    def steps_recorded(self) -> int: ...

    @contextmanager
    def step(
        self,
        active_label: str,
        *,
        done_label: str | None = None,
        detail: str | None = None,
    ) -> Generator[ProgressStep]: ...

    def done(self, label: str, *, detail: str | None = None) -> None: ...


class _ActiveStep:
    def __init__(self, done_label: str, detail: str | None) -> None:
        self.done_label = done_label
        self.detail = detail
        self.skipped = False

    def succeed(self, label: str | None = None, *, detail: str | None = None) -> None:
        if label is not None:
            self.done_label = label
        if detail is not None:
            self.detail = detail

    def skip(self) -> None:
        self.skipped = True


class GenerationProgress:
    """Render live generation steps and a final destination summary in the active prompt style."""

    def __init__(
        self,
        *,
        style: Style | None = None,
        label_width: int = 32,
        console: Console | None = None,
    ) -> None:
        self.style: Style = style or CompactStyle()
        self.console = console if console is not None else default_console
        max_label = self.style.max_label_width if isinstance(self.style, CompactStyle) else 32
        self.label_width = min(max(label_width, 28), max_label)
        self._section_opened = False
        self._steps_recorded = 0

    @property
    def steps_recorded(self) -> int:
        return self._steps_recorded

    @contextmanager
    def step(
        self,
        active_label: str,
        *,
        done_label: str | None = None,
        detail: str | None = None,
    ) -> Generator[ProgressStep]:
        self._open_section()
        active = _ActiveStep(done_label or active_label, detail)
        palette = self.style.palette
        if self.console.is_terminal:
            spinner = Padding(
                Spinner(
                    "dots",
                    text=Text(f" {active_label}", style=palette.title),
                    style=palette.accent,
                ),
                (0, 0, 0, 2),
            )
            with Live(
                spinner,
                console=self.console,
                transient=True,
                refresh_per_second=12,
            ):
                try:
                    yield active
                except BaseException:
                    self._print_failed(active_label)
                    raise
        else:
            try:
                yield active
            except BaseException:
                self._print_failed(active_label)
                raise

        if not active.skipped:
            self._print_done(active.done_label, detail=active.detail)

    def done(self, label: str, *, detail: str | None = None) -> None:
        self._open_section()
        self._print_done(label, detail=detail)

    def finish(
        self,
        destination: Path | None,
        *,
        noun: str = "project",
    ) -> None:
        if destination is None:
            return

        palette = self.style.palette
        line = Text()
        line.append(self._indent())
        line.append(f"Created {noun}", style=palette.brand)
        line.append(" in ", style=palette.muted)
        line.append(shorten_home(destination), style=palette.title)
        self.console.print()
        self.console.print(line, soft_wrap=True)
        self.console.print()

    def _open_section(self) -> None:
        if not self._section_opened:
            self.console.print()
            self._section_opened = True

    def _indent(self) -> str:
        return "" if isinstance(self.style, RailStyle) else "  "

    def _done_symbol(self) -> str:
        return self.style.symbols.done

    def _error_symbol(self) -> str:
        return self.style.symbols.error

    def _print_done(self, label: str, *, detail: str | None = None) -> None:
        palette = self.style.palette
        line = Text()
        line.append(self._indent())
        line.append(self._done_symbol(), style=palette.success)
        line.append("  ")
        line.append(label, style=palette.answer)
        if detail:
            pad = max(2, self.label_width + 2 - cell_len(label))
            line.append(" " * pad)
            detail_style = (
                palette.accent if detail.startswith(("http://", "https://")) else palette.muted
            )
            line.append(detail, style=detail_style)
        self.console.print(line, soft_wrap=True)
        self._steps_recorded += 1

    def _print_failed(self, label: str) -> None:
        palette = self.style.palette
        line = Text()
        line.append(self._indent())
        line.append(self._error_symbol(), style=palette.error)
        line.append("  ")
        line.append(label, style=palette.error)
        self.console.print(line, soft_wrap=True)
        self._steps_recorded += 1


def format_file_count(count: int) -> str:
    return f"{count} file" if count == 1 else f"{count} files"


__all__ = [
    "GenerationProgress",
    "ProgressReporter",
    "ProgressStep",
    "format_file_count",
]
