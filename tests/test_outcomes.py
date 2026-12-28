"""Agent work that did not finish never looks finished.

The streams in ``fixtures/server_frames.json`` were written by the server's own frame
builders (server-api, 2026-12-27), not by hand: earlier tests used error frames the
server never sends, and a failed turn read as an empty answer for months.
"""

from __future__ import annotations

import json
import os
import signal
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from typer.testing import CliRunner

import querri._base_client as base_client
from querri import AsyncQuerri, Querri
from querri._exceptions import APIError, StreamError, StreamTimeoutError
from querri._outcome import EXIT_CODES, job_outcome
from querri.cli import library as library_cli
from querri.cli._app import main_app

FRAMES: dict[str, dict[str, str]] = json.loads(
    (Path(__file__).parent / "fixtures" / "server_frames.json").read_text()
)
HOST = "https://test.querri.com"
API = f"{HOST}/api/v1"
CHAT = f"{API}/library/chat"
JOB = f"{API}/library/chats/chat_1/job"
STREAM = f"{API}/projects/p1/chats/c1/stream"

KEY_ENV = {"QUERRI_API_KEY": "qk_test", "QUERRI_ACCESS_TOKEN": ""}
PERSON_ENV = {"QUERRI_API_KEY": "", "QUERRI_ACCESS_TOKEN": "eyJ.person"}

runner = CliRunner()

LIBRARY = {
    "done": "done",
    "job_started": "working",
    "failed": "failed",
    "stopped": "failed",
    "stale": "cut_off",
    "cut": "cut_off",
    "credits": "failed",
    "question": "needs_answer",
    "approval": "needs_approval",
    "cancelled": "done",
    "already_decided": "failed",
    "truncated": "partial",
    "out_of_steps": "partial",
    "refused": "failed",
    "unknown_stop": "cut_off",
}
PROJECT = {
    "done": "done",
    "failed": "failed",
    "cut": "cut_off",
    "stale": "cut_off",
    "credits": "failed",
    "question": "needs_answer",
    "step_failed": "failed",
    "step_recovered": "done",
    "partial": "partial",
}


def _sse(kind: str, name: str) -> httpx.Response:
    return httpx.Response(
        200,
        headers={"content-type": "text/event-stream"},
        content=FRAMES[kind][name].encode(),
    )


def _client(**kwargs: Any) -> Querri:
    return Querri(api_key="qk_test", org_id="org_1", host=HOST, **kwargs)


def _async_client(**kwargs: Any) -> AsyncQuerri:
    return AsyncQuerri(api_key="qk_test", org_id="org_1", host=HOST, **kwargs)


@pytest.fixture(autouse=True)
def _no_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(base_client, "_backoff_delay", lambda *a, **k: 0)


def _cli(
    *args: str, env: dict[str, str] | None = None, input: str | None = None
) -> Any:
    base = {
        "QUERRI_HOST": HOST,
        "QUERRI_ORG_ID": "org_1",
        "QUERRI_USER_ID": "user_1",
        "QUERRI_LIBRARY_ID": "lib_1",
        "QUERRI_WORKSPACE_ID": "",
    }
    return runner.invoke(
        main_app, list(args), env={**base, **(env or KEY_ENV)}, input=input
    )


def _body(route: respx.Route, call: int = 0) -> dict[str, Any]:
    return json.loads(route.calls[call].request.content)


# ── The SDK ──────────────────────────────────────────────────────────────────


@respx.mock
@pytest.mark.parametrize(("name", "expected"), LIBRARY.items())
async def test_library_chat_outcome(name: str, expected: str) -> None:
    respx.post(CHAT).mock(side_effect=lambda _: _sse("library", name))
    sync = _client().library.chat(library_id="lib_1", message="hi")
    async_ = await _async_client().library.chat(library_id="lib_1", message="hi")
    assert sync.outcome == async_.outcome == expected
    assert bool(sync.message) == (expected != "done")


@respx.mock
def test_library_chat_keeps_the_chat_id_and_reason_of_a_failed_turn() -> None:
    respx.post(CHAT).mock(side_effect=[_sse("library", "failed"),
                                       _sse("library", "credits")])
    lib = _client().library
    failed = lib.chat(library_id="lib_1", message="hi")
    assert failed.chat_id == "chat_1"
    assert failed.message == "Something went wrong. Please try again."
    # A first message refused for credits has no chat: this used to crash.
    refused = lib.chat(library_id="lib_1", message="hi")
    assert (refused.chat_id, refused.code) == ("", "credit_refused")


async def _read(name: str, how: str) -> str:
    """One project answer, read the way ``how`` says, sync and async alike."""
    ask: dict[str, str] = {"prompt": "hi", "user_id": "u1"}
    stream = _client().projects.chats.stream("p1", "c1", **ask)
    astream = await _async_client().projects.chats.stream("p1", "c1", **ask)
    if how == "text":
        texts = stream.text(), await astream.text()
    else:
        texts = "".join(stream), "".join([c async for c in astream])
    assert texts[0] == texts[1]
    assert stream.outcome == astream.outcome
    return texts[0]


@respx.mock
@pytest.mark.parametrize("how", ["text", "iterate"])
async def test_project_text_reads_the_current_format(how: str) -> None:
    respx.post(STREAM).mock(side_effect=lambda _: _sse("project", "done"))
    assert await _read("done", how) == "Acme leads."


@respx.mock
@pytest.mark.parametrize("how", ["text", "iterate"])
@pytest.mark.parametrize("name", ["failed", "cut", "stale", "credits"])
async def test_project_text_never_passes_off_a_broken_answer(
    name: str, how: str
) -> None:
    respx.post(STREAM).mock(side_effect=lambda _: _sse("project", name))
    ask: dict[str, str] = {"prompt": "hi", "user_id": "u1"}
    stream = _client().projects.chats.stream("p1", "c1", **ask)
    with pytest.raises(StreamError):
        stream.text() if how == "text" else list(stream)
    astream = await _async_client().projects.chats.stream("p1", "c1", **ask)
    with pytest.raises(StreamError):
        if how == "text":
            await astream.text()
        else:
            [c async for c in astream]


@respx.mock
def test_project_events_carry_the_error_reason_and_options() -> None:
    respx.post(STREAM).mock(side_effect=[_sse("project", "failed"),
                                         _sse("project", "question")])
    chats = _client().projects.chats
    errors = [
        e.error for e in chats.stream("p1", "c1", prompt="x", user_id="u").events()
        if e.event_type == "error"
    ]
    assert errors == ["The model is overloaded."]
    stream = chats.stream("p1", "c1", prompt="x", user_id="u")
    assert stream.text() == "Which view do you want?"
    choices = stream.outcome.choices or {}
    assert [o["label"] for o in choices["options"]] == ["Trend by month", "By region"]


@respx.mock
@pytest.mark.parametrize(
    ("error", "method", "sent"),
    [
        (httpx.ReadTimeout, "POST", 1),
        (httpx.WriteTimeout, "POST", 1),
        (httpx.ReadTimeout, "PATCH", 1),
        (httpx.ConnectTimeout, "POST", 3),  # never reached the server
        (httpx.ConnectError, "POST", 3),
        (httpx.ReadTimeout, "GET", 3),
    ],
)
async def test_a_request_that_may_have_run_is_not_sent_again(
    error: type[httpx.TransportError], method: str, sent: int
) -> None:
    route = respx.request(method, f"{API}/x").mock(side_effect=error("slow"))
    with pytest.raises(APIError):
        _client(max_retries=2)._http.request(method, "/x")
    assert route.call_count == sent
    with pytest.raises(APIError):
        await _async_client(max_retries=2)._http.request(method, "/x")
    assert route.call_count == 2 * sent


class _Drops(httpx.SyncByteStream):
    """A body whose connection dies part-way."""

    def __init__(self, error: httpx.TransportError) -> None:
        self.error = error

    def __iter__(self) -> Any:
        yield b'data: {"type": "text-delta", "id": "t", "delta": "Rev"}\n\n'
        raise self.error


@respx.mock
def test_a_dropped_connection_is_a_typed_error() -> None:
    respx.post(CHAT).mock(
        return_value=httpx.Response(200, stream=_Drops(httpx.ReadTimeout("slow")))
    )
    respx.post(STREAM).mock(
        return_value=httpx.Response(200, stream=_Drops(httpx.ReadError("gone")))
    )
    with pytest.raises(StreamTimeoutError):
        _client().library.chat(library_id="lib_1", message="hi")
    stream = _client().projects.chats.stream("p1", "c1", prompt="x", user_id="u")
    with pytest.raises(StreamError):
        list(stream.events())
    assert stream.outcome.status == "cut_off"


@respx.mock
async def test_build_view_without_a_result_is_a_failure() -> None:
    respx.post(f"{API}/library/collections/c/views").mock(
        side_effect=lambda _: _sse("build", "crashed")
    )
    args: dict[str, Any] = {"collection_id": "c", "source_node_ids": ["s"]}
    assert _client().library.build_view(**args)["error"]
    assert (await _async_client().library.build_view(**args))["error"]


# ── Background jobs ──────────────────────────────────────────────────────────


def _step(status: str, **extra: Any) -> dict[str, Any]:
    return {"id": "s1", "title_key": "job_step_build", "status": status, **extra}


def _job(*steps: dict[str, Any], live: bool = True, **extra: Any) -> dict[str, Any]:
    return {
        "id": "job_1", "live": live, "started_by_me": True, "steps": list(steps),
        "end_reason": None if live else "completed", **extra,
    }


@pytest.mark.parametrize(
    ("job", "expected"),
    [
        (_job(_step("running")), "working"),
        (_job(_step("done"), news=True), "working"),
        (_job(_step("not_started"), awaiting_start=True), "needs_approval"),
        (_job(_step("running", detail={"needs_you": True})), "needs_approval"),
        (_job(_step("running", detail={"needs_input": True})), "needs_answer"),
        (_job(_step("failed"), _step("not_started")), "failed"),
        (_job(_step("done"), _step("failed", unfinished=True)), "partial"),
        (_job(_step("done"), live=False), "done"),
        (_job(_step("done"), _step("offered", wanted=False), live=False), "done"),
        (_job(_step("done"), _step("failed"), live=False), "partial"),
        (_job(_step("failed"), live=False), "failed"),
        (_job(_step("done", detail={"result_status": "partial"}), live=False),
         "failed"),
        (_job(_step("done", check={"ok": False}), live=False), "failed"),
        (_job(_step("done"), live=False, end_reason="stopped"), "partial"),
        (_job(_step("a_status_from_next_year"), live=False), "failed"),
        (_job(live=False), "failed"),
    ],
)
def test_job_outcome(job: dict[str, Any], expected: str) -> None:
    assert job_outcome(job).status == expected


def _job_reply(job: dict[str, Any] | None) -> httpx.Response:
    return httpx.Response(200, json={"data": {"job": job}})


@respx.mock
@pytest.mark.parametrize(
    ("job", "expected"),
    [
        (_job_reply(_job(_step("running"))), "working"),
        (_job_reply(_job(_step("not_started"), awaiting_start=True)),
         "needs_approval"),
        (_job_reply(_job(_step("done"), live=False)), "done"),
        (_job_reply(None), "working"),
        (httpx.Response(500, json={}), "working"),
    ],
)
def test_a_chat_that_started_a_job_reads_it(
    job: httpx.Response, expected: str
) -> None:
    respx.post(CHAT).mock(return_value=_sse("library", "job_started"))
    respx.get(JOB).mock(return_value=job)
    result = _cli("library", "chat", "build it", env=PERSON_ENV)
    assert result.exit_code == EXIT_CODES[expected], result.output
    assert "chat_1" in result.output


@respx.mock
def test_an_answer_in_a_chat_with_work_going_on_is_not_done() -> None:
    respx.post(CHAT).mock(return_value=_sse("library", "done"))
    respx.get(JOB).mock(return_value=_job_reply(_job(_step("running"))))
    result = _cli("--json", "library", "chat", "hi", env=PERSON_ENV)
    payload = json.loads(result.output)
    assert (payload["outcome"], payload["exit_code"]) == ("working", 12)
    assert payload["job"]["id"] == "job_1"
    assert payload["chat_url"] == f"{HOST}/home?chat=chat_1"


@respx.mock
def test_an_api_key_never_asks_for_a_job() -> None:
    respx.post(CHAT).mock(return_value=_sse("library", "done"))
    job = respx.get(JOB)
    assert _cli("library", "chat", "hi").exit_code == 0
    assert not job.called
    refused = _cli("--json", "library", "job", "chat_1")
    assert refused.exit_code == 1
    assert json.loads(refused.output)["error"] == "person_only"
    assert not job.called


@respx.mock
def test_library_job_moves_on_what_is_ready() -> None:
    respx.get(JOB).mock(side_effect=[
        _job_reply(_job(_step("done"), news=True)),
        _job_reply(_job(_step("done"), live=False)),
    ])
    advance = respx.post(f"{JOB}/advance").mock(
        return_value=httpx.Response(200, json={"data": {"continued": True}})
    )
    result = _cli("library", "job", "chat_1", env=PERSON_ENV)
    assert result.exit_code == 0, result.output
    assert advance.call_count == 1


@respx.mock
def test_library_job_wait_ends_when_the_work_does(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(library_cli, "JOB_POLL_SECONDS", 0)
    respx.get(JOB).mock(side_effect=[
        _job_reply(_job(_step("running"))),
        _job_reply(_job(_step("done"), _step("failed"), live=False)),
    ])
    result = _cli("library", "job", "chat_1", "--wait", env=PERSON_ENV)
    assert result.exit_code == 13, result.output


@respx.mock
def test_library_job_stop() -> None:
    respx.get(JOB).mock(return_value=_job_reply(_job(_step("running"))))
    stop = respx.post(f"{JOB}/stop").mock(
        return_value=httpx.Response(200, json={"data": {"stopped": True}})
    )
    assert _cli("library", "job", "chat_1", "--stop", env=PERSON_ENV).exit_code == 0
    assert stop.called


# ── Chat commands ────────────────────────────────────────────────────────────


@respx.mock
@pytest.mark.parametrize("flags", [[], ["--json"]])
@pytest.mark.parametrize(("name", "expected"), LIBRARY.items())
def test_library_chat_exit_code(name: str, expected: str, flags: list[str]) -> None:
    respx.post(CHAT).mock(return_value=_sse("library", name))
    result = _cli(*flags, "library", "chat", "hi")
    assert result.exit_code == EXIT_CODES[expected], result.output
    if flags:
        payload = json.loads(result.output)
        assert payload["outcome"] == expected
        assert payload["exit_code"] == result.exit_code
        assert ("error" in payload) == (expected in ("failed", "cut_off"))


@respx.mock
@pytest.mark.parametrize("flags", [[], ["--json"]])
@pytest.mark.parametrize("command", ["project", "chat"])
@pytest.mark.parametrize(("name", "expected"), PROJECT.items())
def test_project_chat_exit_code(
    name: str, expected: str, command: str, flags: list[str]
) -> None:
    respx.post(STREAM).mock(return_value=_sse("project", name))
    args = (
        ["--project", "p1", "--chat", "c1", "project", "chat", "-m", "hi"]
        if command == "project"
        else ["chat", "stream", "p1", "c1", "-m", "hi"]
    )
    result = _cli(*flags, *args)
    assert result.exit_code == EXIT_CODES[expected], result.output
    if flags:
        payload = json.loads(result.output)
        assert payload["outcome"] == expected
        assert payload["chat_id"] == "c1"


@respx.mock
def test_project_chat_shows_the_reason_and_the_options() -> None:
    respx.post(STREAM).mock(side_effect=[_sse("project", "failed"),
                                         _sse("project", "question")])
    args = ("--project", "p1", "--chat", "c1", "project", "chat", "-m", "hi")
    assert "The model is overloaded." in _cli(*args).output
    asked = _cli(*args).output
    assert "1. Trend by month" in asked
    assert "2. By region" in asked


@respx.mock
def test_a_dropped_connection_keeps_what_arrived() -> None:
    respx.post(STREAM).mock(
        return_value=httpx.Response(200, stream=_Drops(httpx.ReadError("gone")))
    )
    respx.post(CHAT).mock(
        return_value=httpx.Response(200, stream=_Drops(httpx.ReadError("gone")))
    )
    project = _cli("--json", "chat", "stream", "p1", "c1", "-m", "hi")
    library = _cli("--json", "library", "chat", "hi")
    for result, key in ((project, "text"), (library, "narrative")):
        assert result.exit_code == 14, result.output
        assert json.loads(result.output)[key] == "Rev"


class _Interrupted(httpx.SyncByteStream):
    """A body during which the person presses Ctrl-C."""

    def __iter__(self) -> Any:
        os.kill(os.getpid(), signal.SIGINT)
        yield b'data: {"type": "text-delta", "id": "t", "delta": "Rev"}\n\n'


@respx.mock
@pytest.mark.parametrize(("cancelled", "code"), [(True, 14), (False, 12)])
def test_ctrl_c_stops_the_work_and_is_not_success(cancelled: bool, code: int) -> None:
    respx.post(STREAM).mock(
        side_effect=lambda _: httpx.Response(200, stream=_Interrupted())
    )
    cancel = respx.post(f"{API}/projects/p1/chats/c1/cancel").mock(
        return_value=httpx.Response(200, json={
            "id": "c1", "message_id": "m1", "cancelled": cancelled,
        })
    )
    result = _cli("--json", "chat", "stream", "p1", "c1", "-m", "hi")
    assert cancel.called
    assert result.exit_code == code, result.output


# ── Approvals ────────────────────────────────────────────────────────────────

DELETE = {
    "tool_call_id": "toolu_del",
    "tool_name": "retire_view",
    "plan": {"title": "Permanently delete the View 'Orders'"},
}

def _chat_waits_for(*approvals: dict[str, Any]) -> None:
    respx.get(f"{API}/library/chats/chat_1").mock(
        return_value=httpx.Response(200, json={"data": {
            "chat_id": "chat_1", "pending_approvals": list(approvals),
        }})
    )


@respx.mock
@pytest.mark.parametrize("env", [PERSON_ENV, KEY_ENV], ids=["person", "api-key"])
@pytest.mark.parametrize(
    ("name", "shown"),
    [
        ("approval", ["Save the rule 'Revenue excludes refunds'",
                      "Answers follow it straight away."]),
        ("approval_delete", ["Permanently delete the View 'Orders'",
                             "This cannot be undone."]),
    ],
)
def test_an_approval_is_shown_and_given_in_querri(
    monkeypatch: pytest.MonkeyPatch, name: str, shown: list[str], env: dict[str, str]
) -> None:
    # A yes typed in the terminal is not read: only the one request is sent.
    monkeypatch.setattr(library_cli, "_is_interactive", lambda: True)
    chat = respx.post(CHAT).mock(return_value=_sse("library", name))
    result = _cli("library", "chat", "do it", env=env, input="y\n")
    assert result.exit_code == 11, result.output
    for text in (*shown, f"{HOST}/home?chat=chat_1", "--chat-id chat_1 --cancel"):
        assert text in result.output
    assert chat.call_count == 1


@respx.mock
def test_a_waiting_plan_is_started_in_querri() -> None:
    respx.get(JOB).mock(
        return_value=_job_reply(_job(_step("not_started"), awaiting_start=True))
    )
    result = _cli("library", "job", "chat_1", env=PERSON_ENV)
    assert result.exit_code == 11
    assert f"Start it in Querri:  {HOST}/home?chat=chat_1" in result.output


@respx.mock
def test_cancel_frees_a_stuck_chat() -> None:
    respx.get(JOB).mock(return_value=_job_reply(None))
    chat = respx.post(CHAT).mock(side_effect=[
        httpx.Response(409, json={"detail": {
            "error": "pending_approval", "message": "Decide first.",
            "chat_id": "chat_1", "pending_approvals": [DELETE],
        }}),
        _sse("library", "cancelled"),
    ])
    stuck = _cli("library", "chat", "-c", "chat_1", "yes, go ahead", env=PERSON_ENV)
    assert stuck.exit_code == 11
    assert "Permanently delete the View 'Orders'" in stuck.output
    assert "--cancel" in stuck.output

    _chat_waits_for(DELETE)
    freed = _cli("library", "chat", "-c", "chat_1", "--cancel", env=PERSON_ENV)
    assert freed.exit_code == 0, freed.output
    assert _body(chat, 1)["resolve_pending"] == "cancel"


@respx.mock
def test_cancel_with_nothing_waiting_sends_nothing() -> None:
    _chat_waits_for()
    chat = respx.post(CHAT)
    result = _cli("--json", "library", "chat", "-c", "chat_1", "--cancel")
    assert result.exit_code == 1
    assert json.loads(result.output)["error"] == "nothing_waiting"
    assert not chat.called


@respx.mock
def test_a_chat_that_is_busy_says_so() -> None:
    respx.post(CHAT).mock(return_value=httpx.Response(409, json={"detail": {
        "error": "turn_in_flight", "message": "busy", "chat_id": "chat_1",
    }}))
    assert _cli("library", "chat", "-c", "chat_1", "hi").exit_code == 12


# ── The other agent commands ─────────────────────────────────────────────────


@respx.mock
@pytest.mark.parametrize(
    ("reply", "code"),
    [
        ({"declined": False, "status": "done"}, 0),
        ({"declined": False}, 0),
        ({"declined": False, "status": "partial"}, 13),
        ({"declined": True, "status": "blocked"}, 1),
    ],
)
@pytest.mark.parametrize("flags", [[], ["--json"]])
def test_library_ask(reply: dict[str, Any], code: int, flags: list[str]) -> None:
    respx.post(f"{API}/library/ask").mock(return_value=httpx.Response(200, json={
        "library_id": "lib_1", "tenant_id": "org_1", "question": "q",
        "answer": "a", "outcome": "answered", **reply,
    }))
    result = _cli(*flags, "library", "ask", "q")
    assert result.exit_code == code, result.output
    if flags:
        payload = json.loads(result.output)
        assert payload["exit_code"] == code
        assert payload["outcome"] == "answered"  # the server's word, unchanged


@respx.mock
@pytest.mark.parametrize("flags", [[], ["--json"]])
@pytest.mark.parametrize(
    ("name", "code"), [("built", 0), ("failed", 1), ("crashed", 1)]
)
def test_library_view_build(name: str, code: int, flags: list[str]) -> None:
    respx.post(f"{API}/library/collections/coll_1/views").mock(
        return_value=_sse("build", name)
    )
    result = _cli(*flags, "library", "view-build", "coll_1", "-s", "src_1")
    assert result.exit_code == code, result.output
    if flags and name == "failed":
        assert json.loads(result.output)["error"] == "The query failed."


@respx.mock
@pytest.mark.parametrize("flags", [[], ["--json"]])
@pytest.mark.parametrize(
    ("name", "sql", "code"),
    [
        ("changed", "SELECT 1", 0),
        ("answered", None, 10),  # it talked, and there is still no query
        ("failed", None, 1),
        ("held", None, 10),
    ],
)
def test_view_new_with_a_prompt(
    name: str, sql: str | None, code: int, flags: list[str]
) -> None:
    respx.post(f"{API}/views").mock(return_value=httpx.Response(201, json={"id": "v"}))
    respx.post(f"{API}/views/v/chat").mock(return_value=_sse("view", name))
    respx.get(f"{API}/views/v").mock(
        return_value=httpx.Response(200, json={"id": "v", "sql_definition": sql})
    )
    respx.post(f"{API}/views/v/generate-metadata").mock(
        return_value=httpx.Response(200, json={"name": "n", "description": "d"})
    )
    result = _cli(*flags, "view", "new", "--prompt", "orders")
    assert result.exit_code == code, result.output
    assert "v" in result.output


@respx.mock
@pytest.mark.parametrize(
    ("name", "code"), [("changed", 0), ("answered", 0), ("failed", 1), ("held", 10)]
)
def test_view_chat_json_keeps_the_agents_words(name: str, code: int) -> None:
    respx.post(f"{API}/views/v/chat").mock(return_value=_sse("view", name))
    respx.get(f"{API}/views/v").mock(
        return_value=httpx.Response(200, json={"id": "v", "name": "Orders"})
    )
    result = _cli("--json", "view", "chat", "v", "-m", "x")
    assert result.exit_code == code, result.output
    payload = json.loads(result.output)
    assert payload["text"]
    assert payload["name"] == "Orders"
    assert payload["view_changed"] == (name == "changed")


@respx.mock
@pytest.mark.parametrize("flags", [[], ["--json"]])
@pytest.mark.parametrize(
    ("status", "code"), [("completed", 0), ("partial", 13), ("failed", 1)]
)
def test_view_run(status: str, code: int, flags: list[str]) -> None:
    respx.post(f"{API}/views/run").mock(
        return_value=httpx.Response(202, json={"run_id": "r", "status": "queued"})
    )
    respx.get(f"{API}/views/runs/r").mock(
        return_value=httpx.Response(200, json={"run_id": "r", "status": status})
    )
    assert _cli(*flags, "view", "run").exit_code == code


@respx.mock
@pytest.mark.parametrize("flags", [[], ["--json"]])
@pytest.mark.parametrize(
    ("status", "code"), [("complete", 0), ("error", 1), ("idle", 14)]
)
def test_project_run_wait(status: str, code: int, flags: list[str]) -> None:
    respx.post(f"{API}/projects/p1/run").mock(return_value=httpx.Response(
        200, json={"id": "p1", "run_id": "r", "status": "submitted"}))
    respx.get(f"{API}/projects/p1/run/status").mock(return_value=httpx.Response(
        200, json={"id": "p1", "status": status, "is_running": False}))
    assert _cli(*flags, "project", "run", "p1", "--wait").exit_code == code


@respx.mock
@pytest.mark.parametrize(
    ("name", "status", "code"),
    [
        ("source_loaded", "added", 0),
        ("source_failed", "not_added", 1),
        ("failed", "not_added", 1),
        ("cut", "not_added", 14),
    ],
)
def test_project_add_source(name: str, status: str, code: int) -> None:
    respx.post(f"{API}/projects/p1/chats").mock(
        return_value=httpx.Response(201, json={"id": "c1"})
    )
    respx.post(STREAM).mock(return_value=_sse("project", name))
    result = _cli("--json", "project", "add-source", "src_1", "p1")
    assert result.exit_code == code, result.output
    assert json.loads(result.output)["status"] == status


@respx.mock
@pytest.mark.parametrize(
    ("states", "code"),
    [(["complete", "complete"], 0), (["complete", "error"], 13), (["error"] * 2, 1)],
)
def test_dashboard_refresh_wait_asks_each_project(states: list[str], code: int) -> None:
    url = f"{API}/dashboards/d1"
    respx.post(f"{url}/refresh").mock(
        return_value=httpx.Response(200, json={"id": "d1", "status": "refreshing"}))
    respx.get(f"{url}/refresh/status").mock(
        return_value=httpx.Response(200, json={"id": "d1", "status": "complete"}))
    respx.get(url).mock(return_value=httpx.Response(200, json={
        "id": "d1", "name": "Sales",
        "widgets": [{"project_id": f"p{i}"} for i in range(len(states))],
    }))
    for i, state in enumerate(states):
        respx.get(f"{API}/projects/p{i}/run/status").mock(
            return_value=httpx.Response(200, json={"id": f"p{i}", "status": state}))
    assert _cli("dashboard", "refresh", "d1", "--wait").exit_code == code


# ── Commands that ask first, and commands that are gone ──────────────────────

ASKS_FIRST = [
    ["file", "delete", "x"],
    ["user", "delete", "x"],
    ["source", "delete", "x"],
    ["view", "delete", "x"],
    ["project", "delete", "x"],
    ["chat", "delete", "p", "x"],
    ["key", "delete", "x"],
    ["policy", "delete", "x"],
    ["policy", "remove", "x", "u"],
    ["role", "delete", "x"],
    ["library", "delete", "x"],
    ["key", "new", "--name", "k", "--scopes", "data:read"],
    ["user", "new", "--email", "a@example.com"],
    ["user", "update", "u", "--role", "admin"],
    ["share", "project", "add", "p", "--user-id", "u"],
    ["share", "dashboard", "add", "d", "--user-id", "u"],
    ["share", "source", "add", "s", "--user-id", "u"],
    ["share", "source", "org", "s"],
    ["share", "workspace", "add", "kpi", "k", "--to", "repo_default"],
    ["workspace", "add-member", "u", "--to", "repo_default"],
]


@respx.mock
@pytest.mark.parametrize("args", ASKS_FIRST, ids=lambda a: "-".join(a[:3]))
def test_asks_first(args: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    sent = respx.route().mock(return_value=httpx.Response(200, json={}))
    refused = _cli("--json", *args)
    assert refused.exit_code == 1
    assert json.loads(refused.output)["error"] == "confirmation_required"
    monkeypatch.setattr("querri.cli._output.has_terminal", lambda: True)
    assert _cli("--no-interactive", *args).exit_code == 1
    assert _cli(*args, input="n\n").exit_code == 1
    assert not sent.called
    _cli(*args, input="y\n")
    assert sent.called


@respx.mock
def test_taking_access_away_does_not_ask() -> None:
    respx.post(f"{API}/sources/s/org-share").mock(
        return_value=httpx.Response(200, json={"org_shared": False})
    )
    assert _cli("share", "source", "org", "s", "--disable").exit_code == 0


@pytest.mark.parametrize(
    "args",
    [
        ["dashboard", "new", "--name", "x"],
        ["dashboard", "delete", "x"],
        ["source", "sync", "x"],
        ["share", "source", "list", "x"],
        ["share", "source", "remove", "x", "u"],
    ],
    ids=lambda a: "-".join(a[:3]),
)
def test_commands_that_never_worked_are_gone(args: list[str]) -> None:
    result = _cli(*args)
    assert result.exit_code == 2
    assert "No such command" in result.output
