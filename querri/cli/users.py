"""querri user — manage organization users."""

from __future__ import annotations

import sys

import typer

from querri.cli._context import get_client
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

users_app = typer.Typer(
    name="users",
    help="Manage users in the organization.",
    no_args_is_help=True,
)


@users_app.command("list")
def list_users(
    ctx: typer.Context,
    limit: int = typer.Option(25, "--limit", "-l", help="Max results."),
    after: str | None = typer.Option(None, "--after", help="Cursor for pagination."),
    external_id: str | None = typer.Option(
        None, "--external-id", help="Filter by external ID."
    ),
) -> None:
    """List users in the organization."""
    obj = ctx.ensure_object(dict)
    client = get_client(ctx)
    try:
        page = client.users.list(limit=limit, after=after, external_id=external_id)
        items = list(page)
    except Exception as exc:
        raise typer.Exit(code=handle_api_error(exc, is_json=obj.get("json"))) from None

    if obj.get("json"):
        print_json([u.model_dump(mode="json") for u in items])
    elif obj.get("quiet"):
        for u in items:
            print_id(u.id)
    else:
        print_table(
            items,
            [
                ("id", "ID"),
                ("email", "Email"),
                ("role", "Role"),
                ("external_id", "External ID"),
            ],
            ctx=ctx,
        )


@users_app.command("get")
def get_user(
    ctx: typer.Context,
    user_id: str | None = typer.Argument(None, help="User ID."),
) -> None:
    """Get user details."""
    obj = ctx.ensure_object(dict)
    if not user_id:
        if sys.stdin.isatty():
            user_id = input("User ID: ").strip()
            if not user_id:
                print_error("User ID is required.")
                raise typer.Exit(code=1)
        else:
            print_error(
                "Missing required argument USER_ID. Usage: querri user get USER_ID"
            )
            raise typer.Exit(code=1)
    client = get_client(ctx)
    try:
        user = client.users.get(user_id)
    except Exception as exc:
        raise typer.Exit(code=handle_api_error(exc, is_json=obj.get("json"))) from None

    if obj.get("json"):
        print_json(user)
    elif obj.get("quiet"):
        print_id(user.id)
    else:
        print_detail(
            user,
            [
                ("id", "ID"),
                ("email", "Email"),
                ("first_name", "First Name"),
                ("last_name", "Last Name"),
                ("role", "Role"),
                ("external_id", "External ID"),
                ("created_at", "Created"),
            ],
        )


@users_app.command("new")
def new_user(
    ctx: typer.Context,
    email: str | None = typer.Option(None, "--email", "-e", help="User email."),
    role: str | None = typer.Option(
        None, "--role", "-r", help="System role: member (default), admin, guest."
    ),
    role_id: str | None = typer.Option(
        None,
        "--role-id",
        help=(
            "Custom Role id or key (see `querri role list`). The seat follows "
            "the role; --role is only needed if it names the same seat."
        ),
    ),
    external_id: str | None = typer.Option(None, "--external-id", help="External ID."),
    first_name: str | None = typer.Option(None, "--first-name", help="First name."),
    last_name: str | None = typer.Option(None, "--last-name", help="Last name."),
    yes: bool = YES_OPTION,
) -> None:
    """Create a new user."""
    obj = ctx.ensure_object(dict)
    if not email:
        if sys.stdin.isatty():
            email = input("User email: ").strip()
            if not email:
                print_error("User email is required.")
                raise typer.Exit(code=1)
        else:
            print_error(
                "Missing required option --email."
                " Usage: querri user new"
                " --email EMAIL [--role ROLE]"
            )
            raise typer.Exit(code=1)
    confirm_or_exit(
        ctx,
        f"Give {email} access to this organization as {role_id or role or 'member'}?",
        yes=yes,
    )
    client = get_client(ctx)
    try:
        user = client.users.create(
            email=email,
            role=role,
            role_id=role_id,
            external_id=external_id,
            first_name=first_name,
            last_name=last_name,
        )
    except Exception as exc:
        raise typer.Exit(code=handle_api_error(exc, is_json=obj.get("json"))) from None

    if obj.get("json"):
        print_json(user)
    elif obj.get("quiet"):
        print_id(user.id)
    else:
        print_success(f"Created user {user.id} ({user.email})")


@users_app.command("update")
def update_user(
    ctx: typer.Context,
    user_id: str | None = typer.Argument(None, help="User ID."),
    role: str | None = typer.Option(
        None, "--role", "-r", help="New system role: member, admin, guest."
    ),
    role_id: str | None = typer.Option(
        None,
        "--role-id",
        help=(
            "Assign a Custom Role by id or key (see `querri role list`). The "
            "seat follows the role; --role is only needed if it names the same "
            "seat."
        ),
    ),
    first_name: str | None = typer.Option(None, "--first-name", help="New first name."),
    last_name: str | None = typer.Option(None, "--last-name", help="New last name."),
    yes: bool = YES_OPTION,
) -> None:
    """Update a user."""
    obj = ctx.ensure_object(dict)
    if not user_id:
        if sys.stdin.isatty():
            user_id = input("User ID: ").strip()
            if not user_id:
                print_error("User ID is required.")
                raise typer.Exit(code=1)
        else:
            print_error(
                "Missing required argument USER_ID."
                " Usage: querri user update"
                " USER_ID [options]"
            )
            raise typer.Exit(code=1)
    if role is not None or role_id is not None:
        confirm_or_exit(
            ctx,
            f"Change what user {user_id} can do, to role {role_id or role}?",
            yes=yes,
        )
    client = get_client(ctx)
    try:
        kwargs: dict[str, str] = {}
        if role is not None:
            kwargs["role"] = role
        if role_id is not None:
            kwargs["role_id"] = role_id
        if first_name is not None:
            kwargs["first_name"] = first_name
        if last_name is not None:
            kwargs["last_name"] = last_name
        user = client.users.update(user_id, **kwargs)
    except Exception as exc:
        raise typer.Exit(code=handle_api_error(exc, is_json=obj.get("json"))) from None

    if obj.get("json"):
        print_json(user)
    elif obj.get("quiet"):
        print_id(user.id)
    else:
        print_success(f"Updated user {user_id}")


@users_app.command("delete")
def delete_user(
    ctx: typer.Context,
    user_id: str | None = typer.Argument(None, help="User ID."),
    yes: bool = YES_OPTION,
) -> None:
    """Delete a user."""
    obj = ctx.ensure_object(dict)
    if not user_id:
        if sys.stdin.isatty():
            user_id = input("User ID: ").strip()
            if not user_id:
                print_error("User ID is required.")
                raise typer.Exit(code=1)
        else:
            print_error(
                "Missing required argument USER_ID. Usage: querri user delete USER_ID"
            )
            raise typer.Exit(code=1)
    confirm_or_exit(
        ctx, f"Delete user {user_id}? They lose access to this organization.", yes=yes
    )
    client = get_client(ctx)
    try:
        client.users.delete(user_id)
    except Exception as exc:
        raise typer.Exit(code=handle_api_error(exc, is_json=obj.get("json"))) from None

    if obj.get("json"):
        print_json({"id": user_id, "deleted": True})
    else:
        print_success(f"Deleted user {user_id}")
