"""querri dashboard — manage dashboards and refreshes."""

from __future__ import annotations

import sys
import time
from typing import Any

import typer

from querri._outcome import CUT_OFF, DONE, FAILED, PARTIAL, Outcome
from querri.cli._agent import end_command
from querri.cli._context import get_client
from querri.cli._output import (
    handle_api_error,
    print_detail,
    print_error,
    print_id,
    print_json,
    print_success,
    print_table,
)

dashboards_app = typer.Typer(
    name="dashboards",
    help=(
        "Manage dashboards — list, view, rename and refresh. To make one, ask "
        "the agent: querri library chat \"build a dashboard of ...\"."
    ),
    no_args_is_help=True,
)


@dashboards_app.command("list")
def list_dashboards(
    ctx: typer.Context,
    limit: int = typer.Option(25, "--limit", "-l", help="Max results."),
    after: str | None = typer.Option(None, "--after", help="Cursor for pagination."),
) -> None:
    """List dashboards."""
    obj = ctx.ensure_object(dict)
    client = get_client(ctx)
    try:
        items = client.dashboards.list(limit=limit, after=after)
    except Exception as exc:
        raise typer.Exit(code=handle_api_error(exc, is_json=obj.get("json"))) from None

    if obj.get("json"):
        print_json([d.model_dump(mode="json") for d in items])
    elif obj.get("quiet"):
        for d in items:
            print_id(d.id)
    else:
        print_table(
            items,
            [
                ("id", "ID"),
                ("name", "Name"),
                ("widget_count", "Widgets"),
                ("updated_at", "Updated"),
            ],
            ctx=ctx,
        )


@dashboards_app.command("get")
def get_dashboard(
    ctx: typer.Context,
    dashboard_id: str | None = typer.Argument(None, help="Dashboard ID."),
) -> None:
    """Get dashboard details."""
    if not dashboard_id:
        if sys.stdin.isatty():
            dashboard_id = input("Dashboard ID: ").strip()
            if not dashboard_id:
                print_error("Dashboard ID is required.")
                raise typer.Exit(code=1)
        else:
            print_error(
                "Missing required argument DASHBOARD_ID."
                " Usage: querri dashboard get DASHBOARD_ID"
            )
            raise typer.Exit(code=1)
    obj = ctx.ensure_object(dict)
    client = get_client(ctx)
    try:
        dashboard = client.dashboards.get(dashboard_id)
    except Exception as exc:
        raise typer.Exit(code=handle_api_error(exc, is_json=obj.get("json"))) from None

    if obj.get("json"):
        print_json(dashboard)
    elif obj.get("quiet"):
        print_id(dashboard.id)
    else:
        print_detail(
            dashboard,
            [
                ("id", "ID"),
                ("name", "Name"),
                ("description", "Description"),
                ("widget_count", "Widgets"),
                ("created_by", "Created By"),
                ("created_at", "Created"),
                ("updated_at", "Updated"),
            ],
        )


@dashboards_app.command("update")
def update_dashboard(
    ctx: typer.Context,
    dashboard_id: str | None = typer.Argument(None, help="Dashboard ID."),
    name: str | None = typer.Option(None, "--name", "-n", help="New name."),
    description: str | None = typer.Option(
        None, "--description", "-d", help="New description."
    ),
) -> None:
    """Update a dashboard."""
    if not dashboard_id:
        if sys.stdin.isatty():
            dashboard_id = input("Dashboard ID: ").strip()
            if not dashboard_id:
                print_error("Dashboard ID is required.")
                raise typer.Exit(code=1)
        else:
            print_error(
                "Missing required argument DASHBOARD_ID."
                " Usage: querri dashboard update"
                " DASHBOARD_ID"
                " [--name NAME] [--description DESCRIPTION]"
            )
            raise typer.Exit(code=1)
    obj = ctx.ensure_object(dict)
    client = get_client(ctx)
    try:
        client.dashboards.update(dashboard_id, name=name, description=description)
    except Exception as exc:
        raise typer.Exit(code=handle_api_error(exc, is_json=obj.get("json"))) from None

    if obj.get("json"):
        print_json({"id": dashboard_id, "updated": True})
    else:
        print_success(f"Updated dashboard {dashboard_id}")


@dashboards_app.command("refresh")
def refresh_dashboard(
    ctx: typer.Context,
    dashboard_id: str | None = typer.Argument(None, help="Dashboard ID."),
    wait: bool = typer.Option(
        False, "--wait", "-w", help="Block until refresh completes."
    ),
) -> None:
    """Trigger a dashboard refresh.

    With ``--wait``, exits 0 only when every project behind it ran: 1 when none
    did, 13 when some did not.
    """
    if not dashboard_id:
        if sys.stdin.isatty():
            dashboard_id = input("Dashboard ID: ").strip()
            if not dashboard_id:
                print_error("Dashboard ID is required.")
                raise typer.Exit(code=1)
        else:
            print_error(
                "Missing required argument DASHBOARD_ID."
                " Usage: querri dashboard refresh"
                " DASHBOARD_ID [--wait]"
            )
            raise typer.Exit(code=1)
    obj = ctx.ensure_object(dict)
    client = get_client(ctx)
    try:
        result = client.dashboards.refresh(dashboard_id)
    except Exception as exc:
        raise typer.Exit(code=handle_api_error(exc, is_json=obj.get("json"))) from None

    if wait:
        try:
            while True:
                status = client.dashboards.refresh_status(dashboard_id)
                if status.status != "refreshing":
                    break
                time.sleep(2)
        except Exception as exc:
            raise typer.Exit(
                code=handle_api_error(exc, is_json=obj.get("json"))
            ) from None

        outcome, failed = _refresh_outcome(client, dashboard_id, status.status)
        if outcome.done and not obj.get("json"):
            print_success(f"Dashboard refresh completed: {status.status}")
        end_command(
            outcome,
            is_json=bool(obj.get("json")),
            payload={**status.model_dump(mode="json"), "failed_projects": failed},
        )
    else:
        if obj.get("json"):
            print_json(result)
        else:
            print_success(f"Dashboard refresh started (status: {result.status})")


def _refresh_outcome(
    client: Any, dashboard_id: str, status: str
) -> tuple[Outcome, list[str]]:
    """How a refresh ended, and the projects that failed.

    The refresh reads ``complete`` once nothing is running, whether or not the
    projects worked, so each project behind the dashboard is asked.
    """
    if status not in ("complete", "idle"):
        return Outcome(CUT_OFF, f"The refresh stopped as {status!r}."), []
    try:
        widgets = client.dashboards.get(dashboard_id).widgets or []
        projects = sorted({
            str(w["project_id"]) for w in widgets if w.get("project_id")
        })
        states = {p: client.projects.run_status(p).status for p in projects}
    except Exception as exc:  # noqa: BLE001 — not knowing is not success
        return Outcome(
            CUT_OFF, f"The refresh ended, but its result could not be read: {exc}"
        ), []
    failed = [p for p, s in states.items() if s not in ("complete", "completed")]
    if failed:
        return Outcome(
            PARTIAL if len(failed) < len(projects) else FAILED,
            f"{len(failed)} of {len(projects)} projects did not finish: "
            f"{', '.join(failed)}",
        ), failed
    return Outcome(DONE), []


@dashboards_app.command("refresh-status")
def refresh_status(
    ctx: typer.Context,
    dashboard_id: str | None = typer.Argument(None, help="Dashboard ID."),
) -> None:
    """Check dashboard refresh status."""
    if not dashboard_id:
        if sys.stdin.isatty():
            dashboard_id = input("Dashboard ID: ").strip()
            if not dashboard_id:
                print_error("Dashboard ID is required.")
                raise typer.Exit(code=1)
        else:
            print_error(
                "Missing required argument DASHBOARD_ID."
                " Usage: querri dashboard"
                " refresh-status DASHBOARD_ID"
            )
            raise typer.Exit(code=1)
    obj = ctx.ensure_object(dict)
    client = get_client(ctx)
    try:
        status = client.dashboards.refresh_status(dashboard_id)
    except Exception as exc:
        raise typer.Exit(code=handle_api_error(exc, is_json=obj.get("json"))) from None

    if obj.get("json"):
        print_json(status)
    else:
        print_detail(
            status,
            [("id", "ID"), ("status", "Status"), ("project_count", "Projects")],
        )
