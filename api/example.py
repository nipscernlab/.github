#!/usr/bin/env python3
"""A minimal program that follows the nipscernlab API standard, version 1.2.0.

It is the invented program `example` that the standard uses in its examples. It exists
for two reasons. The conformance cases in `cases.json` are run against it, so the cases,
the runner and the standard are checked against each other. And a reader can see every
rule of the standard at work in one file.

It offers the `stdio` transport and the three commands of section 17:

    python example.py serve --stdio
    python example.py call items.get '{"name": "alpha"}'
    python example.py manifest

It offers idempotency keys and events and does not offer cancellation, `pipe` or `http`. Two things
a real program keeps are left out to stay small: the versioned manifest file and the
`docs/` files of section 18.

Environment:

    EXAMPLE_DATA_DIR      where the items and the idempotency keys are kept
    EXAMPLE_IDEMPOTENCY   `off` turns the idempotency capability off, so that the cases
                          for a program without it can be run too
    EXAMPLE_EVENTS        `off` turns the events of section 21 off, for the same reason
    EXAMPLE_LOG_FORMAT    `text`, the default, or `json`

The store assumes one process at a time. Needs Python 3.11 or later and nothing else.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import platform
import queue
import re
import secrets
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

PROGRAM = "example"
PROGRAM_VERSION = "1.2.0"
PROTOCOL = "nips-cern/1"
SCHEMA_VERSION = "1.1.0"
ERROR_DOCS = "docs/ERRORS.md"

LIMITS = {
    "max_request_bytes": 1048576,
    "max_nesting_depth": 64,
    "max_id_string_bytes": 256,
    "default_max_output_bytes": 1048576,
    "default_timeout_ms": 5000,
    "max_abandoned_workers": 8,
}
MAX_SAFE_INTEGER = 9007199254740991
MAX_DETAILS = 16
MAX_RECEIVED_BYTES = 256
MAX_NAME_BYTES = 128
MAX_TEXT_CHARS = 1024
MAX_DIAGNOSTICS = 100
NEGATIVE_OUTCOME_EXIT_CODE = 3
RETENTION_S = 86400
IDEMPOTENCY = os.environ.get("EXAMPLE_IDEMPOTENCY", "on") != "off"
EVENTS_OFFERED = os.environ.get("EXAMPLE_EVENTS", "on") != "off"
if EVENTS_OFFERED:
    LIMITS["max_queued_events"] = 256
LOG_FORMAT = os.environ.get("EXAMPLE_LOG_FORMAT", "text")
BOM = b"\xef\xbb\xbf"

# Section 7.1: one JSON-RPC code and one exit code per status.
STATUSES = [
    ("INVALID_ARGUMENT", -32602, 10),
    ("NOT_FOUND", -32001, 11),
    ("ALREADY_EXISTS", -32002, 12),
    ("FAILED_PRECONDITION", -32003, 13),
    ("UNAUTHENTICATED", -32004, 14),
    ("PERMISSION_DENIED", -32005, 15),
    ("RESOURCE_EXHAUSTED", -32006, 16),
    ("DEADLINE_EXCEEDED", -32007, 17),
    ("UNAVAILABLE", -32008, 18),
    ("UNIMPLEMENTED", -32009, 19),
    ("INTERNAL", -32603, 20),
    ("UNKNOWN", -32010, 21),
    ("CANCELLED", -32011, 22),
    ("ABORTED", -32012, 23),
    ("OUT_OF_RANGE", -32013, 24),
    ("DATA_LOSS", -32014, 25),
]
STATUS_CODE = {status: code for status, code, _ in STATUSES}
EXIT_CODE = {status: exit_code for status, _, exit_code in STATUSES}

# Section 7.1: the reasons that use one of the codes JSON-RPC itself defines.
ENVELOPE_REASONS = (
    "NOT_AN_OBJECT",
    "DUPLICATE_MEMBER",
    "NOTIFICATION_NOT_ACCEPTED",
    "INVALID_ID",
    "ID_IN_FLIGHT",
    "INVALID_JSONRPC_VERSION",
    "MISSING_METHOD",
    "INVALID_METHOD_TYPE",
    "PARAMS_NOT_OBJECT",
    "UNKNOWN_MEMBER",
)
REASON_CODE = {"PARSE_ERROR": -32700, "INVALID_UTF8": -32700, "METHOD_NOT_FOUND": -32601}
REASON_CODE.update(dict.fromkeys(ENVELOPE_REASONS, -32600))

# Section 7.2: the error catalogue of this program, every reason with its status.
REASONS = {
    "PARSE_ERROR": "INVALID_ARGUMENT",
    "INVALID_UTF8": "INVALID_ARGUMENT",
    "NOT_AN_OBJECT": "INVALID_ARGUMENT",
    "DUPLICATE_MEMBER": "INVALID_ARGUMENT",
    "NOTIFICATION_NOT_ACCEPTED": "INVALID_ARGUMENT",
    "INVALID_ID": "INVALID_ARGUMENT",
    "INVALID_JSONRPC_VERSION": "INVALID_ARGUMENT",
    "MISSING_METHOD": "INVALID_ARGUMENT",
    "INVALID_METHOD_TYPE": "INVALID_ARGUMENT",
    "PARAMS_NOT_OBJECT": "INVALID_ARGUMENT",
    "UNKNOWN_MEMBER": "INVALID_ARGUMENT",
    "MISSING_FIELD": "INVALID_ARGUMENT",
    "UNKNOWN_FIELD": "INVALID_ARGUMENT",
    "INVALID_TYPE": "INVALID_ARGUMENT",
    "INVALID_VALUE": "INVALID_ARGUMENT",
    "IDEMPOTENCY_KEY_REUSED": "INVALID_ARGUMENT",
    "METHOD_NOT_FOUND": "NOT_FOUND",
    "API_NOT_FOUND": "NOT_FOUND",
    "EVENT_TYPE_NOT_FOUND": "NOT_FOUND",
    "ITEM_NOT_FOUND": "NOT_FOUND",
    "PATH_NOT_FOUND": "NOT_FOUND",
    "ITEM_ALREADY_EXISTS": "ALREADY_EXISTS",
    "PATH_NOT_USABLE": "FAILED_PRECONDITION",
    "BATCH_NOT_SUPPORTED": "UNIMPLEMENTED",
    "IDEMPOTENCY_NOT_SUPPORTED": "UNIMPLEMENTED",
    "EVENTS_NOT_ON_TRANSPORT": "UNIMPLEMENTED",
    "REQUEST_TOO_LARGE": "RESOURCE_EXHAUSTED",
    "NESTING_TOO_DEEP": "RESOURCE_EXHAUSTED",
    "RESPONSE_TOO_LARGE": "RESOURCE_EXHAUSTED",
    "TIMEOUT": "DEADLINE_EXCEEDED",
    "TOO_MANY_ABANDONED_WORKERS": "UNAVAILABLE",
    "PANIC": "INTERNAL",
    "IDEMPOTENCY_OUTCOME_UNKNOWN": "UNKNOWN",
    "IDEMPOTENCY_KEY_IN_FLIGHT": "ABORTED",
}
WARNINGS = {
    "TRACEPARENT_IGNORED": "`_meta.traceparent` was not a version 00 trace context, "
    "so the call started a new trace.",
    "TRACESTATE_IGNORED": "`_meta.tracestate` was not a string of at most 512 bytes "
    "beside a valid `traceparent`, so it was not kept.",
    "DIAGNOSTICS_OMITTED": "Some diagnostics were left out of the result.",
}

ABSENT: Any = object()
TRACEPARENT = re.compile(r"00-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})")
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
OS_NAME = {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")
ARCH_NAME = "aarch64" if platform.machine().lower() in ("arm64", "aarch64") else "x86_64"


# --------------------------------------------------------------------------------------
# Errors and details, section 7
# --------------------------------------------------------------------------------------


class ApiError(Exception):
    """An error response: a reason of the catalogue, a message and one detail or more."""

    def __init__(self, reason: str, message: str, details: list[dict[str, Any]]) -> None:
        super().__init__(message)
        self.reason = reason
        self.status = REASONS[reason]
        self.code = REASON_CODE.get(reason, STATUS_CODE[self.status])
        self.message = cut(message)
        details = sorted(details, key=lambda one: one["field"] or "")
        if len(details) > MAX_DETAILS:
            omitted = len(details) - (MAX_DETAILS - 1)
            last = detail(None, details[0]["location"], "at most 15 problems in one error")
            last["hint"] = f"Correct these first: {omitted} more problems were left out."
            last["omitted"] = omitted
            details = details[: MAX_DETAILS - 1] + [last]
        for one in details:
            one["docs"] = f"{ERROR_DOCS}#{self.status.lower()}"
        self.details = details

    def stored(self) -> dict[str, Any]:
        return {"reason": self.reason, "message": self.message, "details": self.details}


def cut(text: str) -> str:
    """Section 7.4: a text is cut at a fixed size with a suffix."""
    return text if len(text) <= MAX_TEXT_CHARS else text[:MAX_TEXT_CHARS] + "...(cut)"


def json_text(value: Any) -> str:
    """Deterministic JSON on one line. Refuses what JSON cannot say, such as infinity."""
    return json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",", ":"))


def type_name(value: Any) -> str:
    if value is ABSENT:
        return "absent"
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    return "array" if isinstance(value, list) else "object"


def detail(
    field: str | None,
    location: str,
    expected: str,
    received: Any = ABSENT,
    hint: str = "",
    received_type: str | None = None,
    **more: Any,
) -> dict[str, Any]:
    """One detail object of section 7.3, its seven members in order and then `more`."""
    shown = None
    if received is not ABSENT and received_type is None:
        try:
            if len(json_text(received)) <= MAX_RECEIVED_BYTES:
                shown = received
        except ValueError:
            shown = None
    one = {
        "field": field,
        "location": location,
        "expected": cut(expected),
        "received": shown,
        "received_type": received_type or type_name(received),
        "hint": cut(hint),
        "docs": "",
    }
    one.update(more)
    return one


def pointer(*names: str) -> str:
    """A JSON Pointer, RFC 6901, from member names."""
    return "".join("/" + name.replace("~", "~0").replace("/", "~1") for name in names)


# --------------------------------------------------------------------------------------
# Reading the message, steps 2 to 7 of section 5.2
# --------------------------------------------------------------------------------------


class Huge(float):
    """A JSON number too large to hold. It behaves as a number that fits no range."""

    def __new__(cls, text: str) -> Huge:
        return super().__new__(cls, "-inf" if text.startswith("-") else "inf")


def read_int(text: str) -> int | Huge:
    return int(text) if len(text) <= 64 else Huge(text)


def read_float(text: str) -> float:
    value = float(text)
    return Huge(text) if value in (float("inf"), float("-inf")) else value


def refuse_constant(text: str) -> None:
    raise ValueError(f"{text} is not JSON")


def depth_of(text: str) -> int:
    """Section 5.2, step 4: the depth counted on the text, outside strings."""
    depth = deepest = 0
    in_string = escaped = False
    for char in text:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char in "[{":
            depth += 1
            deepest = max(deepest, depth)
        elif char in "]}":
            depth = max(0, depth - 1)
    return deepest


def read_message(raw: bytes, overflow: bool) -> dict[str, Any]:
    """The message as an object, or the error of the first step that fails."""
    limit = LIMITS["max_request_bytes"]
    if overflow or len(raw) > limit:
        raise ApiError(
            "REQUEST_TOO_LARGE",
            f"The request is larger than {limit} bytes, the limit `max_request_bytes`.",
            [
                detail(
                    None,
                    "message",
                    f"at most {limit} bytes",
                    received_type="bytes",
                    hint="Send less in one request: page the data or pass it by reference.",
                    limit=limit,
                )
            ],
        )
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ApiError(
            "INVALID_UTF8",
            f"The request is not UTF-8: the byte at offset {error.start} cannot be decoded.",
            [
                detail(
                    None,
                    "message",
                    "UTF-8 encoded JSON text",
                    received_type="bytes",
                    hint="Encode the request as UTF-8.",
                )
            ],
        ) from None
    deepest = LIMITS["max_nesting_depth"]
    if depth_of(text) > deepest:
        raise ApiError(
            "NESTING_TOO_DEEP",
            f"The request nests arrays and objects deeper than {deepest} levels, "
            "the limit `max_nesting_depth`.",
            [
                detail(
                    None,
                    "message",
                    f"at most {deepest} levels of nesting",
                    received_type="bytes",
                    hint="Flatten the parameters.",
                    limit=deepest,
                )
            ],
        )
    repeated: list[str] = []

    def members(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        found: dict[str, Any] = {}
        for name, value in pairs:
            if name in found and name not in repeated:
                repeated.append(name)
            found[name] = value
        return found

    decoder = json.JSONDecoder(
        object_pairs_hook=members,
        parse_constant=refuse_constant,
        parse_int=read_int,
        parse_float=read_float,
    )
    try:
        message = decoder.decode(text)
    except (ValueError, RecursionError):
        raise ApiError(
            "PARSE_ERROR",
            "The request is not one JSON value. A request is one JSON object on one line.",
            [
                detail(
                    None,
                    "message",
                    "one JSON object",
                    received_type="bytes",
                    hint='Send one object, as in {"jsonrpc":"2.0","id":1,'
                    f'"method":"{PROGRAM}.list_apis"}}.',
                )
            ],
        ) from None
    if isinstance(message, list):
        raise ApiError(
            "BATCH_NOT_SUPPORTED",
            "The request is an array. Batches are not accepted: send one request per line.",
            [
                detail(
                    None,
                    "message",
                    "one JSON object",
                    received_type="array",
                    hint="Send each request of the array as its own line.",
                )
            ],
        )
    if not isinstance(message, dict):
        raise ApiError(
            "NOT_AN_OBJECT",
            f"The request is a JSON {type_name(message)}. A request is a JSON object.",
            [
                detail(
                    None,
                    "message",
                    "one JSON object",
                    message,
                    'Send an object with "jsonrpc", "id" and "method".',
                )
            ],
        )
    if repeated:
        raise ApiError(
            "DUPLICATE_MEMBER",
            "A member name is repeated in an object of the request: "
            + ", ".join(f"`{cut_name(name)}`" for name in repeated[:3])
            + ".",
            [
                detail(
                    None,
                    "message",
                    "each member name once in an object",
                    name,
                    "Send each member once.",
                )
                for name in repeated
            ],
        )
    return message


def size_of(text: str) -> int:
    """The size of a text in UTF-8 bytes. An unpaired surrogate counts and does not fail."""
    return len(text.encode("utf-8", "surrogatepass"))


def cut_name(name: str) -> str:
    """Section 8: a name is cut at 128 bytes, on a character boundary."""
    data = name.encode("utf-8", "surrogatepass")
    if len(data) <= MAX_NAME_BYTES:
        return name
    return data[:MAX_NAME_BYTES].decode("utf-8", "ignore")


# --------------------------------------------------------------------------------------
# One call: what `meta` and the call record say about it
# --------------------------------------------------------------------------------------


def random_hex(size: int) -> str:
    while True:
        value = secrets.token_hex(size)
        if value.strip("0"):
            return value


class Call:
    def __init__(self, session: Session | None = None) -> None:
        self.session = session
        self.answered = False
        self.started = datetime.now(UTC)
        self.clock = time.monotonic_ns()
        self.request_id: str | int | None = None
        self.method: str | None = None
        self.api: dict[str, Any] | None = None
        self.trace_id = random_hex(16)
        self.span_id = random_hex(8)
        self.parent_span_id: str | None = None
        self.client: dict[str, str] | None = None
        self.replayed = False
        self.warnings: list[dict[str, str]] = []

    def emit(self, kind: str, **data: Any) -> None:
        """Section 21: tell the caller of this call, when it subscribed to `kind`."""
        if self.session:
            self.session.emit(self, kind, {"request_id": self.request_id, **data})

    def warn(self, reason: str) -> None:
        self.warnings.append({"reason": reason, "message": WARNINGS[reason]})

    def meta(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "method": self.method,
            "api_version": self.api["version"] if self.api else None,
            "program": PROGRAM,
            "program_version": PROGRAM_VERSION,
            "protocol": PROTOCOL,
            "started_at": timestamp(self.started),
            "duration_us": (time.monotonic_ns() - self.clock) // 1000,
            "os": OS_NAME,
            "arch": ARCH_NAME,
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "replayed": self.replayed,
        }


def timestamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


# --------------------------------------------------------------------------------------
# Sessions and events, section 21
# --------------------------------------------------------------------------------------


class Session:
    """One `stdio` session: its subscription and the one writer of its output.

    Responses and events leave through one queue, so they keep their order. Only events
    are bounded, and only they can be dropped.
    """

    def __init__(self, writer: Any) -> None:
        self.writer = writer
        self.types: set[str] = set()
        self.source = f"/{PROGRAM}/{random_hex(8)}"
        self.last = 0
        self.waiting = 0
        self.lock = threading.Lock()
        self.lines: queue.SimpleQueue[tuple[bytes, bool] | None] = queue.SimpleQueue()
        self.thread = threading.Thread(target=self.write)
        self.thread.start()

    def emit(self, call: Call, kind: str, data: dict[str, Any]) -> None:
        with self.lock:
            if kind not in self.types or call.answered:
                return
            self.last += 1
            if self.waiting >= LIMITS["max_queued_events"]:
                return
            event = {
                "specversion": "1.0",
                "id": str(self.last),
                "source": self.source,
                "type": kind,
                "time": timestamp(datetime.now(UTC)),
                "data": data,
            }
            message = {"jsonrpc": "2.0", "method": f"{PROGRAM}.event", "params": event}
            self.waiting += 1
            self.lines.put((json_text(message).encode("ascii"), True))

    def respond(self, call: Call, response: bytes) -> None:
        """Send the response of `call`. No event of that call is sent after it."""
        with self.lock:
            call.answered = True
            self.lines.put((response, False))

    def close(self) -> None:
        """Write what is waiting and end."""
        self.lines.put(None)
        self.thread.join()

    def write(self) -> None:
        while (one := self.lines.get()) is not None:
            line, is_event = one
            self.writer.write(line + b"\n")
            self.writer.flush()
            if is_event:
                with self.lock:
                    self.waiting -= 1


# The call a worker thread is serving, for the APIs that need it.
CURRENT = threading.local()


# --------------------------------------------------------------------------------------
# The envelope, steps 8 to 13
# --------------------------------------------------------------------------------------


def valid_id(value: Any) -> bool:
    if isinstance(value, str):
        return 1 <= size_of(value) <= LIMITS["max_id_string_bytes"]
    if isinstance(value, bool) or not isinstance(value, int):
        return False
    return -MAX_SAFE_INTEGER <= value <= MAX_SAFE_INTEGER


def read_envelope(message: dict[str, Any], call: Call) -> tuple[dict[str, Any], dict[str, Any]]:
    """The API and the parameters the message names, or the error of the first step."""
    method = message.get("method", ABSENT)
    if isinstance(method, str):
        call.method = cut_name(method)
    request_id = message.get("id", ABSENT)
    if request_id is ABSENT:
        raise ApiError(
            "NOTIFICATION_NOT_ACCEPTED",
            "The request has no `id`. Notifications are not accepted: every call gets a "
            "response, so every request needs an `id`.",
            [
                detail(
                    "/id",
                    "envelope",
                    "a string or an integer",
                    hint='Add an `id`, as in "id": 1.',
                )
            ],
        )
    if not valid_id(request_id):
        limit = LIMITS["max_id_string_bytes"]
        raise ApiError(
            "INVALID_ID",
            f"`id` must be a string of 1 to {limit} bytes or an integer from "
            f"-{MAX_SAFE_INTEGER} to {MAX_SAFE_INTEGER} written without fraction or exponent.",
            [
                detail(
                    "/id",
                    "envelope",
                    f"a string of 1 to {limit} bytes, or an integer within the safe range",
                    request_id,
                    'Use an integer or a short string, as in "id": 1.',
                )
            ],
        )
    call.request_id = request_id
    version = message.get("jsonrpc", ABSENT)
    if not isinstance(version, str) or version != "2.0":
        raise ApiError(
            "INVALID_JSONRPC_VERSION",
            '`jsonrpc` must be exactly the string "2.0".',
            [detail("/jsonrpc", "envelope", 'the string "2.0"', version, 'Add "jsonrpc": "2.0".')],
        )
    if method is ABSENT:
        raise ApiError(
            "MISSING_METHOD",
            "The request has no `method`.",
            [
                detail(
                    "/method",
                    "envelope",
                    "a string",
                    hint=f'Add a `method`, as in "method": "{PROGRAM}.list_apis".',
                )
            ],
        )
    if not isinstance(method, str):
        raise ApiError(
            "INVALID_METHOD_TYPE",
            f"`method` must be a string, and a JSON {type_name(method)} arrived.",
            [
                detail(
                    "/method",
                    "envelope",
                    "a string",
                    method,
                    f'Name the method as a string, as in "method": "{PROGRAM}.list_apis".',
                )
            ],
        )
    params = message.get("params", ABSENT)
    if params is not ABSENT and not isinstance(params, dict):
        raise ApiError(
            "PARAMS_NOT_OBJECT",
            f"`params` must be an object, and a JSON {type_name(params)} arrived. "
            "Parameters are named.",
            [
                detail(
                    "/params",
                    "envelope",
                    "an object, or no `params` at all",
                    params,
                    "Send the parameters by name in an object, or leave `params` out.",
                )
            ],
        )
    params = {} if params is ABSENT else params
    read_trace(params, call)
    members = ("jsonrpc", "id", "method", "params")
    unknown = sorted((name for name in message if name not in members), key=pointer)
    if unknown:
        raise ApiError(
            "UNKNOWN_MEMBER",
            "The request has a member the envelope does not define: "
            + ", ".join(f"`{cut_name(name)}`" for name in unknown[:3])
            + ". Only `jsonrpc`, `id`, `method` and `params` are accepted.",
            [
                detail(
                    pointer(name),
                    "envelope",
                    "only `jsonrpc`, `id`, `method` and `params`",
                    message[name],
                    "Remove the member. Parameters of the API go inside `params`.",
                )
                for name in unknown
            ],
        )
    api = APIS.get(method)
    if api is None:
        near = suggestions(method, list(APIS))
        hint = f"Call `{near[0]}`." if near else f"Call `{PROGRAM}.list_apis` to see every method."
        raise ApiError(
            "METHOD_NOT_FOUND",
            f"No method is named `{cut_name(method)}`. {hint}",
            [
                detail(
                    "/method",
                    "envelope",
                    "a registered method name",
                    call.method,
                    hint,
                    suggestions=near,
                )
            ],
        )
    call.api = api
    return api, params


def distance(left: str, right: str) -> int:
    """The Levenshtein distance between two names."""
    row = list(range(len(right) + 1))
    for i, a in enumerate(left, 1):
        previous, row[0] = row[0], i
        for j, b in enumerate(right, 1):
            previous, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, previous + (a != b))
    return row[-1]


def suggestions(name: str, known: list[str]) -> list[str]:
    """Section 7.3: at most three names within a distance of 3, nearest first."""
    if len(name) > MAX_NAME_BYTES:
        return []
    near = sorted((distance(name, other), other) for other in known)
    return [other for gap, other in near if gap <= 3][:3]


# --------------------------------------------------------------------------------------
# Request metadata, sections 5.1, 14 and 15
# --------------------------------------------------------------------------------------


def read_trace(params: dict[str, Any], call: Call) -> None:
    """Section 14: join the trace of a valid `traceparent`, and never refuse a call."""
    meta = params.get("_meta")
    if not isinstance(meta, dict):
        return
    parent = meta.get("traceparent", ABSENT)
    state = meta.get("tracestate", ABSENT)
    joined = False
    if parent is not ABSENT:
        found = TRACEPARENT.fullmatch(parent) if isinstance(parent, str) else None
        if found and found[1].strip("0") and found[2].strip("0"):
            call.trace_id, call.parent_span_id = found[1], found[2]
            joined = True
        else:
            call.warn("TRACEPARENT_IGNORED")
    if state is not ABSENT and (joined or parent is ABSENT):
        if not (joined and isinstance(state, str) and size_of(state) <= 512):
            call.warn("TRACESTATE_IGNORED")


def read_meta(params: dict[str, Any], call: Call) -> tuple[dict[str, Any], str | None]:
    """Step 15: the parameters without `_meta`, and the idempotency key when one came."""
    if "_meta" not in params:
        return params, None
    meta = params["_meta"]
    arguments = {name: value for name, value in params.items() if name != "_meta"}
    if not isinstance(meta, dict):
        raise ApiError(
            "INVALID_TYPE",
            f"`_meta` must be an object, and a JSON {type_name(meta)} arrived.",
            [detail("/_meta", "params", "an object", meta, "Send `_meta` as an object.")],
        )
    known = ("client", "idempotency_key", "traceparent", "tracestate")
    unknown = sorted((name for name in meta if name not in known), key=pointer)
    if unknown:
        raise ApiError(
            "UNKNOWN_FIELD",
            "`_meta` has a key the standard does not define: "
            + ", ".join(f"`{cut_name(name)}`" for name in unknown[:3])
            + ".",
            [
                detail(
                    pointer("_meta", name),
                    "params",
                    "one of: " + ", ".join(known),
                    meta[name],
                    "Remove the key. A parameter of the API goes beside `_meta`, not in it.",
                )
                for name in unknown
            ],
        )
    client = meta.get("client", ABSENT)
    if client is not ABSENT:
        if not isinstance(client, dict):
            raise ApiError(
                "INVALID_TYPE",
                f"`_meta.client` must be an object, and a JSON {type_name(client)} arrived.",
                [
                    detail(
                        "/_meta/client",
                        "params",
                        "an object with `name` and `version`",
                        client,
                        'Send it as in {"name": "notebook", "version": "2.3.0"}.',
                    )
                ],
            )
        texts = [client.get("name"), client.get("version")]
        sized = all(isinstance(t, str) and 1 <= size_of(t) <= 64 for t in texts)
        if sorted(client) != ["name", "version"] or not sized:
            raise ApiError(
                "INVALID_VALUE",
                "`_meta.client` must have exactly `name` and `version`, two strings of 1 to "
                "64 bytes.",
                [
                    detail(
                        "/_meta/client",
                        "params",
                        "exactly `name` and `version`, two strings of 1 to 64 bytes",
                        client,
                        'Send it as in {"name": "notebook", "version": "2.3.0"}.',
                    )
                ],
            )
        call.client = {"name": client["name"], "version": client["version"]}
    key = meta.get("idempotency_key", ABSENT)
    if key is ABSENT:
        return arguments, None
    example = "8e03978e-40d5-43e8-bc93-6894a57f9324"
    if not isinstance(key, str):
        raise ApiError(
            "INVALID_TYPE",
            f"`_meta.idempotency_key` must be a string, and a JSON {type_name(key)} arrived.",
            [
                detail(
                    "/_meta/idempotency_key",
                    "params",
                    "a UUID as a string",
                    key,
                    f'Send a UUID, as in "{example}".',
                )
            ],
        )
    if not UUID.fullmatch(key):
        raise ApiError(
            "INVALID_VALUE",
            "`_meta.idempotency_key` must be a UUID written as 36 characters with lowercase "
            "letters.",
            [
                detail(
                    "/_meta/idempotency_key",
                    "params",
                    "a UUID, RFC 9562, as 36 characters with lowercase letters",
                    key,
                    f'Send a new random UUID, as in "{example}".',
                )
            ],
        )
    if not IDEMPOTENCY:
        raise ApiError(
            "IDEMPOTENCY_NOT_SUPPORTED",
            "This program does not offer idempotency keys, so a request that carries one is "
            "refused instead of being run without that protection.",
            [
                detail(
                    "/_meta/idempotency_key",
                    "params",
                    "no idempotency key",
                    key,
                    "Remove `idempotency_key`, and check the state before you repeat a call.",
                )
            ],
        )
    return arguments, key


# --------------------------------------------------------------------------------------
# Parameters, step 16
# --------------------------------------------------------------------------------------


def plain_numbers(value: Any) -> Any:
    """The same JSON value with every number that has no fraction held as an integer.

    JSON Schema takes `5.0` for an integer, and section 13 compares numbers as numbers,
    so `5`, `5.0` and `5e0` must be one value before the parameters are checked.
    """
    if isinstance(value, float) and not isinstance(value, Huge) and value.is_integer():
        return int(value)
    if isinstance(value, list):
        return [plain_numbers(one) for one in value]
    if isinstance(value, dict):
        return {name: plain_numbers(one) for name, one in value.items()}
    return value


def check_value(value: Any, rule: dict[str, Any], where: str) -> tuple[str, dict[str, Any]] | None:
    """One parameter against its rule. Supports what the schemas of this program use."""
    kind = rule["type"]
    if kind == "string":
        fits = isinstance(value, str)
    elif kind == "array":
        fits = isinstance(value, list) and all(isinstance(one, str) for one in value)
    else:
        fits = isinstance(value, int) and not isinstance(value, bool)
    article = "an" if kind in ("integer", "array") else "a"
    if not fits:
        return "INVALID_TYPE", detail(
            where, "params", f"{article} {kind}", value, f"Send {article} {kind}."
        )
    expected = rule.get("description", f"{article} {kind}")
    wrong = False
    if kind == "string":
        size = len(value)
        wrong = size < rule.get("minLength", 0) or size > rule.get("maxLength", size)
        wrong = wrong or ("pattern" in rule and not matches(rule["pattern"], value))
        wrong = wrong or ("enum" in rule and value not in rule["enum"])
    elif kind == "array":
        wrong = len(value) > rule["maxItems"] or len(set(value)) != len(value)
    else:
        wrong = value < rule.get("minimum", value) or value > rule.get("maximum", value)
    if wrong:
        return "INVALID_VALUE", detail(where, "params", expected, value, f"Send {expected}.")
    return None


def matches(pattern: str, value: str) -> bool:
    """A JSON Schema pattern: `$` is the end of the text, not the end of a line."""
    return re.search(pattern.replace("$", r"\Z"), value) is not None


def check_params(arguments: dict[str, Any], api: dict[str, Any]) -> None:
    """Refuse parameters the schema does not accept, one reason at a time, in a fixed order."""
    schema = api["params"]
    rules = schema["properties"]
    accepted = ", ".join(f"`{name}`" for name in rules) or "no parameter"
    problems: list[tuple[str, dict[str, Any]]] = []
    for name, value in arguments.items():
        if name not in rules:
            problems.append(
                (
                    "UNKNOWN_FIELD",
                    detail(
                        pointer(name),
                        "params",
                        f"only {accepted}",
                        value,
                        f"Remove `{cut_name(name)}`: {api['name']} takes {accepted}.",
                    ),
                )
            )
    for name in schema.get("required", []):
        if name not in arguments:
            kind = rules[name]["type"]
            problems.append(
                (
                    "MISSING_FIELD",
                    detail(pointer(name), "params", kind, hint=f"Add `{name}`, a {kind}."),
                )
            )
    for name, rule in rules.items():
        if name in arguments:
            problem = check_value(arguments[name], rule, pointer(name))
            if problem:
                problems.append(problem)
    for reason in ("UNKNOWN_FIELD", "MISSING_FIELD", "INVALID_TYPE", "INVALID_VALUE"):
        chosen = [one for found, one in problems if found == reason]
        chosen.sort(key=lambda one: one["field"])
        if chosen:
            fields = ", ".join(f"`{one['field'][1:]}`" for one in chosen[:3])
            what = {
                "UNKNOWN_FIELD": "unknown field",
                "MISSING_FIELD": "missing field",
                "INVALID_TYPE": "wrong type for",
                "INVALID_VALUE": "wrong value for",
            }[reason]
            raise ApiError(reason, f"Invalid params for {api['name']}: {what} {fields}.", chosen)


# --------------------------------------------------------------------------------------
# Storage: the items and the idempotency keys
# --------------------------------------------------------------------------------------


def data_dir() -> Path:
    where = os.environ.get("EXAMPLE_DATA_DIR")
    folder = Path(where) if where else Path(tempfile.gettempdir()) / "nipscernlab-example-api"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return folder


class JsonFile:
    """One JSON object in a file that only the user can read, replaced whole on each write."""

    def __init__(self, name: str, first: dict[str, Any]) -> None:
        self.name = name
        self.first = first
        self.lock = threading.Lock()

    def read(self) -> dict[str, Any]:
        path = data_dir() / self.name
        if not path.exists():
            return dict(self.first)
        return json.loads(path.read_text(encoding="utf-8"))

    def write(self, content: dict[str, Any]) -> None:
        path = data_dir() / self.name
        draft = path.with_suffix(".writing")
        draft.write_text(json_text(content), encoding="utf-8")
        os.chmod(draft, 0o600)
        os.replace(draft, path)


ITEMS = JsonFile("items.json", {"alpha": 3})
KEYS = JsonFile("idempotency.json", {})
RUNNING: set[str] = set()


def fingerprint(method: str, arguments: dict[str, Any]) -> str:
    """Section 13: the method and the parameters as JSON values, `_meta` left out."""
    text = json.dumps([method, arguments], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def live_keys() -> dict[str, Any]:
    """The stored keys, without those whose retention has passed."""
    now = time.time()
    longest = RETENTION_S + LIMITS["default_timeout_ms"] / 1000
    kept = {}
    for key, entry in KEYS.read().items():
        age = now - (entry["ended"] or entry["started"])
        if age <= (RETENTION_S if entry["ended"] else longest):
            kept[key] = entry
    return kept


def look_up_key(key: str, mark: str) -> dict[str, Any] | None:
    """Step 17: the stored outcome of `key`, `None` for a first call, or the error."""
    where = "/_meta/idempotency_key"
    with KEYS.lock:
        entry = live_keys().get(key)
        if entry is None:
            return None
        if entry["fingerprint"] != mark:
            raise ApiError(
                "IDEMPOTENCY_KEY_REUSED",
                "This idempotency key was already used with a different method or different "
                "parameters. Nothing was executed.",
                [
                    detail(
                        where,
                        "params",
                        "a key that was not used with another request",
                        key,
                        "Send a new key for a different call, and the same key only to "
                        "repeat the same call.",
                    )
                ],
            )
        if entry["outcome"] is not None:
            return entry["outcome"]
        if key in RUNNING:
            raise ApiError(
                "IDEMPOTENCY_KEY_IN_FLIGHT",
                "The call that first carried this idempotency key is still running.",
                [
                    detail(
                        where,
                        "params",
                        "a key whose call has ended",
                        key,
                        "Send the same request again later, with the same key.",
                    )
                ],
            )
        raise ApiError(
            "IDEMPOTENCY_OUTCOME_UNKNOWN",
            "The program stopped before it recorded the outcome of the call that carried "
            "this idempotency key. Its effect may or may not have happened.",
            [
                detail(
                    where,
                    "execution",
                    "a recorded outcome",
                    key,
                    "Check the state, then try again with a new key if the effect is missing.",
                )
            ],
        )


def record_key(key: str, mark: str) -> None:
    """Section 13: the key and the request are recorded before the execution starts."""
    with KEYS.lock:
        entries = live_keys()
        entries[key] = {"fingerprint": mark, "started": time.time(), "ended": None, "outcome": None}
        KEYS.write(entries)
        RUNNING.add(key)


def record_outcome(key: str, outcome: dict[str, Any]) -> None:
    with KEYS.lock:
        entries = live_keys()
        if key in entries:
            entries[key].update(ended=time.time(), outcome=outcome)
            KEYS.write(entries)
        RUNNING.discard(key)


# --------------------------------------------------------------------------------------
# Execution, steps 18 and 19
# --------------------------------------------------------------------------------------

WORKERS = threading.Lock()
ABANDONED = [0]


def execute(
    api: dict[str, Any], arguments: dict[str, Any], key: str | None, call: Call
) -> dict[str, Any]:
    """Run the API under its deadline and return the outcome of the execution."""
    bound = LIMITS["max_abandoned_workers"]
    if ABANDONED[0] >= bound:
        raise ApiError(
            "TOO_MANY_ABANDONED_WORKERS",
            f"{bound} earlier calls overran their deadline and are still running, so no new "
            "call is started.",
            [
                detail(
                    None,
                    "execution",
                    f"fewer than {bound} abandoned calls",
                    hint="Try again later, or restart the program.",
                    limit=bound,
                )
            ],
        )
    if key:
        record_key(key, fingerprint(api["name"], arguments))
    box: dict[str, Any] = {}

    def work() -> None:
        CURRENT.call = call
        try:
            produced = api["handler"](arguments)
            data, warnings = produced if isinstance(produced, tuple) else (produced, [])
            size = len(json_text(data))
            if size > api["max_output_bytes"]:
                raise ApiError(
                    "RESPONSE_TOO_LARGE",
                    f"The output of {api['name']} has {size} bytes, more than its "
                    f"`max_output_bytes`, {api['max_output_bytes']}.",
                    [
                        detail(
                            None,
                            "result",
                            f"at most {api['max_output_bytes']} bytes",
                            received_type="object",
                            hint="Ask for less: a smaller page, or a narrower request.",
                            limit=api["max_output_bytes"],
                            actual=size,
                        )
                    ],
                )
            outcome: dict[str, Any] = {"data": data, "warnings": warnings}
        except ApiError as error:
            outcome = {"error": error.stored()}
        except Exception as failure:  # an unhandled failure is an answer too, principle 1
            panic = ApiError(
                "PANIC",
                f"{api['name']} failed in a way its code does not handle: "
                f"{type(failure).__name__}.",
                [
                    detail(
                        None,
                        "execution",
                        "the call to end with a result or a declared error",
                        hint="Report this to the maintainers with the `trace_id` of `meta`.",
                    )
                ],
            )
            outcome = {"error": panic.stored()}
        if key:
            record_outcome(key, outcome)
        with WORKERS:
            box["outcome"] = outcome
            if box.get("abandoned"):
                ABANDONED[0] -= 1

    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    worker.join(api["timeout_ms"] / 1000)
    with WORKERS:
        if "outcome" in box:
            return box["outcome"]
        box["abandoned"] = True
        ABANDONED[0] += 1
    raise ApiError(
        "TIMEOUT",
        f"{api['name']} did not end within its deadline of {api['timeout_ms']} ms.",
        [
            detail(
                None,
                "execution",
                f"the call to end within {api['timeout_ms']} ms",
                hint="Check the state before you repeat the call: its effect may still happen.",
                limit=api["timeout_ms"],
                actual=api["timeout_ms"],
            )
        ],
    )


def serve(raw: bytes, overflow: bool, call: Call) -> Any:
    """Steps 2 to 19 of section 5.2. Returns the data of the call or raises its error."""
    message = read_message(raw, overflow)
    api, params = read_envelope(message, call)
    arguments, key = read_meta(params, call)
    arguments = plain_numbers(arguments)
    check_params(arguments, api)
    outcome = look_up_key(key, fingerprint(api["name"], arguments)) if key else None
    if outcome is None:
        outcome = execute(api, arguments, key, call)
    else:
        call.replayed = True
    if "error" in outcome:
        raise ApiError(**outcome["error"])
    call.warnings = outcome["warnings"] + call.warnings
    return outcome["data"]


def handle(
    raw: bytes, overflow: bool = False, session: Session | None = None
) -> tuple[bytes, dict[str, Any], int]:
    """One request message in, one response message out, whatever the bytes are.

    Returns the response, the call record and the exit code of the call. With a `session`
    the response is sent there too.
    """
    call = Call(session)
    error: ApiError | None = None
    data: Any = None
    try:
        data = serve(raw, overflow, call)
    except ApiError as refused:
        error = refused
    except Exception as failure:  # no code path ends without a response, principle 1
        error = ApiError(
            "PANIC",
            f"The program failed in a way its code does not handle: {type(failure).__name__}.",
            [
                detail(
                    None,
                    "execution",
                    "the call to end with a result or a declared error",
                    hint="Report this to the maintainers with the `trace_id` of `meta`.",
                )
            ],
        )
    if error is None:
        body: dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": call.request_id,
            "result": {"data": data, "meta": call.meta(), "warnings": call.warnings},
        }
    else:
        body = {
            "jsonrpc": "2.0",
            "id": call.request_id,
            "error": {
                "code": error.code,
                "message": error.message,
                "data": {
                    "status": error.status,
                    "reason": error.reason,
                    "details": error.details,
                    "meta": call.meta(),
                },
            },
        }
    record = {
        "time": timestamp(datetime.now(UTC)),
        "level": "info",
        "id": call.request_id,
        "method": call.method,
        "outcome": "error" if error else "ok",
        "status": error.status if error else None,
        "reason": error.reason if error else None,
        "duration_us": (time.monotonic_ns() - call.clock) // 1000,
        "trace_id": call.trace_id,
        "span_id": call.span_id,
        "parent_span_id": call.parent_span_id,
        "client": call.client,
        "replayed": call.replayed,
        "message": "call refused" if error else "call served",
    }
    if error:
        exit_code = EXIT_CODE[error.status]
    else:
        exit_code = NEGATIVE_OUTCOME_EXIT_CODE if ended_badly(data) else 0
    response = json_text(body).encode("ascii")
    if session:
        session.respond(call, response)
    return response, record, exit_code


def ended_badly(data: Any) -> bool:
    """Section 6.1: the call ran and its outcome is negative."""
    return isinstance(data, dict) and data.get("succeeded") is False


# --------------------------------------------------------------------------------------
# The APIs and the manifest, sections 9 and 10
# --------------------------------------------------------------------------------------

NO_PARAMS = {"type": "object", "properties": {}, "additionalProperties": False}
ITEM_NAME = {
    "type": "string",
    "minLength": 1,
    "maxLength": 64,
    "pattern": "^[a-z][a-z0-9_]*$",
    "description": "a name of 1 to 64 lowercase letters, digits and underscores that "
    "starts with a letter",
}
ITEM = {
    "type": "object",
    "properties": {"name": ITEM_NAME, "size": {"type": "integer", "minimum": 0}},
    "required": ["name", "size"],
    "additionalProperties": False,
}
ABSOLUTE_PATH = "^(/|[A-Za-z]:[/\\\\]|\\\\\\\\)[^\\u0000]*$"
BUILD_PARAMS = {
    "type": "object",
    "properties": {
        "source_dir": {
            "type": "string",
            "maxLength": 4096,
            "pattern": ABSOLUTE_PATH,
            "description": "the absolute path of the folder a relative `file` starts from",
        },
        "file": {
            "type": "string",
            "minLength": 1,
            "maxLength": 4096,
            "pattern": "^[^\\u0000]*$",
            "description": "the path of the list to read, absolute or relative to `source_dir`",
        },
        "output_dir": {
            "type": "string",
            "maxLength": 4096,
            "pattern": ABSOLUTE_PATH,
            "description": "the absolute path of a folder that exists, for the file written",
        },
        "language": {
            "type": "string",
            "enum": ["en", "pt-BR"],
            "default": "en",
            "description": "the language of the diagnostics, `en` or `pt-BR`",
        },
    },
    "required": ["source_dir", "file", "output_dir"],
    "additionalProperties": False,
}
BUILD_RESULT = {
    "type": "object",
    "properties": {
        "succeeded": {"type": "boolean"},
        "diagnostics": {
            "type": "object",
            "description": "A SARIF 2.1.0 log with one run, section 6.2 of the standard.",
            "required": ["version", "runs"],
        },
        "files": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "base": {"type": ["string", "null"]},
                    "kind": {"enum": ["item_list"]},
                },
                "required": ["path", "base", "kind"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["succeeded", "diagnostics", "files"],
    "additionalProperties": False,
}
API_SUMMARY = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "version": {"type": "string"},
        "summary": {"type": "string"},
        "stability": {"enum": ["experimental", "stable", "deprecated"]},
    },
    "required": ["name", "version", "summary", "stability"],
    "additionalProperties": False,
}
API_ENTRY = {
    "type": "object",
    "description": "One API as the manifest holds it, section 10 of the standard.",
    "required": [
        "name",
        "version",
        "summary",
        "description",
        "params",
        "result",
        "errors",
        "side_effects",
        "idempotent",
        "stability",
        "deprecation",
        "since",
        "timeout_ms",
        "max_output_bytes",
        "examples",
    ],
}


def list_apis(arguments: dict[str, Any]) -> dict[str, Any]:
    names = ("name", "version", "summary", "stability")
    return {"apis": [{name: api[name] for name in names} for api in sorted_apis()]}


def describe(arguments: dict[str, Any]) -> dict[str, Any]:
    api = APIS.get(arguments["api"])
    if api is None:
        near = suggestions(arguments["api"], list(APIS))
        hint = f"Ask for `{near[0]}`." if near else f"Call `{PROGRAM}.list_apis` for the names."
        raise ApiError(
            "API_NOT_FOUND",
            f"No API is named `{cut_name(arguments['api'])}`. {hint}",
            [
                detail(
                    "/api",
                    "params",
                    "the name of a registered API",
                    cut_name(arguments["api"]),
                    hint,
                    suggestions=near,
                )
            ],
        )
    return entry(api)


def subscribe(arguments: dict[str, Any]) -> dict[str, Any]:
    session = CURRENT.call.session
    if session is None:
        raise ApiError(
            "EVENTS_NOT_ON_TRANSPORT",
            "Events need a session, and this call has none.",
            [
                detail(
                    None,
                    "transport",
                    "a session of `serve --stdio`",
                    hint="Open a session with `serve --stdio` and subscribe in it.",
                )
            ],
        )
    unknown = [(at, kind) for at, kind in enumerate(arguments["types"]) if kind not in EVENTS]
    if unknown:
        problems = []
        for at, kind in unknown:
            near = suggestions(kind, list(EVENTS))
            hint = f"Ask for `{near[0]}`." if near else "Read `events` in the manifest."
            problems.append(
                detail(
                    f"/types/{at}",
                    "params",
                    "a type of event the manifest lists",
                    cut_name(kind),
                    hint,
                    suggestions=near,
                )
            )
        raise ApiError(
            "EVENT_TYPE_NOT_FOUND",
            f"No type of event is named `{cut_name(unknown[0][1])}`. The subscription stays "
            "as it was.",
            problems,
        )
    with session.lock:
        session.types = set(arguments["types"])
    return {"types": sorted(arguments["types"])}


def get_item(arguments: dict[str, Any]) -> dict[str, Any]:
    items = ITEMS.read()
    name = arguments["name"]
    if name not in items:
        raise ApiError(
            "ITEM_NOT_FOUND",
            f"No item is named `{name}`.",
            [
                detail(
                    "/name",
                    "params",
                    "the name of an item that exists",
                    name,
                    "Create it first with items.create, or ask for `alpha`.",
                )
            ],
        )
    return {"name": name, "size": items[name]}


def create_item(arguments: dict[str, Any]) -> dict[str, Any]:
    name = arguments["name"]
    with ITEMS.lock:
        items = ITEMS.read()
        if name in items:
            raise ApiError(
                "ITEM_ALREADY_EXISTS",
                f"An item named `{name}` already exists. Nothing was changed.",
                [
                    detail(
                        "/name",
                        "params",
                        "a name no item has yet",
                        name,
                        "Choose another name, or read the item with items.get.",
                    )
                ],
            )
        items[name] = arguments["size"]
        ITEMS.write(items)
    CURRENT.call.emit("items.item_created", name=name)
    return {"name": name, "size": arguments["size"]}


# --------------------------------------------------------------------------------------
# items.build: work that can end badly, diagnostics, files and paths, sections 6 and 11.1
# --------------------------------------------------------------------------------------

# The text of each `ruleId`, in each language the API offers.
RULES = {
    "ITM001": {
        "en": "The line is not a name and a size.",
        "pt-BR": "A linha n\u00e3o \u00e9 um nome e um tamanho.",
    },
    "ITM002": {
        "en": "The size `{0}` is not a whole number.",
        "pt-BR": "O tamanho `{0}` n\u00e3o \u00e9 um n\u00famero inteiro.",
    },
    "ITM003": {
        "en": "The item `{0}` has size 0.",
        "pt-BR": "O item `{0}` tem tamanho 0.",
    },
    "ITM004": {
        "en": "The file has no item.",
        "pt-BR": "O arquivo n\u00e3o tem nenhum item.",
    },
}


def sarif_result(
    rule: str,
    level: str,
    language: str,
    where: dict[str, Any],
    line: int | None = None,
    column: int | None = None,
    about: str = "",
) -> dict[str, Any]:
    """One problem of section 6.2. The line and the column are left out when not known."""
    physical: dict[str, Any] = {"artifactLocation": where}
    if line is not None:
        physical["region"] = {"startLine": line}
        if column is not None:
            physical["region"]["startColumn"] = column
    return {
        "ruleId": rule,
        "level": level,
        "message": {"text": cut(RULES[rule][language].format(about))},
        "locations": [{"physicalLocation": physical}],
    }


def sarif_log(results: list[dict[str, Any]], language: str) -> dict[str, Any]:
    """Section 6.2: a SARIF 2.1.0 log with one run."""
    run: dict[str, Any] = {
        "tool": {"driver": {"name": PROGRAM, "version": PROGRAM_VERSION}},
        "language": language,
    }
    places = [one["locations"][0]["physicalLocation"] for one in results]
    if any("startColumn" in place.get("region", {}) for place in places):
        run["columnKind"] = "unicodeCodePoints"
    if any("uriBaseId" in place["artifactLocation"] for place in places):
        run["originalUriBaseIds"] = {
            "source_dir": {"description": {"text": "The folder sent in `source_dir`."}}
        }
    run["results"] = results
    return {"version": "2.1.0", "runs": [run]}


def bounded(results: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Section 6.2: at most MAX_DIAGNOSTICS results, errors first to stay, order kept."""
    if len(results) <= MAX_DIAGNOSTICS:
        return results, []
    by_level = sorted(range(len(results)), key=lambda at: results[at]["level"] != "error")
    kept = [results[at] for at in sorted(by_level[:MAX_DIAGNOSTICS])]
    omitted = len(results) - MAX_DIAGNOSTICS
    message = f"{omitted} diagnostics were left out: a result holds at most {MAX_DIAGNOSTICS}."
    return kept, [{"reason": "DIAGNOSTICS_OMITTED", "message": message}]


def path_error(reason: str, name: str, sent: str, message: str, expected: str) -> ApiError:
    """An error about a path. It carries the path the caller sent and no other."""
    hint = f"Send in `{name}` {expected}."
    return ApiError(reason, message, [detail(f"/{name}", "params", expected, sent, hint)])


def read_items(
    text: str, where: dict[str, Any], language: str
) -> tuple[dict[str, int], list[dict[str, Any]]]:
    """The items of a list and the problems found in it. A line is a name and a size."""
    items: dict[str, int] = {}
    results = []
    lines = text.splitlines()
    percent = 0
    for number, line in enumerate(lines, 1):
        before, percent = percent, 100 * (number - 1) // len(lines) // 10 * 10
        if percent > before:
            CURRENT.call.emit("items.build_progressed", percent=percent)
        words = line.split()
        if not words:
            continue
        if len(words) != 2:
            results.append(sarif_result("ITM001", "error", language, where, number))
            continue
        name, size = words
        if not (size.isascii() and size.isdigit()) or len(size) > 15:
            column = line.rindex(size) + 1
            results.append(
                sarif_result("ITM002", "error", language, where, number, column, cut_name(size))
            )
            continue
        items[name] = int(size)
        if items[name] == 0:
            results.append(
                sarif_result("ITM003", "warning", language, where, number, about=cut_name(name))
            )
    if not items and not results:
        results.append(sarif_result("ITM004", "error", language, where))
    return items, results


def build_items(arguments: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, str]]]:
    sent = arguments["file"]
    language = arguments.get("language", "en")
    output_dir = Path(arguments["output_dir"])
    absolute = Path(sent).is_absolute()
    source = Path(sent) if absolute else Path(arguments["source_dir"]) / sent
    try:
        text = source.read_text(encoding="utf-8", errors="replace")
    except (FileNotFoundError, NotADirectoryError, ValueError):
        raise path_error(
            "PATH_NOT_FOUND",
            "file",
            sent,
            "The file named in `file` does not exist.",
            "a file that exists, absolute or relative to `source_dir`",
        ) from None
    except OSError:
        raise path_error(
            "PATH_NOT_USABLE",
            "file",
            sent,
            "The file named in `file` cannot be read.",
            "a file the program can read",
        ) from None
    where = (
        {"uri": source.as_uri()}
        if absolute
        else {"uri": quote(sent.replace(os.sep, "/")), "uriBaseId": "source_dir"}
    )
    items, found = read_items(text, where, language)
    succeeded = all(one["level"] != "error" for one in found)
    files = []
    if succeeded:
        target = output_dir / f"{source.stem}.json"
        draft = target.with_suffix(".writing")
        try:
            draft.write_text(json_text(items), encoding="utf-8")
            os.replace(draft, target)
        except (OSError, ValueError):
            with contextlib.suppress(OSError, ValueError):
                draft.unlink(missing_ok=True)
            raise path_error(
                "PATH_NOT_USABLE",
                "output_dir",
                arguments["output_dir"],
                "The result could not be written in the folder named in `output_dir`.",
                "a folder that exists and the program can write in",
            ) from None
        files.append({"path": target.name, "base": "output_dir", "kind": "item_list"})
    results, warnings = bounded(found)
    data = {
        "succeeded": succeeded,
        "diagnostics": sarif_log(results, language),
        "files": files,
    }
    return data, warnings


def api(
    name: str,
    summary: str,
    description: str,
    handler: Any,
    params: dict[str, Any],
    result: dict[str, Any],
    errors: list[str],
    side_effects: list[str],
    idempotent: bool,
) -> dict[str, Any]:
    return {
        "name": name,
        "version": "1.0.0",
        "summary": summary,
        "description": description,
        "handler": handler,
        "params": params,
        "result": result,
        "errors": [{"status": REASONS[reason], "reason": reason} for reason in errors],
        "side_effects": side_effects,
        "idempotent": idempotent,
        "stability": "stable",
        "deprecation": None,
        "since": "1.0.0",
        "timeout_ms": LIMITS["default_timeout_ms"],
        "max_output_bytes": LIMITS["default_max_output_bytes"],
    }


APIS = {
    one["name"]: one
    for one in (
        api(
            f"{PROGRAM}.list_apis",
            "Lists every API with its version, summary and stability",
            "Returns the short list a caller reads first to find the API it needs. It reads "
            "nothing but the program itself. For the parameters, the output and the errors "
            f"of one API, call {PROGRAM}.describe with its name.",
            list_apis,
            NO_PARAMS,
            {
                "type": "object",
                "properties": {"apis": {"type": "array", "items": {"$ref": "#/$defs/ApiSummary"}}},
                "required": ["apis"],
                "additionalProperties": False,
            },
            [],
            ["none"],
            True,
        ),
        api(
            f"{PROGRAM}.describe",
            "Returns the manifest entry of one API",
            "Returns the entry of the API named `api` exactly as the manifest holds it: its "
            "schemas, errors, side effects, limits and examples. It does not call the API. "
            "An unknown name gives NOT_FOUND with the closest registered names.",
            describe,
            {
                "type": "object",
                "properties": {"api": {"type": "string", "description": "the name of an API"}},
                "required": ["api"],
                "additionalProperties": False,
            },
            {"$ref": "#/$defs/ApiEntry"},
            ["API_NOT_FOUND"],
            ["none"],
            True,
        ),
        api(
            f"{PROGRAM}.manifest",
            "Returns the whole manifest of the program",
            "Returns everything a caller needs in one object: the protocol, the "
            "capabilities, the limits, the errors and every API with its schemas. It is "
            f"large. To find one API, call {PROGRAM}.list_apis and then {PROGRAM}.describe.",
            lambda arguments: manifest(),
            NO_PARAMS,
            {"type": "object", "description": "The manifest, section 10 of the standard."},
            [],
            ["none"],
            True,
        ),
        api(
            "items.get",
            "Returns one item by its name",
            "Reads the item named `name` from the store of the program and returns its "
            "name and its size. It changes nothing. An item that does not exist gives "
            "NOT_FOUND.",
            get_item,
            {
                "type": "object",
                "properties": {"name": ITEM_NAME},
                "required": ["name"],
                "additionalProperties": False,
            },
            {"$ref": "#/$defs/Item"},
            ["ITEM_NOT_FOUND"],
            ["reads_filesystem"],
            True,
        ),
        api(
            "items.create",
            "Creates one item with a name and a size",
            "Adds an item to the store of the program and returns it. It never replaces an "
            "item: a name that is taken gives ALREADY_EXISTS and changes nothing. Calling it "
            "twice is therefore not the same as calling it once, so send an idempotency key "
            "to repeat a call safely.",
            create_item,
            {
                "type": "object",
                "properties": {
                    "name": ITEM_NAME,
                    "size": {
                        "type": "integer",
                        "minimum": 0,
                        "maximum": 1000000,
                        "description": "an integer from 0 to 1000000",
                    },
                },
                "required": ["name", "size"],
                "additionalProperties": False,
            },
            {"$ref": "#/$defs/Item"},
            ["ITEM_ALREADY_EXISTS"],
            ["reads_filesystem", "writes_filesystem"],
            False,
        ),
        api(
            "items.build",
            "Builds the JSON file of a list of items",
            "Reads the list in `file`, one name and one size per line, and writes it as JSON "
            "in `output_dir`, with the name of the list and the extension `.json`. A file of "
            "that name is replaced. Problems in the list come in `diagnostics`, and one of "
            "level `error` makes `succeeded` false. Nothing is written after an error response "
            "or when `succeeded` is false: a file from an earlier call stays as it was.",
            build_items,
            BUILD_PARAMS,
            BUILD_RESULT,
            ["PATH_NOT_FOUND", "PATH_NOT_USABLE"],
            ["reads_filesystem", "writes_filesystem"],
            True,
        ),
    )
}


EVENTS = {
    "items.build_progressed": {
        "type": "items.build_progressed",
        "version": "1.0.0",
        "summary": "A build read another part of its list",
        "description": "Sent while items.build reads the list, at most once for each 10 "
        "percent, and never for 0 or 100: the end is the response of the call. A caller "
        "uses it to show progress.",
        "data": {
            "type": "object",
            "properties": {
                "request_id": {"type": ["string", "integer"]},
                "percent": {"type": "integer", "minimum": 10, "maximum": 90},
            },
            "required": ["request_id", "percent"],
        },
    },
    "items.item_created": {
        "type": "items.item_created",
        "version": "1.0.0",
        "summary": "An item was added to the store",
        "description": "Sent once when items.create added an item in this session. A caller "
        "that shows the items reads the new one with items.get.",
        "data": {
            "type": "object",
            "properties": {
                "request_id": {"type": ["string", "integer"]},
                "name": ITEM_NAME,
            },
            "required": ["request_id", "name"],
        },
    },
}
if EVENTS_OFFERED:
    APIS[f"{PROGRAM}.subscribe"] = api(
        f"{PROGRAM}.subscribe",
        "Chooses the events this session receives",
        "Replaces the subscription of the session with `types`. An empty array ends it. "
        "Events come as lines of their own between the responses, and only inform: the "
        "outcome of a call is always in its response. An unknown type gives NOT_FOUND and "
        "changes nothing. It needs a session, so it is refused on the command line.",
        subscribe,
        {
            "type": "object",
            "properties": {
                "types": {
                    "type": "array",
                    "items": {"type": "string"},
                    "maxItems": 64,
                    "uniqueItems": True,
                    "description": "an array of at most 64 event types, each once",
                }
            },
            "required": ["types"],
            "additionalProperties": False,
        },
        {
            "type": "object",
            "properties": {"types": {"type": "array", "items": {"type": "string"}}},
            "required": ["types"],
            "additionalProperties": False,
        },
        ["EVENT_TYPE_NOT_FOUND", "EVENTS_NOT_ON_TRANSPORT"],
        ["none"],
        True,
    )


def sorted_apis() -> list[dict[str, Any]]:
    return [APIS[name] for name in sorted(APIS)]


def examples(name: str) -> list[dict[str, Any]]:
    """Section 10: every API has an example, and every example runs as a test."""
    listed = [
        {key: api[key] for key in ("name", "version", "summary", "stability")}
        for api in sorted_apis()
    ]
    head = top_of_manifest()
    by_name: dict[str, list[dict[str, Any]]] = {
        f"{PROGRAM}.list_apis": [
            {
                "description": "Every API of the program.",
                "params": {},
                "result": {"apis": listed},
                "vary": [],
            },
        ],
        f"{PROGRAM}.describe": [
            {
                "description": "The entry of items.get. Its examples are left out here.",
                "params": {"api": "items.get"},
                "result": {**plain(APIS["items.get"]), "examples": []},
                "vary": ["/examples"],
            },
            {
                "description": "A name that no API has.",
                "params": {"api": "items.gte"},
                "error": {"status": "NOT_FOUND", "reason": "API_NOT_FOUND"},
                "vary": [],
            },
        ],
        f"{PROGRAM}.manifest": [
            {
                "description": "The manifest. The shared schemas and the APIs are left out here.",
                "params": {},
                "result": {**head, "$defs": {}, "apis": []},
                "vary": ["/$defs", "/apis"],
            },
        ],
        f"{PROGRAM}.subscribe": [
            {
                "description": "The progress of the builds of this session.",
                "params": {"types": ["items.build_progressed"]},
                "result": {"types": ["items.build_progressed"]},
                "vary": [],
            },
        ],
        "items.get": [
            {
                "description": "The item every new store starts with.",
                "params": {"name": "alpha"},
                "result": {"name": "alpha", "size": 3},
                "vary": [],
            },
            {
                "description": "An item that does not exist.",
                "params": {"name": "nothing"},
                "error": {"status": "NOT_FOUND", "reason": "ITEM_NOT_FOUND"},
                "vary": [],
            },
        ],
        "items.create": [
            {
                "description": "A new item.",
                "params": {"name": "beta", "size": 7},
                "result": {"name": "beta", "size": 7},
                "vary": [],
            },
            {
                "description": "A name that is taken.",
                "params": {"name": "alpha", "size": 1},
                "error": {"status": "ALREADY_EXISTS", "reason": "ITEM_ALREADY_EXISTS"},
                "vary": [],
            },
        ],
        "items.build": [
            {
                "description": "A list with no problem.",
                "params": {
                    "source_dir": "/home/ana/parts",
                    "file": "list.txt",
                    "output_dir": "/home/ana/build",
                },
                "result": {
                    "succeeded": True,
                    "diagnostics": sarif_log([], "en"),
                    "files": [{"path": "list.json", "base": "output_dir", "kind": "item_list"}],
                },
                "vary": [],
                "runs_in_ci": False,
            },
            {
                "description": "A list whose second line has a size that is not a number.",
                "params": {
                    "source_dir": "/home/ana/parts",
                    "file": "broken.txt",
                    "output_dir": "/home/ana/build",
                },
                "result": {
                    "succeeded": False,
                    "diagnostics": sarif_log(
                        [
                            sarif_result(
                                "ITM002",
                                "error",
                                "en",
                                {"uri": "broken.txt", "uriBaseId": "source_dir"},
                                2,
                                6,
                                "x",
                            )
                        ],
                        "en",
                    ),
                    "files": [],
                },
                "vary": [],
                "runs_in_ci": False,
            },
        ],
    }
    return by_name[name]


def plain(api: dict[str, Any]) -> dict[str, Any]:
    """An API without what is not in its manifest entry."""
    return {key: value for key, value in api.items() if key != "handler"}


def entry(api: dict[str, Any]) -> dict[str, Any]:
    return {**plain(api), "examples": examples(api["name"])}


def top_of_manifest() -> dict[str, Any]:
    codes = {"INVALID_ARGUMENT": [-32700, -32600, -32602], "NOT_FOUND": [-32601, -32001]}
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "schema_version": SCHEMA_VERSION,
        "protocol": PROTOCOL,
        "program": PROGRAM,
        "program_version": PROGRAM_VERSION,
        "capabilities": {
            "notifications": EVENTS_OFFERED,
            "batch": False,
            "cancellation": {"accepted": False, "method": None},
            "idempotency": {
                "accepted": IDEMPOTENCY,
                "retention_s": RETENTION_S if IDEMPOTENCY else None,
            },
            "transports": ["stdio"],
            "limits": dict(LIMITS),
        },
        "errors": {
            "statuses": [
                {
                    "status": status,
                    "codes": codes.get(status, [code]),
                    "exit_code": exit_code,
                }
                for status, code, exit_code in STATUSES
            ],
            "reasons": [
                {"reason": reason, "status": REASONS[reason]} for reason in sorted(REASONS)
            ],
            "warnings": sorted(WARNINGS),
        },
    }


def manifest() -> dict[str, Any]:
    events = {"events": [EVENTS[kind] for kind in sorted(EVENTS)]} if EVENTS_OFFERED else {}
    return {
        **top_of_manifest(),
        "$defs": {"ApiEntry": API_ENTRY, "ApiSummary": API_SUMMARY, "Item": ITEM},
        "apis": [entry(api) for api in sorted_apis()],
        **events,
    }


# --------------------------------------------------------------------------------------
# The stdio transport and the command line, sections 4.1, 16 and 17
# --------------------------------------------------------------------------------------


def log(record: dict[str, Any]) -> None:
    """Section 16: one call record per call, on standard error."""
    if LOG_FORMAT == "json":
        line = json_text(record)
    else:
        shown = dict(record)
        if shown["client"]:
            shown["client"] = f"{shown['client']['name']}/{shown['client']['version']}"
        line = " ".join(f"{name}={json_text(value)}" for name, value in shown.items())
    sys.stderr.write(line + "\n")
    sys.stderr.flush()


def read_line(reader: Any, limit: int, first: bool) -> tuple[bytes, bool] | None:
    """One line without its terminator, and whether it is longer than `limit` bytes.

    The line is not stored past the limit. Returns `None` at the end of input.
    """
    room = limit + 2 + (len(BOM) if first else 0)
    chunk = reader.readline(room)
    if not chunk:
        return None
    ended = chunk.endswith(b"\n")
    if not ended and len(chunk) == room:
        while True:
            rest = reader.readline(65536)
            if not rest or rest.endswith(b"\n"):
                return b"", True
    if ended:
        chunk = chunk[:-1]
        if chunk.endswith(b"\r"):
            chunk = chunk[:-1]
    if first and chunk.startswith(BOM):
        chunk = chunk[len(BOM) :]
    return chunk, len(chunk) > limit


def serve_stdio() -> int:
    reader = sys.stdin.buffer
    session = Session(sys.stdout.buffer)
    first = True
    try:
        while line := read_line(reader, LIMITS["max_request_bytes"], first):
            first = False
            _, record, _ = handle(*line, session)
            log(record)
    finally:
        session.close()
    return 0


def call_once(method: str, params: bytes) -> int:
    request = b'{"jsonrpc":"2.0","id":1,"method":' + json_text(method).encode("ascii")
    response, record, exit_code = handle(request + b',"params":' + params + b"}")
    sys.stdout.buffer.write(response + b"\n")
    sys.stdout.buffer.flush()
    log(record)
    return exit_code


def main(arguments: list[str]) -> int:
    if arguments == ["serve", "--stdio"]:
        return serve_stdio()
    if arguments == ["manifest"]:
        sys.stdout.buffer.write((json.dumps(manifest(), indent=2) + "\n").encode("ascii"))
        return 0
    if len(arguments) in (2, 3) and arguments[0] == "call":
        text = arguments[2] if len(arguments) == 3 else "{}"
        if text == "-":
            params = sys.stdin.buffer.read()
        else:
            params = text.encode("utf-8", "surrogateescape")
        return call_once(arguments[1], params)
    sys.stderr.write(
        f"usage: {PROGRAM} call <method> [params-json | -]\n"
        f"       {PROGRAM} serve --stdio\n"
        f"       {PROGRAM} manifest\n"
    )
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
