"""Presentation layer for Mutvera CLI output.

Provides a consistent visual language across all commands:
- Compact header with product name and version
- Status-aware outcome rendering (KILLED/SURVIVED/TIMEOUT/ERROR/AMBIGUOUS)
- Structured tables with deterministic formatting
- Clear error messages with cause and resolution
- Respects NO_COLOR and non-TTY environments

No business logic lives here; this module only formats data that callers pass in.
"""

from __future__ import annotations

import os
import sys
from typing import Any

from rich.console import Console
from rich.table import Table
from rich.text import Text

from mutvera import __version__

# ---------------------------------------------------------------------------
# Color palette (restrained, works on light and dark terminals)
# ---------------------------------------------------------------------------

_GRAPHITE = "#2a2a3f"
_WARM_WHITE = "#e8e8ea"
_MUTED_GRAY = "#8a8a9a"
_TERRACOTTA = "#b5563e"
_GREEN = "#4caf50"
_YELLOW = "#f0a202"
_RED = "#d32f2f"

# Status -> (label, color)
_STATUS_STYLE: dict[str, tuple[str, str]] = {
    "KILLED": ("KILLED", _RED),
    "SURVIVED": ("SURVIVED", _RED),
    "INVALID": ("INVALID", _MUTED_GRAY),
    "AMBIGUOUS": ("AMBIGUOUS", _YELLOW),
    "TIMEOUT": ("TIMEOUT", _YELLOW),
    "ERROR": ("ERROR", _RED),
    "CONTROL_SURVIVED": ("CONTROL_SURVIVED", _GREEN),
    "CONTROL_KILLED": ("CONTROL_KILLED", _RED),
    "PASS": ("PASS", _GREEN),
    "FAIL": ("FAIL", _RED),
    "INCONCLUSIVE": ("INCONCLUSIVE", _YELLOW),
    "NOT_RUN": ("NOT_RUN", _MUTED_GRAY),
}


def _supports_color() -> bool:
    """Return True if the terminal should emit ANSI colors."""
    if "NO_COLOR" in os.environ:
        return False
    if "FORCE_COLOR" in os.environ:
        return True
    if not sys.stdout.isatty():
        return False
    try:
        import curses

        curses.setupterm()
        return curses.tigetnum("colors") > 0
    except Exception:
        return False


_CONSOLE = Console(
    force_terminal=_supports_color(),
    color_system="auto" if _supports_color() else None,
    width=None,  # auto-detect
    record=False,
    soft_wrap=True,
)


def console() -> Console:
    """Return the shared Rich console instance."""
    return _CONSOLE


# ---------------------------------------------------------------------------
# Header
# ---------------------------------------------------------------------------


def print_header() -> None:
    """Print the compact Mutvera header once at program start."""
    console = _CONSOLE
    console.print()
    console.print(
        f"[{_TERRACOTTA}]Mutvera[/]  [{_GRAPHITE}]v{__version__}[/]",
        style="bold",
    )
    console.print()


# ---------------------------------------------------------------------------
# Sections
# ---------------------------------------------------------------------------


def section(title: str) -> None:
    """Print a section divider with a title."""
    console = _CONSOLE
    console.print()
    console.print(f"[{_TERRACOTTA}]{title}[/]", style="bold")
    console.print(f"[{_MUTED_GRAY}]{'─' * min(60, console.width or 80)}[/]")


# ---------------------------------------------------------------------------
# Status rendering
# ---------------------------------------------------------------------------


def status_text(kind: str) -> Text:
    """Return a styled Text for a status kind."""
    label, color = _STATUS_STYLE.get(kind, (kind, _MUTED_GRAY))
    return Text(f"{label:16}", style=f"bold {color}")


# ---------------------------------------------------------------------------
# Tables
# ---------------------------------------------------------------------------


def table(title: str | None = None) -> Table:
    """Create a styled Table with consistent column styling."""
    t = Table(
        title=title,
        title_style=f"bold {_TERRACOTTA}",
        show_header=True,
        header_style=f"bold {_GRAPHITE}",
        row_styles=["", "dim"],
        border_style=_GRAPHITE,
        box=None,
        padding=(0, 1),
    )
    return t


def column(table: Table, header: str, *, style: str = _MUTED_GRAY, justify: str = "left") -> None:
    """Add a column to a table with consistent styling."""
    table.add_column(header, style=style, justify=justify, no_wrap=False)


# ---------------------------------------------------------------------------
# Outcome rendering
# ---------------------------------------------------------------------------


def outcome_row(outcome: Any) -> tuple[str, str, str, str, str]:
    """Format a CampaignOutcome as a table row."""
    status_label, status_color = _STATUS_STYLE.get(
        outcome.kind.value, (outcome.kind.value, _MUTED_GRAY)
    )
    file_fn = f"{outcome.file}::{outcome.function}"
    return (
        outcome.operator_id,
        status_label,
        outcome.role,
        file_fn,
        str(outcome.line),
    )


def print_campaign_table(title: str, outcomes: list[Any]) -> None:
    """Print a mutation campaign outcome table."""
    console = _CONSOLE
    t = table(title=title)
    column(t, "Operator", style=_GRAPHITE)
    column(t, "Status", style=_GRAPHITE)
    column(t, "Role", style=_MUTED_GRAY)
    column(t, "File:Function", style=_WARM_WHITE)
    column(t, "Line", style=_MUTED_GRAY, justify="right")

    for outcome in outcomes:
        row = outcome_row(outcome)
        t.add_row(*row)

    console.print(t)
    console.print()


def print_campaign_summary(result: Any) -> None:
    """Print campaign summary line."""
    console = _CONSOLE
    real = [o for o in result.outcomes if o.operator_id != "CONTROL_NOOP"]
    killed = sum(1 for o in real if o.kind.value == "KILLED")
    survived = sum(1 for o in real if o.kind.value == "SURVIVED")
    applicable = killed + survived

    console.print()
    console.print(
        f"[{_GRAPHITE}]Mutants:[/] {len(result.outcomes)} total, "
        f"[{_GRAPHITE}]real applicable:[/] {applicable}, "
        f"[{_GREEN}]killed:[/] {killed}, "
        f"[{_RED}]survived:[/] {survived}",
    )

    control = result.control_outcome
    if control is not None:
        ctrl_label, ctrl_color = _STATUS_STYLE.get(
            control.kind.value, (control.kind.value, _MUTED_GRAY)
        )
        console.print(
            f"[{_GRAPHITE}]Control ({control.operator_id}):[/] [{ctrl_color}]{ctrl_label}[/]"
        )


# ---------------------------------------------------------------------------
# Verdict rendering (prove)
# ---------------------------------------------------------------------------


def verdict_text(verdict: str) -> Text:
    """Return a styled Text for a verdict."""
    color = _GREEN if verdict == "VERIFIED" else (_RED if verdict == "FAILED" else _YELLOW)
    return Text(verdict, style=f"bold {color}")


def print_prove_table(result: Any) -> None:
    """Print a prove step table."""
    console = _CONSOLE
    t = table(title=f"proofix prove — {result.property_id}")
    column(t, "Step", style=_GRAPHITE)
    column(t, "Status", style=_GRAPHITE)
    column(t, "Evidence", style=_WARM_WHITE)
    column(t, "Failing tests", style=_MUTED_GRAY)

    for step in result.steps:
        label, color = _STATUS_STYLE.get(step.status.value, (step.status.value, _MUTED_GRAY))
        t.add_row(
            step.name,
            f"[{color}]{step.status.value}[/]",
            step.detail,
            ", ".join(step.failing_tests) if step.failing_tests else "-",
        )

    console.print(t)
    console.print()

    verdict_color = (
        _GREEN
        if result.verdict == "VERIFIED"
        else (_RED if result.verdict == "FAILED" else _YELLOW)
    )
    console.print(f"[{_GRAPHITE}]verdict:[/] [{verdict_color}]{result.verdict}[/]")
    console.print(
        f"[{_MUTED_GRAY}]VERIFIED means only that this property was checked on "
        f"these project copies; it is not a proof of overall security.[/]"
    )


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


def print_error(
    message: str,
    *,
    cause: str | None = None,
    resolution: str | None = None,
    context: str | None = None,
) -> None:
    """Print a structured error message."""
    console = _CONSOLE
    console.print()
    console.print(f"[{_RED}]ERROR[/]", style="bold")
    console.print(f"  {message}")
    if cause:
        console.print(f"  [{_MUTED_GRAY}]Cause:[/] {cause}")
    if resolution:
        console.print(f"  [{_GRAPHITE}]Resolution:[/] {resolution}")
    if context:
        console.print(f"  [{_MUTED_GRAY}]Context:[/] {context}")
    console.print()


# ---------------------------------------------------------------------------
# Single outcome (mutant result)
# ---------------------------------------------------------------------------


def print_outcome(outcome: Any) -> None:
    """Print a single mutation outcome line."""
    console = _CONSOLE
    label, color = _STATUS_STYLE.get(outcome.kind.value, (outcome.kind.value, _MUTED_GRAY))
    console.print(
        f"[{color}]{label:16}[/]  "
        f"[{_GRAPHITE}]{outcome.operator_id}[/]  "
        f"[{_WARM_WHITE}]{outcome.file}::{outcome.function}[/]  "
        f"[{_MUTED_GRAY}]line {outcome.line}[/]"
    )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

__all__ = [
    "console",
    "column",
    "print_campaign_table",
    "print_campaign_summary",
    "print_error",
    "print_prove_table",
    "print_header",
    "print_outcome",
    "section",
    "table",
    "verdict_text",
    "_GRAPHITE",
    "_WARM_WHITE",
    "_MUTED_GRAY",
    "_TERRACOTTA",
    "_GREEN",
    "_YELLOW",
    "_RED",
    "_STATUS_STYLE",
]
