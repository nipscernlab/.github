# nipscernlab API standard

Version 1.2.0. It takes effect when this file is merged. A program that already offers an API follows it from the next time someone works on that API, and no date is fixed.

This document is the laboratory API standard that principle 7 of the [guidelines](GUIDELINES.md) refers to. It applies to every program that offers an API to another program: an interface, a script, a test bench or a coding agent. It is normative. A program implements exactly what it says, and anything that breaks it fails in CI. The words MUST, MUST NOT, SHOULD and MAY are used as in RFC 2119.

The standard names no program. Every example uses an invented program, `example`, with three invented APIs, `items.get`, `items.create` and `items.build`. That program is written out in `api/example.py`, section 19. Section 20 lists the external specifications each part follows.

## 1. Principles

1. Every request gets exactly one response, success or error. No code path ends in silence, in an unhandled failure or in a partial response.
2. Every error says what was expected, what arrived, where, why and what to do. A caller, a person or an agent, corrects the request from the error alone.
3. Every response carries the execution metadata, `meta`.
4. The manifest is generated from the code and says everything a caller needs. A caller reads the manifest instead of experimenting.
5. Every rule here is checked by a test. A rule that no test holds is not part of a program's conformance.

## 2. Protocol and versions

Four things have a version, and they move separately.

| What | Form | Changes when |
|---|---|---|
| This standard | Semantic version, `1.2.0` | By pull request to this repository. |
| The protocol | `nips-cern/1`, in `meta.protocol` and in the manifest | The name is the same in every program. The number after the slash is the major version of this standard. It changes only when a message shape changes in a way that breaks a caller: a member removed, a type changed, a status added or removed, the code table changed. |
| Each API | Semantic version | MAJOR: a parameter or output member removed or renamed, a type changed, an optional parameter made required. MINOR: an optional parameter or an output member added. PATCH: a fix that changes no schema. |
| The manifest | `schema_version`, semantic, `1.1.0` | The same rules, applied to the shape of the manifest. |

The version of the program itself is reported in `meta.program_version`.

Adding an API, a reason, a warning, a member of `meta` or a member of `result.data` breaks no caller. Callers MUST ignore members of `meta` and of `result.data` they do not know.

## 3. Deviations from JSON-RPC 2.0

A request is a [JSON-RPC 2.0](https://www.jsonrpc.org/specification) message. The standard follows that specification except where this table says otherwise.

| JSON-RPC 2.0 | This standard | Why |
|---|---|---|
| A request without `id` is a notification and gets no response. | Notifications are not accepted. A message without `id` receives an error with `id: null`, reason `NOTIFICATION_NOT_ACCEPTED`. | Every call needs a response. |
| `id` may be `null`. | `id` is a string or an integer. `null` is refused with reason `INVALID_ID`. | A `null` id cannot be told apart from the `id: null` of an error found before the id was read. |
| `params` may be an array. | `params` is an object or absent. | Named parameters only, validated against a schema that accepts no unknown field. |
| An array of requests is a batch. | Batches are not accepted. An array receives one error with `id: null`, status `UNIMPLEMENTED`, reason `BATCH_NOT_SUPPORTED`. | A caller that wants several results sends several requests. One response per request keeps every transport simple. |
| Unknown members and repeated member names are not addressed. | Both are refused. | One unambiguous reading of every message. |
| `error.data` is free. | `error.data` has a fixed shape, section 7. | Callers depend on its content. |

A program sends responses only, with one exception: a program that offers events sends them, as notifications, to a caller that subscribed, section 21. It never sends a request to its caller.

## 4. Transport

The part of a program that implements this standard does not depend on a transport. It receives the bytes of one request message and returns the bytes of one response message. It never returns nothing and never returns more than one message. A transport only moves those bytes, and it changes neither the envelope nor the APIs. An event is not a response, and section 21 says how it travels.

- A message is UTF-8 encoded JSON text, RFC 8259, without a byte order mark.
- A response is returned for any input bytes, including bytes that are not UTF-8, are not JSON or exceed a limit.
- A response never contains a raw line break.

There are three transports. Every program offers `stdio`, and a program MAY also offer `pipe` and `http`. No other transport is allowed. A raw TCP connection is not a transport, because it can neither be limited to one user nor carry a credential outside the message. The manifest lists the transports a program offers.

### 4.1 `stdio`

Standard input and output, one message per line.

- Each request is one line of standard input, terminated by `\n`. A `\r` immediately before `\n` is removed. A last line without terminator is still a request.
- One byte order mark at the very start of the input is skipped. At the start of any later line it is part of the message and gets `PARSE_ERROR`.
- Every line, an empty line included, receives exactly one response line. An empty line receives `PARSE_ERROR`.
- Each response is one line of standard output, terminated by `\n` on every platform.
- Only protocol goes to standard output. Everything else, logs included, goes to standard error.
- A line longer than `max_request_bytes` is refused with `REQUEST_TOO_LARGE` and `id: null`. The transport stops storing the line at the limit, discards the rest up to the next `\n`, answers, and continues with the next line.
- Without the cancellation capability of section 12, requests are served one at a time, and responses come in the order of the requests.
- At the end of input the session answers every complete line and ends with exit code 0.

### 4.2 `pipe`

A named pipe on Windows and a Unix domain socket elsewhere, for calls to a program that is already running.

- The framing is that of `stdio`: one message per line in each direction, and nothing else on the channel. Every rule of 4.1 about lines applies to each connection.
- The pipe is created so that only the user who runs the program can open it.
- The program's contract says how the name of the pipe is formed.

### 4.3 `http`

One call per HTTP exchange, for calls from another machine.

- A request is a `POST` to the one URL of the API, with `Content-Type: application/json` and one request message as the body. The answer has one response message as the body, with the same content type.
- The HTTP status is 200 whenever the body is a response message, with one exception: 401 when the status is `UNAUTHENTICATED`. A caller reads the outcome from the message, never from the HTTP status.
- An HTTP request that is not a `POST` to that URL is not a call. It gets HTTP 404 or 405 and no message.
- Every request carries `Authorization: Bearer <token>`, RFC 6750. Section 15 says what the token is and where it lives.
- By default the program listens on the loopback interface only. Listening on another interface is a setting the user turns on, and then the connection runs over TLS or inside a private network that encrypts the traffic between the machines.
- A body longer than `max_request_bytes` is refused with `REQUEST_TOO_LARGE` and `id: null`. The transport stops reading at the limit.

## 5. The request

```json
{"jsonrpc": "2.0", "id": 1, "method": "items.get", "params": {"name": "alpha"}}
```

| Member | Required | Rule |
|---|---|---|
| `jsonrpc` | yes | Exactly the string `"2.0"`. |
| `id` | yes | A string of 1 to `max_id_string_bytes` bytes, or an integer from -9007199254740991 to 9007199254740991 written without fraction or exponent. It is echoed unchanged in the response. |
| `method` | yes | A string. Registered names follow section 9. |
| `params` | no | An object. Absent is equivalent to `{}`. `null`, arrays and scalars are refused. |

No other member is accepted. Any other member is refused with `UNKNOWN_MEMBER`.

### 5.1 Request metadata

`params` MAY carry one member that is not a parameter of the API: `_meta`, an object with what the protocol itself needs to know about the call. The program takes it out before it validates the parameters.

```json
{"jsonrpc": "2.0", "id": 2, "method": "items.create", "params": {
  "name": "beta",
  "_meta": {
    "client": {"name": "notebook", "version": "2.3.0"},
    "idempotency_key": "8e03978e-40d5-43e8-bc93-6894a57f9324",
    "traceparent": "00-0af7651916cd43dd8448eb211c80319c-00f067aa0ba902b7-01"
  }
}}
```

| Key | Form | Use |
|---|---|---|
| `client` | An object with exactly `name` and `version`, two strings of 1 to 64 bytes | Who is calling, section 15. |
| `idempotency_key` | A UUID, RFC 9562, written as 36 characters with lowercase letters | Section 13. |
| `traceparent` | A string | Section 14. |
| `tracestate` | A string of at most 512 bytes | Section 14. |

Every key is optional, and no other key is accepted. A caller SHOULD send `client`. On the command line, `_meta` goes inside the parameters like any other member.

### 5.2 Order of validation

A program checks a message in this order and answers with the first problem found, so that two programs answer the same broken message the same way.

1. Credential, on `http` only: no credential gives `MISSING_CREDENTIAL`, and one the program does not know gives `INVALID_CREDENTIAL`.
2. Size: more than `max_request_bytes` gives `REQUEST_TOO_LARGE`.
3. Encoding: bytes that are not UTF-8 give `INVALID_UTF8`.
4. Nesting: arrays and objects nested deeper than `max_nesting_depth` give `NESTING_TOO_DEEP`. The depth is counted on the text, before it is parsed: the largest number of `[` and `{` open at the same time outside strings. A request without `params` has depth 1.
5. Syntax: text that is not one JSON value gives `PARSE_ERROR`.
6. Shape: an array gives `BATCH_NOT_SUPPORTED`. Any other value that is not an object gives `NOT_AN_OBJECT`.
7. A member name repeated in any object of the message, at any depth, gives `DUPLICATE_MEMBER`.
8. `id`: absent gives `NOTIFICATION_NOT_ACCEPTED`, and invalid gives `INVALID_ID`. With the cancellation capability, an `id` that is queued or running gives `ID_IN_FLIGHT`. Up to this step the response carries `id: null`. From the next step on it carries the received `id`.
9. `jsonrpc`: absent or different from `"2.0"` gives `INVALID_JSONRPC_VERSION`.
10. `method`: absent gives `MISSING_METHOD`, and not a string gives `INVALID_METHOD_TYPE`.
11. `params`: present and not an object gives `PARAMS_NOT_OBJECT`.
12. Other members: any gives `UNKNOWN_MEMBER`.
13. Method: a name that is not registered gives `METHOD_NOT_FOUND`, with the closest registered names, 7.3.
14. Permission: a method the credential may not call gives `METHOD_NOT_PERMITTED`, section 15.
15. Request metadata, checked in this order. `_meta` that is not an object gives `INVALID_TYPE`. A key that 5.1 does not list gives `UNKNOWN_FIELD`. `client` that is not an object gives `INVALID_TYPE`, and a `client` object in any other form than that of 5.1 gives `INVALID_VALUE`. `idempotency_key` that is not a string gives `INVALID_TYPE`, and a string that is not a UUID in the form of 5.1 gives `INVALID_VALUE`. A well-formed `idempotency_key` sent to a program without that capability gives `IDEMPOTENCY_NOT_SUPPORTED`. The two trace keys never refuse a call, section 14.
16. Parameters: validation against the parameter schema gives `UNKNOWN_FIELD`, `MISSING_FIELD`, `INVALID_TYPE` or `INVALID_VALUE`. `INVALID_TYPE` is a value of a JSON type the schema does not accept in that place, and `INVALID_VALUE` is a value of an accepted type that the schema refuses for another reason. When the parameters have problems of more than one of these reasons, the error carries the first of them in the order given here, and `details` lists every problem of that reason and of no other.
17. Idempotency key: a key already bound to a different request gives `IDEMPOTENCY_KEY_REUSED`. A key whose execution is still running gives `IDEMPOTENCY_KEY_IN_FLIGHT`. A key whose outcome was lost gives `IDEMPOTENCY_OUTCOME_UNKNOWN`. A key whose execution has ended returns the stored outcome, and the last two steps do not run. Section 13.
18. Execution: with the cancellation capability, a full queue gives `QUEUE_FULL`, section 12. A program at its bound of abandoned calls gives `TOO_MANY_ABANDONED_WORKERS`, section 11. Otherwise the API runs under its deadline. An unhandled failure gives `PANIC`, and an overrun gives `TIMEOUT`.
19. Output: `result.data` with more bytes than the API's `max_output_bytes`, counted on the JSON text the response would carry, gives `RESPONSE_TOO_LARGE`.

## 6. The success response

```json
{"jsonrpc": "2.0", "id": 1, "result": {
  "data": {"name": "alpha", "size": 3},
  "meta": {"...": "section 8"},
  "warnings": []
}}
```

| Member | Rule |
|---|---|
| `result.data` | The output of the API, described by its result schema in the manifest. |
| `result.meta` | Always present, section 8. |
| `result.warnings` | Always present, possibly empty. Each warning is `{"reason": "UPPERCASE_CONSTANT", "message": "a sentence"}`. A warning never replaces an error. |

Members are serialised in the order shown, so that responses are deterministic apart from time, duration and trace identifiers. The warnings of the API come first, in the order the API produced them, and the warnings of this standard after them.

A warning is about the call. What a compiler or a checker says about the content of a file is not a warning of the call and goes in `data`, section 6.2.

### 6.1 Work that ends badly

An API that did its work and found a problem in what it was given returns a success response. A source that does not compile is the example: the compiler ran, and its answer is that the source has errors. The error response of section 7 is for a call that could not do its work: a bad parameter, a file that does not exist, a deadline.

An API whose work can end badly in this sense has the member `succeeded` in its output, a boolean that is always present. `false` means that the call ran and its outcome is negative. The name is used for nothing else, and `<program> call` ends with exit code 3 when it is `false`, section 17.

### 6.2 Diagnostics

An API that reports problems in the content of a file returns them in the member `diagnostics`, always present, together with `succeeded`. Its value is a log in SARIF 2.1.0, the OASIS format for the results of compilers and checkers, with one run and the members below, so that a program that reads SARIF reads it as it is.

```json
{"succeeded": false,
 "diagnostics": {
   "version": "2.1.0",
   "runs": [{
     "tool": {"driver": {"name": "example", "version": "1.1.0"}},
     "language": "en",
     "columnKind": "unicodeCodePoints",
     "originalUriBaseIds": {"source_dir": {"description": {"text": "The folder sent in `source_dir`."}}},
     "results": [{
       "ruleId": "ITM001",
       "level": "error",
       "message": {"text": "The size `x` is not a whole number."},
       "locations": [{"physicalLocation": {
         "artifactLocation": {"uri": "parts/list.txt", "uriBaseId": "source_dir"},
         "region": {"startLine": 2, "startColumn": 6}}}]
     }]
   }]
 },
 "files": []}
```

| Member of the run | Rule |
|---|---|
| `tool.driver` | `name` and `version` of the program that found the problems. It is another program when this one only passes on what a tool said. |
| `language` | The language of every `message.text`, as a tag of RFC 5646. Always present. |
| `columnKind` | `utf16CodeUnits` or `unicodeCodePoints`, what a column counts. Present when any result has a column. |
| `originalUriBaseIds` | One entry for each `uriBaseId` used, with a `description` and no `uri`, because the folder is a local path the caller already knows. Present when any result has a `uriBaseId`. |
| `results` | One entry per problem, in the order the program found them. Empty when there is none. |

| Member of a result | Rule |
|---|---|
| `ruleId` | The stable name of the kind of problem. Present when the program has one. It never changes with the text and is never reused for another problem. A caller decides from it, never from the text. |
| `level` | `error`, `warning` or `note`. Always present. |
| `message.text` | The text for a person. Its wording may change in any release. |
| `locations` | Zero or one location. It is empty when the problem belongs to no file. |

- A location always names its file, in `artifactLocation`, because the line may be of a file the caller did not write. `uri` is a relative path with `/` and its `uriBaseId`, or an absolute `file:` URI, by the rules of section 11.1.
- `region` is present when the line is known, with `startLine` counted from 1. `startColumn` is present only when the program knows the column. Without it the region is the whole line. SARIF gives an absent `startColumn` the value 1, so a program that does not know the column leaves it out and never writes 1 in its place.
- `succeeded` is `false` when at least one result has the level `error`, and only then.
- A program MAY limit how many results it returns. It then keeps every `error` before any other level, keeps the order among those that stay, and adds the warning `DIAGNOSTICS_OMITTED`, whose message says how many were left out.
- A program MAY add other members that SARIF defines, such as `tool.driver.rules` with a `helpUri` for each `ruleId`. It adds none that SARIF does not define.

An API that has these texts in more than one language takes an optional parameter `language`, whose schema lists the tags it accepts. Absent means the default the schema states. The parameter changes the texts of the result only: `error.message`, `hint` and every other text of this standard are in English.

### 6.3 Files written

An API that writes files for its caller lists them in the member `files` of its output, always present, one entry per file, in the order they were written:

| Member | Rule |
|---|---|
| `path`, `base` | Where the file is, section 11.1. |
| `kind` | What the file is, one of the names the result schema lists, such as `item_list`. |

The list has every file that is there when the call returns and that the caller may use. A temporary file is not in it. The `description` of the API says what is left in the folder after an error response and after `"succeeded": false`.

## 7. The error response

```json
{"jsonrpc": "2.0", "id": 1, "error": {
  "code": -32602,
  "message": "Invalid params for items.get: missing field `name`.",
  "data": {
    "status": "INVALID_ARGUMENT",
    "reason": "MISSING_FIELD",
    "details": [{"field": "/name", "location": "params", "expected": "string",
                 "received": null, "received_type": "absent",
                 "hint": "Add `name`, as in {\"name\":\"alpha\"}.",
                 "docs": "docs/ERRORS.md#invalid_argument"}],
    "meta": {"...": "section 8"}
  }
}}
```

| Member | Rule |
|---|---|
| `error.code` | An integer, fixed by `status` and `reason` through the table in 7.1. |
| `error.message` | One or more sentences in English: what was expected, what arrived, where, why and what to do, as far as they apply. It names the method when the method is known. |
| `error.data.status` | One of the sixteen statuses of 7.1. A caller decides what to do from the status, not from the number. |
| `error.data.reason` | An uppercase constant, 7.2. |
| `error.data.details` | An array of 1 to 16 detail objects, 7.3. It is never empty. |
| `error.data.meta` | Always present, section 8. |

`data` has exactly those four members.

### 7.1 Statuses and the code table

`status` is one of the sixteen error codes of `google.rpc.Code`, the canonical codes of Google APIs and gRPC, with the meaning they have there. No status is added and none is left out, so a caller that already knows them learns nothing new.

The JSON-RPC `code` is fixed by this table and by nothing else. The five codes JSON-RPC defines are used for the reasons listed. Every other error uses one code per status.

| `status` | `reason` | `code` | Exit code |
|---|---|---|---|
| `INVALID_ARGUMENT` | `PARSE_ERROR`, `INVALID_UTF8` | -32700 | 10 |
| `INVALID_ARGUMENT` | `NOT_AN_OBJECT`, `DUPLICATE_MEMBER`, `NOTIFICATION_NOT_ACCEPTED`, `INVALID_ID`, `ID_IN_FLIGHT`, `INVALID_JSONRPC_VERSION`, `MISSING_METHOD`, `INVALID_METHOD_TYPE`, `PARAMS_NOT_OBJECT`, `UNKNOWN_MEMBER` | -32600 | 10 |
| `INVALID_ARGUMENT` | every other reason | -32602 | 10 |
| `NOT_FOUND` | `METHOD_NOT_FOUND` | -32601 | 11 |
| `NOT_FOUND` | every other reason | -32001 | 11 |
| `ALREADY_EXISTS` | any | -32002 | 12 |
| `FAILED_PRECONDITION` | any | -32003 | 13 |
| `UNAUTHENTICATED` | any | -32004 | 14 |
| `PERMISSION_DENIED` | any | -32005 | 15 |
| `RESOURCE_EXHAUSTED` | any | -32006 | 16 |
| `DEADLINE_EXCEEDED` | any | -32007 | 17 |
| `UNAVAILABLE` | any | -32008 | 18 |
| `UNIMPLEMENTED` | any | -32009 | 19 |
| `INTERNAL` | any | -32603 | 20 |
| `UNKNOWN` | any | -32010 | 21 |
| `CANCELLED` | any | -32011 | 22 |
| `ABORTED` | any | -32012 | 23 |
| `OUT_OF_RANGE` | any | -32013 | 24 |
| `DATA_LOSS` | any | -32014 | 25 |

JSON-RPC 2.0 reserves -32000 to -32099 for server errors defined by the implementation, and this table is that definition. Codes from -32015 to -32099 are not used.

### 7.2 Reasons

A reason identifies the exact failure within a status. It matches `[A-Z][A-Z0-9_]+[A-Z0-9]`, has at most 63 characters and belongs to exactly one status. The same failure always has the same reason, and a reason is never reused for a different failure. A warning reason follows the same rules.

The reasons this standard defines are common to every program:

| Status | Common reasons |
|---|---|
| `INVALID_ARGUMENT` | The reasons in the first two rows of 7.1, and `MISSING_FIELD`, `UNKNOWN_FIELD`, `INVALID_TYPE`, `INVALID_VALUE`, `INVALID_PAGE_TOKEN`, `IDEMPOTENCY_KEY_REUSED`. |
| `NOT_FOUND` | `METHOD_NOT_FOUND`, `API_NOT_FOUND`, `EVENT_TYPE_NOT_FOUND`. |
| `UNAUTHENTICATED` | `MISSING_CREDENTIAL`, `INVALID_CREDENTIAL`. |
| `PERMISSION_DENIED` | `METHOD_NOT_PERMITTED`. |
| `UNIMPLEMENTED` | `BATCH_NOT_SUPPORTED`, `IDEMPOTENCY_NOT_SUPPORTED`, `EVENTS_NOT_ON_TRANSPORT`. |
| `RESOURCE_EXHAUSTED` | `REQUEST_TOO_LARGE`, `NESTING_TOO_DEEP`, `RESPONSE_TOO_LARGE`, `QUEUE_FULL`. |
| `DEADLINE_EXCEEDED` | `TIMEOUT`. |
| `UNAVAILABLE` | `TOO_MANY_ABANDONED_WORKERS`. |
| `INTERNAL` | `PANIC`. |
| `UNKNOWN` | `IDEMPOTENCY_OUTCOME_UNKNOWN`. |
| `CANCELLED` | `CALL_CANCELLED`. |
| `ABORTED` | `IDEMPOTENCY_KEY_IN_FLIGHT`. |

The common warnings are `TRACEPARENT_IGNORED` and `TRACESTATE_IGNORED`, section 14, and `DIAGNOSTICS_OMITTED`, section 6.2.

Every program keeps an error catalogue, `docs/ERRORS.md`, with every status, reason and warning it can return, the common ones included. An API declares in the manifest every `{status, reason}` pair its own code may return. A pair that is returned without being declared is a defect.

### 7.3 Details

Every detail object has these members, always present, in this order.

| Member | Rule |
|---|---|
| `field` | Where the problem is, as a JSON Pointer, RFC 6901, relative to `location`: `/name`, `/filter/start`, `/items/3`, `/_meta/client`. `null` when the problem is not about one member. |
| `location` | `transport` (what the transport carries outside the message, such as an HTTP header), `message` (the raw bytes), `envelope` (the request members), `params`, `result` (the output of the API) or `execution` (running the call). |
| `expected` | A short description of what was expected: `"string"`, `"an integer from 1 to 100"`, `"at most 1048576 bytes"`. |
| `received` | The value received, when its JSON text has at most 256 bytes. Otherwise `null`. `null` also when nothing was received. A path the caller sent is a value like any other and is echoed. A credential is never echoed. |
| `received_type` | `string`, `number`, `boolean`, `null`, `object`, `array`, `absent` when nothing was received, or `bytes` when it was not JSON. |
| `hint` | What to do, in one sentence in the imperative, with a working example where one helps. |
| `docs` | The anchor of the status in the error catalogue, as `docs/ERRORS.md#invalid_argument`. |

A reason MAY add members after these, listed for that reason in the catalogue, such as `suggestions`, `limit` and `actual`.

When an error reports several problems, its details are sorted by `field`, compared as strings by Unicode code point, so `/p10` comes before `/p2`. When more than 16 problems are found, the first 15 in that order are reported. The sixteenth has `field: null` and the `location` of the others, and says how many were left out, in its `hint` and in the added member `omitted`.

When a method name is not registered, the `METHOD_NOT_FOUND` detail carries `suggestions`, and so do the `API_NOT_FOUND` and `EVENT_TYPE_NOT_FOUND` details: at most three registered names within a Levenshtein distance of 3 of the received name, counted in Unicode code points, ordered by distance and then by code point.

### 7.4 What an error never does

- An error response is never larger than `default_max_output_bytes`, whatever its API declares. Texts are cut at a fixed size with the suffix `...(cut)`.
- An error never carries a stack trace or a credential. It carries a local path or a user name only inside a value the caller sent in this request.
- The response carries `id: null`, and `meta.request_id` is `null`, when the problem was found before the `id` was validated, steps 1 to 8 of 5.2.

## 8. `meta`

Every response, success or error, carries `meta`, in `result.meta` or in `error.data.meta`. Every member is always present, in this order.

| Member | Type | Rule |
|---|---|---|
| `request_id` | string, integer or `null` | The `id` received. |
| `method` | string or `null` | The `method` received, cut to at most 128 bytes without splitting a character. `null` when the message was refused in steps 1 to 7 of 5.2, and when `method` is absent or is not a string. |
| `api_version` | string or `null` | The semantic version of the API that `method` names. `null` when the message was refused before step 13 of 5.2 passed. |
| `program` | string | The name of the program that answered, lowercase: `example`. |
| `program_version` | string | The version of that program. |
| `protocol` | string | `"nips-cern/1"`. |
| `started_at` | string | When the program started handling the message. RFC 3339 in UTC with exactly six fractional digits and `Z`: `2026-10-23T18:00:00.000123Z`. |
| `duration_us` | integer | Microseconds from `started_at` until the response was built, on a monotonic clock. |
| `os` | string | `windows`, `linux`, `macos`. |
| `arch` | string | `x86_64`, `aarch64`. |
| `trace_id` | string | The trace the call belongs to, 32 lowercase hexadecimal characters, section 14. |
| `span_id` | string | The identifier of this call within the trace, 16 lowercase hexadecimal characters, section 14. |
| `replayed` | boolean | `true` when the outcome was produced by an earlier call with the same idempotency key, section 13. Otherwise `false`. |

A program MAY add members after these. Every timestamp of a program, in `meta`, in API outputs and in the log, follows the format of `started_at`.

## 9. Names

A registered method name has the form `namespace.verb_noun` and matches

```text
^[a-z]+(\.[a-z]+(_[a-z]+)*)+$
```

Names are in English and lowercase. A name is unique in a program and is never reused for a different meaning. The namespace equal to the program's name belongs to the program's own APIs, such as `example.manifest`. The namespace `rpc` is never used: JSON-RPC 2.0 reserves it.

Every program provides three APIs in its own namespace, so that a caller can discover the rest without reading a file:

| API | Parameters | Returns |
|---|---|---|
| `<program>.list_apis` | none | `{"apis": [...]}`, one `{"name", "version", "summary", "stability"}` per API, sorted by name. It is the short list an agent reads first. |
| `<program>.describe` | `{"api": "<name>"}` | The entry of that API, exactly as the manifest holds it. An unknown name gives `NOT_FOUND`, reason `API_NOT_FOUND`, with `suggestions` by the rule of 7.3. |
| `<program>.manifest` | none | The whole manifest of section 10. |

The name of a parameter and of a member of an output is in English, lowercase, with words joined by `_`, and matches `^[a-z][a-z0-9_]*$`. No parameter can therefore be named `_meta`. The members inside `diagnostics` keep the names SARIF gives them.

## 10. The manifest

The manifest describes everything a caller needs: the protocol, the capabilities, the limits, the errors and every API with its schemas. It is generated from the code, never written by hand, and versioned in the repository. A test fails when the versioned file differs from the generated one. The file is deterministic: members in a fixed order, APIs sorted by name, and nothing that changes between two generations of the same code.

Top-level members, in this order:

| Member | Content |
|---|---|
| `$schema` | `https://json-schema.org/draft/2020-12/schema` |
| `schema_version` | `1.1.0` |
| `protocol` | `nips-cern/1` |
| `program`, `program_version` | As in `meta`. |
| `capabilities` | `{"notifications", "batch": false, "cancellation": {"accepted", "method"}, "idempotency": {"accepted", "retention_s"}, "transports": [...], "limits": {...}}`. `notifications` is `true` when the program offers events, section 21, and `false` otherwise. `transports` lists `stdio` and, when offered, `pipe` and `http`. `limits` is an object with `max_request_bytes`, `max_nesting_depth`, `max_id_string_bytes`, `default_max_output_bytes` and `default_timeout_ms`, and with `max_abandoned_workers` the bounds of section 12 and `max_queued_events` when the program has them. Each value is the one the code enforces, and a test compares them. |
| `errors` | `{"statuses": [...], "reasons": [...], "warnings": [...]}`. `statuses` has the sixteen statuses in the order of 7.1, each as `{"status", "codes", "exit_code"}`, with `codes` in the order of that table. `reasons` has every reason of the catalogue as `{"reason", "status"}`, sorted by reason. `warnings` has every warning of the catalogue, sorted. |
| `$defs` | The shared schemas, written once and referenced with `$ref`. |
| `apis` | One entry per API, sorted by `name`. |
| `events` | One entry per type of event, sorted by `type`, section 21.4. Present only when `notifications` is `true`. |

Each API entry has, in this order:

| Member | Content |
|---|---|
| `name`, `version` | Sections 9 and 2. |
| `summary` | One line, no full stop, what the API does. |
| `description` | Prose: what it is for, what it guarantees, what it does not do, and, when it writes files, what is left after an error, section 6.3. Written as for a new member of the team, because agents read it to decide whether and how to call. |
| `params`, `result` | JSON Schema 2020-12, generated from the types in the code. A parameter schema rejects unknown fields. |
| `errors` | The `{status, reason}` pairs the API's own code may return. |
| `side_effects` | `["none"]`, or one or more of `reads_filesystem`, `writes_filesystem`, `spawns_process`, `network`. |
| `idempotent` | Whether calling twice with the same parameters has the same effect as calling once. |
| `stability` | `experimental`, `stable` or `deprecated`. |
| `deprecation` | `null`, or `{"since", "removal_not_before", "replacement"}` when `stability` is `deprecated`. `removal_not_before` is a date at least 90 days after the release that deprecated the API. |
| `since` | The version of the program that first served the API. |
| `timeout_ms`, `max_output_bytes` | Section 11. |
| `examples` | At least one. |

The three stabilities mean:

- `experimental`: the API has a version below `1.0.0`, and it may change or leave in any release of the program.
- `stable`: the API has a version from `1.0.0` on and follows the rules of section 2. A change that breaks a caller is a new MAJOR version.
- `deprecated`: the API still behaves as `stable`. It leaves no earlier than `removal_not_before`, and `replacement` names the API to call instead, or is `null` when there is none.

An example is `{"description", "params", "result"}` or `{"description", "params", "error": {"status", "reason"}}`, plus `vary`: an array of JSON Pointers into `result` for values that change between runs, such as times, and for values the example leaves out to stay short, such as the APIs inside an example of the manifest. The `params` of every example validate against the schema. Every example runs as a test, and its `result` or `error` matches the real execution except at the `vary` pointers. An example that cannot run on a CI machine, because it opens a window or depends on a local path, carries `"runs_in_ci": false` and is checked against the schemas only.

## 11. Limits and deadlines

Limits are declared in the program's contract and in `capabilities.limits`, are enforced by the code, and are tested at the limit and one past it. The names are fixed by this standard. The values are chosen by each program.

| Limit | When exceeded |
|---|---|
| `max_request_bytes` | `RESOURCE_EXHAUSTED`, `REQUEST_TOO_LARGE`, `id: null` |
| `max_nesting_depth` | `RESOURCE_EXHAUSTED`, `NESTING_TOO_DEEP`, `id: null` |
| `max_id_string_bytes`, at most 256 | `INVALID_ARGUMENT`, `INVALID_ID` |
| `default_max_output_bytes`, and each API's `max_output_bytes` | `RESOURCE_EXHAUSTED`, `RESPONSE_TOO_LARGE` |
| `default_timeout_ms`, and each API's `timeout_ms` | `DEADLINE_EXCEEDED`, `TIMEOUT`, with `limit` and `actual` in the detail |

- Every call runs under its deadline. A call that overruns receives `TIMEOUT`, and its late result is discarded, unless an idempotency key keeps it, section 13.
- A program that cannot stop an overrun call bounds the calls it has abandoned with `max_abandoned_workers`. At the bound, every new call receives `UNAVAILABLE`, `TOO_MANY_ABANDONED_WORKERS`, without running.
- Large data never travels in one response. It is passed by reference, as a path the caller opens, or returned in pages.

An API that returns a collection in pages uses these names:

| Member | Where | Rule |
|---|---|---|
| `page_size` | parameter, optional | An integer from 1 up. Absent means the default of the API. A value above the maximum of the API is lowered to the maximum. A page MAY hold fewer items than asked. |
| `page_token` | parameter, optional | The `next_page_token` of the previous page. Absent asks for the first page. A token the program did not issue for the same other parameters gives `INVALID_PAGE_TOKEN`. |
| `next_page_token` | output | An opaque string, or `null` when there is no further page. `null` is the only sign of the end. |

### 11.1 Paths

A relative path never starts from the working directory of the program. In a session that directory belongs to whoever opened it, and the caller may not know it.

- **In a request.** An API that accepts a relative path takes the folder it starts from as another parameter, required and absolute, such as `source_dir`. The description of each path parameter names its folder. A program MAY require absolute paths and have no such parameter.
- **In a result.** A path is written as `path` and `base`. `path` is relative, with `/` as separator on every system, and `base` is the name of the parameter that held the folder, such as `output_dir`. A file outside every folder of the request that comes with the program, such as a header of its own, has `base` `PROGRAM` and a `path` relative to where the program is installed. A file in none of these places has no path in the result: a diagnostic about it has an empty `locations`, and its text gives the name of the file. In a diagnostic, `uriBaseId` is the base and `uri` is the path, percent-encoded as RFC 3986 asks.
- **Absolute paths.** A result has an absolute path only when the caller sent that file as an absolute path. `path` is then what the caller sent, and `base` is `null`. In a diagnostic, `uri` is the `file:` URI of that path, and there is no `uriBaseId`.
- **In an error.** Section 7.4: only a path the caller sent.

## 12. Cancellation

Cancellation is optional. A program that offers it declares `"cancellation": {"accepted": true, "method": "<program>.cancel"}`, and a program that does not declares `{"accepted": false, "method": null}`.

- The method is an ordinary API with `{"id": <the id>}` as parameters. It is answered when it is read, not in its turn.
- Its result reports one `outcome`: `cancelled_while_queued`, `cancellation_requested`, `already_finished` or `unknown`.
- Every request still gets exactly one response: its result, or `CANCELLED` with reason `CALL_CANCELLED`, never both and never neither.
- Cancelling is a request, not a command. A handler checks for it where stopping is safe, and a handler that has already produced its result returns it.
- An `id` that is queued or running is refused for a new request, with `ID_IN_FLIGHT`.
- The queue of waiting requests is bounded, and a request that arrives at a full queue receives `QUEUE_FULL`. The bounds are in `capabilities.limits`.
- A caller that never cancels sees its responses in the order of its requests.

## 13. Idempotency keys

An idempotency key lets a caller repeat a call that changes something, after a failure or a lost response, without doing it twice. It is optional. A program that offers it declares `"idempotency": {"accepted": true, "retention_s": <seconds>}`, and a program that does not declares `{"accepted": false, "retention_s": null}` and refuses every request that carries a key, with `IDEMPOTENCY_NOT_SUPPORTED`, so that no caller believes it is protected when it is not.

- The caller creates one key for each effect it wants and sends it in `_meta.idempotency_key`. A retry of the same call carries the same key. A different call carries a different key.
- A key is bound to one request: the method and the parameters, compared as JSON values, with `_meta` left out. Two JSON values are the same when JSON Schema calls them equal: objects with the same members in any order, arrays with the same elements in the same order, and numbers with the same mathematical value, so `5` and `5.0` are one value. A key is unique within a program.
- Before the execution starts, the program records the key and the request in storage that survives a restart. When the execution ends, it records the outcome, a result or an error, beside them.
- The same key with the same request, after the execution ended, returns the stored outcome and executes nothing. `data` and the warnings of the API, or `code`, `message`, `status`, `reason` and `details`, are the stored ones. `meta` and the warnings of section 14 belong to the new response, and `meta` carries `replayed: true`.
- The same key with the same request, while the execution is still running, gives `ABORTED`, reason `IDEMPOTENCY_KEY_IN_FLIGHT`. The caller sends the same request again later.
- The same key with a different request gives `INVALID_ARGUMENT`, reason `IDEMPOTENCY_KEY_REUSED`. Nothing is executed, and the stored outcome is not returned.
- A request refused before step 17 of 5.2 records nothing. The caller corrects it and MAY use the same key again. A request refused at step 18 with `QUEUE_FULL` or `TOO_MANY_ABANDONED_WORKERS` never started and records nothing either, so a retry with the same key can succeed.
- An execution that ends in an error is recorded like one that succeeds, so the same key always gives the same answer. A caller that wants a new attempt after an error sends a new key.
- The key follows the execution, not the response. When a call received `TIMEOUT` and its execution went on, the outcome of that execution is what the key returns later.
- When the program stopped before it recorded the outcome, the key gives `UNKNOWN`, reason `IDEMPOTENCY_OUTCOME_UNKNOWN`: the effect may or may not have happened. The caller checks the state before it tries again with a new key.
- A key and its outcome are kept for at least `retention_s` seconds after the execution ended, and `retention_s` is at least 86400. After that the key is forgotten, and a call with it is a first call.
- The store is readable by the user who runs the program and by nobody else.
- A key is treated the same way on every API. A caller needs one only for an API whose manifest entry says `"idempotent": false`.

## 14. Trace context

A trace ties together the calls that one action causes across programs. The identifiers and the `traceparent` string are those of the W3C Trace Context recommendation.

- Every call has a `trace_id`, 32 lowercase hexadecimal characters, and a `span_id`, 16 lowercase hexadecimal characters. Neither is all zeros. Both are in `meta` and in the call record.
- The program creates the `span_id` at random when it starts handling the message.
- A call joins a trace when `_meta.traceparent` matches `^00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}$` with no identifier all zeros. Its `trace_id` is the one received, and the call record keeps the received span identifier as `parent_span_id`.
- Without `traceparent`, the program starts a trace: it creates the `trace_id` at random, and `parent_span_id` is `null`.
- The program reads the two trace keys as soon as step 11 of 5.2 has passed, before anything else in `_meta`. An error found from step 12 on therefore belongs to the trace the caller sent, and an error found earlier belongs to a trace the program starts.
- Tracing never makes a call fail. A `traceparent` in any other form is ignored together with `tracestate`, as the recommendation requires: the program starts a trace, and a success response carries the warning `TRACEPARENT_IGNORED`. A `tracestate` that is not a string of at most 512 bytes is ignored, with the warning `TRACESTATE_IGNORED`, and so is a `tracestate` that arrives without `traceparent`.
- A program that calls another program while it serves a call sends `traceparent` with the same `trace_id`, its own `span_id` and the flags it received, or `01` when it started the trace. It forwards `tracestate` unchanged.

## 15. Identity and credentials

- No message carries a credential. There is no place for one in the envelope or in `_meta`. No API takes a password, a token or a key as a parameter, and none returns one in a result.
- A program reads the credentials it needs from the environment or from a file that only the user can read. A credential never appears in a URL, a command line argument, a message, the call record or a repository.
- On `stdio` and `pipe`, the operating system decides who may call: the user who started the program, or the user who may open the pipe. These transports have no authentication step and never answer `UNAUTHENTICATED`.
- On `http`, the credential is a bearer token with at least 256 bits from a secure random source. The program compares it in constant time. A request without the header gives `UNAUTHENTICATED`, reason `MISSING_CREDENTIAL`, and a token the program does not know gives `INVALID_CREDENTIAL`, both with `id: null`, before the body is read.
- A program MAY limit the APIs a token may call. A call outside that limit gives `PERMISSION_DENIED`, reason `METHOD_NOT_PERMITTED`.
- `_meta.client` says which software is calling, for the call record. It is reported by the caller and never verified. A program MUST NOT use it to allow or refuse a call, or to change what a call does.

## 16. The call record

- Every call, success or error, leaves exactly one call record at the default level, `info`, with no configuration. A line refused for size, encoding or syntax is a call too.
- The record has, in this order: `time`, `level`, `id`, `method`, `outcome` (`ok` or `error`), `status`, `reason`, `duration_us`, `trace_id`, `span_id`, `parent_span_id`, `client`, `replayed` and `message`. `<PROGRAM>_LOG_FORMAT` chooses `text`, the default, or `json`.
- `<PROGRAM>_LOG` sets the level: `info`, `debug` or `trace`.
- The record never contains the content of parameters or results, and never quotes the error message, which may echo values the caller sent. Only `trace` writes them, and `trace` is never turned on in production.
- Writing the log never holds back a response.
- On the `stdio` transport the log goes to standard error. Standard output carries protocol only, at every level.

## 17. The command line

Every program has a command line with these commands. This section applies to them only. The other commands a program has keep their arguments, their output and their exit codes.

| Command | What it does |
|---|---|
| `<program> call <method> [params-json]` | Runs one call and prints the whole response envelope on standard output. `-` in place of the parameters reads them from standard input. A script or an agent SHOULD use `-`, because each shell has its own rules for the quotes of a JSON argument. |
| `<program> serve --stdio` | A session over the `stdio` transport of 4.1. |
| `<program> manifest` | The whole manifest, exactly as the repository holds it. |

Exit codes:

| Code | Meaning |
|---|---|
| 0 | Success. For `serve`, the end of input was reached, whatever the outcome of each call. |
| 1 | The program could not complete outside any call. |
| 2 | Usage error. A message on standard error says what was expected. |
| 3 | For `call`, the call ran and its outcome is negative: `succeeded` is `false`, section 6.1. |
| 10 to 25 | The call ended with an error, one code per status, from the table in 7.1. |

Codes 4 to 9 are not used. Machine-readable output goes to standard output. Messages for a person go to standard error.

## 18. What every program keeps

| File | Content |
|---|---|
| `docs/CONTRACT.md` | What the program adds to this standard: its transports, how the name of its pipe or its URL is found, the values of its limits, its own reasons and warnings, and the `ruleId` of its diagnostics. It states the version of the standard it follows and repeats none of it. |
| `docs/ERRORS.md` | The error catalogue of 7.2. |
| The manifest file | Generated, section 10. |
| `docs/ADDING_AN_API.md` | The steps to add an API in that program. |
| `tests/conformance/cases.json` | The copy of the conformance cases the program passes, section 19. |

## 19. Conformance

A program conforms to a version of this standard when its CI runs the conformance cases of that version and its own contract tests, and both pass. The guidelines make this a required check for software with an API.

| Rule | Checked by |
|---|---|
| Every line gets exactly one response, in order | Conformance cases |
| Each step of 5.2 that needs no limit gives its reason, status and code, with the right `id`, and the steps come in their order | Conformance cases, at least one per reason |
| `meta` and `details` have every member, in order, and several details are sorted | Conformance cases |
| Standard output carries protocol only | Conformance cases |
| The trace keys of section 14 join, start and never refuse | Conformance cases |
| An idempotency key replays, refuses another request and survives a restart, when offered, and is refused when not offered | Conformance cases |
| The manifest has the members of section 10, in order, with the names of section 9, each once | The runner, on the manifest |
| Parameter schemas are object schemas that reject unknown fields | The runner, on the manifest |
| `list_apis` and `describe` return what the manifest holds | The runner, on the manifest |
| `succeeded`, `diagnostics` and `files` have the form of section 6 in the result schemas and in the examples | The runner, on the manifest |
| `succeeded`, `diagnostics`, `files` and the paths follow sections 6 and 11.1 in real calls, and `call` ends with 3 | Program tests |
| A call refused at step 18 records nothing under its key | Program tests |
| The subscription of section 21 is accepted, replaced and refused, when offered, and a program without events has no `subscribe` | Conformance cases |
| The manifest declares the events, and an event line has the form of section 21.2 | The runner |
| Events go only to a subscriber, in order, before the response of their call, and a full queue drops them | Program tests |
| Limits are enforced at the limit and one past it | Program tests |
| Deadlines and abandoned calls follow section 11 | Program tests |
| `pipe` and `http`, when offered, return the same messages as `stdio` | Program tests |
| A key whose call is still running or whose outcome was lost, and cancellation when offered, follow sections 12 and 13 | Program tests |
| The versioned manifest is what the generator produces | Program tests |
| Schemas are JSON Schema 2020-12 | Program tests |
| Every example validates, and every example that runs in CI matches the real execution | Program tests |
| Every returned `{status, reason}` pair is declared and catalogued | Program tests |

The conformance cases are data. They live in `api/cases.json` of this repository, beside a reference runner, `api/run_cases.py`, that needs only the Python standard library. A program copies the file to `tests/conformance/cases.json` and runs it in CI, with the reference runner or from its own test suite. The file states the version of the standard, and updating the copy is a pull request in the program's repository.

The third file there, `api/example.py`, is the invented program of the examples, written out in one file with only the Python standard library. The CI of this repository runs the cases against it, so that the standard, the cases and the runner are checked against each other. It is also the shortest place to see every rule at work. A fourth file, `api/test_example.py`, holds the tests that no case can hold, because they need an API of the program itself.

The file is `{"standard": "1.2.0", "cases": [...]}`, and a case is an object:

```json
{
  "id": "envelope-missing-id",
  "rule": "5.2 step 8",
  "requires": [],
  "send": [{"text": "{\"jsonrpc\":\"2.0\",\"method\":\"{program}.manifest\"}"}],
  "expect": [{
    "equal": {"/id": null, "/error/code": -32600,
              "/error/data/status": "INVALID_ARGUMENT",
              "/error/data/reason": "NOTIFICATION_NOT_ACCEPTED"},
    "absent": ["/result"]
  }]
}
```

| Member | Rule |
|---|---|
| `id` | The name of the case, unique in the file and never reused. |
| `rule` | The section and step the case checks. |
| `requires` | What the case needs, read from `capabilities` in the manifest: `idempotency` or `no_idempotency`, and `events` or `no_events`. A case whose requirement is not met is skipped and reported as skipped. |
| `send` | The lines of one session, in order. A line is `{"text": "..."}`, sent as UTF-8, or `{"base64": "..."}`, sent as raw bytes. In a text, `{program}` is replaced with the name of the program, and `{uuid1}` to `{uuid9}` with nine UUIDs the runner creates at random each time it runs the case, so that a case with an idempotency key can be run again. Each line is followed by `\n`, except the last one when the case carries `"final_newline": false`. A line that carries `"new_session": true` is sent in a new session, started after the one before it has ended, so that a case can check what survives a restart. |
| `expect` | One entry per line sent, in the same order. `equal` maps JSON Pointers into the response to the exact value expected there, with the same replacements as in `send`. Values are compared as JSON values, and an integer is never equal to a boolean. `absent` lists pointers that must not exist. |

A runner first calls `<program>.manifest` and checks the answer against sections 9 and 10: the members and their order, the capabilities, the table of 7.1 in `errors`, and in every API entry the name, the version, the parameter schema, the declared errors, the examples, and the members `succeeded`, `diagnostics` and `files` when the API has them. It then checks that `list_apis` and `describe` return what the manifest holds. When the manifest fails, no case is run.

The runner then runs each case in a new session of `<program> serve --stdio`: it starts the program, writes the lines, closes the input and reads the output to the end. Besides what the case expects, it checks in every case that:

- the output has exactly one response message per line sent, and any other line is an event of section 21, in a session that subscribed;
- a success has `data`, `meta` and `warnings`, and an error has `code`, `message` and `data` with `status`, `reason`, `details` and `meta`, each in the order of sections 6 and 7;
- `meta` begins with the members of section 8, and each detail with the members of 7.3, in order and with the right types;
- `code` is the one the table in 7.1 gives for the `status` and the `reason`;
- the session ends with exit code 0.

## 20. Relation to other specifications

This section is not normative. It records where each part comes from, as read in December 2026.

| Part | Follows |
|---|---|
| The envelope | [JSON-RPC 2.0](https://www.jsonrpc.org/specification), with the deviations of section 3. The Model Context Protocol (MCP), the Agent2Agent protocol (A2A) and the Agent Client Protocol (ACP) use the same envelope. |
| The `stdio` transport | The stdio transport of MCP, revision 2026-07-28, and of ACP: one message per line, standard output for protocol only. MCP removed batches in revision 2025-06-18. |
| Request metadata | `_meta` inside `params`, as in MCP, which carries the client name and version and the trace keys there. |
| Statuses | [`google.rpc.Code`](https://github.com/googleapis/googleapis/blob/master/google/rpc/code.proto). |
| Reasons | The `reason` of `ErrorInfo` in Google's [AIP-193](https://google.aip.dev/193). |
| Details | [RFC 9457](https://www.rfc-editor.org/rfc/rfc9457), which locates a problem with a JSON Pointer, and `BadRequest` of the Google error model. |
| Schemas | [JSON Schema 2020-12](https://json-schema.org/specification). |
| The manifest | The role of `server/discover` and `tools/list` in MCP, and of an [OpenRPC](https://spec.open-rpc.org/) document. The format is the laboratory's own. `side_effects` and `idempotent` say what the MCP tool annotations `readOnlyHint`, `destructiveHint`, `idempotentHint` and `openWorldHint` say. |
| Versions and stability | [Semantic Versioning 2.0.0](https://semver.org/). The protocol name carries the major version only, as Google's AIP-185 does for API names. The deprecation period follows AIP-181. |
| Work that ends badly | The status code in the result of a compilation in the [Build Server Protocol](https://build-server-protocol.github.io/docs/specification), and MCP, which separates a malformed request from a tool that ran and failed. |
| Diagnostics | [SARIF 2.1.0](https://docs.oasis-open.org/sarif/sarif/v2.1.0/errata01/os/sarif-v2.1.0-errata01-os-complete.html). GCC, Clang and Verilator write it too. SARIF itself lets a base folder come without its `uri`, to hide a user name. |
| Pages | Google's [AIP-158](https://google.aip.dev/158): `page_size`, `page_token` and `next_page_token`. |
| Idempotency keys | Google's [AIP-155](https://google.aip.dev/155) and the IETF draft "The Idempotency-Key HTTP Header Field", revision 09 of November 2026: a UUID as key, a fingerprint of the request, and separate errors for a key reused and a call still running. |
| Events | [CloudEvents 1.0](https://github.com/cloudevents/spec/blob/v1.0.2/cloudevents/spec.md), sent as a JSON-RPC notification. LSP and MCP report progress with notifications too. CloudEvents recommends a reversed domain name at the start of `type`. The names here have none, because `source` already names the program. |
| Trace context | The W3C [Trace Context](https://www.w3.org/TR/trace-context/) recommendation, which requires an invalid `traceparent` to be ignored. Only version `00` is read. |
| Credentials | MCP, which takes credentials from the environment on stdio, and [RFC 6750](https://www.rfc-editor.org/rfc/rfc6750) for the bearer token on HTTP. |
| The command line | The [Command Line Interface Guidelines](https://clig.dev/): exit codes, standard output for data, standard error for messages. |

The standard has a protocol of its own, close to MCP, for two reasons. MCP changes at its own pace: its revision 2026-07-28 removed the initial handshake, for example. And the manifest already gives the name, the description and the parameter schema of every API, which is what an MCP client asks for. One adapter that reads the manifest can therefore offer any program over MCP, and a change in MCP touches that adapter and not every program.

Not every SARIF file in circulation is valid. In a test of December 2026, Verilator 5.048 wrote one with a comma missing. A program that passes on the output of a tool reads it and writes its own log, and never copies the text.

A program that also serves MCP keeps this standard's codes out of MCP protocol errors, because MCP reserves -32020 to -32099 for itself and treats -32000 to -32019 as legacy. An API error becomes an MCP tool result with `isError: true` that carries `status`, `reason` and `details`.

## 21. Events

This section is normative. It comes last so that no other section changes its number.

An event tells a caller that something happened, such as the progress of a call, without the caller asking again and again. Events are optional. A program that offers them declares `"notifications": true`, and a caller that never subscribes sees no difference.

An event only informs. The outcome of a call is always in its response, so a caller that loses an event loses no result. A program never makes a caller depend on an event.

### 21.1 Subscribing

A program that offers events has one more API in its own namespace, `<program>.subscribe`, with one parameter, `types`: an array of event types, each once.

- The array replaces the subscription of the session. An empty array ends it. The result is `{"types": [...]}`, the types subscribed from then on, sorted.
- A type the manifest does not list gives `NOT_FOUND`, reason `EVENT_TYPE_NOT_FOUND`, with `suggestions` by the rule of 7.3, and the subscription stays as it was.
- A subscription belongs to one session of `stdio` or to one connection of `pipe`, starts empty and ends with it.
- `http` and `<program> call` carry one call and no session. There `subscribe` gives `UNIMPLEMENTED`, reason `EVENTS_NOT_ON_TRANSPORT`. Events between machines are outside this version of the standard.

### 21.2 The message

An event is one line in the direction of the responses. It is a JSON-RPC notification: it has `method` and no `id`, so it is never taken for a response.

```json
{"jsonrpc": "2.0", "method": "example.event", "params": {
  "specversion": "1.0",
  "id": "4",
  "source": "/example/5b0c6f1e9a7d4c32",
  "type": "items.build_progressed",
  "time": "2026-12-31T15:04:05.000123Z",
  "data": {"request_id": 7, "percent": 60}
}}
```

`method` is always `<program>.event`, a name no API has. `params` is an event of CloudEvents 1.0 with exactly these members, in this order:

| Member | Rule |
|---|---|
| `specversion` | `"1.0"`, the version of CloudEvents. |
| `id` | The number of the event in the session, in decimal, from `"1"` up, one more for each event of a type the caller subscribed to. |
| `source` | `/<program>/<session>`, where `<session>` is 16 lowercase hexadecimal characters chosen at random for each session. `source` and `id` together identify an event. |
| `type` | What happened. A name of the form of section 9, with a verb in the past: `items.build_progressed`. |
| `time` | When it happened, in the format of `started_at`. |
| `data` | An object, described by the schema of the type in the manifest. An event about a call has the member `request_id`, the `id` of that call. |

An event line has at most `default_max_output_bytes` bytes. It carries no credential, and its paths follow section 11.1. Sending an event writes no call record.

### 21.3 Order and loss

- The events of a session arrive in the order of their `id`, each at most once.
- An event about a call arrives before the response to that call. After the response there is none, even when the execution goes on after a `TIMEOUT`.
- An event never holds back a call or a response. A program keeps at most `max_queued_events` events waiting to be written, and drops a new one when the queue is full. The dropped event uses its `id`, so the caller sees a gap in the numbers and knows that something was lost.
- An event is never sent again, and nothing that happened before the subscription or outside the session is sent. A caller that needs the state asks for it with a call.

### 21.4 In the manifest

Each entry of `events` has, in this order:

| Member | Content |
|---|---|
| `type` | The name of 21.2. |
| `version` | Semantic, by the rules of an API in section 2, applied to `data`. |
| `summary` | One line, no full stop, what happened. |
| `description` | When it is sent, how often, and what a caller does with it. |
| `data` | JSON Schema 2020-12 of the member `data`. It is an object schema. |

Callers MUST ignore members of `data` they do not know.
