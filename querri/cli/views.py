"""querri view — manage SQL-defined views."""

from __future__ import annotations

import json
import sys
from typing import Any

import httpx
import typer

from querri._outcome import (
    DONE,
    FAILED,
    NEEDS_ANSWER,
    PARTIAL,
    WORKING,
    Outcome,
    TurnReader,
)
from querri.cli._agent import end_command
from querri.cli._context import (
    WORKSPACE_OPTION,
    get_client,
    use_workspace_flag,
    workspace_kwarg,
)
from querri.cli._output import (
    YES_OPTION,
    confirm_or_exit,
    handle_api_error,
    print_detail,
    print_error,
    print_id,
    print_json,
    print_success,
    print_table,
)

view_app = typer.Typer(
    name="views",
    help="Manage SQL-defined views.",
    no_args_is_help=True,
)


@view_app.command("new")
def new_view(
    ctx: typer.Context,
    name: str | None = typer.Option(None, "--name", "-n", help="View name."),
    sql: str | None = typer.Option(
        None,
        "--sql",
        "-s",
        help="SQL definition. Reference sources with the {source:UUID} token "
        "(e.g. 'SELECT * FROM {source:<uuid>}'), not a plain table name. The "
        "source must be materialized (CSV/JSON/Parquet; .xlsx is not).",
    ),
    description: str | None = typer.Option(
        None, "--description", "-d", help="View description."
    ),
    prompt: str | None = typer.Option(
        None, "--prompt", help="Describe the view with AI (optional)."
    ),
    workspace: str | None = WORKSPACE_OPTION,
) -> None:
    """Create a new view — directly with SQL or via the AI authoring agent.

    If --prompt is given (or entered interactively), the AI agent writes the
    SQL and auto-generates a name and description from the conversation.

    If --sql is given without --prompt, the view is created directly.

    Running with no arguments drops into interactive mode — all fields are
    optional. Provide at least a prompt or SQL definition.

    View SQL references sources with the {source:UUID} token, not a table name,
    and the source must be materialized (CSV/JSON/Parquet auto-materialize on
    upload; .xlsx does not). Get UUIDs from `querri --json source list`. After
    AI authoring, verify the chosen source with `view get` (read sql_definition).

    Examples:
        querri view new                                                   # interactive
        querri view new --prompt "monthly revenue by product line"       # AI agent
        querri view new --name "Orders" --sql "SELECT * FROM {source:<uuid>}"  # direct
        querri view new -n "Revenue" --prompt "revenue by region"
                                                       # AI + custom name
    """
    is_interactive = sys.stdin.isatty()

    # Interactive: collect all inputs inline when no flags were passed
    if (
        is_interactive
        and name is None
        and sql is None
        and description is None
        and prompt is None
    ):
        name = input("Name (optional): ").strip() or None
        sql = input("SQL definition (optional): ").strip() or None
        description = input("Description (optional): ").strip() or None
        prompt = input("AI prompt (optional, press Enter to skip): ").strip() or None

    obj = ctx.ensure_object(dict)
    use_workspace_flag(ctx, workspace)
    client = get_client(ctx)

    if prompt:
        # ── AI agent flow ──────────────────────────────────────────────────────
        # Create a draft view, optionally seeding name/sql/description
        try:
            result = client.views.create(
                name=name or None,
                sql_definition=sql or None,
                description=description or None,
                **workspace_kwarg(client),
            )
        except Exception as exc:
            raise typer.Exit(
                code=handle_api_error(exc, is_json=obj.get("json"))
            ) from None

        view_id = result.get("id", result.get("uuid", ""))
        print(f"Created draft view {view_id}", file=sys.stderr, flush=True)

        # Run the authoring agent
        try:
            turn, outcome = _view_turn(
                client, view_id, prompt, is_json=bool(obj.get("json"))
            )
            if outcome.done and not turn["view_changed"]:
                view = client.views.get(view_id)
                if not (view.get("sql_definition") or view.get("polars_script")):
                    # It answered without writing a query, so there is no table yet.
                    outcome = Outcome(
                        NEEDS_ANSWER,
                        "The View has no query yet. Reply with "
                        f"'querri view chat {view_id} -m \"...\"'.",
                    )
        except Exception as exc:
            print(
                f"\nView UUID: {view_id} (draft — use 'querri view chat' to continue)",
                file=sys.stderr,
            )
            raise typer.Exit(
                code=handle_api_error(exc, is_json=obj.get("json"))
            ) from None
        if not outcome.done:
            end_command(
                outcome, is_json=bool(obj.get("json")),
                payload={**turn, "id": view_id, "name": name or ""},
            )

        # Auto-generate name + description unless user already supplied a name
        generated_name = name or ""
        generated_desc = description or ""
        if not name:
            try:
                meta = client.views.generate_metadata(view_id)
                generated_name = meta.get("name", "")
                generated_desc = meta.get("description", "")
                if generated_name:
                    print(f"\n  Name: {generated_name}", file=sys.stderr, flush=True)
                if generated_desc:
                    print(
                        f"  Description: {generated_desc}", file=sys.stderr, flush=True
                    )
            except Exception as exc:
                print(f"\n  (metadata generation failed: {exc})", file=sys.stderr)

        if obj.get("json"):
            end_command(outcome, is_json=True, payload={
                **turn,
                "id": view_id,
                "name": generated_name,
                "description": generated_desc,
            })
        elif obj.get("quiet"):
            print_id(view_id)
        else:
            print(f"\n  View: {view_id}", file=sys.stderr)

    elif sql:
        # ── Direct create flow ────────────────────────────────────────────────
        try:
            result = client.views.create(
                name=name,
                sql_definition=sql,
                description=description,
                **workspace_kwarg(client),
            )
        except Exception as exc:
            raise typer.Exit(
                code=handle_api_error(exc, is_json=obj.get("json"))
            ) from None

        if obj.get("json"):
            print_json(result)
        elif obj.get("quiet"):
            print_id(result.get("id", result.get("uuid", "")))
        else:
            view_id = result.get("id", result.get("uuid", ""))
            label = f" ({name})" if name else ""
            print_success(f"Created view {view_id}{label}")

    else:
        if not is_interactive:
            print_error(
                "Provide --prompt (AI agent) or --sql (direct). "
                "Usage: querri view new --prompt <DESC> | --sql <SQL>"
            )
        else:
            print_error("Need a prompt or SQL definition. Try: querri view new --help")
        raise typer.Exit(code=1)


@view_app.command("list")
def list_views(
    ctx: typer.Context,
    limit: int = typer.Option(25, "--limit", "-l", help="Results fetched per page."),
    after: str | None = typer.Option(None, "--after", help="Cursor to start from."),
) -> None:
    """List all views (fetches all pages)."""
    obj = ctx.ensure_object(dict)
    client = get_client(ctx)
    try:
        items = list(client.views.list(limit=limit, after=after))
    except Exception as exc:
        raise typer.Exit(code=handle_api_error(exc, is_json=obj.get("json"))) from None

    if obj.get("json"):
        print_json(items)
    elif obj.get("quiet"):
        for v in items:
            print_id(v.get("id", v.get("uuid", "")))
    else:
        print_table(
            items,
            [
                ("id", "ID"),
                ("name", "Name"),
                ("status", "Status"),
                ("description", "Description"),
            ],
            ctx=ctx,
        )


@view_app.command("get")
def get_view(
    ctx: typer.Context,
    view_id: str | None = typer.Argument(default=None, help="View ID."),
) -> None:
    """Get view details."""
    if view_id is None:
        if sys.stdin.isatty():
            view_id = input("View ID: ").strip()
        else:
            print_error(
                "Missing required argument <VIEW_ID>. Usage: querri view get <VIEW_ID>"
            )
            raise typer.Exit(code=1)
    obj = ctx.ensure_object(dict)
    client = get_client(ctx)
    try:
        view = client.views.get(view_id)
    except Exception as exc:
        raise typer.Exit(code=handle_api_error(exc, is_json=obj.get("json"))) from None

    if obj.get("json"):
        print_json(view)
    elif obj.get("quiet"):
        print_id(view.get("id", view.get("uuid", "")))
    else:
        print_detail(
            view,
            [(k, k) for k in view],
        )


@view_app.command("update")
def update_view(
    ctx: typer.Context,
    view_id: str | None = typer.Argument(default=None, help="View ID."),
    sql: str | None = typer.Option(None, "--sql", "-s", help="Updated SQL definition."),
    description: str | None = typer.Option(
        None, "--description", "-d", help="Updated description."
    ),
) -> None:
    """Update a view's SQL definition or description."""
    if view_id is None:
        if sys.stdin.isatty():
            view_id = input("View ID: ").strip()
        else:
            print_error(
                "Missing required argument <VIEW_ID>."
                " Usage: querri view update <VIEW_ID>"
            )
            raise typer.Exit(code=1)
    obj = ctx.ensure_object(dict)
    client = get_client(ctx)

    try:
        result = client.views.update(
            view_id, sql_definition=sql, description=description
        )
    except Exception as exc:
        raise typer.Exit(code=handle_api_error(exc, is_json=obj.get("json"))) from None

    if obj.get("json"):
        print_json(result)
    else:
        print_success(f"Updated view {view_id}")


@view_app.command("delete")
def delete_view(
    ctx: typer.Context,
    view_id: str | None = typer.Argument(default=None, help="View ID."),
    yes: bool = YES_OPTION,
) -> None:
    """Delete a view."""
    if view_id is None:
        if sys.stdin.isatty():
            view_id = input("View ID: ").strip()
        else:
            print_error(
                "Missing required argument <VIEW_ID>."
                " Usage: querri view delete <VIEW_ID>"
            )
            raise typer.Exit(code=1)
    obj = ctx.ensure_object(dict)
    confirm_or_exit(
        ctx, f"Delete view {view_id} and its data? This cannot be undone.", yes=yes
    )
    client = get_client(ctx)
    try:
        client.views.delete(view_id)
    except Exception as exc:
        raise typer.Exit(code=handle_api_error(exc, is_json=obj.get("json"))) from None

    if obj.get("json"):
        print_json({"id": view_id, "deleted": True})
    else:
        print_success(f"Deleted view {view_id}")


@view_app.command("run")
def run_views(
    ctx: typer.Context,
    view_ids: str | None = typer.Option(
        None, "--view-ids", help="Comma-separated view IDs to materialize."
    ),
    no_wait: bool = typer.Option(
        False,
        "--no-wait",
        help=(
            "Return the run_id immediately without polling. Use "
            "`querri view run-status <run_id>` to check progress."
        ),
    ),
    timeout: float = typer.Option(
        1800.0,
        "--timeout",
        help="Max seconds to wait for materialization (default 30 min).",
    ),
) -> None:
    """Run view materialization (polls until done by default).

    Omit --view-ids to materialize the full DAG. The server returns 202 with
    a ``run_id`` immediately; this command then polls the status endpoint
    until the run reaches a terminal state (``completed`` | ``partial`` |
    ``failed``) and prints a summary. Exits 0 only when every view was built: 13
    when some failed, 1 when it failed, 12 when it is still going at --timeout.
    Pass ``--no-wait`` to get the run_id and exit.
    """
    obj = ctx.ensure_object(dict)
    client = get_client(ctx)

    uuids = None
    if view_ids:
        uuids = [u.strip() for u in view_ids.split(",") if u.strip()]

    is_json = obj.get("json")

    def _progress(record: dict[str, Any]) -> None:
        # Suppress progress prints in --json mode; the final printed record
        # already conveys the terminal state and progress chatter would
        # pollute machine-parsed output.
        if is_json:
            return
        status = record.get("status", "?")
        print(f"  → {status}", file=sys.stderr, flush=True)

    try:
        if no_wait:
            result = client.views.run(view_uuids=uuids, wait=False)
        else:
            result = client.views.run(
                view_uuids=uuids,
                wait=True,
                timeout=timeout,
                on_progress=_progress,
            )
    except TimeoutError as exc:
        # The build goes on without us.
        end_command(
            Outcome(WORKING, str(exc)), is_json=bool(is_json),
            payload={"error": str(exc)},
        )
        return
    except Exception as exc:
        raise typer.Exit(code=handle_api_error(exc, is_json=is_json)) from None

    status = result.get("status", "?")
    if no_wait:
        if is_json:
            print_json(result)
            return
        print_success(f"View materialization queued ({status})")
        if result.get("run_id"):
            print(f"  Run ID: {result['run_id']}", file=sys.stderr)
        return

    succeeded = result.get("succeeded") or []
    failed = result.get("failed") or []
    counts = f"{len(succeeded)} succeeded, {len(failed)} failed"
    if status == "completed":
        outcome = Outcome(DONE)
    elif status == "partial":
        outcome = Outcome(PARTIAL, f"View materialization partial — {counts}")
    elif status == "failed":
        why = result.get("error")
        outcome = Outcome(
            FAILED, f"View materialization failed{': ' + why if why else ''}"
        )
    else:
        outcome = Outcome(WORKING, f"View materialization is {status}.")
    if not is_json:
        if outcome.done:
            print_success(
                f"View materialization completed — {len(succeeded)} view(s)"
            )
        for vid in failed:
            print(f"  ✗ {vid}", file=sys.stderr)
    end_command(outcome, is_json=bool(is_json), payload=result)


@view_app.command("run-status")
def run_status(
    ctx: typer.Context,
    run_id: str = typer.Argument(..., help="Run ID returned by `view run`."),
) -> None:
    """Print the current state of a view run (one-shot, no polling)."""
    obj = ctx.ensure_object(dict)
    client = get_client(ctx)

    try:
        record = client.views.get_run(run_id)
    except Exception as exc:
        raise typer.Exit(
            code=handle_api_error(exc, is_json=obj.get("json"))
        ) from None

    if obj.get("json"):
        print_json(record)
        return

    fields = [
        ("run_id", "Run ID"),
        ("status", "Status"),
        ("started_at", "Started"),
        ("finished_at", "Finished"),
    ]
    summary = {
        "run_id": record.get("run_id", run_id),
        "status": record.get("status", "?"),
        "started_at": record.get("started_at") or "—",
        "finished_at": record.get("finished_at") or "—",
    }
    print_detail(summary, fields)

    succeeded = record.get("succeeded") or []
    failed = record.get("failed") or []
    if succeeded:
        print(f"  succeeded: {len(succeeded)} view(s)", file=sys.stderr)
    if failed:
        print(f"  failed: {len(failed)} view(s)", file=sys.stderr)
        for vid in failed:
            print(f"    ✗ {vid}", file=sys.stderr)
    if record.get("error"):
        print(f"  error: {record['error']}", file=sys.stderr)


@view_app.command("preview")
def preview_view(
    ctx: typer.Context,
    view_id: str | None = typer.Argument(default=None, help="View ID."),
    limit: int = typer.Option(25, "--limit", "-l", help="Max rows to return."),
) -> None:
    """Preview view results without materializing."""
    if view_id is None:
        if sys.stdin.isatty():
            view_id = input("View ID: ").strip()
        else:
            print_error(
                "Missing required argument <VIEW_ID>."
                " Usage: querri view preview <VIEW_ID>"
            )
            raise typer.Exit(code=1)
    obj = ctx.ensure_object(dict)
    client = get_client(ctx)

    try:
        result = client.views.preview(view_id, limit=limit)
    except Exception as exc:
        raise typer.Exit(code=handle_api_error(exc, is_json=obj.get("json"))) from None

    if obj.get("json"):
        print_json(result)
    else:
        rows = result.get("rows", result.get("data", []))
        if rows:
            cols = list(rows[0].keys())
            print_table(rows, [(c, c) for c in cols], ctx=ctx)
            total = result.get("total_rows", len(rows))
            print(f"\n{total} total rows (showing up to {limit})", file=sys.stderr)
        else:
            print("No data returned.", file=sys.stderr)


def _iter_sse_events(stream: Any) -> Any:
    """Yield parsed SSE events from a view agent stream."""
    for line in stream:
        line = line.strip()
        if not line or line == "[DONE]":
            continue
        if line.startswith("data: "):
            line = line[6:]
        try:
            event = json.loads(line)
        except (json.JSONDecodeError, TypeError):
            continue
        yield event


def _print_view_event(event: dict[str, Any]) -> None:
    """Print one frame of the View agent's stream: text, then tool activity."""
    event_type = event.get("type", "")

    if event_type == "text-delta":
        sys.stdout.write(event.get("delta", ""))
        sys.stdout.flush()
    elif event_type == "tool-input-available":
        tool_name = event.get("toolName", "?")
        print(f"\n  ⚡ {tool_name}", file=sys.stderr, end="", flush=True)
    elif event_type == "tool-output-available":
        output = event.get("output", {})
        if "error" in output:
            print(f" → error: {output['error']}", file=sys.stderr, flush=True)
        elif output.get("materialized"):
            rows = output.get("rows", "?")
            print(f" → materialized ✓ ({rows} rows)", file=sys.stderr, flush=True)
        elif output.get("saved"):
            print(" → saved ✓", file=sys.stderr, flush=True)
        elif output.get("status") == "ok" and "total_rows" in output:
            print(
                f" → {output['total_rows']} rows, "
                f"{len(output.get('columns', []))} cols",
                file=sys.stderr,
                flush=True,
            )
        elif "sources" in output:
            print(
                f" → {len(output['sources'])} sources found",
                file=sys.stderr,
                flush=True,
            )
        elif output.get("status") == "awaiting_user_choice":
            # Choices were presented in the text stream
            print("", file=sys.stderr, flush=True)
        else:
            print(" → done", file=sys.stderr, flush=True)
    elif event_type == "data-view_sources_selected":
        # The authoring agent reports which source(s) the view will scan.
        # Surface them so you can confirm it picked the right one (it can
        # pick the wrong source, and the UUID is otherwise only visible by
        # reading the saved view's sql_definition).
        srcs = event.get("data", {}).get("sources", [])
        if srcs:
            labels = ", ".join(
                f"{s.get('name', '?')} ({str(s.get('uuid', ''))[:8]})"
                for s in srcs
            )
            print(
                f"\n  📎 View scans source(s): {labels}",
                file=sys.stderr,
                flush=True,
            )
    elif event_type == "finish":
        print("", flush=True)  # Final newline


def _view_turn(
    client: Any, view_id: str, message: str, *, is_json: bool
) -> tuple[dict[str, Any], Outcome]:
    """Run one turn with the View agent: what it said and did, and how it ended."""
    reader = TurnReader(change_tool="update_view")
    text_parts: list[str] = []
    tool_calls: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    try:
        for event in _iter_sse_events(client.views.chat(view_id, message=message)):
            reader.feed(event)
            if not is_json:
                _print_view_event(event)
            event_type = event.get("type", "")
            if event_type == "text-delta":
                text_parts.append(event.get("delta", ""))
            elif event_type == "tool-output-available":
                call = reader.tools.get(str(event.get("toolCallId") or ""), ("", {}))
                tool_calls.append(
                    {"tool_name": call[0], "output": event.get("output", {})}
                )
            elif event_type == "data-view_sources_selected":
                sources = event.get("data", {}).get("sources", [])
    except httpx.TransportError as exc:
        reader.lost(f"The connection dropped before the end: {exc}")
    turn = {
        "text": "".join(text_parts),
        "tool_calls": tool_calls,
        "sources_selected": sources,
        "view_changed": (reader.change or {}).get("status") == "updated",
    }
    return turn, reader.outcome()


@view_app.command("chat")
def chat_with_view(
    ctx: typer.Context,
    view_id: str | None = typer.Argument(default=None, help="View ID."),
    message: str | None = typer.Option(
        None, "--message", "-m", help="Message for the view agent."
    ),
) -> None:
    """Ask about a view's data, or have its agent create or change its SQL.

    Exits 0 when the question was answered or the change was made, 1 when the
    change failed, 10 when it waits for your reply. ``--json`` prints the view
    with the agent's ``text``, ``view_changed`` and ``outcome``.

    Examples:
        querri view chat <UUID> -m "join customers with orders by customer_id"
        querri view chat <UUID> -m "add a filter for active customers only"
    """
    if view_id is None:
        if sys.stdin.isatty():
            view_id = input("View ID: ").strip()
        else:
            print_error(
                "Missing required argument <VIEW_ID>."
                " Usage: querri view chat"
                " <VIEW_ID> -m <MESSAGE>"
            )
            raise typer.Exit(code=1)
    if message is None:
        if sys.stdin.isatty():
            message = input("Message: ").strip()
        else:
            print_error(
                "Missing required option --message."
                " Usage: querri view chat"
                " <VIEW_ID> -m <MESSAGE>"
            )
            raise typer.Exit(code=1)

    obj = ctx.ensure_object(dict)
    is_json = obj.get("json", False)
    client = get_client(ctx)

    try:
        turn, outcome = _view_turn(client, view_id, message, is_json=bool(is_json))
        # The View as it is now, beside what the agent said about it.
        payload = {**client.views.get(view_id), **turn} if is_json else turn
    except Exception as exc:
        raise typer.Exit(code=handle_api_error(exc, is_json=is_json)) from None
    end_command(outcome, is_json=bool(is_json), payload=payload)
