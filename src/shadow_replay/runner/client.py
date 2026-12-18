"""Loopback-only (127.0.0.1) streaming OpenAI chat-completions SSE client."""

from __future__ import annotations

import http.client
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from shadow_replay.canonical import canonical_bytes, parse_strict_json


class LoopbackViolationError(ValueError):
    """Raised before socket creation when an endpoint is not http://127.0.0.1:<port>."""


class ServerFaultError(RuntimeError):
    """Raised on connection refusal, timeout, HTTP 5xx, or truncated SSE stream."""


@dataclass(frozen=True)
class ParsedToolCall:
    """Reassembled OpenAI tool call from streamed deltas."""

    call_id: str
    name: str
    raw_arguments: str
    parsed_arguments: dict[str, Any] | None
    parse_error: str | None


@dataclass(frozen=True)
class StreamedChatResult:
    """Exact wire bytes, nanosecond timestamps, and reassembled turn output."""

    request_bytes: bytes
    response_bytes: bytes
    http_status: int
    started_ns: str
    first_chunk_ns: str | None
    completed_ns: str
    chunk_offsets_ns: tuple[str, ...]
    assistant_text: str
    tool_calls: tuple[ParsedToolCall, ...]
    finish_reason: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    protocol_error: str | None


def validate_loopback_endpoint(base_url: str) -> tuple[str, int, str]:
    """Verify base_url is strictly http://127.0.0.1:<port>[/prefix] and return parts."""
    parsed = urlparse(base_url)
    if parsed.scheme != "http":
        raise LoopbackViolationError(
            f"Only http://127.0.0.1:<port> is permitted; got scheme {parsed.scheme!r}"
        )
    if parsed.hostname != "127.0.0.1":
        raise LoopbackViolationError(
            f"Only 127.0.0.1 loopback is permitted; got host {parsed.hostname!r}"
        )
    if parsed.username is not None or parsed.password is not None:
        raise LoopbackViolationError("Credentials in loopback URL are forbidden")
    try:
        port = parsed.port
    except ValueError as exc:
        raise LoopbackViolationError("Invalid port in loopback URL") from exc
    if port is None or not (1 <= port <= 65535):
        raise LoopbackViolationError("Explicit port 1..65535 is required for loopback URL")
    base_path = parsed.path.rstrip("/")
    return ("127.0.0.1", port, base_path)


class LoopbackChatClient:
    """Deterministic stdlib HTTP/SSE client restricted to 127.0.0.1."""

    def __init__(self, base_url: str, *, timeout_seconds: float = 120.0) -> None:
        host, port, base_path = validate_loopback_endpoint(base_url)
        self._host = host
        self._port = port
        self._base_path = base_path
        self._timeout = timeout_seconds

    @property
    def endpoint_summary(self) -> str:
        return f"http://{self._host}:{self._port}{self._base_path}"

    def stream_chat_completion(
        self,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        max_tokens: int = 1024,
        disable_thinking: bool = False,
    ) -> StreamedChatResult:
        payload: dict[str, Any] = {
            "max_tokens": max_tokens,
            "messages": messages,
            "model": model_id,
            "stream": True,
            "stream_options": {"include_usage": True},
            "temperature": 0,
            "tools": tools,
        }
        if disable_thinking:
            payload["chat_template_kwargs"] = {"enable_thinking": False}

        request_bytes = canonical_bytes(payload)
        path = f"{self._base_path}/v1/chat/completions"

        base_wall_ns = time.time_ns()
        base_mono_ns = time.monotonic_ns()
        started_int = base_wall_ns
        first_chunk_int: int | None = None
        chunk_offsets: list[str] = []
        raw_chunks: list[bytes] = []

        def _now_ns() -> int:
            return base_wall_ns + max(0, time.monotonic_ns() - base_mono_ns)

        conn = http.client.HTTPConnection(self._host, self._port, timeout=self._timeout)
        try:
            conn.request(
                "POST",
                path,
                body=request_bytes,
                headers={
                    "Accept": "text/event-stream",
                    "Content-Type": "application/json",
                },
            )
            resp = conn.getresponse()
            status = resp.status
            if 300 <= status < 400:
                _ = resp.read()
                raise LoopbackViolationError(
                    f"Refusing HTTP {status} redirect from loopback server"
                )
            if status >= 500:
                err_body = resp.read()
                raise ServerFaultError(
                    f"Server HTTP {status}: {err_body[:200].decode(errors='replace')}"
                )
            if status >= 400:
                err_body = resp.read()
                completed_int = _now_ns()
                return StreamedChatResult(
                    request_bytes=request_bytes,
                    response_bytes=err_body,
                    http_status=status,
                    started_ns=str(started_int),
                    first_chunk_ns=None,
                    completed_ns=str(completed_int),
                    chunk_offsets_ns=(),
                    assistant_text="",
                    tool_calls=(),
                    finish_reason=None,
                    prompt_tokens=None,
                    completion_tokens=None,
                    protocol_error=f"http_{status}",
                )

            text_parts: list[str] = []
            tc_accum: dict[int, dict[str, str]] = {}
            finish_reason: str | None = None
            prompt_tokens: int | None = None
            completion_tokens: int | None = None
            saw_done = False
            protocol_error: str | None = None

            while True:
                line = resp.fp.readline()
                if not line:
                    break
                now_int = _now_ns()
                if first_chunk_int is None:
                    first_chunk_int = now_int
                raw_chunks.append(line)

                try:
                    stripped = line.decode("utf-8", errors="strict").strip()
                except UnicodeDecodeError as exc:
                    raise ServerFaultError(f"Invalid UTF-8 in SSE chunk: {exc}") from exc
                if not stripped or stripped.startswith(":"):
                    continue
                if not stripped.startswith("data:"):
                    continue

                data_str = stripped[5:].strip()
                chunk_offsets.append(str(max(0, now_int - started_int)))
                if data_str == "[DONE]":
                    saw_done = True
                    break

                try:
                    event_obj = parse_strict_json(data_str)
                except Exception as exc:
                    raise ServerFaultError(f"Malformed SSE JSON chunk: {exc}") from exc

                if not isinstance(event_obj, dict):
                    raise ServerFaultError("SSE chunk root is not an object")

                usage = event_obj.get("usage")
                if isinstance(usage, dict):
                    if isinstance(usage.get("prompt_tokens"), int):
                        prompt_tokens = int(usage["prompt_tokens"])
                    if isinstance(usage.get("completion_tokens"), int):
                        completion_tokens = int(usage["completion_tokens"])

                choices = event_obj.get("choices")
                if not isinstance(choices, list) or not choices:
                    continue
                choice0 = choices[0]
                if isinstance(choice0.get("finish_reason"), str):
                    finish_reason = str(choice0["finish_reason"])
                delta = choice0.get("delta")
                if not isinstance(delta, dict):
                    continue
                if isinstance(delta.get("content"), str):
                    text_parts.append(delta["content"])
                tcs = delta.get("tool_calls")
                if isinstance(tcs, list):
                    for tc in tcs:
                        if not isinstance(tc, dict):
                            continue
                        idx = int(tc.get("index", 0))
                        slot = tc_accum.setdefault(
                            idx, {"id": f"call_{idx}", "name": "", "arguments": ""}
                        )
                        if isinstance(tc.get("id"), str) and tc["id"]:
                            slot["id"] = tc["id"]
                        fn = tc.get("function")
                        if isinstance(fn, dict):
                            if isinstance(fn.get("name"), str):
                                slot["name"] += fn["name"]
                            if isinstance(fn.get("arguments"), str):
                                slot["arguments"] += fn["arguments"]

            completed_int = _now_ns()
            response_bytes = b"".join(raw_chunks)
            if not saw_done:
                raise ServerFaultError("Truncated SSE stream: missing data: [DONE]")

            parsed_calls: list[ParsedToolCall] = []
            for idx in sorted(tc_accum):
                slot = tc_accum[idx]
                raw_args = slot["arguments"]
                parsed_args: dict[str, Any] | None = None
                parse_err: str | None = None
                try:
                    val = parse_strict_json(raw_args) if raw_args else {}
                    if isinstance(val, dict):
                        parsed_args = val
                    else:
                        parse_err = "tool_arguments_not_object"
                except Exception:
                    parse_err = "malformed_tool_arguments_json"
                if parse_err is not None and protocol_error is None:
                    protocol_error = parse_err
                parsed_calls.append(
                    ParsedToolCall(
                        call_id=slot["id"],
                        name=slot["name"],
                        raw_arguments=raw_args,
                        parsed_arguments=parsed_args,
                        parse_error=parse_err,
                    )
                )

            return StreamedChatResult(
                request_bytes=request_bytes,
                response_bytes=response_bytes,
                http_status=status,
                started_ns=str(started_int),
                first_chunk_ns=(str(first_chunk_int) if first_chunk_int is not None else None),
                completed_ns=str(completed_int),
                chunk_offsets_ns=tuple(chunk_offsets),
                assistant_text="".join(text_parts),
                tool_calls=tuple(parsed_calls),
                finish_reason=finish_reason,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                protocol_error=protocol_error,
            )
        except (LoopbackViolationError, ServerFaultError):
            raise
        except (OSError, http.client.HTTPException) as exc:
            raise ServerFaultError(f"Transport error talking to loopback server: {exc}") from exc
        finally:
            conn.close()
