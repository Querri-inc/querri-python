"""How a piece of agent work ended, decided in one place.

Every agent stream (project chat, Library chat, View chat, View build) is folded
by :class:`TurnReader`, and every caller reads the resulting :class:`Outcome`.
Nothing else in the SDK or the CLI may decide that agent work is finished.

An ending this version does not recognise is never ``done``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

DONE = "done"  #: Finished. The only outcome that exits 0.
FAILED = "failed"  #: Did not happen: an error, a refusal, no credits.
NEEDS_ANSWER = "needs_answer"  #: Ended on a question or a choice for the person.
NEEDS_APPROVAL = "needs_approval"  #: Waiting for a yes before it acts.
WORKING = "working"  #: Still going in the background.
PARTIAL = "partial"  #: Some of it was done.
CUT_OFF = "cut_off"  #: Stopped before its end, or ended in an unknown way.

#: The CLI's exit code per outcome. 2 to 6 are taken by request errors.
EXIT_CODES: dict[str, int] = {
    DONE: 0,
    FAILED: 1,
    NEEDS_ANSWER: 10,
    NEEDS_APPROVAL: 11,
    WORKING: 12,
    PARTIAL: 13,
    CUT_OFF: 14,
}

#: ``Outcome.code`` of a turn that started a background job.
JOB_STARTED = "job_started"

#: Finish reasons that mean the agent came to its own end.
_CLEAN_FINISHES = {"stop", "end_turn", "stop_sequence"}
#: Finish reasons that mean the answer hit a length limit.
_LENGTH_FINISHES = {"length", "max_tokens"}
_REFUSED_FINISHES = {"content-filter", "refusal"}


@dataclass
class Outcome:
    """How a piece of agent work ended."""

    status: str  #: One of the outcome names, e.g. ``"done"``.
    message: str = ""  #: Why, in plain words. Empty when done.
    code: str = ""  #: A short machine-readable reason, e.g. ``"credit_refused"``.
    #: The question to answer: ``question`` and ``options`` (each with a ``label``).
    choices: dict[str, Any] | None = None
    #: The actions waiting for a yes: ``tool_call_id``, ``tool_name``, ``plan``.
    approvals: list[dict[str, Any]] = field(default_factory=list)
    job: dict[str, Any] | None = None  #: The chat's background job, if it has one.

    @property
    def done(self) -> bool:
        """Whether the work finished."""
        return self.status == DONE

    @property
    def exit_code(self) -> int:
        """The CLI's exit code for this outcome."""
        return EXIT_CODES.get(self.status, EXIT_CODES[CUT_OFF])

    def as_dict(self) -> dict[str, Any]:
        """The fields every ``--json`` agent command prints."""
        out: dict[str, Any] = {"outcome": self.status, "exit_code": self.exit_code}
        if self.status in (FAILED, CUT_OFF):
            out["error"] = self.code or f"agent_{self.status}"
        if self.message:
            out["message"] = self.message
        if self.choices:
            out["choices"] = self.choices
        if self.approvals:
            out["approvals"] = self.approvals
        if self.job:
            out["job"] = self.job
        return out


def is_choice_card(output: Any) -> bool:
    """Is this tool output an ``ask_choices`` card the person must answer?"""
    return (
        isinstance(output, dict)
        and bool(output.get("presented"))
        and isinstance(output.get("options"), list)
        and bool(output.get("options"))
    )


def _error_text(frame: dict[str, Any]) -> str:
    for key in ("errorText", "message", "error"):
        value = frame.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return "The agent reported an error."


class TurnReader:
    """Fold one agent stream's frames into an :class:`Outcome`.

    Feed it every frame, in order. A stream that ends without the server's own
    ``finish`` frame was cut off, whatever text arrived.
    """

    def __init__(
        self, *, change_tool: str | None = None, step_errors: bool = False
    ) -> None:
        """Read one turn.

        Args:
            change_tool: The tool whose result decides the outcome, for a chat
                whose stream always finishes cleanly (the View chat).
            step_errors: Read the project chat's own error results: a turn whose
                last piece of work failed also finishes cleanly.
        """
        self.chat_id: str = ""
        self.finish_reason: str | None = None
        self.approvals: list[dict[str, Any]] = []
        self.choices: dict[str, Any] | None = None
        self.change: dict[str, Any] | None = None
        self.built: dict[str, Any] | None = None
        self.tools: dict[str, tuple[str, Any]] = {}
        self.loaded = False  #: A project turn's sources finished loading.
        self._change_tool = change_tool
        self._step_errors = step_errors
        self._step_failure = ""
        self._step_worked = False
        self._error = ""
        self._lost = ""
        self._ended = False
        self._credit_refusal: str | None = None
        self._usage: dict[str, Any] = {}
        self._job_started = False
        self._limit = ""
        self._short = ""
        self._decided: list[dict[str, Any]] = []
        self._text_id: object = None
        self._text = ""

    def lost(self, message: str) -> None:
        """The stream broke before its end."""
        self._lost = message or "The connection dropped."

    def feed(self, frame: dict[str, Any]) -> None:
        """Read one frame. Unknown frames change nothing."""
        kind = str(frame.get("type") or "")
        data = frame.get("data")
        data = data if isinstance(data, dict) else {}
        if kind == "text-delta":
            if frame.get("id") != self._text_id:
                self._text_id, self._text = frame.get("id"), ""
            self._text += str(frame.get("textDelta") or frame.get("delta") or "")
        elif kind == "tool-input-available":
            self._tool_input(frame)
        elif kind == "tool-output-available":
            self._tool_output(frame)
        elif kind == "error":
            self._error = _error_text(frame)
        elif kind == "finish":
            meta = _querri_metadata(frame)
            reason = meta.get("finishReason") or frame.get("finishReason")
            self.finish_reason = str(reason or "")
        elif kind == "terminate":
            why = frame.get("message") or frame.get("reason") or "no reason given"
            self.lost(f"The server closed the stream: {why}")
        elif kind == "stream-stale":
            self.lost(
                "The connection to the agent was lost. It may still be working."
            )
        elif kind == "message-metadata":
            self._sufficiency(_querri_metadata(frame).get("sufficiency"))
        elif kind == "data-chat-id":
            self.chat_id = str(data.get("chat_id") or self.chat_id)
        elif kind == "data-librarian":
            self._ended = True
            self.chat_id = str(data.get("chat_id") or self.chat_id)
            if data.get("stop_reason") == "credit_refused" or data.get(
                "credit_refusal"
            ):
                self._credit_refusal = self._text.strip()
        elif kind == "data-approval-request":
            self.approvals.append(data)
        elif kind == "data-approval-result":
            self._decided.append(data)
        elif kind == "data-truncated":
            self._limit = str(data.get("message") or "") or (
                "The answer hit its length limit and stops early."
            )
        elif kind == "data-turn-paused":
            self._limit = (
                "The agent used all its steps before it finished. "
                "Ask it to keep going."
            )
        elif kind == "data-view-built":
            self.built = data

    def _tool_input(self, frame: dict[str, Any]) -> None:
        name, value = str(frame.get("toolName") or ""), frame.get("input")
        self.tools[str(frame.get("toolCallId") or "")] = (name, value)
        if name == "usage" and isinstance(value, dict):
            self._usage = value
        elif name == "choices":
            # The analyst's options. Its question is the text it wrote just before.
            options = value.get("choices") if isinstance(value, dict) else value
            if isinstance(options, list) and options:
                self.choices = {
                    "question": self._text.strip(),
                    "options": [
                        o if isinstance(o, dict) else {"label": str(o)}
                        for o in options
                    ],
                    "allow_other": True,
                }

    def _tool_output(self, frame: dict[str, Any]) -> None:
        output = frame.get("output")
        name = self.tools.get(str(frame.get("toolCallId") or ""), ("", None))[0]
        if is_choice_card(output):
            self.choices = output
        if self._change_tool and name == self._change_tool and isinstance(output, dict):
            self.change = output
        if not isinstance(output, dict):
            return
        if output.get("job_id") and (output.get("planned") or output.get("started")):
            self._job_started = True
        if self._step_errors:
            self._step(output)

    def _step(self, output: dict[str, Any]) -> None:
        """Remember whether the project's last piece of work failed."""
        status = output.get("status")
        if status in ("error", "timeout"):
            why = str(output.get("message") or "").strip()
            self._step_failure = why or "A step of the analysis failed."
        elif status in ("success", "complete", "loading_complete"):
            self.loaded = self.loaded or status == "loading_complete"
            # A bare success is a card or a counter, not work that made up for it.
            if set(output) - {"status", "timestamp"}:
                self._step_failure, self._step_worked = "", True

    def _sufficiency(self, record: Any) -> None:
        if not isinstance(record, dict):
            return
        if record.get("value") not in ("partial", "insufficient"):
            return
        missing = [str(m) for m in record.get("missing") or [] if m]
        self._short = "The agent says this does not fully answer the question."
        if missing:
            self._short += f" Missing: {', '.join(missing)}."

    def outcome(self) -> Outcome:
        """How the turn ended, from everything read so far."""
        refused = self._refused_for_credits()
        if refused is not None:
            return Outcome(FAILED, refused, code="credit_refused")
        if self._error and not self._ended:
            return Outcome(CUT_OFF if self._lost else FAILED, self._error)
        if self._lost:
            return Outcome(CUT_OFF, self._lost)
        if self.finish_reason is None:
            return Outcome(
                CUT_OFF,
                "The answer stopped before its end. The agent may still be working.",
            )
        if self.finish_reason == "error":
            return Outcome(
                FAILED, "The agent stopped, or was stopped, before it finished."
            )
        if self.finish_reason in _REFUSED_FINISHES:
            return Outcome(FAILED, "The agent declined to answer this.", code="refused")
        if self.approvals:
            return Outcome(
                NEEDS_APPROVAL,
                "The agent is waiting for approval before it goes on.",
                approvals=self.approvals,
            )
        return self._decision() or self._change() or self._ending()

    def _refused_for_credits(self) -> str | None:
        if self._credit_refusal is not None:
            return self._credit_refusal or "All of your monthly credits are used."
        # A refused project turn is a `usage` call at the limit that spent nothing,
        # with no other work beside it.
        if (
            self._usage.get("user_over_limit")
            and not self._usage.get("used")
            and all(name == "usage" for name, _ in self.tools.values())
        ):
            return self._text.strip() or "All of your monthly credits are used."
        return None

    def _decision(self) -> Outcome | None:
        """An action this turn cancelled that may already have been carried out."""
        for result in self._decided:
            if result.get("status") in ("cancelled", "rejected"):
                continue
            what = str(result.get("title") or result.get("tool_name") or "the action")
            return Outcome(
                FAILED,
                f"This was already decided and may have been done: {what}. "
                "Check it in Querri.",
                code="already_decided",
            )
        return None

    def _change(self) -> Outcome | None:
        """The View chat: its stream always finishes cleanly, its tool result says
        whether the View was changed."""
        change = self.change
        if change is None:
            return None
        status = change.get("status")
        why = str(change.get("refused_reason") or change.get("error") or "").strip()
        if status == "updated":
            return None
        if change.get("applied") is False or status == "refused":
            if change.get("needs_approver"):
                return Outcome(NEEDS_APPROVAL, why or "This change needs an approver.")
            return Outcome(
                NEEDS_ANSWER,
                f"{why} The View was not changed. Reply to go ahead, or say what to "
                "do instead.".strip(),
            )
        if status == "applying":
            return Outcome(WORKING, "The change is still being applied.")
        return Outcome(FAILED, why or "The View was not changed.")

    def _ending(self) -> Outcome:
        if self._step_failure:
            return Outcome(
                PARTIAL if self._step_worked else FAILED,
                self._step_failure,
                choices=self.choices,
            )
        if self.choices or self.finish_reason == "waiting_for_input":
            return Outcome(
                NEEDS_ANSWER, "The agent ended on a question.", choices=self.choices
            )
        if self._error:
            return Outcome(PARTIAL, f"Part of the work failed: {self._error}")
        if self._limit or self.finish_reason in _LENGTH_FINISHES:
            return Outcome(
                PARTIAL,
                self._limit or "The answer hit its length limit and stops early.",
            )
        if self._short:
            return Outcome(PARTIAL, self._short)
        if self._job_started:
            return Outcome(
                WORKING,
                "The agent started work in the background. It is not finished.",
                code=JOB_STARTED,
            )
        if self.finish_reason in _CLEAN_FINISHES:
            return Outcome(DONE)
        return Outcome(
            CUT_OFF,
            f"The agent ended in a way this version does not know "
            f"({self.finish_reason or 'no reason given'}). Check the result "
            "before relying on it.",
            code="unknown_ending",
        )

    def build_outcome(self) -> Outcome:
        """The outcome of a View build, which ends on a ``data-view-built`` frame."""
        if self.built is None:
            ended = self.outcome()
            if not ended.done:
                return ended
            return Outcome(FAILED, "The build ended without making a View.")
        error = self.built.get("error")
        if error:
            return Outcome(FAILED, str(error))
        if not self.built.get("view_uuid"):
            return Outcome(FAILED, "The build ended without making a View.")
        if self.built.get("status") in ("error", "failed"):
            return Outcome(FAILED, "The View was saved but its table did not build.")
        return Outcome(DONE)


def _querri_metadata(frame: dict[str, Any]) -> dict[str, Any]:
    meta = frame.get("messageMetadata")
    querri = meta.get("querri") if isinstance(meta, dict) else None
    return querri if isinstance(querri, dict) else {}


def job_outcome(job: dict[str, Any]) -> Outcome:
    """The outcome of a chat's background job, from the server's own read of it."""
    steps = [s for s in job.get("steps") or [] if s.get("wanted", True)]
    details = [s.get("detail") or {} for s in steps]
    done = [s for s in steps if _step_done(s)]
    if job.get("live"):
        if job.get("awaiting_start"):
            return Outcome(
                NEEDS_APPROVAL,
                "The agent made a plan. Nothing runs until you start it in Querri.",
                code="plan_waiting",
                job=job,
            )
        if any(d.get("needs_you") for d in details):
            return Outcome(
                NEEDS_APPROVAL,
                "A step of the background work is waiting for your approval.",
                job=job,
            )
        if any(d.get("needs_input") for d in details):
            return Outcome(
                NEEDS_ANSWER,
                "A step of the background work has a question for you.",
                job=job,
            )
        if not _job_moving(job, steps):
            return Outcome(
                PARTIAL if done else FAILED,
                "The background work stopped: a step did not finish. "
                "It can be tried again in Querri.",
                job=job,
            )
        return Outcome(WORKING, "Work is still going on in the background.", job=job)
    if steps and len(done) == len(steps) and job.get("end_reason") == "completed":
        return Outcome(DONE, job=job)
    return Outcome(
        PARTIAL if done else FAILED,
        f"The background work ended with {len(done)} of {len(steps)} steps done.",
        job=job,
    )


def _step_done(step: dict[str, Any]) -> bool:
    """Done, and nothing about the step says otherwise."""
    result = (step.get("detail") or {}).get("result_status")
    check = step.get("check") or {}
    return (
        step.get("status") == "done"
        and not step.get("unfinished")
        and result in (None, "", "done")
        and check.get("ok") is not False
    )


def _job_moving(job: dict[str, Any], steps: list[dict[str, Any]]) -> bool:
    """Will a live job go on by itself?"""
    if job.get("news") or any(s.get("status") == "running" for s in steps):
        return True
    if job.get("interrupted"):
        return False
    return not any(
        s.get("unfinished") or s.get("status") in ("failed", "stopped") for s in steps
    )


def outcome_from_error(exc: BaseException) -> Outcome | None:
    """The outcome a refused chat request states, or None for any other error.

    A chat with an undecided action, or with a turn already running, refuses a new
    message with a 409 that says which.
    """
    body = getattr(exc, "body", None)
    detail = body.get("detail") if isinstance(body, dict) else None
    if not isinstance(detail, dict):
        return None
    message = str(detail.get("message") or "")
    if detail.get("error") == "pending_approval":
        if detail.get("moved"):
            return Outcome(FAILED, message, code="nothing_waiting")
        return Outcome(
            NEEDS_APPROVAL,
            "This chat is waiting for a decision, so your message was not sent.",
            code="pending_approval",
            approvals=[
                a for a in detail.get("pending_approvals") or [] if isinstance(a, dict)
            ],
        )
    if detail.get("error") == "turn_in_flight":
        return Outcome(
            WORKING,
            "The agent is still answering an earlier message in this chat, so this "
            "one was not sent.",
            code="turn_in_flight",
        )
    return None


def v1_finish_reason(data: str) -> str:
    """The finish reason of an old-format ``d:`` line."""
    try:
        parsed = json.loads(data)
    except (json.JSONDecodeError, TypeError):
        return "stop"
    reason = parsed.get("finishReason") if isinstance(parsed, dict) else None
    return str(reason or "stop")
