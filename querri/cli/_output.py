"""CLI output formatting — shared helpers for all commands.

Governs all CLI output behavior: Rich tables for TTY, plain text for pipes,
JSON for --json, IDs only for --quiet. Handles exit codes and error formatting.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Iterable, Sequence
from typing import Any

import typer

# ---------------------------------------------------------------------------
# Querri brand colors
# ---------------------------------------------------------------------------

QUERRI_ORANGE = "#f15a24"
QUERRI_ORANGE_LIGHT = "#ff7a47"

# ---------------------------------------------------------------------------
# TTY auto-detection — single check, drives all output behavior
# ---------------------------------------------------------------------------

IS_INTERACTIVE = sys.stdout.isatty()


# ---------------------------------------------------------------------------
# Exit code helpers
# ---------------------------------------------------------------------------

EXIT_SUCCESS = 0
EXIT_ERROR = 1
EXIT_AUTH_ERROR = 2
EXIT_NOT_FOUND = 3
EXIT_RATE_LIMITED = 4


def exit_success() -> None:
    raise typer.Exit(code=EXIT_SUCCESS)


def exit_error() -> None:
    raise typer.Exit(code=EXIT_ERROR)


def exit_auth_error() -> None:
    raise typer.Exit(code=EXIT_AUTH_ERROR)


def exit_not_found() -> None:
    raise typer.Exit(code=EXIT_NOT_FOUND)


def exit_rate_limited() -> None:
    raise typer.Exit(code=EXIT_RATE_LIMITED)


# ---------------------------------------------------------------------------
# Output helpers
# ---------------------------------------------------------------------------


def print_json(data: Any) -> None:
    """Output pretty-printed JSON to stdout."""
    if hasattr(data, "model_dump"):
        data = data.model_dump(mode="json")
    elif hasattr(data, "__dict__") and not isinstance(data, dict):
        data = {k: v for k, v in data.__dict__.items() if not k.startswith("_")}
    print(json.dumps(data, indent=2, default=str))


def print_id(id_value: str) -> None:
    """Output bare ID string (for --quiet mode)."""
    print(id_value)


def page_items(page: Any, *, all_pages: bool) -> tuple[list[Any], str | None]:
    """Resolve a cursor page into a list of items plus an optional next cursor.

    Args:
        page: A ``SyncCursorPage`` (or anything iterable with ``data`` /
            ``has_more`` / ``next_cursor`` attributes).
        all_pages: When ``True``, drain every page and return all items (the
            next cursor is then ``None``). When ``False``, return just the first
            page's items and the cursor for the next page if more exist.

    Returns:
        A ``(items, next_cursor)`` tuple.
    """
    if all_pages:
        return list(page), None
    items = list(page.data)
    next_cursor = page.next_cursor if page.has_more else None
    return items, next_cursor


def print_more_hint(next_cursor: str | None) -> None:
    """Tell the user how to fetch the next page (stderr, all output modes).

    No-op when there is no further page.
    """
    if next_cursor:
        print(
            f"\nMore results available. Re-run with --after {next_cursor}"
            " for the next page, or --all to fetch everything.",
            file=sys.stderr,
        )


def print_table(
    data: Iterable[Any],
    columns: list[tuple[str, str]],
    *,
    ctx: typer.Context | None = None,
) -> None:
    """Render data as a table.

    In TTY mode, uses Rich tables. In non-TTY mode, outputs tab-delimited text.

    Args:
        data: Iterable of objects (dicts, Pydantic models, or cursor pages).
        columns: List of (field_name, display_header) tuples.
        ctx: Optional Typer context for checking --json/--quiet flags.
    """
    data = list(data)
    obj = ctx.ensure_object(dict) if ctx else {}
    is_interactive = obj.get("interactive", IS_INTERACTIVE)

    if is_interactive:
        _print_rich_table(data, columns)
    else:
        _print_plain_table(data, columns)


def _get_field(item: Any, field: str) -> str:
    """Extract a field from a dict or object, return as string."""
    val = item.get(field, "") if isinstance(item, dict) else getattr(item, field, "")
    if val is None:
        return "—"
    if isinstance(val, list):
        return ", ".join(str(v) for v in val)
    return str(val)


def _is_id_column(field: str, header: str) -> bool:
    """Return True for columns holding IDs/UUIDs that must never be truncated.

    Rich shrinks and ellipsis-clips wide columns to fit the terminal, which
    turns a 36-char UUID into ``...``-truncated garbage that fails downstream
    commands with a misleading 403. ID columns must stay ``no_wrap`` so the
    full value is always shown and copyable.
    """
    field_l = field.lower()
    header_l = header.lower()
    return (
        field_l in {"id", "uuid"}
        or header_l in {"id", "uuid"}
        or field_l.endswith("_id")
        or field_l.endswith("_uuid")
    )


def _print_rich_table(data: Sequence[Any], columns: list[tuple[str, str]]) -> None:
    """Render a Rich table to stdout."""
    from rich.console import Console
    from rich.table import Table

    table = Table(show_header=True, header_style=f"bold {QUERRI_ORANGE}")
    for field, header in columns:
        # Keep ID/UUID columns intact — Rich otherwise clips them to fit width,
        # producing truncated IDs that fail downstream commands (QUE-135).
        table.add_column(header, no_wrap=_is_id_column(field, header))

    for item in data:
        row = [_get_field(item, field) for field, _ in columns]
        table.add_row(*row)

    console = Console()
    console.print(table)


def _print_plain_table(data: Sequence[Any], columns: list[tuple[str, str]]) -> None:
    """Output tab-delimited text (for piping)."""
    # Header
    print("\t".join(header for _, header in columns))
    # Rows
    for item in data:
        row = [_get_field(item, field) for field, _ in columns]
        print("\t".join(row))


def print_detail(data: Any, fields: list[tuple[str, str]]) -> None:
    """Print a single object's details in a key-value format.

    Args:
        data: Dict or Pydantic model.
        fields: List of (field_name, display_label) tuples.
    """
    if IS_INTERACTIVE:
        from rich.console import Console
        from rich.table import Table

        table = Table(show_header=False, box=None, padding=(0, 2))
        table.add_column("Field", style=f"bold {QUERRI_ORANGE}")
        table.add_column("Value")

        for field, label in fields:
            table.add_row(label, _get_field(data, field))

        console = Console()
        console.print(table)
    else:
        for field, label in fields:
            print(f"{label}: {_get_field(data, field)}")


def print_success(message: str) -> None:
    """Print a success message."""
    if IS_INTERACTIVE:
        from rich.console import Console

        Console(stderr=True).print(f"[{QUERRI_ORANGE}]✓[/{QUERRI_ORANGE}] {message}")
    else:
        print(message, file=sys.stderr)


def print_error(message: str) -> None:
    """Print an error message to stderr (red in TTY mode)."""
    if IS_INTERACTIVE:
        from rich.console import Console

        Console(stderr=True).print(f"[red]Error:[/red] {message}")
    else:
        print(f"Error: {message}", file=sys.stderr)


def has_terminal() -> bool:
    """Is there someone to ask?"""
    return sys.stdin.isatty()


def confirm_or_exit(ctx: typer.Context, question: str, *, yes: bool) -> None:
    """Ask before something permanent, or something that gives access.

    With no terminal to ask in, refuse unless ``--yes`` was passed: a script must
    say so itself. The question goes to stderr, so ``--json`` output stays clean.
    """
    if yes:
        return
    obj = ctx.ensure_object(dict)
    if obj.get("no_input") or not has_terminal():
        message = f"{question} Nothing was done. Pass --yes to go ahead."
        if obj.get("json"):
            print_json_error("confirmation_required", message, EXIT_ERROR)
        else:
            print_error(message)
        raise typer.Exit(code=EXIT_ERROR)
    if not typer.confirm(question, default=False, err=True):
        print("Nothing was done.", file=sys.stderr)
        raise typer.Exit(code=EXIT_ERROR)


#: ``--yes`` on a command that asks first.
YES_OPTION: Any = typer.Option(
    False, "--yes", "-y", help="Do it without asking. Needed in scripts."
)


def print_json_error(
    error_type: str,
    message: str,
    exit_code: int,
    *,
    hint: str | None = None,
) -> None:
    """Print a JSON-formatted error to stdout.

    The 2.1.0 shape (``error``, ``message``, ``code`` — the exit code — and
    ``hint`` when set) plus ``exit_code``, the process exit code.
    """
    error_obj: dict[str, Any] = {
        "error": error_type,
        "message": message,
        "code": exit_code,
    }
    if hint:
        error_obj["hint"] = hint
    error_obj["exit_code"] = exit_code
    print(json.dumps(error_obj))


# ---------------------------------------------------------------------------
# Error handler — maps SDK exceptions to CLI output + exit codes
# ---------------------------------------------------------------------------


EXIT_SERVER_ERROR = 5
EXIT_FORBIDDEN = 6


def handle_api_error(exc: Exception, *, is_json: bool | None = False) -> int:
    """Handle an SDK exception, print appropriate output, return exit code.

    Args:
        exc: The exception from the SDK.
        is_json: Whether --json mode is active. ``None`` is treated as ``False``.

    In ``--json`` mode the printed object has exactly the keys and values
    2.1.0 printed — ``error``, ``message``, ``code`` (the API error code when
    the server sent one, else the exit code), and ``status``, ``type``,
    ``request_id``, ``doc_url`` when set — plus ``exit_code``, the process
    exit code. A 403 is ``"error": "api_error"`` as in 2.1.0; its permission
    and reason appear in the text-mode message only.

    Returns:
        Exit code to use.
    """
    is_json = bool(is_json)
    text_message: str | None = None
    # Imported here, and by module path: ``querri.PermissionError`` shadows
    # the builtin, so a bare ``PermissionError`` would test the wrong class.
    from querri._exceptions import (
        APIError,
        AuthenticationError,
        NotFoundError,
        RateLimitError,
        ServerError,
    )
    from querri._exceptions import PermissionError as QuerriPermissionError

    if isinstance(exc, AuthenticationError):
        exit_code = EXIT_AUTH_ERROR
        error_type = "auth_failed"
        message = (
            "Authentication failed. Check your API key"
            " or set QUERRI_API_KEY environment variable."
        )
    elif isinstance(exc, QuerriPermissionError):
        exit_code = EXIT_FORBIDDEN
        # ``api_error``, not a 403-specific type: the ``--json`` contract is
        # unchanged from 2.1.0, which printed every 403 this way.
        error_type = "api_error"
        message = str(exc)
        # Text mode only: ``code`` is not repeated here (it gets its own
        # ``Code:`` line), and ``--json`` keeps 2.1.0's ``message``.
        extras = [
            f"{label}: {value}"
            for label, value in (
                ("permission", exc.permission),
                ("reason", exc.reason),
            )
            if value
        ]
        if extras:
            text_message = f"{message} ({', '.join(extras)})"
    elif isinstance(exc, NotFoundError):
        exit_code = EXIT_NOT_FOUND
        error_type = "not_found"
        message = str(exc)
    elif isinstance(exc, RateLimitError):
        exit_code = EXIT_RATE_LIMITED
        error_type = "rate_limited"
        retry_after = getattr(exc, "retry_after", None)
        message = (
            f"Rate limited. Retry after {retry_after}s."
            if retry_after
            else "Rate limited."
        )
    elif isinstance(exc, ServerError):
        exit_code = EXIT_SERVER_ERROR
        error_type = "server_error"
        message = str(exc)
    elif isinstance(exc, APIError) and exc.status == 501:
        exit_code = EXIT_ERROR
        error_type = "not_implemented"
        message = (
            "This feature is not yet available via the API. "
            "Use the Querri web app instead."
        )
    else:
        exit_code = EXIT_ERROR
        error_type = "api_error"
        message = str(exc)

    # Extract rich context from APIError subclasses
    details: dict[str, str] = {}
    if isinstance(exc, APIError):
        if exc.status:
            details["status"] = str(exc.status)
        if exc.code:
            details["code"] = exc.code
        if exc.type:
            details["type"] = exc.type
        if exc.request_id:
            details["request_id"] = exc.request_id
        if exc.doc_url:
            details["doc_url"] = exc.doc_url

    if is_json:
        # The 2.1.0 shape, unchanged: ``code`` starts as the exit code and the
        # API error code, when there is one, overwrites it. ``exit_code`` is
        # the one addition, so a script can always read the exit code.
        error_obj: dict[str, object] = {
            "error": error_type,
            "message": message,
            "code": exit_code,
        }
        error_obj.update(details)
        error_obj["exit_code"] = exit_code
        print(json.dumps(error_obj))
    else:
        print_error(text_message or message)
        # Show additional context for server errors and unexpected failures
        if details.get("code"):
            print_error(f"  Code: {details['code']}")
        if details.get("request_id"):
            print_error(f"  Request ID: {details['request_id']}")
        if details.get("doc_url"):
            print_error(f"  Docs: {details['doc_url']}")

    return exit_code
