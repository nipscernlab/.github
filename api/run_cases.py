#!/usr/bin/env python3
"""Reference runner of the conformance cases of the nipscernlab API standard.

It starts a program over its `stdio` transport, checks the manifest against sections 9
and 10 of the standard, and runs every case of `cases.json`, section 19.

    python run_cases.py --program example -- python example.py serve --stdio

Everything after `--` is the command that starts one `stdio` session of the program.
The exit code is 0 when every check passes, 1 when one fails and 2 on a usage error.
Needs Python 3.11 or later and nothing else.
"""

from __future__ import annotations

import argparse
import base64
import json
import re
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

PROTOCOL = "nips-cern/1"
STANDARD_MAJOR = "1"

# Section 7.1: status, JSON-RPC codes and exit code.
STATUSES = {
    "INVALID_ARGUMENT": ([-32700, -32600, -32602], 10),
    "NOT_FOUND": ([-32601, -32001], 11),
    "ALREADY_EXISTS": ([-32002], 12),
    "FAILED_PRECONDITION": ([-32003], 13),
    "UNAUTHENTICATED": ([-32004], 14),
    "PERMISSION_DENIED": ([-32005], 15),
    "RESOURCE_EXHAUSTED": ([-32006], 16),
    "DEADLINE_EXCEEDED": ([-32007], 17),
    "UNAVAILABLE": ([-32008], 18),
    "UNIMPLEMENTED": ([-32009], 19),
    "INTERNAL": ([-32603], 20),
    "UNKNOWN": ([-32010], 21),
    "CANCELLED": ([-32011], 22),
    "ABORTED": ([-32012], 23),
    "OUT_OF_RANGE": ([-32013], 24),
    "DATA_LOSS": ([-32014], 25),
}
REASON_CODE = {"PARSE_ERROR": -32700, "INVALID_UTF8": -32700, "METHOD_NOT_FOUND": -32601}
REASON_CODE.update(
    dict.fromkeys(
        (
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
        ),
        -32600,
    )
)

META = [
    "request_id",
    "method",
    "api_version",
    "program",
    "program_version",
    "protocol",
    "started_at",
    "duration_us",
    "os",
    "arch",
    "trace_id",
    "span_id",
    "replayed",
]
DETAIL = ["field", "location", "expected", "received", "received_type", "hint", "docs"]
LOCATIONS = ("transport", "message", "envelope", "params", "result", "execution")
RECEIVED_TYPES = ("string", "number", "boolean", "null", "object", "array", "absent", "bytes")
MANIFEST = [
    "$schema",
    "schema_version",
    "protocol",
    "program",
    "program_version",
    "capabilities",
    "errors",
    "$defs",
    "apis",
]
EVENT = ["specversion", "id", "source", "type", "time", "data"]
EVENT_ENTRY = ["type", "version", "summary", "description", "data"]
CAPABILITIES = ["notifications", "batch", "cancellation", "idempotency", "transports", "limits"]
LIMITS = [
    "max_request_bytes",
    "max_nesting_depth",
    "max_id_string_bytes",
    "default_max_output_bytes",
    "default_timeout_ms",
]
API = [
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
]
LEVELS = ("error", "warning", "note")
COLUMN_KINDS = ("utf16CodeUnits", "unicodeCodePoints")
SIDE_EFFECTS = ("reads_filesystem", "writes_filesystem", "spawns_process", "network")

REASON = re.compile(r"[A-Z][A-Z0-9_]+[A-Z0-9]")
METHOD = re.compile(r"[a-z]+(\.[a-z]+(_[a-z]+)*)+")
MEMBER = re.compile(r"[a-z][a-z0-9_]*")
SEMVER = re.compile(
    r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(-[0-9A-Za-z.-]+)?(\+[0-9A-Za-z.-]+)?"
)
TIMESTAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z")
MISSING: Any = object()


class Failure(Exception):
    """One check that did not pass."""


def need(condition: bool, message: str) -> None:
    if not condition:
        raise Failure(message)


def is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def same(left: Any, right: Any) -> bool:
    """Equality of JSON values that keeps `1`, `1.0` and `true` apart."""
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(same(left[k], right[k]) for k in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(same(a, b) for a, b in zip(left, right, strict=True))
    return left == right


def resolve(document: Any, pointer: str) -> Any:
    """The value a JSON Pointer, RFC 6901, names in `document`, or `MISSING`."""
    value = document
    for token in pointer.split("/")[1:]:
        token = token.replace("~1", "/").replace("~0", "~")
        if isinstance(value, dict) and token in value:
            value = value[token]
        elif isinstance(value, list) and token.isdigit() and int(token) < len(value):
            value = value[int(token)]
        else:
            return MISSING
    return value


def starts_with(found: dict[str, Any], expected: list[str], what: str) -> None:
    need(
        list(found)[: len(expected)] == expected,
        f"{what} must begin with {expected}, in this order, and has {list(found)}",
    )


def hexadecimal(value: Any, size: int) -> bool:
    return (
        isinstance(value, str)
        and re.fullmatch(f"[0-9a-f]{{{size}}}", value) is not None
        and value.strip("0") != ""
    )


# --------------------------------------------------------------------------------------
# What every response must be, sections 6, 7 and 8
# --------------------------------------------------------------------------------------


def check_meta(meta: Any, request_id: Any, program: str) -> None:
    need(isinstance(meta, dict), "`meta` must be an object")
    starts_with(meta, META, "`meta`")
    need(same(meta["request_id"], request_id), "`meta.request_id` must be the `id` of the response")
    method = meta["method"]
    need(method is None or isinstance(method, str), "`meta.method` must be a string or null")
    if isinstance(method, str):
        size = len(method.encode("utf-8", "surrogatepass"))
        need(size <= 128, "`meta.method` must be cut at 128 bytes")
    version = meta["api_version"]
    need(
        version is None or (isinstance(version, str) and SEMVER.fullmatch(version) is not None),
        "`meta.api_version` must be a semantic version or null",
    )
    need(meta["program"] == program, f"`meta.program` must be `{program}`")
    need(isinstance(meta["program_version"], str), "`meta.program_version` must be a string")
    need(meta["protocol"] == PROTOCOL, f"`meta.protocol` must be `{PROTOCOL}`")
    started = meta["started_at"]
    need(
        isinstance(started, str) and TIMESTAMP.fullmatch(started) is not None,
        "`meta.started_at` must be RFC 3339 in UTC with six fractional digits and `Z`",
    )
    need(
        is_int(meta["duration_us"]) and meta["duration_us"] >= 0,
        "`meta.duration_us` must be an integer from 0 up",
    )
    need(meta["os"] in ("windows", "linux", "macos"), "`meta.os` has an unknown value")
    need(meta["arch"] in ("x86_64", "aarch64"), "`meta.arch` has an unknown value")
    need(hexadecimal(meta["trace_id"], 32), "`meta.trace_id` must be 32 hexadecimal characters")
    need(hexadecimal(meta["span_id"], 16), "`meta.span_id` must be 16 hexadecimal characters")
    need(isinstance(meta["replayed"], bool), "`meta.replayed` must be a boolean")


def check_response(line: bytes, program: str) -> dict[str, Any]:
    """One output line as a response message of the standard. Returns the message."""
    need(not line.endswith(b"\r"), "a response line must end with a line feed alone")
    try:
        message = json.loads(line.decode("utf-8"))
    except ValueError as error:
        raise Failure(f"the output line is not UTF-8 JSON: {error}") from None
    need(isinstance(message, dict), "a response must be an object")
    need(
        list(message) in (["jsonrpc", "id", "result"], ["jsonrpc", "id", "error"]),
        f"a response must have `jsonrpc`, `id` and `result` or `error`, and has {list(message)}",
    )
    need(message["jsonrpc"] == "2.0", '`jsonrpc` must be "2.0"')
    request_id = message["id"]
    need(
        request_id is None or isinstance(request_id, str) or is_int(request_id),
        "`id` must be a string, an integer or null",
    )
    if "result" in message:
        result = message["result"]
        need(isinstance(result, dict), "`result` must be an object")
        need(
            list(result) == ["data", "meta", "warnings"],
            f"`result` must have `data`, `meta` and `warnings`, and has {list(result)}",
        )
        check_meta(result["meta"], request_id, program)
        need(isinstance(result["warnings"], list), "`warnings` must be an array")
        for warning in result["warnings"]:
            need(
                isinstance(warning, dict) and list(warning) == ["reason", "message"],
                "a warning must have `reason` and `message`",
            )
            check_reason(warning["reason"])
            need(isinstance(warning["message"], str), "a warning message must be a string")
        return message
    error = message["error"]
    need(isinstance(error, dict), "`error` must be an object")
    need(
        list(error) == ["code", "message", "data"],
        f"`error` must have `code`, `message` and `data`, and has {list(error)}",
    )
    need(
        isinstance(error["message"], str) and error["message"] != "",
        "`error.message` must be a sentence",
    )
    data = error["data"]
    need(isinstance(data, dict), "`error.data` must be an object")
    need(
        list(data) == ["status", "reason", "details", "meta"],
        f"`error.data` must have `status`, `reason`, `details` and `meta`, and has {list(data)}",
    )
    status, reason = data["status"], data["reason"]
    need(status in STATUSES, f"`{status}` is not one of the sixteen statuses")
    check_reason(reason)
    code = REASON_CODE.get(reason, STATUSES[status][0][-1])
    need(
        same(error["code"], code),
        f"`code` must be {code} for {status} and {reason}, and is {error['code']}",
    )
    details = data["details"]
    need(
        isinstance(details, list) and 1 <= len(details) <= 16,
        "`details` must hold 1 to 16 detail objects",
    )
    for detail in details:
        need(isinstance(detail, dict), "a detail must be an object")
        starts_with(detail, DETAIL, "a detail")
        field = detail["field"]
        need(
            field is None or (isinstance(field, str) and (field == "" or field.startswith("/"))),
            "`field` must be a JSON Pointer or null",
        )
        need(detail["location"] in LOCATIONS, f"`{detail['location']}` is not a location")
        need(isinstance(detail["expected"], str), "`expected` must be a string")
        need(
            detail["received_type"] in RECEIVED_TYPES,
            f"`{detail['received_type']}` is not a received type",
        )
        need(isinstance(detail["hint"], str) and detail["hint"] != "", "`hint` must be a sentence")
        need(
            detail["docs"] == f"docs/ERRORS.md#{status.lower()}",
            "`docs` must be the anchor of the status in the error catalogue",
        )
    check_meta(data["meta"], request_id, program)
    return message


def is_event(line: bytes) -> bool:
    """Section 21.2: an event has `method` and no `id`."""
    try:
        message = json.loads(line.decode("utf-8"))
    except ValueError:
        return False
    return isinstance(message, dict) and "method" in message and "id" not in message


def check_events(lines: list[bytes], program: str, types: list[str]) -> None:
    """Sections 21.2 and 21.3: the form of each event of a session, and their order."""
    last, source = 0, None
    for line in lines:
        message = json.loads(line.decode("utf-8"))
        need(
            list(message) == ["jsonrpc", "method", "params"] and message["jsonrpc"] == "2.0",
            "an event must have `jsonrpc`, `method` and `params`",
        )
        need(message["method"] == f"{program}.event", f"the method must be `{program}.event`")
        event = message["params"]
        need(
            isinstance(event, dict) and list(event) == EVENT,
            f"the `params` of an event must have {EVENT}, in this order",
        )
        need(event["specversion"] == "1.0", '`specversion` must be "1.0"')
        number = event["id"]
        need(
            isinstance(number, str) and re.fullmatch(r"[1-9][0-9]*", number) is not None,
            "the `id` of an event must be a decimal number from 1 up, as a string",
        )
        need(int(number) > last, "events must come in the order of their `id`, each once")
        last = int(number)
        need(
            isinstance(event["source"], str)
            and re.fullmatch(f"/{program}/[0-9a-f]{{16}}", event["source"]) is not None,
            f"`source` must be `/{program}/` and 16 hexadecimal characters",
        )
        need(source in (None, event["source"]), "`source` must not change in a session")
        source = event["source"]
        need(event["type"] in types, f"the manifest has no event `{event['type']}`")
        need(
            isinstance(event["time"], str) and TIMESTAMP.fullmatch(event["time"]) is not None,
            "`time` must have the format of `started_at`",
        )
        need(isinstance(event["data"], dict), "the `data` of an event must be an object")


def check_reason(reason: Any) -> None:
    need(
        isinstance(reason, str) and REASON.fullmatch(reason) is not None and len(reason) <= 63,
        f"`{reason}` is not a reason: an uppercase constant of at most 63 characters",
    )


# --------------------------------------------------------------------------------------
# Sessions
# --------------------------------------------------------------------------------------


class Program:
    def __init__(self, name: str, command: list[str], timeout: float) -> None:
        self.events: list[str] = []
        self.name = name
        self.command = command
        self.timeout = timeout

    def session(self, lines: list[bytes], final_newline: bool = True) -> list[dict[str, Any]]:
        """Run one session: write the lines, close the input, read the output to the end."""
        payload = b"\n".join(lines) + (b"\n" if final_newline else b"")
        try:
            done = subprocess.run(
                self.command, input=payload, capture_output=True, timeout=self.timeout, check=False
            )
        except subprocess.TimeoutExpired:
            raise Failure(f"the session did not end within {self.timeout} s") from None
        except OSError as error:
            raise Failure(f"the program could not be started: {error}") from None
        need(done.returncode == 0, f"the session must end with exit code 0, not {done.returncode}")
        output = done.stdout
        need(output == b"" or output.endswith(b"\n"), "every response line must end with `\\n`")
        found, events = [], []
        for line in output.split(b"\n")[:-1]:
            (events if is_event(line) else found).append(line)
        subscribed = any(f"{self.name}.subscribe".encode() in line for line in lines)
        need(not events or subscribed, "an event came in a session that did not subscribe")
        check_events(events, self.name, self.events)
        need(
            len(found) == len(lines),
            f"{len(lines)} lines were sent and {len(found)} came back: one response per line",
        )
        return [check_response(line, self.name) for line in found]

    def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        """The data of one successful call."""
        request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
        message = self.session([json.dumps(request).encode("utf-8")])[0]
        if "error" in message:
            data = message["error"]["data"]
            raise Failure(f"{method} must succeed, and gave {data['status']}, {data['reason']}")
        return message["result"]["data"]


# --------------------------------------------------------------------------------------
# The manifest, sections 9 and 10
# --------------------------------------------------------------------------------------


def semver(value: Any, what: str) -> tuple[int, int, int]:
    found = SEMVER.fullmatch(value) if isinstance(value, str) else None
    if found is None:
        raise Failure(f"{what} must be a semantic version, and is {value!r}")
    return int(found[1]), int(found[2]), int(found[3])


def check_manifest(manifest: Any, program: str) -> None:
    need(isinstance(manifest, dict), "the manifest must be an object")
    wanted_members = MANIFEST + ["events"] * ("events" in manifest)
    need(
        list(manifest) == wanted_members,
        f"the manifest must have {wanted_members}, in this order, and has {list(manifest)}",
    )
    need(
        manifest["$schema"] == "https://json-schema.org/draft/2020-12/schema",
        "`$schema` must name JSON Schema 2020-12",
    )
    semver(manifest["schema_version"], "`schema_version`")
    need(manifest["protocol"] == PROTOCOL, f"`protocol` must be `{PROTOCOL}`")
    need(manifest["program"] == program, f"`program` must be `{program}`")
    need(isinstance(manifest["program_version"], str), "`program_version` must be a string")

    capabilities = manifest["capabilities"]
    need(isinstance(capabilities, dict), "`capabilities` must be an object")
    starts_with(capabilities, CAPABILITIES, "`capabilities`")
    need(
        capabilities["notifications"] is ("events" in manifest),
        "`capabilities.notifications` must be true when the manifest has `events`, and only then",
    )
    need(capabilities["batch"] is False, "`capabilities.batch` must be false")
    cancellation = capabilities["cancellation"]
    wanted = (
        {"accepted": True, "method": f"{program}.cancel"},
        {"accepted": False, "method": None},
    )
    need(cancellation in wanted, f"`capabilities.cancellation` must be one of {wanted}")
    idempotency = capabilities["idempotency"]
    need(
        isinstance(idempotency, dict) and list(idempotency) == ["accepted", "retention_s"],
        "`capabilities.idempotency` must have `accepted` and `retention_s`",
    )
    if idempotency["accepted"] is True:
        need(
            is_int(idempotency["retention_s"]) and idempotency["retention_s"] >= 86400,
            "`retention_s` must be at least 86400 when idempotency keys are accepted",
        )
    else:
        need(
            idempotency == {"accepted": False, "retention_s": None},
            "`capabilities.idempotency` must be accepted, or false with a null `retention_s`",
        )
    transports = capabilities["transports"]
    need(
        isinstance(transports, list)
        and "stdio" in transports
        and set(transports) <= {"stdio", "pipe", "http"}
        and len(set(transports)) == len(transports),
        "`transports` must list `stdio` and, when offered, `pipe` and `http`",
    )
    limits = capabilities["limits"]
    need(isinstance(limits, dict), "`capabilities.limits` must be an object")
    for name in LIMITS:
        need(
            is_int(limits.get(name)) and limits[name] > 0, f"the limit `{name}` must be an integer"
        )
    need(limits["max_id_string_bytes"] <= 256, "`max_id_string_bytes` must be at most 256")

    errors = manifest["errors"]
    need(
        isinstance(errors, dict) and list(errors) == ["statuses", "reasons", "warnings"],
        "`errors` must have `statuses`, `reasons` and `warnings`",
    )
    wanted_statuses = [
        {"status": status, "codes": codes, "exit_code": exit_code}
        for status, (codes, exit_code) in STATUSES.items()
    ]
    need(
        same(errors["statuses"], wanted_statuses),
        "`errors.statuses` must be the table of section 7.1, in its order",
    )
    catalogue: dict[str, str] = {}
    for one in errors["reasons"]:
        need(
            isinstance(one, dict) and list(one) == ["reason", "status"],
            "an entry of `errors.reasons` must have `reason` and `status`",
        )
        check_reason(one["reason"])
        need(one["status"] in STATUSES, f"`{one['status']}` is not a status")
        need(one["reason"] not in catalogue, f"the reason `{one['reason']}` is listed twice")
        catalogue[one["reason"]] = one["status"]
    need(list(catalogue) == sorted(catalogue), "`errors.reasons` must be sorted by reason")
    for warning in errors["warnings"]:
        check_reason(warning)
    need(
        errors["warnings"] == sorted(set(errors["warnings"])),
        "`errors.warnings` must be sorted, each warning once",
    )
    need(isinstance(manifest["$defs"], dict), "`$defs` must be an object")

    apis = manifest["apis"]
    need(isinstance(apis, list) and apis, "`apis` must be an array with one entry per API")
    names = [api.get("name") if isinstance(api, dict) else None for api in apis]
    need(names == sorted(set(names), key=str), "`apis` must be sorted by name, each name once")
    for wanted_name in ("list_apis", "describe", "manifest"):
        need(f"{program}.{wanted_name}" in names, f"`{program}.{wanted_name}` must be an API")
    for api in apis:
        try:
            check_api(api, manifest, catalogue)
        except Failure as failure:
            raise Failure(f"{api.get('name')}: {failure}") from None
    need(
        (f"{program}.subscribe" in names) is ("events" in manifest),
        f"`{program}.subscribe` must be an API when the program offers events, and only then",
    )
    need(f"{program}.event" not in names, f"`{program}.event` is the method of the events")
    if "events" in manifest:
        need(
            is_int(limits.get("max_queued_events")) and limits["max_queued_events"] > 0,
            "the limit `max_queued_events` must be an integer",
        )
        check_event_entries(manifest["events"])


def check_event_entries(events: Any) -> None:
    """Section 21.4: what the manifest says about each type of event."""
    need(isinstance(events, list) and events, "`events` must be an array with one entry per type")
    for one in events:
        need(
            isinstance(one, dict) and list(one) == EVENT_ENTRY,
            f"an entry of `events` must have {EVENT_ENTRY}, in this order",
        )
        need(
            isinstance(one["type"], str) and METHOD.fullmatch(one["type"]) is not None,
            "the type of an event must have the form of section 9",
        )
        semver(one["version"], f"the version of {one['type']}")
        summary = one["summary"]
        need(
            isinstance(summary, str) and summary and not summary.endswith("."),
            "the summary of an event must be one line with no full stop",
        )
        need(isinstance(one["description"], str) and one["description"], "`description` is empty")
        need(
            isinstance(one["data"], dict) and one["data"].get("type") == "object",
            "the `data` of an event must have an object schema",
        )
    types = [one["type"] for one in events]
    need(types == sorted(set(types)), "`events` must be sorted by type, each once")


def check_api(api: dict[str, Any], manifest: dict[str, Any], catalogue: dict[str, str]) -> None:
    need(list(api) == API, f"an API entry must have {API}, in this order, and has {list(api)}")
    name = api["name"]
    need(
        isinstance(name, str) and METHOD.fullmatch(name) is not None,
        "the name must have the form `namespace.verb_noun` of section 9",
    )
    need(not name.startswith("rpc."), "the namespace `rpc` is never used")
    version = semver(api["version"], "`version`")
    summary = api["summary"]
    need(
        isinstance(summary, str) and summary and "\n" not in summary and not summary.endswith("."),
        "`summary` must be one line with no full stop",
    )
    need(isinstance(api["description"], str) and api["description"], "`description` is empty")
    for side in ("params", "result"):
        need(isinstance(api[side], dict), f"`{side}` must be a JSON Schema object")
    params = api["params"]
    if "$ref" in params:
        params = resolve(manifest, params["$ref"].removeprefix("#"))
    need(
        isinstance(params, dict)
        and params.get("type") == "object"
        and params.get("additionalProperties") is False,
        "the parameter schema must be an object schema that rejects unknown fields",
    )
    for member in params.get("properties", {}):
        need(
            MEMBER.fullmatch(member) is not None,
            f"the parameter `{member}` must be lowercase with words joined by `_`",
        )
    for pair in api["errors"]:
        need(
            isinstance(pair, dict) and list(pair) == ["status", "reason"],
            "an entry of `errors` must have `status` and `reason`",
        )
        need(
            catalogue.get(pair["reason"]) == pair["status"],
            f"the pair {pair['status']}, {pair['reason']} is not in the catalogue of the manifest",
        )
    effects = api["side_effects"]
    need(
        effects == ["none"]
        or (
            isinstance(effects, list)
            and effects
            and set(effects) <= set(SIDE_EFFECTS)
            and len(set(effects)) == len(effects)
        ),
        f'`side_effects` must be ["none"] or some of {list(SIDE_EFFECTS)}',
    )
    need(isinstance(api["idempotent"], bool), "`idempotent` must be a boolean")
    stability = api["stability"]
    need(stability in ("experimental", "stable", "deprecated"), f"`{stability}` is not a stability")
    need(
        (version[0] == 0) == (stability == "experimental"),
        "an experimental API has a version below 1.0.0, and every other one from 1.0.0 on",
    )
    deprecation = api["deprecation"]
    if stability == "deprecated":
        need(
            isinstance(deprecation, dict)
            and list(deprecation) == ["since", "removal_not_before", "replacement"],
            "`deprecation` must have `since`, `removal_not_before` and `replacement`",
        )
    else:
        need(deprecation is None, "`deprecation` must be null unless the API is deprecated")
    need(isinstance(api["since"], str) and api["since"], "`since` must be a version")
    for limit in ("timeout_ms", "max_output_bytes"):
        need(is_int(api[limit]) and api[limit] > 0, f"`{limit}` must be an integer above 0")
    result = api["result"]
    if "$ref" in result:
        result = resolve(manifest, result["$ref"].removeprefix("#"))
    check_outcome_schema(result)
    examples = api["examples"]
    need(isinstance(examples, list) and examples, "an API needs at least one example")
    for example in examples:
        need(isinstance(example, dict), "an example must be an object")
        need(
            isinstance(example.get("description"), str)
            and isinstance(example.get("params"), dict)
            and isinstance(example.get("vary"), list),
            "an example needs `description`, `params` and `vary`",
        )
        need(
            ("result" in example) != ("error" in example),
            "an example has either `result` or `error`",
        )
        if "error" in example:
            need(
                isinstance(example["error"], dict)
                and list(example["error"]) == ["status", "reason"],
                "the `error` of an example must have `status` and `reason`",
            )
        else:
            check_outcome(example["result"], list(params.get("properties", {})))


def check_outcome_schema(schema: Any) -> None:
    """Section 6: `succeeded`, `diagnostics` and `files` have one meaning and are required."""
    if not isinstance(schema, dict):
        return
    members = schema.get("properties", {})
    kinds = {"succeeded": "boolean", "diagnostics": "object", "files": "array"}
    for name, kind in kinds.items():
        if name in members:
            need(name in schema.get("required", []), f"`{name}` must be required in the result")
            rule = members[name]
            need(
                isinstance(rule, dict) and ("$ref" in rule or rule.get("type") == kind),
                f"`{name}` must be of type {kind} in the result schema",
            )
    need(
        "diagnostics" not in members or "succeeded" in members,
        "an API with `diagnostics` must have `succeeded` too",
    )


def check_outcome(data: Any, params: list[str]) -> None:
    """Sections 6 and 11.1: the form of the outcome, the diagnostics and the files."""
    if not isinstance(data, dict):
        return
    if "succeeded" in data:
        need(isinstance(data["succeeded"], bool), "`succeeded` must be a boolean")
    if "diagnostics" in data:
        levels = check_diagnostics(data["diagnostics"], params)
        need(
            data.get("succeeded") is ("error" not in levels),
            "`succeeded` must be false when a diagnostic is an error, and only then",
        )
    for one in data.get("files", []):
        need(
            isinstance(one, dict) and list(one) == ["path", "base", "kind"],
            "an entry of `files` must have `path`, `base` and `kind`",
        )
        need(isinstance(one["kind"], str) and one["kind"] != "", "`kind` must name what it is")
        need(isinstance(one["path"], str) and one["path"] != "", "`path` must be a path")
        if one["base"] is not None:
            check_relative(one["path"], one["base"], params)


def check_relative(path: Any, base: Any, params: list[str]) -> None:
    need(
        base == "PROGRAM" or base in params,
        f"the base `{base}` must be a parameter of the API or `PROGRAM`",
    )
    need(
        isinstance(path, str)
        and "\\" not in path
        and re.match(r"/|[A-Za-z][A-Za-z0-9+.-]*:", path) is None,
        f"`{path}` must be a relative path with `/`, because it has a base",
    )


def check_diagnostics(log: Any, params: list[str]) -> list[str]:
    """Section 6.2: a SARIF log with one run. Returns the levels of its results."""
    need(
        isinstance(log, dict) and log.get("version") == "2.1.0",
        "`diagnostics` must be a SARIF 2.1.0 log",
    )
    runs = log.get("runs")
    need(
        isinstance(runs, list) and len(runs) == 1 and isinstance(runs[0], dict),
        "`diagnostics` must have exactly one run",
    )
    run = runs[0]
    for name in ("name", "version"):
        need(
            isinstance(resolve(run, f"/tool/driver/{name}"), str),
            f"the run must have `tool.driver.{name}`",
        )
    need(isinstance(run.get("language"), str), "the run must have `language`")
    results = run.get("results")
    need(isinstance(results, list), "the run must have `results`, even when empty")
    bases = run.get("originalUriBaseIds", {})
    levels = []
    for one in results:
        need(isinstance(one, dict), "a diagnostic must be an object")
        need(one.get("level") in LEVELS, f"`level` must be one of {LEVELS}")
        levels.append(one["level"])
        need(isinstance(resolve(one, "/message/text"), str), "a diagnostic needs `message.text`")
        places = one.get("locations")
        need(
            isinstance(places, list) and len(places) <= 1,
            "`locations` must be an array with at most one location",
        )
        for place in places:
            check_place(place, run, bases, params)
    return levels


def check_place(place: Any, run: dict[str, Any], bases: Any, params: list[str]) -> None:
    """The file a diagnostic names, and its line and column when they are known."""
    uri = resolve(place, "/physicalLocation/artifactLocation/uri")
    need(isinstance(uri, str), "a location must name its file in `artifactLocation.uri`")
    base = resolve(place, "/physicalLocation/artifactLocation/uriBaseId")
    if base is MISSING:
        need(uri.startswith("file:"), "a `uri` with no `uriBaseId` must be a `file:` URI")
    else:
        check_relative(uri, base, params)
        need(
            isinstance(bases, dict)
            and isinstance(bases.get(base), dict)
            and "description" in bases[base]
            and "uri" not in bases[base],
            f"`originalUriBaseIds` must describe `{base}`, with no `uri`",
        )
    region = resolve(place, "/physicalLocation/region")
    if region is MISSING:
        return
    line = resolve(region, "/startLine")
    need(is_int(line) and line >= 1, "`startLine` must be an integer from 1 up")
    column = resolve(region, "/startColumn")
    if column is not MISSING:
        need(is_int(column) and column >= 1, "`startColumn` must be an integer from 1 up")
        need(run.get("columnKind") in COLUMN_KINDS, "a run with columns must have `columnKind`")


def check_discovery(program: Program, manifest: dict[str, Any]) -> None:
    """Section 9: `list_apis` and `describe` say what the manifest says."""
    listed = program.call(f"{program.name}.list_apis")
    names = ("name", "version", "summary", "stability")
    wanted = {"apis": [{name: api[name] for name in names} for api in manifest["apis"]]}
    need(same(listed, wanted), "`list_apis` must list every API of the manifest, sorted by name")
    requests = [
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": index,
                "method": f"{program.name}.describe",
                "params": {"api": api["name"]},
            }
        ).encode("utf-8")
        for index, api in enumerate(manifest["apis"])
    ]
    for api, message in zip(manifest["apis"], program.session(requests), strict=True):
        need(
            "result" in message and same(message["result"]["data"], api),
            f"`describe` of {api['name']} must return its manifest entry",
        )


# --------------------------------------------------------------------------------------
# The cases, section 19
# --------------------------------------------------------------------------------------


def fill(value: Any, names: dict[str, str]) -> Any:
    """Replace `{program}` and `{uuid1}` to `{uuid9}` in every string of a JSON value."""
    if isinstance(value, str):
        for name, text in names.items():
            value = value.replace("{" + name + "}", text)
        return value
    if isinstance(value, list):
        return [fill(one, names) for one in value]
    if isinstance(value, dict):
        return {fill(key, names): fill(one, names) for key, one in value.items()}
    return value


def run_case(case: dict[str, Any], program: Program) -> None:
    names = {"program": program.name}
    names.update({f"uuid{number}": str(uuid.uuid4()) for number in range(1, 10)})
    sessions: list[list[bytes]] = []
    for line in case["send"]:
        if "text" in line:
            data = fill(line["text"], names).encode("utf-8")
        else:
            data = base64.b64decode(line["base64"], validate=True)
        need(b"\n" not in data, "a line of a case cannot hold a line feed")
        if line.get("new_session") or not sessions:
            sessions.append([])
        sessions[-1].append(data)
    sent = sum(len(lines) for lines in sessions)
    need(len(case["expect"]) == sent, "a case needs one `expect` entry per line sent")
    responses: list[dict[str, Any]] = []
    for lines in sessions:
        last = lines is sessions[-1]
        responses += program.session(lines, case.get("final_newline", True) or not last)
    for number, (expected, response) in enumerate(zip(case["expect"], responses, strict=True), 1):
        for where, value in fill(expected.get("equal", {}), names).items():
            found = resolve(response, where)
            shown = "nothing" if found is MISSING else json.dumps(found)
            need(
                found is not MISSING and same(found, value),
                f"line {number}: {where} must be {json.dumps(value)}, and is {shown}",
            )
        for where in expected.get("absent", []):
            need(resolve(response, where) is MISSING, f"line {number}: {where} must not exist")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--program", required=True, help="the name of the program, lowercase")
    parser.add_argument(
        "--cases", type=Path, default=Path(__file__).with_name("cases.json"), help="the cases file"
    )
    parser.add_argument("--timeout", type=float, default=30.0, help="seconds for one session")
    parser.add_argument("--only", help="run only the case with this id")
    parser.add_argument("command", nargs="+", help="after `--`, the command of a stdio session")
    arguments = parser.parse_args()

    document = json.loads(arguments.cases.read_text(encoding="utf-8"))
    major = str(document.get("standard", "")).split(".")[0]
    if major != STANDARD_MAJOR:
        print(f"the cases are of standard {document.get('standard')}, and this runner reads 1.x")
        return 2
    program = Program(arguments.program, arguments.command, arguments.timeout)
    passed = failed = skipped = 0

    def report(name: str, check: Any) -> bool:
        nonlocal passed, failed
        try:
            check()
        except Failure as failure:
            failed += 1
            print(f"FAIL  {name}: {failure}")
            return False
        passed += 1
        if not arguments.only:
            print(f"ok    {name}")
        return True

    manifest: dict[str, Any] = {}

    def read_manifest() -> None:
        manifest.update(program.call(f"{program.name}.manifest"))
        check_manifest(manifest, program.name)
        program.events = [one["type"] for one in manifest.get("events", [])]

    if not report("the manifest, sections 9 and 10", read_manifest):
        print("The manifest could not be read or is not valid, so no case was run.")
        return 1
    if not arguments.only:
        report(
            "list_apis and describe agree with the manifest",
            lambda: check_discovery(program, manifest),
        )
    accepted = manifest["capabilities"]["idempotency"]["accepted"]
    offered = {"idempotency" if accepted else "no_idempotency"}
    offered.add("events" if manifest["capabilities"]["notifications"] else "no_events")
    seen: set[str] = set()
    for case in document["cases"]:
        if case["id"] in seen:
            print(f"the case id `{case['id']}` is used twice in the cases file")
            return 2
        seen.add(case["id"])
        if arguments.only and case["id"] != arguments.only:
            continue
        if not set(case.get("requires", [])) <= offered:
            skipped += 1
            print(f"skip  {case['id']}: needs {', '.join(case['requires'])}")
            continue
        report(f"{case['id']} ({case['rule']})", lambda case=case: run_case(case, program))
    print(f"{passed} passed, {failed} failed, {skipped} skipped, standard {document['standard']}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
