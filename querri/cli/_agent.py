"""What every agent command shows and how it exits.

The outcome itself is decided in :mod:`querri._outcome`. This module prints it,
offers the way on, and turns it into the exit code.
"""

from __future__ import annotations

import sys
from typing import Any

import typer

from querri._exceptions import NotFoundError
from querri._outcome import (
    CUT_OFF,
    DONE,
    FAILED,
    JOB_STARTED,
    NEEDS_ANSWER,
    NEEDS_APPROVAL,
    PARTIAL,
    WORKING,
    Outcome,
    job_outcome,
)
from querri.cli._output import print_json

_TITLES = {
    FAILED: "Failed",
    CUT_OFF: "Cut off",
    NEEDS_ANSWER: "Needs your answer",
    NEEDS_APPROVAL: "Needs your approval",
    WORKING: "Still working",
    PARTIAL: "Only partly done",
}

def end_command(
    outcome: Outcome, *, is_json: bool, payload: dict[str, Any] | None = None
) -> None:
    """Print how the work ended and exit with its code. Returns only when done.

    With ``--json`` the outcome's fields are added to ``payload``, whose own
    ``error`` is kept when it has one.
    """
    if is_json:
        fields = {**(payload or {}), **outcome.as_dict()}
        if payload and payload.get("error"):
            fields["error"] = payload["error"]
        print_json(fields)
    elif not outcome.done:
        title = _TITLES.get(outcome.status, "Not finished")
        print(f"\n{title}: {outcome.message}", file=sys.stderr)
    if not outcome.done:
        raise typer.Exit(code=outcome.exit_code)


def is_person(client: Any) -> bool:
    """Is this a signed-in person, not an API key? Jobs need one."""
    config = getattr(client, "_config", None)
    return bool(getattr(config, "access_token", None)) and not getattr(
        config, "api_key", None
    )


def app_link(client: Any, path: str) -> str:
    """A page in the Querri app this client is connected to."""
    host = str(getattr(getattr(client, "_config", None), "host", "") or "")
    return f"{host.rstrip('/')}{path}"


def chat_link(client: Any, chat_id: str) -> str:
    """The Library chat, open in the app."""
    return app_link(client, f"/home?chat={chat_id}")


def approval_title(approval: dict[str, Any]) -> str:
    """The action in the server's words, or its name made readable."""
    plan = approval.get("plan")
    title = plan.get("title") if isinstance(plan, dict) else None
    name = str(approval.get("tool_name") or "this action").replace("_", " ")
    return str(title or name[:1].upper() + name[1:])


def print_approvals(
    client: Any, approvals: list[dict[str, Any]], chat_id: str
) -> None:
    """Show what the agent wants to do, and the ways on.

    A yes is given in Querri only: Claude often runs this CLI, so a yes typed here
    would not show that a person agreed.
    """
    for approval in approvals:
        plan = approval.get("plan")
        plan = plan if isinstance(plan, dict) else {}
        print(f"\n! {approval_title(approval)}")
        if plan.get("summary"):
            print(f"    {plan['summary']}")
        for effect in plan.get("effects") or []:
            print(f"    - {effect}")
        undo = plan.get("reversible")
        if undo is False:
            undo = "This cannot be undone."
        if isinstance(undo, str) and undo:
            print(f"    {undo}")
        for warning in plan.get("warnings") or []:
            print(f"    Note: {warning}")
    print(f"\nApprove in Querri:  {chat_link(client, chat_id)}", file=sys.stderr)
    print(
        f"Cancel:             querri library chat --chat-id {chat_id} --cancel",
        file=sys.stderr,
    )


def with_background_work(
    client: Any, chat_id: str, outcome: Outcome, *, used_tools: bool
) -> Outcome:
    """The turn's outcome, given what the agent left running in the background.

    A turn that started a job ends cleanly while the work goes on, so the chat's
    job is read from the server before the turn may count as done.
    """
    if outcome.status not in (DONE, PARTIAL, WORKING):
        return outcome
    if not chat_id or not is_person(client):
        return outcome
    try:
        job = client.library.get_job(chat_id)
    except NotFoundError:
        return outcome
    except Exception as exc:  # noqa: BLE001 — not knowing is an answer of its own
        if not used_tools:
            return outcome
        return Outcome(
            WORKING,
            f"Could not check whether work is still going on in the background: {exc}",
            code="job_unknown",
        )
    if job and (job.get("live") or outcome.code == JOB_STARTED):
        return job_outcome(job)
    return outcome


def step_title(step: dict[str, Any]) -> str:
    """A job step in words: who does it, and on what."""
    title = str(step.get("title_key") or step.get("kind") or "step")
    title = title.removeprefix("job_step_").replace("_", " ")
    name = step.get("project_name")
    return f"{title}: {name}" if name else title


def print_job(client: Any, job: dict[str, Any], chat_id: str) -> None:
    """The background work, step by step, and every way on."""
    for step in job.get("steps") or []:
        if not step.get("wanted", True):
            continue
        status = str(step.get("status") or "unknown").replace("_", " ")
        print(f"  [{status}] {step_title(step)}")
        for ref in step.get("outputs") or []:
            print(f"      {ref.get('type', 'item')} {ref.get('id', '')}")
        detail = step.get("detail") or {}
        for text in (step.get("error"), detail.get("question")):
            if text:
                print(f"      {text}")
    command = f"querri library job {chat_id}"
    print(f"\nCheck again:  {command}", file=sys.stderr)
    if job.get("live"):
        print(f"Stop it:      {command} --stop", file=sys.stderr)
    where = "Start it in Querri:  " if job.get("awaiting_start") else "In Querri:    "
    print(f"{where}{chat_link(client, chat_id)}", file=sys.stderr)
