"""Loopback-only (127.0.0.1) streaming HTTP/SSE chat-completions client."""

from __future__ import annotations

import http.client
import re
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from shadow_replay.canonical import canonical_bytes, parse_strict_json

_SAFE_PATH_RE = re.compile(r"\A(?:/[A-Za-z0-9._-]+)*\Z")


class LoopbackViolationError(ValueError):
    """Raised before or during HTTP exchange when an endpoint violates 127.0.0.1 rules."""


class ServerFaultError(RuntimeError):
    """Raised on connection refusal, timeout, HTTP 5xx, or malformed/truncated SSE stream."""


@dataclass(frozen=True)
class ParsedToolCall:
    """Reassembled tool call from streamed SSE deltas."""

    call_id: str
    name: str
    raw_arguments: str
    parsed_arguments: dict[str, Any] | None
    parse_error: str | None


@dataclass(frozen=True)
class StreamedChatResult:
    """Exact HTTP-decoded wire bytes, nanosecond timestamps, and reassembled turn output."""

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
    """Verify base_url is strictly http://127.0.0.1:<port>[/clean-prefix] and return parts."""
    if not isinstance(base_url, str) or "@" in base_url or "\\" in base_url:
        raise LoopbackViolationError("Credentials or backslashes in loopback URL are forbidden")
    if any(ch in base_url for ch in ("?", "#", ";")):
        raise LoopbackViolationError("Query, params, and fragments are forbidden in loopback URL")
    if not base_url.startswith("http://127.0.0.1:"):
        raise LoopbackViolationError("Loopback URL must start with lowercase http://127.0.0.1:")
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in base_url):
        raise LoopbackViolationError("Whitespace or control characters in loopback URL")

    parsed = urlparse(base_url)
    if parsed.scheme != "http":
        raise LoopbackViolationError(
            f"Only http://127.0.0.1:<port> is permitted; got scheme {parsed.scheme!r}"
        )
    if parsed.username is not None or parsed.password is not None:
        raise LoopbackViolationError("Credentials in loopback URL are forbidden")
    if parsed.hostname != "127.0.0.1":
        raise LoopbackViolationError(
            f"Only 127.0.0.1 loopback is permitted; got host {parsed.hostname!r}"
        )
    if parsed.query or parsed.fragment or parsed.params:
        raise LoopbackViolationError("Query, params, and fragments are forbidden in loopback URL")
    try:
        port = parsed.port
    except ValueError as exc:
        raise LoopbackViolationError("Invalid port in loopback URL") from exc
    if port is None or not (1 <= port <= 65535):
        raise LoopbackViolationError("Explicit port 1..65535 is required for loopback URL")
    # Reject '+80' style netloc port spellings that int() accepts
    host_port = parsed.netloc
    expected_netloc_prefix = f"127.0.0.1:{port}"
    if host_port != expected_netloc_prefix:
        raise LoopbackViolationError(f"Non-canonical loopback authority: {host_port!r}")

    base_path = parsed.path.rstrip("/")
    if (
        "//" in parsed.path
        or any(seg in (".", "..") for seg in parsed.path.split("/"))
        or (base_path and not _SAFE_PATH_RE.fullmatch(base_path))
    ):
        raise LoopbackViolationError(f"Disallowed characters in loopback path: {parsed.path!r}")
    return ("127.0.0.1", port, base_path)


class LoopbackChatClient:
    """Deterministic stdlib HTTP/SSE client restricted strictly to 127.0.0.1."""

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
        seed: int = 0,
    ) -> StreamedChatResult:
        payload: dict[str, Any] = {
            "max_tokens": max_tokens,
            "messages": messages,
            "model": model_id,
            "seed": seed,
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
        first_token_int: int | None = None
        first_data_int: int | None = None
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
                    "Connection": "close",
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
            line_buffer = bytearray()

            def _process_sse_line(raw_line: bytes, arrival_ns: int) -> None:
                nonlocal first_token_int, first_data_int, finish_reason
                nonlocal prompt_tokens, completion_tokens, saw_done
                try:
                    decoded = raw_line.decode("utf-8", errors="strict")
                except UnicodeDecodeError as exc:
                    raise ServerFaultError(f"Invalid UTF-8 in SSE line: {exc}") from exc

                stripped = decoded.strip()
                if not stripped or stripped.startswith(":"):
                    return
                if not stripped.startswith("data:"):
                    return

                data_str = stripped[5:].strip()
                chunk_offsets.append(str(max(0, arrival_ns - started_int)))
                if saw_done:
                    return
                if data_str == "[DONE]":
                    saw_done = True
                    return

                if first_data_int is None:
                    first_data_int = arrival_ns

                try:
                    event_obj = parse_strict_json(data_str)
                except Exception as exc:
                    raise ServerFaultError(f"Malformed SSE JSON chunk: {exc}") from exc

                if not isinstance(event_obj, dict):
                    raise ServerFaultError("SSE chunk root is not an object")

                usage = event_obj.get("usage")
                if isinstance(usage, dict):
                    p_tok = usage.get("prompt_tokens")
                    c_tok = usage.get("completion_tokens")
                    if isinstance(p_tok, int) and not isinstance(p_tok, bool):
                        prompt_tokens = p_tok
                    if isinstance(c_tok, int) and not isinstance(c_tok, bool):
                        completion_tokens = c_tok

                choices = event_obj.get("choices")
                if choices is None:
                    return
                if not isinstance(choices, list):
                    raise ServerFaultError("SSE choices field must be a list")
                if not choices:
                    return
                choice0 = choices[0]
                if not isinstance(choice0, dict):
                    raise ServerFaultError("SSE choices[0] must be an object")

                if isinstance(choice0.get("finish_reason"), str):
                    finish_reason = str(choice0["finish_reason"])
                delta = choice0.get("delta")
                if delta is None:
                    return
                if not isinstance(delta, dict):
                    raise ServerFaultError("SSE delta must be an object")

                content_piece = delta.get("content")
                if isinstance(content_piece, str) and content_piece:
                    if first_token_int is None:
                        first_token_int = arrival_ns
                    text_parts.append(content_piece)

                tcs = delta.get("tool_calls")
                if tcs is not None:
                    if not isinstance(tcs, list):
                        raise ServerFaultError("SSE delta.tool_calls must be a list")
                    for tc in tcs:
                        if not isinstance(tc, dict):
                            raise ServerFaultError("SSE tool_call entry must be an object")
                        raw_idx = tc.get("index", 0)
                        if isinstance(raw_idx, bool) or not isinstance(raw_idx, int) or raw_idx < 0:
                            raise ServerFaultError(f"Invalid SSE tool_call index: {raw_idx!r}")
                        if first_token_int is None:
                            first_token_int = arrival_ns
                        slot = tc_accum.setdefault(
                            raw_idx, {"id": f"call_{raw_idx}", "name": "", "arguments": ""}
                        )
                        if isinstance(tc.get("id"), str) and tc["id"]:
                            slot["id"] = tc["id"]
                        fn = tc.get("function")
                        if fn is not None:
                            if not isinstance(fn, dict):
                                raise ServerFaultError("SSE tool_call.function must be an object")
                            if isinstance(fn.get("name"), str):
                                slot["name"] += fn["name"]
                            if isinstance(fn.get("arguments"), str):
                                slot["arguments"] += fn["arguments"]

            # Read decoded HTTP body via read1() through EOF (handles Transfer-Encoding: chunked
            # and preserves every byte after data: [DONE]).
            while True:
                chunk = resp.read1(4096) if hasattr(resp, "read1") else resp.read(4096)
                if not chunk:
                    break
                arrival_ns = _now_ns()
                raw_chunks.append(chunk)
                line_buffer.extend(chunk)
                while True:
                    nl_pos = line_buffer.find(b"\n")
                    if nl_pos < 0:
                        break
                    raw_line = bytes(line_buffer[:nl_pos]).rstrip(b"\r")
                    del line_buffer[: nl_pos + 1]
                    _process_sse_line(raw_line, arrival_ns)

            if line_buffer:
                _process_sse_line(bytes(line_buffer).rstrip(b"\r"), _now_ns())
                line_buffer.clear()

            completed_int = _now_ns()
            response_bytes = b"".join(raw_chunks)
            if not saw_done:
                raise ServerFaultError("Truncated SSE stream: missing data: [DONE]")

            effective_first_ns = first_token_int if first_token_int is not None else first_data_int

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
                first_chunk_ns=(
                    str(effective_first_ns) if effective_first_ns is not None else None
                ),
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
