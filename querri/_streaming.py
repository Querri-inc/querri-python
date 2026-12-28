"""SSE stream handling for chat responses.

Parses both Vercel AI SDK v1 format (``0:text``, ``e:error``, ``d:done``)
and v2 SSE format (``event: text-delta``, ``data: {...}``).

Every frame is also fed to :class:`~querri._outcome.TurnReader`, which decides
how the turn ended (:attr:`ChatStream.outcome`). Unknown event types pass through
with their raw data.
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from typing import Any

import httpx

from ._exceptions import StreamCancelledError, StreamError, StreamTimeoutError
from ._outcome import CUT_OFF, FAILED, Outcome, TurnReader, v1_finish_reason

logger = logging.getLogger("querri")


# ---------------------------------------------------------------------------
# Typed event model
# ---------------------------------------------------------------------------


@dataclass
class ChatStreamEvent:
    """Typed event from a Vercel AI SDK v2 SSE stream.

    The ``event_type`` field indicates which fields are populated:

    - ``text-delta``: ``text`` contains the chunk.
    - ``reasoning-delta``: ``reasoning_text`` contains reasoning chunk.
    - ``reasoning-start`` / ``reasoning-end``: reasoning lifecycle markers.
    - ``tool-input-available``: ``tool_name`` and ``tool_data`` (its input).
    - ``tool-output-available``: ``tool_name`` and ``tool_data``.
    - ``file``: ``file_url`` and ``media_type``.
    - ``error``: ``error`` message.
    - ``finish``: ``finish_reason``, and ``usage`` when the server sends it.
    - ``status-update``: ``text`` has the message, ``raw_data`` has the JSON.
    - ``terminate``: ``terminate_reason`` and ``terminate_message``.
    - Unknown types: ``raw_data`` contains the unparsed data string.
    """

    event_type: str
    text: str | None = None
    reasoning_text: str | None = None
    tool_name: str | None = None
    tool_data: Any | None = None
    file_url: str | None = None
    media_type: str | None = None
    step_result: dict[str, Any] | None = None
    error: str | None = None
    usage: dict[str, Any] | None = None
    finish_reason: str | None = None
    terminate_reason: str | None = None
    terminate_message: str | None = None
    raw_data: str | None = None


# ---------------------------------------------------------------------------
# SSE line parsing
# ---------------------------------------------------------------------------


def _parse_sse_line(line: str) -> tuple[str, str] | None:
    """Parse a single SSE line into (type_prefix, data).

    Returns None for empty lines and unparseable lines.
    SSE comments starting with ``:`` are checked for status-update payloads.
    """
    line = line.strip()
    if not line:
        return None

    # SSE comments — check for status-update payload
    if line.startswith(":"):
        if line.startswith(": status-update "):
            return ("status-update", line[16:])
        return None

    # Vercel AI SDK v1 format: "0:text chunk" or "e:event" or "d:done"
    if len(line) >= 2 and line[1] == ":":
        return (line[0], line[2:])

    # Standard SSE format: "data: ..."
    if line.startswith("data: "):
        return ("data", line[6:])

    # SSE event type line: "event: text-delta"
    if line.startswith("event: "):
        return ("event", line[7:])

    return None


def _unquote_text(data: str) -> str:
    """Strip surrounding quotes and unescape a text chunk."""
    if data.startswith('"') and data.endswith('"'):
        data = data[1:-1]
        data = data.replace("\\n", "\n").replace('\\"', '"').replace("\\\\", "\\")
    return data


def _parse_json_safe(data: str) -> dict[str, Any] | None:
    """Parse JSON data, return None on failure."""
    try:
        result = json.loads(data)
        return result if isinstance(result, dict) else None
    except (json.JSONDecodeError, TypeError):
        return None


def _error_message(parsed: dict[str, Any] | None, data: str) -> str:
    """The sentence of an ``error`` frame, whichever field carries it."""
    for key in ("errorText", "message", "error"):
        if parsed and parsed.get(key):
            return str(parsed[key])
    return data


def _build_event(event_type: str, data: str) -> ChatStreamEvent:
    """Build a ChatStreamEvent from an event type and data payload."""
    parsed = _parse_json_safe(data)

    match event_type:
        case "text-delta":
            text = parsed.get("textDelta", data) if parsed else _unquote_text(data)
            return ChatStreamEvent(event_type=event_type, text=text)

        case "tool-output-available":
            output = parsed.get("output") if parsed else None
            # Check for step-result subtype (sent when a step completes
            # with full result data including figure_url, qdf, etc.)
            if isinstance(output, dict) and output.get("type") == "step-result":
                return ChatStreamEvent(
                    event_type="step-result",
                    tool_name=output.get("stepType") or output.get("stepName"),
                    step_result=output.get("result"),
                    raw_data=data,
                )
            return ChatStreamEvent(
                event_type=event_type,
                tool_name=parsed.get("toolName") if parsed else None,
                tool_data=output,
                raw_data=data,
            )

        case "file":
            return ChatStreamEvent(
                event_type=event_type,
                file_url=parsed.get("url") if parsed else None,
                media_type=parsed.get("mediaType") if parsed else None,
                raw_data=data,
            )

        case "error":
            err_msg = _error_message(parsed, data)
            return ChatStreamEvent(event_type=event_type, error=err_msg, raw_data=data)

        case "finish":
            return ChatStreamEvent(
                event_type=event_type,
                usage=parsed.get("usage") if parsed else None,
                raw_data=data,
            )

        case "terminate":
            return ChatStreamEvent(
                event_type=event_type,
                terminate_reason=parsed.get("reason") if parsed else None,
                terminate_message=parsed.get("message") if parsed else None,
                raw_data=data,
            )

        case "reasoning-delta":
            text = (
                parsed.get("textDelta", parsed.get("delta", data))
                if parsed
                else _unquote_text(data)
            )
            return ChatStreamEvent(event_type=event_type, reasoning_text=text)

        case "reasoning-start" | "reasoning-end":
            return ChatStreamEvent(event_type=event_type)

        case "[DONE]":
            return ChatStreamEvent(event_type=event_type)

        case _:
            # Unknown event type — pass through for forward compatibility
            return ChatStreamEvent(event_type=event_type, raw_data=data)


def _build_event_from_json(data: str) -> ChatStreamEvent | None:
    """Build a ChatStreamEvent from a JSON SSE payload.

    Handles the server's native JSON SSE format where each line is:
        data: {"type": "...", ...}

    Maps server event types to ChatStreamEvent types.
    """
    parsed = _parse_json_safe(data)
    if not parsed or "type" not in parsed:
        return None

    event_type = parsed["type"]

    match event_type:
        # Text content
        case "text-delta":
            return ChatStreamEvent(
                event_type="text-delta",
                text=parsed.get("textDelta", parsed.get("delta", "")),
            )

        # Reasoning / thinking
        case "reasoning-delta":
            return ChatStreamEvent(
                event_type="reasoning-delta",
                reasoning_text=parsed.get("textDelta", parsed.get("delta", "")),
            )

        # Tool calls
        case "tool-call-start":
            return ChatStreamEvent(
                event_type="tool-output-available",
                tool_name=parsed.get("toolName", parsed.get("name")),
                raw_data=data,
            )
        case "tool-call-delta":
            return None  # Intermediate tool output, skip
        case "tool-input-available":
            return ChatStreamEvent(
                event_type="tool-input-available",
                tool_name=parsed.get("toolName"),
                tool_data=parsed.get("input"),
                raw_data=data,
            )
        case "tool-output-available":
            output = parsed.get("output") or {}
            # Check for step-result subtype
            if isinstance(output, dict) and output.get("type") == "step-result":
                return ChatStreamEvent(
                    event_type="step-result",
                    tool_name=output.get("stepType") or output.get("stepName"),
                    step_result=output.get("result"),
                    raw_data=data,
                )
            return ChatStreamEvent(
                event_type="tool-output-available",
                tool_name=parsed.get("toolName")
                or (
                    output.get("message", "").split(" - ")[0].replace("Step ", "")
                    if output.get("message")
                    else None
                ),
                tool_data=output,
                raw_data=data,
            )

        # Choices (Querri's suggestion cards)
        case "choices":
            summary = parsed.get("summary", "")
            choices = parsed.get("choices", [])
            labels = [c.get("label", c.get("prompt", "")) for c in choices]
            text = summary
            if labels:
                text += "\n" + "\n".join(f"  • {label}" for label in labels)
            return ChatStreamEvent(event_type="text-delta", text=text + "\n")

        # Status updates (SSE comments become events here)
        case "status-update" | "update":
            msg = parsed.get("message", "")
            return ChatStreamEvent(
                event_type="text-delta",
                text=f"\n[{msg}]\n" if msg else None,
            )

        # Stream lifecycle
        case "start":
            return None
        case "start-step" | "end-step" | "finish-step":
            return None
        case "reasoning-start" | "reasoning-end":
            return ChatStreamEvent(event_type=event_type)
        case "finish" | "done":
            return ChatStreamEvent(
                event_type="finish",
                finish_reason=parsed.get("finishReason"),
                usage=parsed.get("usage"),
                raw_data=data,
            )
        case "error":
            return ChatStreamEvent(
                event_type="error",
                error=_error_message(parsed, data),
                raw_data=data,
            )
        case "terminate":
            return ChatStreamEvent(
                event_type="terminate",
                terminate_reason=parsed.get("reason"),
                terminate_message=parsed.get("message"),
                raw_data=data,
            )

        case _:
            # Unknown — pass through
            return ChatStreamEvent(event_type=event_type, raw_data=data)


# ---------------------------------------------------------------------------
# What both streams share
# ---------------------------------------------------------------------------


class _StreamState:
    """Everything about a stream that does not depend on how lines are read."""

    def __init__(self, response: httpx.Response) -> None:
        """Wrap an httpx streaming response for SSE chunk parsing.

        Extracts ``x-message-id`` from response headers for message correlation.
        """
        self._response = response
        self._text_chunks: list[str] = []
        self._events: list[ChatStreamEvent] = []
        self._reader = TurnReader(step_errors=True)
        self._event_type: str | None = None
        self._v1_error: str | None = None
        self._done = False
        self._cancelled = False
        self._consumed = False
        self._message_id: str | None = response.headers.get("x-message-id")

    @property
    def message_id(self) -> str | None:
        """Server-assigned message ID from the ``x-message-id`` response header."""
        return self._message_id

    @property
    def outcome(self) -> Outcome:
        """How the turn ended. Read it after the stream is consumed.

        ``outcome.status`` is ``done``, ``failed``, ``cut_off``, ``needs_answer``,
        ``needs_approval``, ``working`` or ``partial``.
        """
        return self._reader.outcome()

    @property
    def loaded(self) -> bool:
        """Whether this turn finished loading the sources it was given."""
        return self._reader.loaded

    def _raise_unless_whole(self) -> None:
        """Text that is not the whole answer is never returned as if it were."""
        if self._cancelled:
            return
        outcome = self.outcome
        if outcome.status in (FAILED, CUT_OFF):
            raise StreamError(outcome.message)

    def _signal_cancel(self) -> None:
        """Signal-safe cancel: set the flag and close, but do NOT raise.

        Safe to call from signal handlers (e.g. SIGINT). The iteration loop
        checks ``self._cancelled`` and exits cleanly. Closes synchronously even
        on the async stream, because signal handlers cannot be async.
        """
        self._cancelled = True
        self._response.close()

    def _broken(self, exc: httpx.TransportError) -> StreamError:
        """The typed error for a connection that failed mid-stream."""
        if isinstance(exc, httpx.ReadTimeout):
            error: StreamError = StreamTimeoutError(
                "Stream timed out waiting for data"
            )
        else:
            error = StreamError(f"The connection dropped before the end: {exc}")
        self._reader.lost(str(error))
        return error

    def _read_line(self, line: str) -> ChatStreamEvent | None:
        """Parse one line, feed the turn reader, and return its event if any."""
        if line.startswith(": stream-stale"):
            self._reader.feed({"type": "stream-stale"})
            return None
        parsed = _parse_sse_line(line)
        if parsed is None:
            return None
        prefix, data = parsed
        event = self._event_for(prefix, data)
        if event is not None:
            self._events.append(event)
            if event.event_type == "text-delta" and event.text:
                self._text_chunks.append(event.text)
        return event

    def _event_for(self, prefix: str, data: str) -> ChatStreamEvent | None:
        # Status-update from an SSE comment
        if prefix == "status-update":
            status = _parse_json_safe(data)
            if not status:
                return None
            return ChatStreamEvent(
                event_type="status-update", raw_data=data, text=status.get("message")
            )

        # v2 SSE: "event: <type>" followed by "data: <payload>"
        if prefix == "event":
            self._event_type = data.strip()
            return None
        if prefix == "data" and self._event_type:
            event_type, self._event_type = self._event_type, None
            frame = _parse_json_safe(data) or {}
            if event_type == "finish":
                # This older format never named a reason.
                frame.setdefault("finishReason", "stop")
            event = _build_event(event_type, data)
            if event_type == "error":
                frame.setdefault("errorText", event.error)
            self._reader.feed({**frame, "type": event_type})
            return event

        # JSON SSE: "data: {"type": "...", ...}" (no preceding event: line)
        if prefix == "data" and data.startswith("{"):
            json_frame = _parse_json_safe(data)
            if json_frame is not None:
                self._reader.feed(json_frame)
            return self._named(_build_event_from_json(data), json_frame)

        # "data: [DONE]": end of stream
        if prefix == "data" and data.strip() == "[DONE]":
            self._done = True
            return None

        # v1 prefix format
        if prefix == "0":
            text = _unquote_text(data)
            self._reader.feed({"type": "text-delta", "delta": text})
            return ChatStreamEvent(event_type="text-delta", text=text)
        if prefix == "e":
            self._reader.feed({"type": "error", "errorText": data})
            self._v1_error = data
            return ChatStreamEvent(event_type="error", error=data, raw_data=data)
        if prefix == "d":
            self._reader.feed(
                {"type": "finish", "finishReason": v1_finish_reason(data)}
            )
            self._done = True
            return ChatStreamEvent(event_type="[DONE]")
        return None

    def _named(
        self, event: ChatStreamEvent | None, frame: dict[str, Any] | None
    ) -> ChatStreamEvent | None:
        """A tool result names its call by id only; look the tool's name up."""
        if event is None or event.event_type != "tool-output-available":
            return event
        frame = frame or {}
        call = self._reader.tools.get(str(frame.get("toolCallId") or ""))
        if call and call[0] and not frame.get("toolName"):
            event.tool_name = call[0]
        return event


# ---------------------------------------------------------------------------
# Synchronous stream
# ---------------------------------------------------------------------------


class ChatStream(_StreamState):
    """Synchronous iterator over SSE chat response chunks.

    Text only::

        for chunk in stream:
            print(chunk, end="", flush=True)

    Typed events::

        for event in stream.events():
            if event.event_type == "text-delta":
                print(event.text, end="")
        if not stream.outcome.done:
            print(stream.outcome.status, stream.outcome.message)

    Iterating text (and :meth:`text`) raises ``StreamError`` when the turn failed
    or was cut off, so a partial answer is never taken for a whole one.
    """

    def __iter__(self) -> Iterator[str]:
        """Iterate text chunks.

        Raises:
            StreamError: The turn failed, or ended before its end.
        """
        for event in self.events():
            if event.event_type == "text-delta" and event.text:
                yield event.text
        self._raise_unless_whole()

    def events(self) -> Iterator[ChatStreamEvent]:
        """Iterate typed events.

        Yields ``ChatStreamEvent`` objects for each SSE event. Handles:
        - v1 prefix format (``0:``, ``e:``, ``d:``)
        - v2 SSE format (``event: text-delta`` / ``data: {...}``)
        - JSON SSE format (``data: {"type": "...", ...}``)

        A failed turn yields an ``error`` event and ends; read
        :attr:`outcome` for how it ended.
        """
        try:
            for line in self._response.iter_lines():
                if self._cancelled:
                    break
                event = self._read_line(line)
                if event is not None:
                    yield event
                if self._v1_error is not None:
                    raise StreamError(f"Stream error: {self._v1_error}")
                if self._done:
                    break
        except httpx.TransportError as exc:
            raise self._broken(exc) from exc
        finally:
            self._consumed = True
            self._response.close()

    def text(self) -> str:
        """Consume the entire stream and return the full text.

        Raises:
            StreamError: The turn failed, or ended before its end.
        """
        if not self._consumed:
            for _ in self.events():
                pass
        self._raise_unless_whole()
        return "".join(self._text_chunks)

    def cancel(self) -> None:
        """Cancel the stream (user-callable path).

        Raises ``StreamCancelledError`` so callers outside signal handlers
        get an explicit exception.
        """
        self._signal_cancel()
        raise StreamCancelledError("Stream cancelled by client")


# ---------------------------------------------------------------------------
# Asynchronous stream
# ---------------------------------------------------------------------------


class AsyncChatStream(_StreamState):
    """Asynchronous iterator over SSE chat response chunks.

    Text only::

        async for chunk in stream:
            print(chunk, end="", flush=True)

    Typed events::

        async for event in stream.events():
            if event.event_type == "text-delta":
                print(event.text, end="")
        if not stream.outcome.done:
            print(stream.outcome.status, stream.outcome.message)

    Iterating text (and :meth:`text`) raises ``StreamError`` when the turn failed
    or was cut off, so a partial answer is never taken for a whole one.
    """

    async def __aiter__(self) -> AsyncIterator[str]:
        """Iterate text chunks.

        Raises:
            StreamError: The turn failed, or ended before its end.
        """
        async for event in self.events():
            if event.event_type == "text-delta" and event.text:
                yield event.text
        self._raise_unless_whole()

    async def events(self) -> AsyncIterator[ChatStreamEvent]:
        """Iterate typed events. See :meth:`ChatStream.events`.

        Yields ``ChatStreamEvent`` objects for each SSE event.
        """
        try:
            async for line in self._response.aiter_lines():
                if self._cancelled:
                    break
                event = self._read_line(line)
                if event is not None:
                    yield event
                if self._v1_error is not None:
                    raise StreamError(f"Stream error: {self._v1_error}")
                if self._done:
                    break
        except httpx.TransportError as exc:
            raise self._broken(exc) from exc
        finally:
            self._consumed = True
            await self._response.aclose()

    async def text(self) -> str:
        """Consume the entire stream and return the full text.

        Raises:
            StreamError: The turn failed, or ended before its end.
        """
        if not self._consumed:
            async for _ in self.events():
                pass
        self._raise_unless_whole()
        return "".join(self._text_chunks)

    async def cancel(self) -> None:
        """Cancel the stream and close the response.

        Always raises ``StreamCancelledError``.
        """
        self._cancelled = True
        await self._response.aclose()
        raise StreamCancelledError("Stream cancelled by client")
