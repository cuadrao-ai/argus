# API_CONTRACT.md

## Argus API Contract Source of Truth (Alpha MVP)

**Status:** Active | **Alpha Contract v1 Locked**
**Audience:** Backend engineers, frontend engineers, AI agents
**Purpose:** Define the existing client/server interfaces and intended contracts. New ecosystem interfaces must be specified explicitly before implementation; the [MVEE](specs/argus-minimum-viable-ecosystem-experience.md) does not imply routes, payloads, or permission models. Preserve these contracts unless intentionally revised in the assigned scope.

> [!IMPORTANT]
> **Locked Status**: No breaking changes (structural JSON shape changes) are allowed without explicit approval or critical implementation blockers. Additive changes and clarifications are permitted.

## Active conversation endpoint table

After #1996 and #2001, `business_conversations.py` owns the retained conversation
and history operations below. This table lists mounted operations, not
permission to start a chat: Business creation remains flag-gated, and Personal
chat creation is closed. Other API families remain documented in their sections.
The generic conversation catch-all is a refusal handler, not a restored operation.

| Method | Path | Status |
| --- | --- | --- |
| `GET` | `/api/v1/conversations` | Active |
| `POST` | `/api/v1/conversations` | Active |
| `DELETE` | `/api/v1/conversations` | Active |
| `PATCH` | `/api/v1/conversations/{conversation_id}` | Active |
| `DELETE` | `/api/v1/conversations/{conversation_id}` | Active |
| `GET` | `/api/v1/conversations/{conversation_id}/messages` | Active |
| `GET` | `/api/v1/history` | Active |

## Retired operations (#1996)

Every operation below was removed from `docs/api/openapi.yaml` when the legacy
conversation routers were unmounted. None is served, including when its former
feature flag is enabled. Historical payloads, examples and behavior below are
retained as history only; this retirement ledger supersedes those descriptions.
Conversation catch-all refusals do not implement the retired operations.

The web chat stream and starter-prompt operations were also retired in #2001.
Their endpoint descriptions have been removed below. Historical investing
admission, action and result contracts describe compatibility data only; they
do not enable a writer, an execution endpoint or a Personal conversation.

| Method | Path | Status |
| --- | --- | --- |
| `GET` | `/api/v1/computations/answers` | Retired |
| `POST` | `/api/v1/computations/compare` | Retired |
| `POST` | `/api/v1/conversations/guest/replace` | Retired |
| `POST` | `/api/v1/conversations/{conversation_id}/confirmations/{confirmation_id}/direct-edit` | Retired |
| `POST` | `/api/v1/conversations/{conversation_id}/confirmations/{confirmation_id}/peer-assets` | Retired |
| `POST` | `/api/v1/conversations/{conversation_id}/messages/{message_id}/computation/refresh` | Retired |
| `POST` | `/api/v1/conversations/{conversation_id}/messages/{message_id}/computation/rerun` | Retired |
| `POST` | `/api/v1/conversations/{conversation_id}/messages/{message_id}/continue` | Retired |
| `POST` | `/api/v1/conversations/{conversation_id}/messages/{message_id}/decision` | Retired |
| `POST` | `/api/v1/conversations/{conversation_id}/public-excerpt` | Retired |
| `GET` | `/api/v1/conversations/{conversation_id}/public-excerpt-candidates` | Retired |
| `POST` | `/api/v1/conversations/{conversation_id}/public-excerpt-preview` | Retired |
| `GET` | `/api/v1/conversations/{conversation_id}/run-dossiers` | Retired |
| `POST` | `/api/v1/conversations/{conversation_id}/tool-results/{artifact_id}/recompute` | Retired |
| `GET` | `/api/v1/decisions/{decision_id}` | Retired |
| `POST` | `/api/v1/decisions/{decision_id}/rerun` | Retired |
| `GET` | `/api/v1/discovery/assets` | Retired |
| `GET` | `/api/v1/discovery/indicators` | Retired |
| `POST` | `/api/v1/evidence-artifacts/{artifact_id}/decision` | Retired |
| `POST` | `/api/v1/evidence-artifacts/{artifact_id}/public-excerpt` | Retired |
| `GET` | `/api/v1/market/session` | Retired |
| `GET` | `/api/v1/public-excerpts` | Retired |
| `DELETE` | `/api/v1/public-excerpts/{snapshot_id}` | Retired |
| `POST` | `/api/v1/public/receipt-funnel` | Retired |
| `GET` | `/api/v1/public/receipts/{public_id}` | Retired |
| `POST` | `/api/v1/public/receipts/{public_id}/fork` | Retired |

---

# 1. Contract Principles

## Current Scope Only

This document reflects the Alpha MVP product, not future vision.

## Explicit > Implied

No undocumented payload shapes.

## Stable Naming

Use consistent field names across endpoints.

## Cuadrao action contract ownership

Future assigned Cuadrao endpoints derive their approval, authorization and retry
requirements from the [architecture action principles](ARCHITECTURE.md#cuadrao-action-and-integration-principles).
Specify each endpoint's payload and failure behavior in its own contract before
implementation. The constitution sources introduce no routes or envelopes and
do not change the behavior of existing endpoints. Month close
(`GET /api/v1/business/month-close`,
`PATCH /api/v1/business/month-close/documents/{activity_id}`, and the open items
read `GET /api/v1/business/open-items`) is specified in
[the month-close contract](contracts/business-month-close.md).

## Forward Evolvable

Prefer shapes that can grow without breaking clients.

## Secure by Default

Authenticated endpoints require valid session.

## AI-Native Defaults

Names and titles should be AI-generated by default where context exists, while allowing users to rename later.

## Metrics Context vs. Engine Canonicality

Metrics are context-specific at the presentation layer but canonical at the
engine layer. Engine result metrics are canonical; chat result cards are
beginner-friendly aggregate presentations; historical Strategy metric
preferences remain read-only compatibility metadata.

## Reproducibility

Every backtest run must be reproducible from its `config_snapshot`. Defaults must be persisted, and result cards must show the assumptions used during execution.

## Ask Only What Improves the Next Useful Response

Do not block users with friction. Language is chosen at signup and improves comprehension. Everything else should be delayed until contextually useful or derived through conversation.

## Language & Locale Consistency

Language preference is global, persistent, and reversible. Changing language updates the UI and AI response language, while the locale controls formatting for dates, numbers, and currency.

---

# 2. Base API Information

```text
Base URL: /api/v1
Transport: HTTPS
Format: JSON
Auth: Supabase Auth session cookie or bearer token
Timezone: UTC server-side

### Headers
- `X-Request-Id`: Required for all responses (success and error) for debugging.
- `Server-Timing`: On every response except `GET /health`. Durations in milliseconds, nothing else:
  `auth` is the sign-in check, with `auth-renew`, `auth-verify` and `auth-db` for the steps that
  ran; `app` is the time to the response headers minus `auth`.
  `db-connect` is the time the request waited while the connection it received was opening.
  `db-wait` is the rest of its wait for a database connection.
  `db-query` is the time in database round trips: statements, and the start and end of transactions.
  Those three cover the whole request, the sign-in check included, and show only when they ran.
  CORS exposes it to the web.
- `Idempotency-Key`: Optional for `POST` write operations. Required for expensive/critical writes in Alpha.
```

---

## Browser session renewal

Supabase owns session validity. Browser sign-in writes an HttpOnly access cookie
for the access token lifetime and an HttpOnly refresh cookie for 30 days.
A cookie-authenticated request with no access cookie or an expired access token
renews through Supabase using its refresh cookie. Both cookies are replaced;
the refresh cookie receives a new 30-day lifetime. The renewed access token
passes the live-session and account-access checks. Invalid, revoked or
mismatched refresh credentials fail closed.
Bearer requests keep their existing behavior and never use browser refresh
cookies. The API retains no per-user Supabase session between requests.

# 3. General Conventions

## Pagination

All list endpoints must use cursor-based pagination.

**Cursor format:**
`opaque base64(timestamp + id)`

**Required for:**
- `GET /conversations`
- `GET /conversations/{id}/messages`
- `GET /history`
- future archived/deleted lists

**Standard response shape:**
```json
{
  "items": [],
  "next_cursor": null
}
```

## Rate Limiting

Every API response must include `X-Request-Id`. Rate-limit headers are emitted
only when they are backed by an active limiter for that response; the API must
not emit static placeholder quota values on successful responses.

When a request exceeds a quota or short-window limit, the API returns `429`
Problem Details and includes `Retry-After`.

Unauthenticated `/auth/login` and `/auth/signup` attempts are also protected by
short-window alpha throttles before allowlist or provider calls. These limits
return the same `429` Problem Details shape with `code: "too_many_requests"`.

There is no daily chat turn ceiling. The guest and signed-in compute
claims (`claim_guest_compute_usage`, `claim_registered_compute_usage`)
left with the chat routes (#1625) and were dropped from the database by
`20261110160100_drop_unowned_objects.sql` (#1890). No endpoint claims a
`guest_compute_turns` or `account_compute_turns` unit, and no `429` or
`503` is answered for one. The retired `GET /me/usage` reported conversation as
unbounded and never projected such a counter.

Supported rate-limit headers where applicable:
- `X-RateLimit-Limit`
- `X-RateLimit-Remaining`
- `X-RateLimit-Reset`
- `Retry-After`

## Asset Classes (Alpha Enum)
- `equity`
- `crypto`
- `currency_pair`

## Backtest Run Status (Alpha Enum)
- `queued`
- `running`
- `completed`
- `failed`

## Backtest Job Status (Private Alpha Target Enum)
- `queued`
- `running`
- `succeeded`
- `failed`
- `canceled`
- `expired`

## Reliability Decision Gate (#229)

The sections below are the exact approval candidate for issue #229. They become
binding only when the founder approves the exact diff that introduced them.
Merging this text without that approval does not unblock consumer issues. After
approval, #230, #234, #235, #240, and #242 must link to the relevant anchored
section before changing behavior.

<a id="contract-idempotency-admission"></a>
### Idempotency, admission, backpressure, and direct runs

Alpha supports server-side idempotency for expensive state-changing operations.

#### Idempotency identity

- `Idempotency-Key` is required for `run_backtest` chat actions and
  `POST /api/v1/backtests/run`. It is optional for ordinary non-executing chat
  turns.
- A key is 1-128 visible ASCII characters (`0x21` through `0x7e`). It is not
  trimmed, lowercased, or otherwise normalized. Empty/whitespace-only required
  values are missing; any other value containing whitespace is invalid.
- An accepted backtest key remains reserved and replayable for the lifetime of
  its durable job record. It is never reused for a new execution after 24 hours;
  a new execution requires a new key.
- A missing/blank required key returns `400 idempotency_key_required`; invalid
  length/characters return `422 validation_error`.
- The unique reservation key is
  `(user_id, operation_scope, Idempotency-Key)`. The two approved operation
  scopes are `chat.run_backtest` and `backtests.run`. (`chat.research` rows are
  created by the research rail and `workflows.proof` rows by the canary's
  workflow proof; neither is admitted through this endpoint, and a proof row
  belongs to no conversation.)
- Before hashing, the launch request is validated and materialized as the full
  `LaunchBacktestRequest` target shape: declared defaults and explicit nulls are
  present; field aliases such as `_execution_realism` are used; dates are ISO
  `YYYY-MM-DD` strings; symbols are trimmed, uppercased, and de-duplicated while
  preserving first occurrence; and non-finite numbers are rejected. A saved
  strategy request first loads the authenticated user's strategy snapshot and
  applies request overrides, then materializes that same target shape. It is
  not hashed as an unresolved `strategy_id` reference.
- The canonical JSON serializer encodes UTF-8 with unescaped Unicode, sorts
  object keys recursively, uses compact `,` and `:` separators, emits explicit
  JSON nulls, serializes UUID values as lowercase hyphenated strings, and
  rejects `NaN`/infinity. Validated target field types own JSON number
  representation. List order is preserved; object-key sorting must not reorder
  symbols, rules, or any other array.
- `launch_payload_hash` is the full persisted `payload_hash`: `sha256:` followed by 64 lowercase hexadecimal characters computed from the canonical launch payload JSON. This is not the shortened display/confirmation fingerprint.
- `chat.run_backtest` identity is the canonical hash of the exact object
  `{"conversation_id": ..., "confirmation_id": ...,
  "launch_payload_hash": ...}`.
- `backtests.run` identity is the canonical hash of the exact object
  `{"conversation_id": <uuid|null>, "strategy_id": <uuid|null>,
  "normalized_payload": {...}}` using the materialized launch payload above.
- Every canonical identity hash uses the same serializer and full-width
  `sha256:` plus 64-lowercase-hex representation as `payload_hash`.
- An exact replay is resolved before quota, capacity, or compute checks. It
  returns the same durable job/current status or the same completed Run and
  counts zero additional simulations.
- Reusing the reservation key with a different canonical identity returns
  `409 idempotency_conflict`. The response must not expose the existing job or
  Run, increment usage, reserve capacity, or execute work. Chat execution also
  persists a separate terminal failure receipt with a derived
  `rejection:<hash>` key; that receipt records the attempted identity and does
  not mutate or disclose the job that already owns the confirmation key.
- Keys are scoped to the authenticated user. The same text used by another user
  is a different reservation and never reveals the first user's state.

Durable `backtest_jobs` rows therefore store `operation_scope`,
`idempotency_key`, `identity_hash`, and the existing launch `payload_hash` as
separate fields. `idempotency_key` is non-null for accepted jobs and failure
receipts, and the
database uniqueness boundary is
`UNIQUE(user_id, operation_scope, idempotency_key)`.

Every newly appended confirmation card checks this durable reservation before
publication. If its proposed `confirmation_id` is already reserved, the server
mints a fresh confirmation identity and rewrites the card and payload together.
An accepted job therefore spends its confirmation identity for the lifetime of
the reservation; checkpoint or fallback state cannot make that identity active
again on a later card.

#### Atomic admission and backpressure

One database-owned operation performs exact-replay/collision resolution,
unique-simulation allowance enforcement, per-user and global queued/running
capacity checks, durable job creation, and the allowance charge. A
count-then-insert sequence in the API is not conforming admission.

The transaction uses this deterministic decision order: exact replay or
identity collision first, unique-simulation allowance exhaustion second,
per-user capacity third, and global capacity fourth; only then does it insert
the job and charge the allowance together. Per-user exhaustion is evaluated
before global exhaustion when both apply. Exact replay returns before every
allowance or capacity check, while a collision returns before either boundary
can disclose or mutate state.

After a non-replay chat refusal, the API inserts one terminal
`backtest_jobs.status = failed` receipt for the attempted launch. The receipt
has a distinct `rejection:<hash>` idempotency key, stable `failure_code` and
`failure_detail`, and `execution_metadata.refused_before_dispatch = true`; it
neither consumes an
allowance nor occupies queued/running capacity. The assistant message links to
that receipt and derives its user-safe copy from the receipt's recorded
`failure_code`. If the receipt cannot be written, production fails closed
instead of emitting an unrecorded business failure.

The private-alpha limits remain:

| Scope | Running | Queued |
| --- | ---: | ---: |
| Per user | 1 | 2 |
| Global | 5 | 10 |

Capacity rejection is provider-neutral and does not disclose counts or other
users' work:

| Exhausted boundary | HTTP status | Problem `code` | `Retry-After` |
| --- | ---: | --- | ---: |
| Per-user running or queued cap | `429` | `backtest_capacity_exceeded` | `15` seconds |
| Global running or queued cap | `503` | `backtest_capacity_exceeded` | `15` seconds |

`Retry-After` is the integer delta-seconds value `15`, not an HTTP date or a
client timer. A capacity rejection creates no job and consumes no simulation
allowance. An exact replay of an already admitted identity bypasses current
capacity checks and returns its existing state.

#### Direct `POST /backtests/run`

The direct route remains a compatibility/manual execution path with its current
successful `200 {"run": ...}` response. It is not a production admission
bypass:

1. It must use the same database-owned reservation, capacity limits, identity
   collision rules, and unique-simulation charge as chat admission.
2. Because this route cannot wait in the asynchronous queue, a new direct
   admission must pass both the queued and running ceilings at both scopes,
   then claim one running slot in the same transaction. This prevents the
   compatibility path from jumping a saturated queue.
3. The direct route atomically inserts a new job as `running`; a conforming
   direct admission never creates a `queued` job. The durable row therefore
   exists before synchronous execution begins. It may have
   `conversation_id = null`; ownership remains `user_id`.
4. The direct process transitions that job from `running` to a durable terminal
   state, then returns the canonical finalized Run on success.
5. An exact replay of a succeeded direct job returns the same Run. An exact
   replay while its job is running returns
   `409 idempotency_in_progress`, includes `Retry-After: 1`, and identifies the
   owner-scoped job as `context.backtest_job_id` without starting work again.
6. An exact replay of a durable failed, canceled, or expired direct job returns
   that same terminal RFC 9457 failure. A new execution requires a new key.

#### Stale direct-job reconciliation

A direct job is stale only while `status = running` and the database clock has
reached `started_at + interval '15 minutes'`. The server-side database
reconciliation operation owns recovery; the API process, frontend, and client
elapsed time do not. Private alpha adds no background sweeper.

Every `POST /api/v1/backtests/run` invokes that operation. It preserves the
approved decision order by resolving identity first: a collision returns
immediately; an exact replay locks and reconciles that owner-scoped row if it is
stale before returning its current state. For a new identity with no existing
reservation, the operation then locks and reconciles at most `20` stale direct
jobs globally in deterministic `started_at ASC, id ASC` order before allowance
and capacity checks. This bounded pass releases capacity stranded by another
crashed API process without charging or admitting the new request.
`GET /api/v1/backtest-jobs/{id}` performs the same reconciliation for the
requested owner-scoped direct job before returning it. Each path rechecks
`operation_scope = backtests.run`, `status = running`, and staleness after the
row lock is acquired.

For each stale row, the finalizer and reconciler serialize on the same locked
job row and apply this evidence order:

1. Resolve the stable job-derived Run identity and query the fully finalized
   Run/evidence tuple first. `result_run_id` being null is not evidence that the
   tuple is absent.
2. If one complete owner-matching tuple exists, atomically link its Run, set
   `status = succeeded`, set `finished_at`, clear failure fields, and set
   `retryable = false`. Exact replay then returns the canonical
   `200 {"run": ...}` response.
3. If no fully finalized tuple exists, atomically set `status = failed`, use
   failure code `direct_execution_abandoned`, failure detail
   `execution_interrupted`, set `retryable = true`, and set `finished_at`.
   Exact replay returns `503` Problem Details with
   `code = direct_execution_abandoned`, `context.backtest_job_id`, and no
   `Retry-After`; it never runs the old key again. Here `retryable = true` means
   the user may intentionally start the request again after recovery, and a new
   execution requires a new `Idempotency-Key`.

Both terminal outcomes release their running-capacity slot in the same
transaction before admission evaluates a new request. If the finalizer obtains
the row lock first, it commits the complete tuple and `succeeded` transition
before the reconciler can inspect it. If stale reconciliation obtains the lock
first, its `failed` transition is terminal: a late process must not create,
attach, expose, or return a Run, change the job to `succeeded`, or deliver its
obsolete HTTP success. This lock order prevents an orphan public Run and keeps
every replay deterministic.

<a id="contract-request-boundaries"></a>
### Chat request-size and RFC 9457 ownership

These retained schema/security limits describe historical chat payloads, not a
served chat endpoint. Provider token or gateway defaults never defined them.

| Boundary | Inclusive maximum |
| --- | ---: |
| Entire request body | `65,536` UTF-8 bytes |
| `conversation_id` | `128` Unicode code points |
| `message` | `16,000` Unicode code points |
| `mentions` | `10` items |
| `mention.id` | `128` Unicode code points |
| `mention.label` | `120` Unicode code points |
| `mention.symbol` | `32` Unicode code points |
| `mention.description` | `256` Unicode code points |
| `mention.insert_text` | `64` Unicode code points |
| `mention.provider` | `64` Unicode code points |
| `action.label` | `120` Unicode code points |
| `action.labelKey` | `160` Unicode code points |
| `action.payload` serialized size | `16,384` UTF-8 bytes |
| `action.payload` container depth | `6` |
| Any `action.payload` object | `50` keys |
| Any `action.payload` array | `50` items |
| Any `action.payload` string | `4,096` Unicode code points |

The compact serialized-size calculation uses UTF-8 JSON, sorted object keys,
separators `,` and `:`, and unescaped Unicode (`ensure_ascii = false`). The
top-level `action.payload` object has container depth 1; each nested object or
array adds 1, while scalars add no depth. Exact boundary-sized values remain
valid.

The application/ASGI boundary counts actual received bytes. A valid declared
`Content-Length` above 65,536 is rejected immediately. Missing, invalid, or
chunked `Content-Length` uses the same cumulative byte counter and cannot bypass
the ceiling. Rejection occurs before JSON parsing, auth dependencies, quota,
persistence, providers, or the interpreter.

- A body above the raw ingress ceiling returns
  `413 request_body_too_large` as RFC 9457 JSON.
- A syntactically valid body that violates a field, list, payload-size, or depth
  rule returns `422 validation_error` with validation details in
  `context.errors`.
- Both responses include one `request_id` in the body and the identical
  `X-Request-Id` response header. Unexpected exceptions also return safe
  `500 internal_error` Problem Details with that same correlation value and no
  request body, secret, provider detail, or stack trace.

### Deployment health

The API and web service expose unauthenticated `GET /health`. The API keeps
`status: healthy` and `version: 1.0.0-alpha`. Both include `git_sha`, the full
40-character hexadecimal commit supplied by Render in `RENDER_GIT_COMMIT`.
Missing or invalid metadata returns `git_sha: null`. Each service reports its
own deployed commit, so matching values confirm that the two services run the
same revision. The web response uses `Cache-Control: no-store` and runs at
request time. Neither handler reads Git nor exposes other environment values.
Render supplies this metadata automatically; it is not a configured secret.

<a id="contract-openapi-authority"></a>
### OpenAPI authority and allowed differences

FastAPI `app.openapi()` is the canonical machine-readable source for registered
public paths, methods, parameters, request/response schemas, required fields,
and enums. `docs/api/openapi.yaml` is the checked compatibility artifact, not a
second API authority. This human contract remains authoritative for semantics
that OpenAPI cannot express, such as idempotent transition ownership and SSE
event ordering.

The checked artifact uses origin-relative servers and generated paths that
already contain `/api/v1`; `/api/v1` appears exactly once in the effective URL.

The structural compatibility gate excludes only these individually named
non-product operations:

- `GET /health`
- `GET /internal/readiness`
- `POST /internal/canary/requested-signup-denial`
- `POST /api/v1/dev/reset`

No public `/api/v1` product route may be hidden by a prefix or wildcard
allowlist. Documentation-only fields (`description`, `summary`, `operationId`,
`tags`, examples, and external documentation links) do not participate in the
structural comparison.

The retired chat streaming success-body exception no longer describes a public
operation. The retained conversation reads use their generated response schemas;
no replacement chat endpoint is introduced.

<a id="contract-run-action-reconciliation"></a>
### Stable Run action identity and ambiguous-result reconciliation

`confirmation_id` is the Run action identity. A `run_backtest` action must carry
the active `confirmation_id`, and `Idempotency-Key` must equal `confirmation_id`.
The confirmation artifact and its action payload are persisted, so retry,
reconnect, and reload can reproduce the same key and canonical identity without
browser-only storage.

A missing/blank header returns `400 idempotency_key_required`; a missing action
`confirmation_id` returns `422 validation_error`; and a nonmatching header and
`confirmation_id` return `409 idempotency_conflict`. All three reject before
usage, admission, persistence, or compute.

One action identity maps to one durable backtest job. The canonical Run id is
stable because finalization derives it from that same job identity and retries
reuse the job. A new intentional experiment requires a new confirmation and
therefore a new action identity.

The one-row rule applies to accepted reservation owners. A refused attempt may
have a separate terminal failure receipt with no reservation key; this is
audit evidence, not an executable job and not a second owner of the action
identity.

The owner-scoped lookup is
`GET /api/v1/backtest-jobs/by-action/{confirmation_id}` and returns the existing
`BacktestJobResponse`. It searches only `operation_scope = chat.run_backtest`
for the authenticated user. `confirmation_id` alone is not comparison input;
the server performs this exact lookup:

1. Read the owner-scoped reservation at
   `(user_id, chat.run_backtest, confirmation_id)`. If none exists, return
   `404 not_found`.
2. Load the immutable confirmed launch artifact through the chat job's required
   `confirmation_message_id` link and verify the same `user_id` and
   `conversation_id`. A missing link, missing artifact, or ownership mismatch is
   inconsistent durable state: return safe `500 internal_error`; the client
   must not replay the Run POST and may retry only this lookup.
3. Recompute the expected `chat.run_backtest` identity from that artifact's
   `conversation_id`, `confirmation_id`, and persisted full-width
   `launch_payload_hash`.
4. Compare the job's stored `identity_hash` to the recomputed value. A mismatch
   returns `409 idempotency_conflict` without returning job details; a match
   returns the existing job.

Therefore:

- `200` returns the current durable job and canonical Run when available.
- `404 not_found` means the owner-scoped reservation does not exist at lookup
  time. It is not a business failure; the client may replay the original action
  once with the same key and body. Atomic admission then returns the racing job
  or admits one job, never both.
- `409 idempotency_conflict` means the stable key was paired with different
  identity data. The client must stop automatic replay and show typed recovery.
- `500 internal_error` means durable lookup or required confirmation-artifact
  integrity failed. It does not prove absence or business failure; the client
  must not replay the Run POST.

A lost HTTP/SSE response is transport ambiguity. The client shows a typed
checking/recoverable presentation while it reads durable truth; `checking` is
not a durable job or turn status. A durable job that is `queued` or `running`
keeps the confirmation non-terminal. `succeeded` hydrates exactly one canonical
result. Only durable `failed`, `canceled`, or `expired` state may settle the
confirmation as unsuccessful. A timeout, disconnect, fetch exception, empty
response, or `404` lookup alone must never produce `could_not_run`.

<a id="contract-chat-turn-lifecycle"></a>
### Retained chat-turn lifecycle reads

Existing lifecycle rows remain readable through Business conversation history.
The retired web chat request boundary and runtime no longer create these turns.
The persisted terminal metadata and read-time recovery rules below continue to
interpret historical rows; they do not expose a new chat writer.

Every terminal assistant message for this ordinary turn persists immutable
`metadata.agent_runtime_turn` with `turn_id`, the lifecycle `request_id`,
`terminal = true`, and status `completed` or `recoverable_failed`. A
recoverable-failure message also stores `failure_code` and `retryable`. This
metadata is written with the terminal message before the lifecycle CAS, so it
remains discoverable if that CAS is the interrupted operation.

| State | Persisted meaning |
| --- | --- |
| `accepted` | User message and lifecycle identity are durable. |
| `running` | Runtime work had started for the accepted turn. |
| `completed` | A terminal assistant message/artifact is durable. |
| `recoverable_failed` | A terminal failure and retry metadata were persisted. |
| `abandoned` | A stale turn has no durable success or failure proof. |
| `reconciled` | Durable evidence proves `completed` or `recoverable_failed`. |

Server reconciler behavior remains part of the retained read path.

Allowed transitions are `accepted -> running`, `accepted|running -> completed`,
`accepted|running -> recoverable_failed`, `accepted|running -> abandoned`, and
`accepted|running -> reconciled`. `reconciled` requires
`reconciled_outcome` with the enum
`completed | recoverable_failed`. No-proof recovery transitions directly to
`abandoned`; `reconciled_outcome = abandoned` is invalid. Completed, recoverable-failed,
abandoned, and reconciled rows are terminal. Repeating the same transition with
the same message links/outcome is a no-op; a conflicting terminal transition is
rejected. Late success must not supersede the existing terminal-runtime-failure
guard.

One database-owned compare-and-set function locks the row, verifies the allowed
source state, applies the transition and message/receipt links, and returns the
current row. SSE completion only reports already-durable state. Client
disconnect/cancellation never marks a turn failed or abandoned by itself;
process loss and incomplete terminal persistence belong to reconciliation.

An `accepted` or `running` row becomes stale after `15 minutes` according to the
database clock and `stale_since = COALESCE(running_at, accepted_at)`. Before returning
`GET /conversations/{id}/messages`, the server selects at most `20` stale rows
for that conversation in deterministic `stale_since ASC, turn_id ASC` order;
private alpha adds no background sweeper.

For each locked row, the reconciler rechecks staleness and queries immutable
messages using this complete predicate: message `user_id` and `conversation_id`
equal the lifecycle row; `role = assistant`;
`metadata.agent_runtime_turn.turn_id = turn_id`;
`metadata.agent_runtime_turn.request_id = request_id`; `terminal = true`; and
status is `completed` or `recoverable_failed`. No message from another owner,
conversation, request, or turn qualifies.

Candidates are ordered by
`created_at ASC, outcome_precedence ASC, id ASC`, where
`outcome_precedence = 0` for `recoverable_failed` and `1` for `completed`; the
first candidate wins and its id becomes `assistant_message_id`. This preserves
the terminal-failure guard for equal timestamps. The winning message status
becomes `reconciled_outcome`. No checkpointer state takes part: the API opens
none since #2677. With no qualifying message, the row
transitions directly to `abandoned`, sets `failure_code` to `turn_abandoned`,
and adds retryable typed recovery.

Message reads project the current row into
`metadata.agent_runtime_turn` with `turn_id`, `status`, `terminal`,
`reconciled_outcome`, `failure_code`, and `retryable` where applicable. The
underlying immutable message is not rewritten. Frontends render that projection
and do not infer lifecycle from prose or elapsed browser time.

When a qualifying terminal assistant message exists, that linked assistant
message owns the read projection. For `status = abandoned`, no such message
exists and `assistant_message_id` remains null, so the accepted user message
whose `id = turn_id` owns the read projection. The message API returns that
persisted user message once and overlays this exact recovery metadata at read
time without rewriting the stored row:

```json
{
  "agent_runtime_turn": {
    "turn_id": "<turn_id>",
    "request_id": "<request_id>",
    "status": "abandoned",
    "terminal": true,
    "reconciled_outcome": null,
    "failure_code": "turn_abandoned",
    "retryable": true
  },
  "recovery": {
    "code": "turn_abandoned",
    "retryable": true
  },
  "retry_last_turn": {
    "request_message_id": "<turn_id>",
    "message": "<exact persisted user-message content>"
  }
}
```

If the accepted user message has `metadata.chat_action`, the projection also
copies that exact object to `retry_last_turn.action`; otherwise `action` is
omitted. The stable retry action type is `retry_last_turn`, keyed by
`request_message_id`, and clients must not derive it from display prose.

The frontend renders one presentation-only recovery row immediately after its
owning user message and before the next persisted message. It stays attached to
that message across cursor pages; a page that does not contain the owning user
message does not render an orphan recovery row. The recovery row is not an
assistant bubble and has no message id. No synthetic assistant message is
inserted into the API response, and no placeholder assistant message is
persisted solely to represent abandonment.

### Public evidence receipts

**Retired (#1996).** The operation descriptions in this section are historical;
see the [retirement ledger](#retired-operations-1996).

#### Approved answer-sharing extension

Founder decision 2026-09-14: sharing is enabled by owner selection and the exact
preview, under [conversation-sharing.md](specs/conversation-sharing.md). The
existing API and snapshot lifecycle support a user question plus its final answer,
selected in the conversation thread. Backtests, research, calculations and plain
answers qualify; confirmations and clarifications are not candidate units.

Version 1 receipts retain their payload and rendering. Version 2 uses the existing
closed `turns` wrapper in conversation order, with kinds `backtest`,
`research_answer`, `calculation`, and `answer`. New backtest leaves freeze question
and answer text beside the public run facts. Calculation leaves retain their
closed public card projection and freeze the final answer too. Optional additions
keep older version 2 documents readable. Plain answers have a closed leaf rather
than masquerading as sourced research.

There is no question/answer length cap, credential-shape scan, required source
list, link/source membership check, or refusal based on degraded output or memory
use. Sources and dates remain visible when present. Exact matching against private
Argus identifiers remains, and the projection adds no account data, hidden memory
records or unselected turns. User-written calculation inputs can be shared through
the explicit preview; absent publisher sources alone do not make them private.

The owner can read share candidates, preview a selection, and create its receipt
under `/conversations/{conversation_id}/public-excerpt-candidates`,
`/conversations/{conversation_id}/public-excerpt-preview`, and
`/conversations/{conversation_id}/public-excerpt`. Candidate reads supply typed
eligibility reasons and field identities for localization; the frontend never
classifies prose. Preview and creation share the same validation, with final
creation checking every source and the previewed payload digest again. One refused
turn refuses the entire selection. All owner endpoints require
`can_save_decision`, and the artifact endpoint becomes an adapter through the same
turn eligibility and receipt identity. The existing public route, owner list,
revoke, tombstone, rate limits, and flag-off byte identity continue to apply.

The reader receives only a frozen snapshot. Founder-locked 2026-09-14, a first
follow-up may import trimmed public history into a receiver-owned chat. This
supersedes the earlier no-fork clause. Reading never creates a chat or performs
provider work. The selected question and final answer render as an Argus thread,
with the owner's note at the top, snapshot date, and a follow-up composer. Exact
owner preview uses the same layout. Anyone with the link can read it without an
access list or sign-in wall; only the receiver-owned write needs authentication.
The existing guest bootstrap supplies that authentication for signed-out users.

Behind the default-off `CUADRAO_EVIDENCE_RECEIPT_SHARING_ENABLED` flag. While it is
off, every path below answers exactly as a route that does not exist: status 404
with body `{"detail":"Not Found"}`, produced by the same handler an unmatched path
uses. A distinctive problem body would still advertise that receipt code is
deployed, so the flag-off response is byte-identical to a deployment without this
lane, and that is pinned by test.

Owner endpoints, authenticated, registered accounts only (`can_save_decision`):

| Method   | Path                                               | Purpose |
| :------- | :------------------------------------------------- | :------ |
| `GET`    | `/conversations/{conversation_id}/public-excerpt-candidates` | **Retired (#1996).** List final answer units with server-owned eligibility |
| `POST`   | `/conversations/{conversation_id}/public-excerpt-preview` | **Retired (#1996).** Validate selected turns and return their exact public rendering payload |
| `POST`   | `/conversations/{conversation_id}/public-excerpt` | **Retired (#1996).** Recheck and freeze the previewed selection |
| `POST`   | `/evidence-artifacts/{artifact_id}/public-excerpt` | **Retired (#1996).** Compatibility adapter to the same single-message receipt |
| `GET`    | `/public-excerpts`                                 | **Retired (#1996).** The owner's receipt list for Data Controls |
| `DELETE` | `/public-excerpts/{snapshot_id}`                   | **Retired (#1996).** Revoke, immediately and irreversibly |

Public endpoints, unauthenticated:

| Method | Path                           | Purpose |
| :----- | :----------------------------- | :------ |
| `GET`  | `/public/receipts/{public_id}` | **Retired (#1996).** Read one frozen receipt |
| `POST` | `/public/receipt-funnel`       | **Retired (#1996).** Accept a viewer-side funnel stage; records nothing |

A result whose conversation has been deleted is no longer shareable: creation answers
`404` with the ordinary not-available detail, and the database refuses the insert even
if the deletion lands mid-request. Revoking is idempotent and emits no analytics
event.

Candidate reads return `{items}`, where each item is
`{message_id, question, kind, eligible, reason, field}`; the client counts the
eligible items, and no limit is part of the contract. Confirmations, clarifications and intermediate messages are omitted; a final
answer refused by the retained privacy/completion checks has `eligible: false`. The reason is a closed language-neutral
enum, and the client displays it in the owner's language. The private message id
is a selection input only; it never reaches a public snapshot payload.

Preview takes `{message_ids: UUID[], owner_note?: string | null}`. There must be
one or more distinct assistant message ids from this owned conversation. A
request carries at most 500 ids, a transport bound no conversation reaches and
not a product limit; the selection screen never shows it. The
server puts them in conversation order and returns
`{payload, payload_digest, kind, existing_receipt}`. Every turn passes the same
eligibility and privacy checks independently. No snapshot or funnel creation
event is written by preview. When this selection already has a live receipt,
preview returns that receipt's frozen payload and note.

Creation takes the same selection plus the required `payload_digest`. It repeats
the source checks and refuses with `409 receipt_preview_changed` if the public
content no longer matches the preview. A successful call returns
`{receipt: PublicExcerptListItem}`. Selection identity depends on the canonical
message selection, not the payload digest or owner note. Concurrent creation and
the artifact compatibility endpoint resolve the same live record. One refused turn means
no receipt is created for any part of the selection.

`POST /evidence-artifacts/{artifact_id}/public-excerpt` takes
`{"owner_note": string | null}`, bounded at 280 characters, and returns
`{"receipt": PublicExcerptListItem}`. Creating a receipt for a result that already
has a live one returns that receipt rather than minting a second link, including
when two concurrent requests race on the insert. Only a real insert counts as a
share, so a retry or a reload cannot inflate it. The share event is
`receipt_shared` (section 17.1), emitted from this insert by SPEC 0 package
0C-8; until then creation emits nothing.

`PublicExcerptListItem` is `{id, public_id, path, title, symbols, date_range, kind,
created_at, revoked_at, revocation_reason}`, where `date_range` is `{start, end}`
as ISO dates or null for research and calculations. `kind` is `backtest`,
`research_answer`, `calculation`, `answer`, or `mixed`; revocation reason is `owner_revoked`, `source_deleted`, or
`removed_by_argus`. It carries no source conversation, message, run, or artifact id. Clients
compose the shareable url as `origin + path`, so the backend owns no origin
configuration.

`GET /public-excerpts` is paginated, newest first, with `limit` (default 50, max
200) and an opaque `cursor`, returning `{items, next_cursor}`. It is paginated
rather than capped on purpose: this list is the only place an owner can find a
snapshot id to revoke, so a row hidden behind a cap would be a public page they
cannot take down. The cursor is keyset on `(created_at, id)` so identical
timestamps cannot drop or repeat a row across pages.

`GET /public/receipts/{public_id}` returns
`{public_id, status, kind, indexing, created_at, payload}`:

- `status` is `available` or `revoked`; `indexing` is always `noindex, nofollow`.
- A revoked receipt returns `200` with `status: "revoked"`, `payload: null`, and
  no `created_at`. It is a tombstone, not a `404`: the viewer already holds the
  link, and a not-found page only makes the sender look careless.
- An unknown `public_id` returns the same tombstone. With unguessable ids there is
  nothing to enumerate, so making unknown and revoked indistinguishable removes an
  oracle and gives a viewer with a stale link an honest page instead of a broken
  one.
- The request carries no credentials, and `payload` is the closed set documented in
  `docs/DATA_MODEL.md` section 12.1.3.
- `kind` derives from the frozen payload. A revoked or unknown receipt carries no
  kind or source information; both render the same tombstone.
- A stored payload this build cannot parse answers `503` with `Retry-After` and
  code `receipt_unavailable`, which the viewer's page reads as temporarily
  unavailable. It is not a tombstone: the row is intact, and telling a viewer their
  live link is gone for good would be permanent-sounding and wrong. It is also not
  an uncaught error, because this is the one Argus surface a stranger arrives at
  from a message.

`POST /public/receipt-funnel` takes
`{"stage": "viewed" | "try_argus" | "followed_up" | "signed_up", "kind": "backtest" | "research_answer" | "calculation" | "answer" | "mixed"}`
(kind defaults to `backtest` for compatible callers) and returns
`204`. It stores nothing, carries no identifier, and emits no analytics event:
wave 1 does not track share-page views or a share funnel (SPEC 0, section 0.5).
It stays a validated `204` so a receipt page already open in a browser does not
error when it reports a stage. It is not rate limited, because it does no work.
Follow-up intent stays in the receiver tab for the bridge to normal chat; it adds
no viewer identifier or tracking URL parameter.

#### Receiver-owned fork

`POST /public/receipts/{public_id}/fork` requires a current Argus user (registered
or guest). It takes `{request_id: UUID, language?: "en" | "es-419",
replace_guest_conversation_id?: UUID}` and returns
`{conversation: Conversation, created: boolean}`. The request id is retry identity,
not a viewer identifier. The client retains the text, destination and request id
until the normal chat stream reaches a terminal frame or canonical reconciliation
proves completion. Reload reconciles the same request before resending.
The server reuses that receiver-owned fork on replay, including after the existing
guest signup handoff transfers ownership. Creating the fork performs
no model, provider, calculation, simulation or allowance operation; the submitted
follow-up uses the existing normal chat endpoint after canonical hydration.

A nonempty existing guest chat returns `409 receipt_guest_choice_required`; the
client presents the existing Start over / create-account-or-sign-in / cancel
choice. Only explicit Start over sends that current conversation id. A stale
choice returns `409 receipt_guest_choice_stale`. Guest replacement and import are
atomic and preserve existing workspace expiry and allowance counters. A revoked,
deleted, unknown or tombstoned source cannot create a fork (`410
receipt_unavailable`). Already-created copies survive later source revocation.

Each selected turn contributes ordinary user/assistant history plus frozen public
card metadata labeled with the snapshot date. No owner note, private source ids,
run/job/confirmation state or calculation execution handle is copied. History
text is trimmed deterministically to at most 64 KiB UTF-8 total, fairly divided
across questions and final answers; text plus carried card metadata is at most
512 KiB. Oversized facts are refused before conversation creation/replacement.
Imported messages are excluded from naming, interest and memory, and charge no
usage. New backtests and calculations follow the receiver's normal flow and
allowances. Existing guest signup handoff retains the conversation and its copy.
The bounded carried context is preserved through runtime history selection;
normal recent-message limits apply to the receiver's own turns, not to the
selected snapshot turns. Internal provenance is not sent as model instructions.
No model-facing instruction or prompt fingerprint changes are part of this route.

Fork admission is limited to 60 requests per client identity per hour, with the
existing 429/Retry-After treatment. Context exceeding the documented bound returns
`413 receipt_context_too_large`; a retry id reused for another receipt returns
`409 receipt_request_conflict`. A deleted destination returns
`410 receipt_fork_deleted` instead of creating another copy.

Rate limits: receipt creation is 10 per hour and 30 per day, keyed by both user id
and client identity, answering `429` with `Retry-After`. The funnel endpoint is 60
per hour per client identity.

Error codes specific to this surface: `receipt_note_rejected` (422, the note carries
a private Argus identifier), `receipt_source_unsupported` (422, an ineligible turn or source),
`receipt_preview_changed` (409, the exact preview must be shown again), and
`receipt_sanitization_failed` (500, the payload could not be proven free of
never-expose data, so nothing was published).

Selection refusals retain `context.reason` and `context.field` in Problem Details.
Field is `question`, `answer`, `owner_note`, or `sources` where applicable. The
backend sends typed facts, and the owner UI supplies localized explanations. It
never repairs a refused field by redacting or truncating it.

A receipt either states the strategy that ran, in full, or it is not created. The
version 2 projection reads the same typed config, figures, costs and rules as the
result card, through a closed public fact-bank subset. A source that cannot project
fully answers `receipt_source_unsupported`; the receipt never invents missing
facts from the result prose.

The version 1 backtest payload remains unchanged. A link is opened by people whose language
has nothing to do with the author's, so `assumptions`, `strategy_facts`, `metrics`,
and `date_range` all carry closed keys and bare scalars, and every sentence, label,
number format, and date format is composed by the reader's client in the reader's
language. `content_language` names the language of the two author-written fields
that remain, `idea_title` and `owner_note`. A run whose assumptions, numbers, or
tested window will not project into that form answers
`receipt_source_unsupported`; there is no passthrough string field, because one
would reopen this defect under a new name.

Version 2 uses the closed `turns` wrapper, including for new singleton shares.
Research leaves freeze the question, answer, available typed sources and dates,
retrieval date, symbols, asset class, typed offered next step, note, content
language, framing and provenance. Sources are optional; links in the answer are
not required to appear in that list. These
audited author fields remain in the author's language. Labels, date and number
formats remain in the reader's language. No usage, raw card, provider, model,
memory, executable action text or private id is included.

The sole header entry belongs to registered owners. The former per-turn guest
conversion entry is dormant. The compatible `share_result` pending action carries
`conversation_id`, `action_id` and a required `message_id`; `artifact_id` remains
exclusive to `save_decision`. If a compatibility caller resumes that action after
claim, the same panel opens on its verified message. No anonymous owner can
create a receipt. See conversation-sharing.md section 6 for the final placement.

The same rule cuts the other way: a projection that cannot describe something
refuses rather than dropping it silently. An unknown metric key is refused, and a
payload that names a `benchmark_symbol` must carry a benchmark figure, so a receipt
can never name a benchmark and then show nothing about it.

## Admin Bypass

If `profiles.is_admin = true`, backend quota and rate-limit restrictions are bypassed.

> [!IMPORTANT]
> Admin bypass must never bypass ownership/RLS privacy rules.

## Error Responses

Errors follow RFC 9457 Problem Details.

**Standard shape:**
```json
{
  "type": "https://api.argus.app/problems/validation-error",
  "title": "Validation Error",
  "status": 400,
  "detail": "Symbol is required.",
  "code": "validation_error",
  "request_id": "uuid"
}
```

*Note: Success responses should also include `X-Request-Id` in the response headers.*

**Error Status Rules:**
- **400 Bad Request**: Invalid input
- **401 Unauthorized**: Missing or invalid auth
- **403 Forbidden**: Disabled feature or insufficient access
- **404 Not Found**: Missing resource or inaccessible resource
- **409 Conflict**: State conflict
- **413 Content Too Large**: Raw request body exceeds the endpoint ingress limit
- **422 Unprocessable**: Valid JSON but invalid domain request
- **429 Too Many Requests**: Rate limit exceeded
- **503 Service Unavailable**: A required fail-closed dependency is temporarily unavailable
- **500 Server Error**: Unexpected failure
- **503 Service Unavailable**: Temporary server capacity or required dependency unavailable

**Example 422 Problem Details:**
```json
{
  "type": "https://api.argus.app/problems/unsupported-timeframe",
  "title": "Unsupported Timeframe",
  "status": 422,
  "detail": "Supported timeframes are 1h, 2h, 4h, 6h, 12h, and 1D. Provider availability depends on asset class, timeframe, and date range.",
  "code": "unsupported_timeframe",
  "request_id": "uuid"
}
```

## Display Date Conventions

Machine-readable values must remain ISO 8601 (YYYY-MM-DD). User-facing cards and explanations must use readable display labels that respect the user's `locale`.

**Format:** `MonthName DD, YYYY` (or locale equivalent)
**Examples:**
- `en-US`: "January 1, 2022 to December 31, 2024"
- `es-419`: "1 de enero de 2022 al 31 de diciembre de 2024"
- Compact cards may derive shorter locale-aware labels from the same ISO fields
  instead of parsing the long `display` string; for example `Jan 1, 2024 → Mar
  31, 2024` in `en-US` and `1 ene 2024 → 31 mar 2024` in `es-419`.

```json
{
  "date_range": {
    "start": "2025-04-23",
    "end": "2026-04-23",
    "display": "April 23, 2025 to April 23, 2026"
  }
}
```

## Static UI vs. AI Response Translation

The API stores and returns language/locale preferences. Static UI translation is handled by the frontend i18n layer. AI response language is handled by backend prompt/orchestration using the resolved user language.

For the enabled private-alpha surface, every literal static translation key used
by frontend source must exist in both `en` and `es-419`. Catalog equality alone
is not sufficient: CI also checks source-extracted literal keys plus an explicit
typed inventory for dynamic keys. Runtime fallback can protect rendering but
cannot satisfy CI or release acceptance. Translated labels are presentation
only; application state and comparisons use language-neutral fields or enums.

**Reserved for later monetization:**
- **402 Payment Required**: Quota exhausted or paid entitlement required

> [!TIP]
> **Global Rule**: Backtest runs may not mix asset classes operationally. Legacy Collection rows may contain mixed organizational themes, but no current surface creates or manages them.

---

# 4. Core Domain Objects

## User

Application-facing user object.

```json
{
  "id": "uuid",
  "email": "user@email.com",
  "username": "alex",
  "display_name": "Alexandra",
  "preferred_name": "Alex",
  "language": "en",
  "locale": "en-US",
  "country": "MX",
  "currency_override": null,
  "currency": "MXN",
  "table_density": "normal",
  "is_admin": false,
  "onboarding": {
    "completed": false,
    "stage": "language_selection",
    "language_confirmed": false,
    "primary_goal": null
  },
  "created_at": "timestamp",
  "updated_at": "timestamp"
}
```

**Notes:**
- `display_name` is an identity field. It is what the account is called.
- `preferred_name` is what Argus calls the user when it addresses them, and it
  is deliberately not `display_name`: people fill an identity field with a legal
  name, so a greeting built from it addresses the account rather than the
  person. It is optional, because being addressed by name is not universally
  welcome. Null or absent means surfaces use no name, which needs no special
  handling.
  - Stated, never inferred. It is a setting; nothing derives it from
    conversation. The one runtime write is at first profile creation: when the
    person typed a name at sign-up, `preferred_name` starts as the first word of
    it (whitespace separated, at most 40 characters, otherwise left empty). That
    write happens once and never touches an existing row, so a name the person
    chose, changed or cleared is never overwritten. Sign-ins that carry no typed
    name start with it empty.
  - Bounded at 40 characters. Blank or whitespace clears it, which is how a user
    opts out after opting in.
- `country` is where the user lives, an ISO 3166-1 alpha-2 code chosen in
  Settings. It is stated, never inferred from conversation, IP or behavior
  (decision 8). Research sends it as the reader's location; null sends none.
- `currency` is read-only: `currency_override` when the user chose one,
  otherwise the currency the country implies (the first tender currency CLDR
  records there with no end date), and null when neither is known. Only the
  override is stored.
- `table_density` is the row height the person chose for dense tables such as
  Transacciones: `compacto` (40px), `normal` (48px), or `amplio` (56px). It is
  `normal` until they choose. Type size does not change, and phones ignore it.
- `email` is for auth/contact, not primary UX identity.
- `username` is optional for Alpha unless implemented.
- Supabase Auth owns identity/session.
- Argus `profiles` table owns product preferences.
- `onboarding` is deprecated legacy compatibility state from the removed
  explicit onboarding flow. It stays in responses so deployed clients keep a
  stable `/me` shape, but no product behavior reads it and no API writes it.

Profile PATCH responses preserve the same current owner-scoped `apple_identity`
projection as GET `/me`. After validating the requested profile fields, the route
reads the existing canonical identity before writing. An unavailable identity
returns 503 `apple_identity_unavailable` without a profile write. The Apple name
command also reads this projection before writing and retains its existing
503 `apple_name_unavailable` error. Neither response infers the session provider.

### Apple first-authorization display-name initialization

`POST /api/v1/me/apple-name` accepts only `{ "display_name": "María 李" }`.
It trims surrounding whitespace, preserves Unicode and interior spelling, and
rejects blank or more than 200 characters with 422. It returns the existing
canonical `UserResponse`, including the current owner-scoped `apple_identity`
projection and when a retry preserves an existing name.
The text is user-supplied account presentation, not verified legal identity.
It never fills `preferred_name` or copies names into Auth metadata.

The existing `CUADRAO_APPLE_REVOCATION_CAPTURE_ENABLED` flag keeps this command
default off. While off, the plain 404 is returned before authentication or body
parsing. When on, it requires the verified registered owner's account capability,
durable PostgreSQL, and one unambiguous current Apple identity from the shared
Auth identity reader. It makes no Apple or other provider call.

Initialization succeeds only for a new profile whose two name fields are absent
and whose internal initialization eligibility remains open. A successful seed,
any explicit display/preferred-name edit, a same-value write, or an explicit
NULL clear closes eligibility permanently. Unrelated partial profile edits leave
it open. Historical profiles are conservatively closed by the migration because
their earlier clear/edit history cannot be proven. They retain ordinary editing.

No request accepts a user ID, Apple subject, email, preferred name or eligibility
marker. Missing Apple identity returns 409 `apple_identity_missing`; an unavailable
identity/database returns 503 `apple_name_unavailable`; an account closed or
admitted to deletion returns 403 `account_unavailable`. Ordinary session
checks still apply. This server command does not establish native callback,
journal/relaunch or real first-authorization acceptance. Those remain separate
work. Name initialization and deletion admission serialize on the same Auth-parent
lock. A deletion run admitted before initialization acquires that lock prevents
any name write, including retries. A name transaction that obtains it first can
finish before deletion admission commits.

## Conversation

```json
{
  "id": "uuid",
  "title": "Tesla dip idea",
  "title_source": "ai_generated",
  "pinned": false,
  "archived": false,
  "deleted_at": null,
  "created_at": "timestamp",
  "updated_at": "timestamp",
  "last_message_preview": null,
  "preview": {
    "kind": "result",
    "symbols": ["TSLA"],
    "template": "buy_and_hold",
    "text": null
  }
}
```

**title_source options:**
- `ai_generated`
- `user_renamed`
- `system_default`

*AI-generated titles should be created from context after first prompt, save, or exit.*

`preview` is a read-time projection of the latest owner-scoped message, shared
by conversation lists (including archives), chat history, Recents and search.
Its kind is `text | result | confirmation | assumptions | breakdown | empty |
unavailable`; `symbols` and `template` are optional context facts. Only `text`
previews may carry verbatim ordinary conversation/user text. Artifact previews
never carry stored assistant prose; the current frontend language bundle voices
their kind and facts. Existing messages receive this projection immediately,
without a database backfill or a model call. The compatibility
`last_message_preview` response is null for artifact messages. A missing source
produces `unavailable`, never a saved-prose fallback.

## Message

```json
{
  "id": "uuid",
  "conversation_id": "uuid",
  "role": "user",
  "content": "What if I bought Tesla dips?",
  "created_at": "timestamp",
  "metadata": {}
}
```

**Allowed roles:**
- `user`
- `assistant`
- `system`
- `tool`

Saved-message fields are recorded in [Saved message shapes](message-shapes.md). `Message` in `src/argus/api/schemas.py` owns the saved object. The OpenAPI component `Message` is generated from that model. The metadata keys below are not fields of the model.

Message `metadata` may include structured continuity artifacts. Assistant
messages may store `pending_strategy`, `confirmation_card`,
`confirmation_payload`, `result_card`, `result_run_id`, `latest_run_id`,
`result_strategy_id`, and `result_conversation_id`. Additive artifact metadata
may also include `artifact_id`, `artifact_type`, `artifact_status`,
`active_artifact_id`, `supersedes_artifact_id`, `saved_strategy_id`,
`failed_action`, `retry_last_turn`, `recovery`, `clarification`,
`result_fact_bank`, and `discovery`. When the reply's punctuation was rewritten
at the point it became visible (the copy rule allows no em dash in any
language), the assistant message and the live `final` payload carry
`reply_rewrites`, for example `{"em_dash": 1}`; the key is absent when nothing
was rewritten. User messages created by action chips may store
`chat_action` so the transcript can hydrate the selected chip as an action item
after reload. Action chip requests and
persisted `chat_action` metadata should preserve `label` plus `labelKey` so
localized transcript chips survive reload. Clients use these fields to hydrate
cards and actions after reload. A runnable confirmation card must include
`confirmation_id` and `confirmation_state`; only the latest active confirmation
can execute. Older legacy cards without that identity are transcript history
and cannot execute. Confirmation cards should include stable
machine-readable fields alongside display labels:

- `kind`: new cards emit `"backtest"`. The web intake boundary normalizes only
  an absent legacy kind to backtest; an explicit unknown kind cannot render a
  backtest card or its execution actions.
- `status`: stable confirmation status code such as `ready_to_run`, `running`,
  `run_complete`, or `could_not_run`.
- `statusLabel`: legacy/user-facing fallback label for old clients and old
  persisted cards.
- `rows[].key`: stable row identity such as `strategy`, `assets`, or `period`.
- `rows[].label` / `rows[].labelKey`: display fallback plus frontend i18n key.
- `asset_class`: optional stable run universe class such as `equity`,
  `crypto`, or `currency_pair`; clients may render this as muted trust metadata.
- `date_range`: optional canonical `{ start, end, display }` range for cards
  whose period row is visually compacted from ISO fields.
- `retest_period`: optional backend-owned typed sidecar for Retest
  confirmations. Its canonical shape is:
  - `original_date_range`: the source Run's immutable `{ start, end }` range.
  - `requested_date_range`: the preserve-start candidate range requested from
    coverage validation.
  - `effective_date_range`: the provider-covered `{ start, end }` range used by
    the visible strategy and executable launch.
  - `duration_days`: the effective range's integer day span.
  - `duration = { unit, count, approximate }`: the backend-derived natural
    duration descriptor rendered by the client; `unit` is `year`, `month`, or
    `day`.

  The client renders the original-to-effective transformation and the natural
  effective duration only after a dossier action has passed the pre-click
  availability gate. Same-period Retest never reaches confirmation, so the Run
  action always keeps its normal localized label. There is no second action,
  modal, toast, or client-owned execution state.
- `period_adjustment`: optional typed sidecar with
  `code = effective_window_adjusted`, `requested_date_range`,
  `effective_date_range`, and optional `limited_by = { symbol,
  first_available }`. The frontend renders one localized, provider-neutral
  assistant lead-in directly above the corrected card. When `limited_by` is
  present the lead-in names that symbol and its first available date; cards
  without it keep the shared data window reason. The backend emits this
  sidecar only when `data_coverage.adjustment_reason =
  provider_coverage_adjustment`; ordinary calendar alignment, full coverage,
  and legacy coverage without a reason omit it. Clients must not infer the
  reason from dates.
- `display_facts`: canonical facts for localized card metadata, such as
  `timeframe`, `data_through`, `fees`, `slippage`, and `benchmark_symbol`, plus
  `capital` or the distinct recurring-plan roles `starting_capital`,
  `recurring_contribution`, and `contribution_period`. The shared
  `argus.agent_runtime.confirmation_facts.confirmation_display_facts` projection
  owns these values for both cards and assumptions answers. Clients render the
  facts through their language bundles. Legacy `assumptions` prose is
  non-presentational compatibility context and must never become a fallback.
- `actions[].label` / `actions[].labelKey`: display fallback plus frontend i18n key.

A confirmation card composes no prose. Cards carry no `summary` field, and a
card turn's message `content` is empty. Rows persisted before that carry the
retired English `summary` sentence in both places; the reader boundary blanks
the content and drops the field, so no reader receives it in any language.
Every other consumer derives from the card's typed facts through
`argus.domain.confirmation_turn_facts`, each fact from one owner with no
fallback: `strategy_type` and the `date_range` start and end from the card, and
`symbols` from `confirmation_payload.strategy.asset_universe`, since the card
holds no symbol list. A legacy card missing a fact yields `null` for that fact,
never a payload value. Model thread history and artifact naming receive
them as `{"confirmation_card": {"strategy_type", "symbols", "date_range"}}`
JSON, and the stored `last_message_preview` search text is the same facts
joined by spaces.

An assumptions answer has `response_intent.kind = artifact_assumptions` and
`response_intent.facts = { artifact_kind, asset_class, display_facts }`.
`artifact_kind` is `confirmation` or `current_idea`; the fact values come from
the visible card or its typed confirmation payload. An empty
`assistant_response` is valid for this successful `ready_to_respond` turn. The
API persists the typed answer and a completed terminal message; the frontend
voices it in the current workspace language for live display, reload, and copy.
This answer does not approve, change, consume, or recreate a confirmation.

For old confirmations without `display_facts`, the typed payload can supply the
same projection. Missing facts yield localized unavailable copy. Historical
freeform assumptions replies that stored neither an assumptions-specific
response intent nor another typed discriminator cannot be classified safely;
they retain ordinary transcript behavior. Clients must not infer their purpose
or recover missing facts by parsing the saved English prose.

Clients must use `status` and `rows[].key` for behavior. They must not infer
card state from translated display labels. Result actions that mutate state must
reference a canonical run id. `result_fact_bank` is a backend-provided,
run-derived context object for result follow-ups; it is not a second metrics
source of truth. On every public read it also carries `figures`, the
one-decimal display projection of its own `metrics` (`total_return_pct`,
`benchmark_return_pct`, `delta_vs_benchmark_pct`, `benchmark_comparison_claim`,
`max_drawdown_pct`, plus `gross_total_return_pct`, `net_total_return_pct` and
`return_drag_pct` when costs were modeled). `delta_vs_benchmark_pct` is the shown
return minus the shown benchmark return, and `return_drag_pct` is the shown gross
return minus the shown net return; the stored engine value is quoted only when a
return is missing. Public runs carry the same `figures` beside their
`metrics`. The backend rounds once, with the same rounding its own prose uses;
clients print those digits verbatim with locale separators and grouping and
never round `metrics` for display. Legacy `saved_strategy_id` metadata remains
readable after reload, but clients must not use it to expose a new write action.

Result Quick Take and Breakdown may carry the additive, closed
`result_readout_content` object:

```json
{
  "schema_version": "result_readout/v1",
  "surface": "quick_take",
  "language": "en",
  "text": "The complete, validated model readout."
}
```

`surface` is `quick_take | breakdown`; `language` is `en | es-419` and records
the workspace language at composition time. `text` is the accepted complete
model draft, or null when generation/grounding failed. Unknown envelope fields
are invalid. The envelope is persisted at creation, transported through live
finals, message metadata, completed job responses and the canonical result
card, and never reconstructed from legacy prose. Breakdown messages carry
their own envelope. The web displays text only for a supported envelope whose
surface and language match the frame and current workspace language.
Missing/legacy, malformed, failed or mismatched envelopes use the existing
typed template. Readouts saved before this lane remain template-only. A new
Breakdown request, including one for an older run, creates a new message with
the current workspace language; it does not replace any saved readout. There is no read-time
model call, translation, historical rewrite or partial-draft display.
`result_readout_source`, `result_readout_fallback_used` and optional
`result_readout_failure_mode` record generation provenance for both surfaces;
existing Breakdown provenance remains read-compatible.

The card owns numerical reporting. Quick take tells the first-glance historical
story; Breakdown develops what holding through the run involved and the
tradeoffs, without repeating Quick take or the card's figures. A figure appears
in prose only when needed to explain a point, through the existing fact
references. A supported next historical test may follow naturally from that
story; it is not investment advice and does not replace the typed action
controls. Frames, labels and their order are unchanged.

Before creating that public envelope, both composers derive facts from the same
internal labeled fact sheet. Each fact identifies its canonical value, unit, meaning,
scope, return basis and stored or derived source. Executed fills are distinct
from completed trades; annualized volatility is distinct from daily returns;
ending nominal equity is distinct from whole-period extrema; starting capital
is distinct from recurring contributions. Optional chart data retains its
dated series meaning. Historical drawdown endpoints are unavailable unless
retained evidence supports their chronological reconstruction; a nominal DCA
chart cannot establish a flow-adjusted drawdown event.

Quick take receives the full labeled sheet. Breakdown receives only labeled
headline scalar facts a sentence could need: tested dates, return and benchmark
comparison, risk, capital and contributions, costs, ending and peak value, and
executed fills versus completed round trips. Available drawdown endpoints remain
explicitly labeled. Chart series, markers, internal field paths and full row
metadata never enter its provider request. The full sheet remains an internal
source for this projection; search cannot add to or replace stored run facts.

The internal structured model draft contains `language`, complete `text`, and
`figures`. Each declared run figure carries its supplied `fact_key` and the
`value` as written, without a quote or occurrence index. Breakdown uses the
supplied plain-language fact label as the key. Model input provides the card's
rounded display values: one decimal for percentages, whole dollars for USD
account values, and localized dates. Stored facts retain their original precision.
One reference per distinct fact
is sufficient even when the prose repeats the number. Code checks each declared
key and value against that run fact within display rounding, with exact counts
and calendar dates. It does not require numeric occurrence coverage: a number
without a reference, including a number in an asset name such as S&P 500, does
not reject the readout. Invalid declared references reject the complete draft.
The model-reported written language must
match the normalized workspace request; a mismatch records `language_mismatch`
and uses complete fallback. This is a structured self-report, not an independent
language classifier, and references do not establish arbitrary prose entailment.
Model quality therefore still requires case-by-case factual review. Invalid
schema, empty drafts and provider failure also select complete fallback. There
are no benchmark-claim or internal-field prose regex gates, required mentions,
figure limits, or per-occurrence bookkeeping.

Quick take is composed on the OpenRouter `readout` tier, with both model keys
set to `openai/gpt-5.6-luna` and no search. Only readout-tier requests omit
`temperature`; every other tier keeps its existing parameters. Breakdown uses a readout-owned Luna
constant through the existing Perplexity Agent client with only `web_search`
and `fetch_url`. Its public message kind stays `result_breakdown`; it is no
longer an OpenRouter task. The chat and context environment keys retain their
other task owners. Before dispatch, Breakdown claims capacity through the same
request-scoped research admission owner as research answers. Capacity refusal makes no provider call and selects the complete template
with `result_readout_failure_mode = research_capacity_exhausted`.

Breakdown uses the same three-field internal draft contract. Its short request
asks what happened to the assets during the tested window and why, what holding
through it was like, and how the test compared with the benchmark, explained for
a normal person with sources. `source_figures` and `citations` are not model
output fields. Code does not request or validate per-claim quotes, occurrences
or dates. The run remains the sole owner of simulation figures; web search adds
historical context and never modifies or resolves a run fact.

Perplexity's returned sources travel separately in the existing
`research.sources` sidecar on live finals and persisted message metadata. The
shared research source projection owns each entry's `title`, `domain`, `url` and
optional `source_date`, including the existing source selection and cap. The
web uses its existing Sources button and panel for Breakdown on completion and
after reload; dates use the current workspace locale. Fallbacks retain returned
sources with the research sidecar's degraded code, so the panel describes where
Argus looked. An absent source date does not discard prose.

Code does not append a bibliography to accepted `text`. The writing brief asks
for short descriptive inline link text in the supporting sentence, never a bare
URL. Before saving an accepted Breakdown, code retains hyperlinks only to URLs
returned with that draft. A bare returned URL uses its source title; a link to
an unreturned URL loses its link while preserving its visible words. This same
saved text travels in live finals and reloads. No additional readout envelope
fields or figure references are exposed. The writing brief asks the model to
distinguish documented
events from inference and excludes forecasts and investing advice. Returned
sources do not prove the truth of every claim; factual review remains required.
Received Breakdown usage is recorded through the shared
research cost ledger even when the draft is rejected; unpriced usage retains the
existing invoice-reconciliation path.

Fact sheets and figure references are internal generation inputs/output, not
additional public readout fields. The closed public envelope above is unchanged.
Only accepted complete prose crosses it; language/figure rejection details use
the existing source/fallback/failure metadata. No read-time composition or
historical rewrite is introduced.

While a Breakdown is pending, its existing frame owns exactly one localized
working state; the generic stream status row does not repeat it. With durable
persistence, the action first reserves a `chat.research` job and saves its
acknowledgement, then starts completion work outside the browser stream. The
acknowledgement carries `artifact_presentation_kind = breakdown` and the existing
`backtest_job` envelope. Job polling serves the saved complete answer as
`result_message`; its `backtest_job_id` replaces that job's pending frame, live
and after reload. The shared research finalizer persists the answer before
linking `execution_metadata.research_result_message_id` and settling the job.
The job stores the source run id and requested language, never another run or
chart series. A disconnect neither cancels composition nor starts another call.

Development memory persistence has no job endpoint. Its retained completion task
uses the existing ordinary-turn finalizer even when the stream is canceled.
Reload derives its pending frame from the saved `show_breakdown` user action and
accepted/running lifecycle, then the existing turn-recovery reader obtains the
saved terminal answer without calling a model. The completed response selects
accepted prose or the template. Empty
pending content is not evidence that saved run facts are insufficient, and empty
legacy message content does not leave a completed envelope permanently working.

The internal headline facts include the worst drawdown's high and low balances,
dates and dollar decline computed from unrounded balances, plus the whole-test
peak date. Dated headline groups are ordered before composition. Display rounding
is applied after arithmetic; chart series and markers stay out of the Breakdown
request. Missing dated evidence remains unavailable.

Template readouts and dossier outcomes render from the same typed run facts
in the current workspace language. The figures those
surfaces share with the result card (returns, the benchmark gap, worst drop)
are the backend's `figures`: rounded once from the engine's returns, with the
gap stated as the difference of the two returns as shown, and printed verbatim
in the workspace locale. Only the backend owner states that difference and no
reader rounds a figure a second time, so the card, the prose beside it, and the
dossier cannot show two numbers for one fact. Original LLM result prose remains
immutable audit/model context, not a presentation fallback. Only the versioned, creation-time envelope above
authorizes visible model readout text.
Public result messages carry empty `content`; live result finals carry empty
`assistant_response`. Public run/card payloads omit stored `quick_take`,
`breakdown`, `result_readout`, and `audit_context`, including nested copies.
The public dossier outcome carries `result_fact_bank` instead of `quick_take`.
Breakdown replies carry `response_intent.kind = result_breakdown` and
`facts.result_fact_bank`; legacy breakdown action metadata derives that intent
on read. Old incomplete message facts can be repaired from the owner-scoped
canonical run in a bounded batch, without rewriting history. Unavailable facts
produce localized unavailable text, not translated or regenerated source prose.

Public assistant message metadata and live chat finals carry
`artifact_presentation_kind`: `result`, `breakdown`, `assumptions`,
`confirmation`, or `null` for an ordinary answer. The API reader computes this
from the canonical artifact classifier on every read, including legacy rows;
it is not a second persisted fact. History hydration uses this field for the
result readout fallback. A `result_fact_bank` by itself does not authorize a
client to replace voiced text: factual follow-ups can carry the bank as context.

## Legacy Strategy Record

A retired saved-executable-idea record retained for owner-scoped historical
reads and direct `backtests/run` compatibility. There is no Strategy CRUD API.

```json
{
  "id": "uuid",
  "name": "Tesla RSI Dip",
  "name_source": "ai_generated",
  "template": "rsi_mean_reversion",
  "asset_class": "equity",
  "symbols": ["TSLA"],
  "parameters": {},
  "metrics_preferences": [
    "total_return_pct",
    "win_rate",
    "max_drawdown_pct"
  ],
  "benchmark_symbol": "SPY",
  "pinned": false,
  "deleted_at": null,
  "created_at": "timestamp",
  "updated_at": "timestamp",
  "strategy_surface_metrics": {
    "display_mode": "symbol_rows",
    "as_of_run_id": "uuid",
    "columns": [
      {
        "key": "total_return_pct",
        "label": "overall profit"
      },
      {
        "key": "max_drawdown_pct",
        "label": "max drawdown"
      },
      {
        "key": "win_rate",
        "label": "win rate"
      }
    ],
    "rows": [
      {
        "symbol": "XYZ",
        "asset_name": "Block",
        "values": {
          "total_return_pct": "+8.5%",
          "max_drawdown_pct": "-1.8%",
          "win_rate": "+42.5%"
        }
      },
      {
        "symbol": "BTC",
        "asset_name": "Bitcoin",
        "values": {
          "total_return_pct": "+103.5%",
          "max_drawdown_pct": "-21.7%",
          "win_rate": "-21.7%"
        }
      },
      {
        "symbol": "SOFI",
        "asset_name": "SoFi Tech",
        "values": {
          "total_return_pct": "+18.4%",
          "max_drawdown_pct": "-8.4%",
          "win_rate": "+54.5%"
        }
      }
    ],
    "headline": {
      "label": "Best performer",
      "value": "BTC +103.5%"
    }
  }
}
```

**Legacy Strategy read constraints:**
- One strategy may apply to one symbol or multiple symbols.
- Maximum 5 symbols.
- All symbols must be from the same asset class.
- Mixed equity + crypto + currency-pair backtests return **422 Unprocessable Content**.
- Cross-asset strategies are deferred.
- Historical metric preferences and `as_of_run_id` display metadata remain
  readable compatibility fields only. They do not define a current Strategy
  surface.

## Legacy Collection Record

A retired grouping record retained for owner-scoped historical reads. There is
no Collection CRUD or attachment API.

```json
{
  "id": "uuid",
  "name": "Tech Ideas",
  "name_source": "ai_generated",
  "pinned": false,
  "strategy_count": 4,
  "deleted_at": null,
  "created_at": "timestamp",
  "updated_at": "timestamp"
}
```

Legacy Collections are organizational records, not portfolio simulations. No
current flow creates, attaches, searches, or manages them.

## Backtest Run

Immutable simulation result.

Ownership hardening:

- Because the backend uses a Supabase service-role client, any supplied
  `conversation_id` or `strategy_id` parent reference must be checked against
  the current authenticated user before a `backtest_runs` row is inserted.
- Direct `/backtests/run` requests with an explicit unowned or missing
  `conversation_id` return `404 not_found` rather than creating an orphaned or
  cross-tenant child row.
- Durable `backtest_jobs` and run context-packet attachments follow the same
  service-role parent ownership rule before inserting child rows.

```json
{
  "id": "uuid",
  "conversation_id": "uuid",
  "strategy_id": "uuid",
  "status": "completed",
  "asset_class": "equity",
  "symbols": ["NVDA", "BYD"],
  "allocation_method": "equal_weight",
  "benchmark_symbol": "SPY",
  "metrics": {
    "aggregate": {},
    "by_symbol": {}
  },
  "config_snapshot": {
    "template": "rsi_mean_reversion",
    "asset_class": "equity",
    "symbols": ["NVDA", "BYD"],
    "timeframe": "1D",
    "start_date": "2022-03-18",
    "end_date": "2024-12-31",
    "requested_date_range": {
      "start": "2022-01-01",
      "end": "2024-12-31"
    },
    "effective_date_range": {
      "start": "2022-03-18",
      "end": "2024-12-31"
    },
    "data_coverage": {
      "schema_version": "market_data_coverage_v1",
      "outcome": "adjusted_coverage",
      "adjustment_reason": "provider_coverage_adjustment",
      "dataset_id": "sha256:...",
      "observations_by_symbol": {
        "NVDA": 700,
        "BYD": 681,
        "SPY": 700
      }
    },
    "side": "long",
    "starting_capital": 1000,
    "allocation_method": "equal_weight",
    "benchmark_symbol": "SPY",
    "parameters": {}
  },
  "conversation_result_card": {
    "title": "Moon Mission (Buy the Dip)",
    "asset_class": "equity",
    "artifact_type": "backtest",
    "idea_id": "uuid",
    "idea_version_id": "uuid",
    "evidence_artifact_id": "uuid",
    "evidence_lifecycle": "captured",
    "date_range": {
      "start": "2022-03-18",
      "end": "2024-12-31",
      "display": "March 18, 2022 to December 31, 2024"
    },
    "status_label": "Simulation Complete",
    "rows": [
      {
        "key": "total_return_pct",
        "label": "Total Return (%)",
        "value": "+23.0%"
      },
      {
        "key": "top_bottom_performer",
        "label": "Top / Bottom Performer",
        "value": "NVDA (top), BYD (bottom)"
      },
      {
        "key": "cash_value",
        "label": "Cash Value ($)",
        "value": "$10k → $31.4k"
      },
      {
        "key": "max_drawdown_pct",
        "label": "Max Drawdown",
        "value": "11%"
      },
      {
        "key": "benchmark_delta",
        "label": "Benchmark",
        "value": "+5.0% vs SPY"
      },
      {
        "key": "holding_period",
        "label": "Holding Period",
        "value": "6 months"
      }
    ],
    "assumptions": [
      "Universe: NVDA, BYD.",
      "Simulation uses long-only preset.",
      "Starting capital: $10,000.",
      "Allocation: equal weight.",
      "No slippage or fees included.",
      "Benchmark: SPY."
    ],
    "execution_costs": {
      "fee_bps": 10.0,
      "slippage_bps": 5.0,
      "gross_total_return_pct": 23.2,
      "net_total_return_pct": 23.0,
      "return_drag_pct": 0.2,
      "benchmark_treatment": "same_modeled_costs"
    },
    "actions": [
      {
        "type": "show_breakdown",
        "label": "Explain result",
        "presentation": "result",
        "payload": {
          "run_id": "uuid",
          "strategy_id": null,
          "conversation_id": "uuid"
        }
      },
      {
        "type": "refine_strategy",
        "label": "Refine idea",
        "presentation": "result",
        "payload": {
          "run_id": "uuid",
          "strategy_id": null,
          "conversation_id": "uuid"
        }
      }
    ],
    "chart": {
      "kind": "portfolio_equity",
      "series": [
        { "time": "2022-03-18", "value": 10000.0 },
        { "time": "2022-03-21", "value": 10042.5 }
      ],
      "markers": [
        {
          "time": "2022-03-18",
          "type": "entry",
          "label": "Buy NVDA, BYD",
          "symbols": ["NVDA", "BYD"]
        }
      ],
      "currency": "USD",
      "base_value": 10000.0,
      "value_summary": {
        "peak_value": 12042.5,
        "lowest_value": 9875.0,
        "currency": "USD",
        "source": "strategy_portfolio_equity_close"
      },
      "exploration_policy": {
        "minimum_visible_observations": 6,
        "minimum_meaningful_duration": "P1M"
      },
      "marker_summary": {
        "total_groups": 124,
        "included_groups": 80,
        "sampled": true
      },
      "attribution": "TradingView Lightweight Charts"
    }
  },
  "trades": [
    {
      "time": "2022-01-03",
      "type": "entry",
      "label": "Buy NVDA, BYD",
      "symbols": ["NVDA", "BYD"]
    }
  ],
  "created_at": "timestamp"
}
```

New coverage records include the code-owned `adjustment_reason`:
`none`, `calendar_alignment`, or `provider_coverage_adjustment`. The field is
optional when reading older records. Requested and effective ranges remain
independent provenance; consumers must not classify their difference with
fixed day thresholds.

When one series' own history sets a start later than the request and the first
session the window could open, new coverage records also carry
`limited_by = { symbol, first_available }`: the series whose first bar is the
effective start, and that bar's ISO date. Calendar alignment, full coverage,
starts set by interleaved gaps, and older records omit it. Like
`adjustment_reason`, it is provenance and is not part of the launch identity.

`save_strategy` is accepted only as a stale-action compatibility request. It
never mutates Strategy records; Argus responds that the completed run remains
available in conversation/history. Completed runs are captured automatically as
evidence, while user commitment is represented by an explicit `DecisionNote`.
A `DecisionNote` attaches to a computation: a backtest's evidence artifact, or
the message that carried a computed answer (see "Decisions on computed
answers" in section 15).

**Result chart contract:**
- `chart.kind` is currently `portfolio_equity`.
- `chart.series` is the aggregate portfolio equity curve. Multi-symbol runs must use the equal-weight portfolio curve, not a symbol comparison chart.
- `chart.value_summary` mirrors aggregate strategy portfolio equity close values for result-card details. It is not an asset OHLC high/low and does not describe the benchmark.
- Legacy persisted `chart.value_extrema` may be read as a fallback only; new writers must emit `chart.value_summary` as the canonical shape.
- `chart.markers` contains capped entry/exit events derived from executed fills only. Raw strategy signals, blocked exits while flat, and duplicate blocked entries must not appear as chart markers.
- `chart.exploration_policy` is an optional, additive object of generic
  presentation hints resolved by the backend from the strategy capability and
  canonical run config: `minimum_visible_observations` (positive integer,
  default 6) and optional `minimum_meaningful_duration` (single-unit ISO-8601
  calendar duration such as `P1M` or `P2W`, may be null or omitted). It carries
  no strategy, template, provider, timeframe, language, or display identity;
  the frontend derives range eligibility from actual `chart.series` timestamps
  plus these hints only.
- `chart.marker_summary` is an optional, additive object recording exact
  executed-fill marker-cap evidence: `total_groups` counts typed executed-fill
  marker groups before the backend cap, `included_groups` is the persisted
  marker count, and `sampled` is true exactly when
  `included_groups < total_groups`.
- Chart range/viewport exploration is presentation-only. Selecting a preset or
  custom range, panning, zooming, or resetting must not trigger any API call,
  provider request, simulation, resampling, usage charge, or durable write, and
  must not change full-run metrics or the result-card date period.
- Legacy persisted charts omit `exploration_policy` and `marker_summary`;
  readers fall back to observation-only range eligibility and make no claim
  about marker completeness or sampling.
- The frontend must keep TradingView attribution visible when rendering Lightweight Charts.

**Result execution costs contract:**
- `execution_costs` is optional and appears only when the engine modeled nonzero execution costs for the completed run.
- Idealized legacy runs omit `execution_costs` and keep the existing no-fees/slippage assumption.
- `fee_bps` and `slippage_bps` are modeled per-trade costs in basis points.
- `gross_total_return_pct`, `net_total_return_pct`, and `return_drag_pct` describe strategy return before costs, after costs, and the gross-minus-net drag in percentage points.
- `benchmark_treatment` is currently `same_modeled_costs`, meaning the benchmark comparison used the same modeled cost assumptions.

**Reproducibility contract:**
- Before a runnable confirmation or direct run exists, the backend fetches the
  requested symbols and benchmark once to compute a viable common data window.
  The requested window remains provenance; `start_date`, `end_date`, result
  cards, metrics, benchmark comparison, and chart use the effective window.
- If the common window is shorter, chat returns one corrected confirmation card
  in the same turn. If there is no viable common window or coverage is too
  sparse, chat returns typed recovery with no runnable card and direct execution
  returns `422 no_common_data_window` or `422 insufficient_common_data`.
- Execution must revalidate the approved effective window. A changed window is
  rejected as `approved_data_window_unavailable`; it is never silently adjusted
  after approval.
- Persisted legacy confirmations without a validated coverage preflight are not
  executable. They return to preflight and require approval of a fresh card.
- Metrics, benchmark alignment, chart construction, finalization, reload, and
  evidence provenance share the same prepared execution dataset identity. Edge
  gaps may not be backward-filled.
- Direct `/backtests/run` records store the normalized engine config directly in
  `config_snapshot`.
- Chat-launched runtime runs may also include
  `config_snapshot.engine_config`, which is the exact normalized engine config
  executed by the launch adapter. Readers should prefer this replay payload when
  present and must not reconstruct run inputs from result-card display copy.
- Benchmark comparisons require sufficient benchmark observations over the
  selected window. The benchmark must have a real observation on the window's
  first and last bar for every template: the first bar anchors the normalized
  curve and is the buy-and-hold benchmark's fill, the last is every
  template's ending value, and neither may be a forward-filled price. A
  benchmark that merely spans the window without trading on those bars, one
  that starts late or ends early, or one too sparse to support a trustworthy
  aligned curve returns `503 benchmark_data_unavailable` instead of silently
  backfilling a comparison.

## Backtest Job

Durable execution state for a chat-confirmed or admitted direct backtest. A job
is not the result truth; a successful job writes an immutable `backtest_runs`
record and references it through `result_run_id`. The example below is a chat
job; direct jobs may have null `conversation_id` and `queued_at`, and start with
`status = running` plus non-null `started_at`.

```json
{
  "id": "uuid",
  "user_id": "uuid",
  "conversation_id": "uuid",
  "request_message_id": "uuid",
  "confirmation_message_id": "uuid",
  "operation_scope": "chat.run_backtest",
  "idempotency_key": "uuid-or-client-key",
  "identity_hash": "sha256:...",
  "payload_hash": "sha256:...",
  "launch_payload": {
    "strategy": {},
    "config": {}
  },
  "status": "running",
  "priority": "normal",
  "attempts": 1,
  "max_attempts": 1,
  "queued_at": "timestamp",
  "started_at": "timestamp",
  "finished_at": null,
  "result_run_id": null,
  "failure_code": null,
  "failure_detail": null,
  "retryable": false,
  "execution_metadata": {
    "workflow_run_id": "render-workflow-run-id",
    "cache_status": "miss",
    "provider_fetch_ms": 420,
    "compute_ms": 1800
  },
  "created_at": "timestamp",
  "updated_at": "timestamp"
}
```

**Job contract:**
- Supabase is the source of truth for job lifecycle state.
- Every admitted job has a non-null `operation_scope`, `idempotency_key`, and
  `identity_hash`. Exact retries reuse the current row; same-key identity
  mismatches return `409 idempotency_conflict` and never return that row.
- Chat jobs use the active `confirmation_id` as their idempotency key. Direct
  jobs use caller keys and may have a null conversation while retaining strict
  `user_id` ownership.
- New chat jobs start `queued`. New direct jobs start `running`, never enter
  `queued`, and set `started_at` in the atomic admission transaction.
- Local/in-process and Render Workflow execution use the same typed backtest
  finalizer. A job becomes `succeeded` only after the immutable run, Idea,
  IdeaVersion, EvidenceArtifact, and enriched result-card identity have been
  finalized as one logical operation and `result_run_id` points to that run.
- Finalization retries reuse a stable run identity and return the same artifact
  ids. A recoverable finalization failure remains in the existing `failed`
  status with `failure_code = finalization_failed`, `retryable = true`, and no
  public `result_run_id`; no new public job status is introduced.
- Job retrieval, conversation reload, history, and search must not expose a
  partially finalized result.
- When a completed asynchronous job is loaded after a refresh, the API projects
  the canonical finalized result and its owned evidence and decision metadata.
  It does not reconstruct a replacement result from display prose or stale
  queued-job state.
- The private-alpha UI currently polls the job status endpoint; Supabase Realtime
  remains the selected target transport for job row changes once subscriptions
  are wired.
- API SSE remains request-scoped for chat turn stages and must not be treated as
  the long-running backtest status channel.
- The frontend must hydrate queued/running/succeeded/failed/canceled/expired
  state from durable job rows after refresh or missed status updates.
- `backtest_jobs.status` tracks lifecycle; `failure_code`, `failure_detail`,
  `retryable`, and `execution_metadata` explain failures and retries.

---

# 5. Metrics Catalog

Metrics are grouped into categories.

## Performance Metrics
```json
{
  "return_basis": "fixed_capital",
  "total_return_pct": 18.4,
  "benchmark_return_pct": 12.1,
  "delta_vs_benchmark_pct": 6.3,
  "profit": 1840.25,
  "cagr_pct": 9.7,
  "annualized_return_pct": 9.7,
  "benchmark_coverage": {
    "observed_points": 122,
    "target_points": 122,
    "observed_ratio": 1.0,
    "deferred_fill_count": 0
  }
}
```

`benchmark_coverage` is what the benchmark comparison rests on, stored with
the run. `observed_points` of `target_points` strategy bars had a real
benchmark observation (`observed_ratio` is their ratio, at least 0.8 or the
run was rejected); the remainder were forward-filled for marking only.
`deferred_fill_count` is the number of contributions-basis benchmark deposits
whose buy waited for the next observed price instead of executing on its own
bar; it is `0` for fixed-capital runs and for fully observed benchmarks.
`metrics.by_symbol.<symbol>.performance.benchmark_coverage` carries the same
block per symbol, and the aggregate block sums points and deferred fills
across symbols.

## Risk Metrics
```json
{
  "max_drawdown_pct": -9.2,
  "max_drawdown_peak_date": "2025-02-18",
  "max_drawdown_trough_date": "2025-08-01",
  "volatility_pct": 18.6,
  "downside_deviation_pct": 11.4,
  "worst_trade_pct": -4.1,
  "best_trade_pct": 7.8
}
```

## Efficiency Metrics
```json
{
  "win_rate": 0.57,
  "total_trades": 42,
  "buy_fills": 21,
  "sell_fills": 21,
  "profit_factor": 1.6,
  "sharpe_ratio": 1.15,
  "sortino_ratio": 1.42,
  "average_trade_pct": 0.38,
  "expectancy_pct": 0.31,
  "average_holding_period_days": 6.2
}
```

`win_rate` and `profit_factor` are nullable closed-trade metrics. A completed
trade is one canonical long-only position with an executed open fill and an
executed close fill. Open positions do not enter either metric. `win_rate` is
winning completed trades divided by all completed trades, so a breakeven trade
is closed but is not a win. `profit_factor` is gross positive realized P&L
divided by absolute gross negative realized P&L after modeled fees and
slippage. It is `null` when there are no completed trades or no losing trade,
and it is `0.0` when completed trades lose money without any winning trade.
`total_trades` retains its existing executed-fill meaning; it is not a count of
completed positions. `buy_fills` and `sell_fills` count executed buy and sell
fills. A fixed-capital run's `total_trades` is their sum; a contributions run's
`total_trades` equals `buy_fills`, and its `sell_fills` is `0` because a
recurring plan only buys. If a close and a new open share one timestamp, the
canonical ledger applies the close before the open. The same ordered fills own
both portfolio equity and closed-trade P&L.

For example, an open buy-and-hold position persists:

```json
{
  "win_rate": null,
  "total_trades": 1,
  "buy_fills": 1,
  "sell_fills": 0,
  "profit_factor": null
}
```

Annual return uses the elapsed calendar time between the first and last
effective market-data timestamps, with 365.2425 calendar days per year.
Irregular gaps therefore remain elapsed time instead of being compressed into
adjacent observations. `annualized_return_pct` is `null` when a valid, extreme
short-window return cannot be represented as a finite annual rate. Volatility
and Sharpe use one asset-aware observation
frequency owned by the market-data coverage boundary: crypto uses continuous
24/7 time, currency pairs use the current provider's continuous calendar, and
equities use 252 sessions plus the real session durations supplied by the same
market calendar, including early closes and provider-emitted partial final
candles. Daily equity uses 252 observations per year.

### Pre-trade baseline

Risk statistics anchor at the pre-trade capital baseline: the cash that funds
the run, meaning the fixed bankroll at the first bar, or the first funded
bar's deposits on a contributions run. `max_drawdown_pct` reads the wealth
path from that baseline, so a first-bar execution cost (fees plus slippage)
is itself a fall from the baseline and can never hide behind a flat
post-entry price. `max_drawdown_peak_date` and `max_drawdown_trough_date`
date that drop on the same path: the first close at its high and the close at
its low. The start is `null` when the drop begins at the baseline, both are
`null` when the path never drops, and runs stored before these keys have
neither. `volatility_pct` and `sharpe_ratio` use exactly one return
per real bar interval, with the funding bar's execution jump compounded into
the first funded interval; no fabricated zero observation joins the sample.
A window with fewer than two real return intervals reports `volatility_pct`
and `sharpe_ratio` as `null` because sample dispersion is undefined there;
consumers must hide a `null`, never substitute zero. A flat multi-interval
series still reports `0.0` volatility and the `0.0` Sharpe sentinel. Bars
before a contributions run holds any capital carry no return observations.
Both capital shapes share this one series contract. `sharpe_ratio` uses a
zero risk-free rate; the simulator's idle cash also earns zero, so the
excess-return convention matches the cash model.

### Return basis

Every performance block declares how its returns relate to capital under
`return_basis`:

- `"fixed_capital"`: one bankroll invested at the start. `total_return_pct`
  is the time return on that starting capital.
- `"contributions"`: a recurring plan (`dca_accumulation`) funded by dated
  deposits. `total_return_pct` is a simple money-on-money ratio, ending
  nominal equity divided by total contributed cash minus one, in percent.
  Deposit dates and exposure time are deliberately not part of this number.

The two bases are different economic quantities and must never share a
comparison column: a surface that compares runs across templates must
partition by `return_basis` (or by the result-card row key below) before
placing values side by side. `benchmark_return_pct` and
`delta_vs_benchmark_pct` always use the run's own basis; a contributions-basis
benchmark receives the identical dated deposit stream, amounts, and modeled
cost rates as the strategy, which is what keeps the delta valid within one
run. Benchmark alignment accepts interior data gaps at 80% observation
coverage and forward-fills them for marking only: a forward-filled price is
never an executable fill price. A contributions-basis benchmark deposit
landing on a gap bar keeps its cash-flow date, idles as cash inside benchmark
equity, and buys at the next observed benchmark close; a deposit with no
later observed close remains cash in the benchmark's ending value. The
window's first and last bars must be real benchmark observations for every
template, so the seed always fills on day one and the ending value is never
a forward-filled price; a benchmark without them is rejected as
`benchmark_data_unavailable`. Every run records the coverage its comparison
rests on in `performance.benchmark_coverage` (below). Stored runs persisted before this field exists carry no `return_basis`;
readers must treat a missing value on a `dca_accumulation` run as
`"contributions"` and as `"fixed_capital"` otherwise.

The result card states the basis in its row contract: a fixed-capital run's
return row uses key `total_return_pct` and the "Total return" label, while a
contributions run's return row uses key `contribution_return_pct` and the
"Return on contributions" / "Retorno sobre aportes" label. Exactly one of the
two rows exists per card, so a consumer keyed on either row cannot silently
receive the other basis. Public excerpts freeze the same row keys.

### Contributions-basis annual return and risk

For `return_basis: "contributions"`, `annualized_return_pct` is the
money-weighted annual rate (a dated-cash-flow IRR): the single rate `r`
solving `sum(deposit_i * (1 + r) ** years_i) = ending nominal equity`, where
`years_i` is the elapsed calendar time from each deposit's bar timestamp to
the final bar timestamp at 365.2425 days per year. Deposits land on their
entry bars; the day-one seed is a deposit on the first bar. The deposit
stream followed by one terminal value has a single sign change, so the rate
is unique when it exists. When no rate above -100% can reproduce the ending
value the limit `-100.0` is reported, and a rate too large to carry meaning
is `null`; consumers must hide a `null` annual rate, never substitute zero.
For a single-deposit run this formula reduces exactly to the fixed-capital
elapsed-time annualization above.

Contributions-basis risk and efficiency statistics measure investment
performance, never deposits. Period returns subtract each bar's external
deposit before the ratio (`(equity[t] - deposit[t]) / equity[t-1] - 1`), and
`max_drawdown_pct` reads the wealth path compounded from those
flow-adjusted returns rather than the nominal equity curve, anchored at the
1.0 pre-trade baseline per "Pre-trade baseline" above, so the first
deposit's execution cost is itself a fall from the baseline.
`volatility_pct` and `sharpe_ratio` consume the same flow-adjusted series
under the same baseline contract. Nominal equity
still owns `profit`, ending value, `portfolio_value_range`, and the chart:
nominal dollars and performance returns are different series, and a deposit
step in the chart is correct cash while a deposit-driven return would be a
lie. `win_rate` and `profit_factor` are `null` for contributions runs
because an accumulation plan never closes a position.

## Benchmark Defaults
- **equity** -> `SPY`
- **crypto** -> `BTC`
- **currency_pair** -> the tested pair itself, for example `EURUSD`

**Notes on units:**
- `_pct` means percent value (e.g., `18.4` = 18.4%).
- Ratio fields are decimal ratios (e.g., `win_rate: 0.57`).
- Currency-like `profit` depends on configured starting capital.
- `metrics.aggregate.performance.portfolio_value_range` stores the aggregate strategy portfolio equity close peak/lowest values during the run period. These values must match `chart.value_summary` when chart data is available.
- `metrics.aggregate.performance.execution_realism` appears only when the run modeled nonzero fees or slippage. Beside `fee_bps`, `slippage_bps`, `gross_total_return_pct`, `net_total_return_pct`, and `return_drag_pct`, it stores `modeled_fee_cost` and `modeled_slippage_cost`: the dollars the strategy's own fills paid, summed over symbols and rounded to cents. A buy spends its market value plus both costs, and a sell returns its market value minus both. `modeled_cost_total` is the sum of the two rounded amounts. Benchmark fills and the zero-cost gross comparison never add to these amounts. Runs stored before these keys existed omit them.
- Conversation result cards use fixed beginner-friendly defaults.
- All supported engine metrics are persisted in `metrics`.
- AI may answer follow-up questions using `metrics.aggregate` and `metrics.by_symbol`.
- AI must not invent unsupported metrics.
- Multi-symbol aggregate metrics use `allocation_method = equal_weight` by default.

---

# 6. Backtest Input Contract

The canonical backtest config used by the engine for execution and reproducibility.

```json
{
  "template": "rsi_mean_reversion",
  "asset_class": "equity",
  "symbols": ["AAPL"],
  "timeframe": "1D",
  "start_date": "2025-04-23",
  "end_date": "2026-04-23",
  "side": "long",
  "starting_capital": 1000,
  "allocation_method": "equal_weight",
  "benchmark_symbol": "SPY",
  "parameters": {}
}
```

## Required vs. Defaulted Fields

**Required by runtime after normalization:**
- `template`, `asset_class`, `symbols`, `timeframe`, `start_date`, `end_date`, `side`, `starting_capital`, `allocation_method`, `benchmark_symbol`, `parameters`.

**Backend Defaults (if omitted):**
- `timeframe`: "1D"
- `start_date`: Rolling 12 months before `end_date`
- `end_date`: Latest available market date
- `side`: "long"
- `starting_capital`: 1000
- `allocation_method`: "equal_weight"
- `benchmark_symbol`: `SPY` (equity), `BTC` (crypto), tested pair (`currency_pair`)
- `parameters`: Template-specific defaults
- Benchmark data must cover the selected comparison window with enough
  observations to avoid future-looking backfill or sparse synthetic comparisons.

## Constraints & Validation (Alpha MVP)

### Side / Direction
- **Allowed:** "long"
- **Rejected:** "short", "long_short", "market_neutral"
- *Return 422 for unsupported values.*

### Starting Capital
- **Default:** 1000
- **Allowed Range:** 10 to 100,000,000 (`MIN_STARTING_CAPITAL` and
  `MAX_STARTING_CAPITAL` in `argus.domain.backtesting.config`)
- *Return 422 for values outside range.*
- The floor is the same for every strategy type except a recurring plan (below)
  and for every way capital is set or edited: chat, a card edit turn, the
  in-place `direct-edit` endpoint, and a retest card. Every layer reads the two
  constants: the run-time validator, the confirm-stage launch envelope, the
  card's `capabilities.edit_constraints.capital`, the capability contract's
  `initial_capital` range, and this endpoint's 422 detail. The web editor was
  removed in #2694.
- The `unsupported_starting_capital` recovery offers the nearest accepted
  amount: the minimum for an amount under it, the maximum for one over it.
- **Retired result money display:** backend result-card generation and its money
  formatter were removed in #2001. The web result card was removed in #2694, and
  the web drops stored investing rows from the transcript. The formatters
  `web/lib/argus-api.ts` still calls read `web/lib/result-money.ts`, which uses
  `web/argus_display_contract/result_display_policy.json` until the chat-shell
  retirement. Business search and receipt amounts do not use this policy.

### DCA / Recurring-Buy Capital Semantics

A recurring plan has exactly two money roles and they are peers, never each
other's default. Both are declared together in one `DcaCapitalPlan`
(`argus.domain.dca_capital`), and every layer that shows, edits, validates, or
executes a plan reads that owner rather than deciding for itself.

- **`starting_capital`** — the seed, a deposit on the first bar invested at
  that bar's fill price after modeled costs. It is routed like every other
  deposit, and because the first bar is always a real observation (benchmark
  endpoint rule above) it never waits. **Default `0`**, because the common
  question ("what if I had bought $200 of Coca-Cola every month") has no lump
  sum in it.
- **`recurring_contribution`** — invested every period.
- **`cadence`** — the contribution period: `daily`, `weekly`, `biweekly`,
  `monthly`, `quarterly`. One contribution lands on the first bar of each
  period present in the data, never once per bar: on intraday timeframes a
  `daily` plan deposits once per calendar day, a `weekly` plan once per week,
  and a period with no bars deposits on the next bar the data has. Wire and
  storage keep the name `cadence`; no user-facing surface names the period as
  a standalone parameter (see the copy rule below).

**Neither role may stand in for the other.** A DCA engine config carries the
plan under `dca_capital` and carries **no** top-level `starting_capital`,
`recurring_contribution`, or `starting_principal`, so a reader that reaches for
the wrong role raises rather than silently reading the other one. Configs
written before this shape existed are migrated at one named site: their
`starting_capital` was the contribution and their seed was `0`.

- `LaunchBacktestRequest` carries `starting_capital` and
  `recurring_contribution` as named fields for DCA and refuses both for any
  other strategy type. `capital_amount` remains the older spelling of the
  contribution for stored cards; when both are present they must state the same
  number (`dca_capital_role_conflict` otherwise), so neither spelling can
  quietly override the other.
- `StrategySummary.capital_amount` continues to mean the recurring contribution
  for DCA drafts. The seed rides `optional_parameters.initial_capital` and only
  counts when the user actually stated it, so the shared bankroll default never
  becomes a seed.

Focused strategy repair after a failed interpretation must pass the same
stated-field and modeled-cost audits before confirmation. A separate deposit
must remain distinct from the recurring contribution. If the audit is unavailable
or cannot establish that money role, Argus asks for the assumptions instead of
issuing a card with silent defaults.
An unresolved deposit is retained in the existing typed assumption ambiguity,
not in the executable contribution. The pending response intent preserves it
across replies until a typed money role resolves it.

**The bankroll floor does not apply to a recurring plan.** `MIN_STARTING_CAPITAL`
answers "is this a fundable one-time position", which a plan seeded at `$0` is
not. A plan is refused by its own rule instead:

| Condition | Refusal code |
| :--- | :--- |
| Both roles `0` | `dca_requires_starting_capital_or_contribution` |
| Contribution `0` beside a seed | `dca_contribution_zero_is_buy_and_hold` |
| Either role negative or above `MAX_STARTING_CAPITAL` | `invalid_starting_capital` / `invalid_recurring_contribution` |
| Period that cannot fit the window once | `contribution_period_exceeds_window` |
| Unsupported period value | `unsupported_dca_cadence` |

**The period must fit the window at least once.** A three week window does not
offer monthly. The card advertises the fitting set in
`capabilities.edit_constraints.contribution.periods`, so the picker can never
present a pair the engine would refuse, and narrowing the window narrows the
choices. A typed or natural-language request for a period that cannot fit
refuses immediately, naming the rule, with no round trip.

**Fractional shares.** Every contribution is fully invested on its contribution
date at the fill price after modeled costs. No cash accumulates waiting for a
whole share and there is no cash drag, so total contributed is the plain sum of
the two roles with no residual. The assumptions strip and the public receipt
both disclose it (`fractional_shares`), as fine print rather than a sentence.

**Non-trading days.** A contribution buys at the first available price in its
period, so one falling on a weekend, a holiday, or a day the month does not
have buys on the next trading day.

**Still not executable in DCA:** a plan-wide budget, a contribution ceiling, or
a maximum invested cap, because each would have to stop contributions partway
through the window (`unsupported_dca_contribution_ceiling`). Starting principal
is no longer among them.

**Copy rule (user-facing):** the contribution renders as one phrase, `$200
monthly` / `$200 cada mes`, with the period an inline choice on that field
rather than a separately labeled parameter. No surface in any language labels
the period on its own.

### Symbol Constraints
- **Minimum:** 1 symbol
- **Maximum:** 5 symbols
- **Rules:** Same asset class required. Cross-asset multi-symbol backtests are deferred.
- *Return 422 for violations.*

### Provider Availability
- **Equity:** Alpaca is the primary availability and OHLC provider.
- **Crypto:** Alpaca is primary; Kraken public OHLC may be used as fallback when available.
- **Currency pairs:** Kraken public market data is the provider. The UI may label this asset class as "Currency" or "Forex".
- **Kraken OHLC limit:** Kraken returns only the latest 720 candles for a requested interval. Requests outside that provider window must return a natural recovery response asking the user to shorten the date range or use a wider timeframe.

### Timeframe & Lookback
- **Supported:** "1h", "2h", "4h", "6h", "12h", "1D"
- **Constraints:** No timeframe lower than "1h". Provider availability depends on asset class, timeframe, and date range: Alpaca equity history starts in 2016 for the launch path; Kraken OHLC currency-pair windows are limited to the latest 720 candles for the requested interval. Daily defaults to a 12-month window when dates are omitted.
- *Return 422 for unsupported combinations.*

### Date Range
- **Format:** ISO 8601 (YYYY-MM-DD)
- **Rules:** `start_date` must be before `end_date`. `end_date` cannot be in the future beyond latest market data.
- *Normalization:* Backend computes rolling 12 months only when dates are omitted. If the user supplies an explicit temporal phrase, that phrase must be normalized, preserved, or clarified before confirmation; it must not silently fall back to the 12-month default.
- *Language-agnostic temporal contract:* Normal chat interpretation must not use localized regex/phrase gates to decide executable date intent before the LLM. The interpreter should emit canonical `date_range` values when confident, canonical `date_range_intent` for relative or semantic windows such as rolling windows, year-to-date, calendar-year, since, or endpoint patches, and bounded `date_range_raw_text` only as evidence for the natural-time wrapper. Endpoint patches must use ISO dates or canonical offset math such as `anchor=today` plus `day_offset=-1`, not localized relative words. Deterministic code may resolve canonical intent and bounded evidence, then apply provider/data-availability validation.

## Reality Gap (Deferred)
Modeled fees and slippage are supported when a user opts in by stating those
costs for an idea. Runs without stated costs remain idealized. The following
market-microstructure effects remain excluded from Alpha MVP:
- order queue modeling, liquidity/spread modeling, volatility hazards.

---

# 7. Authentication Endpoints

Supabase Auth handles identity/session heavy lifting. Alpha should keep auth low-friction and low-cost.

**Supported auth mode:**
- email + password

**Private-alpha access:**
- `CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED` is the one gate over permanent
  signup, login, and authenticated requests. Production sets it to `false`, so
  production is invite only: the server-side Supabase `private_alpha_allowlist`
  table is an admission list, and only an email whose active row carries
  `admin`, `developer`, or `user` may enter. A `requested` row does not admit
  it, and a row whose `disabled_at` is set still refuses it. Staging sets the
  flag to `true`. When the flag is true, the same table admits any email and
  denies only a row whose `disabled_at` is set. The
  [architecture](ARCHITECTURE.md) states the production value.
- While that flag is off and `CUADRAO_BUSINESS_INVITE_ADMISSION_ENABLED=true`
  (default false; with it off, this rule and the next do not run and the
  allowlist alone admits), a Business invitation also admits exactly the
  invited email, normalized the way `business_access_invites.email` is stored:
  a pending invitation on an open Business admits it until the invitation
  expires or is revoked, and the accepted grant keeps admitting it until that
  grant is revoked or its Business is closed. Expired, revoked and
  accepted-then-revoked invitations admit no one, a closed Business admits no
  one, and a different address, however close, is a different email.
  A `private_alpha_allowlist` row with `disabled_at` set refuses the email even
  while a Business admits it; an active allowlist row keeps admitting it after
  the last invitation or grant is gone. Deleting an allowlist row does not end
  the access a live Business grant gives, so an owner is offboarded by setting
  `disabled_at`, never by deleting the row. No allowlist row is written: the
  invitation and grant tables own the fact. With the flag on, nothing changes.
- Under the same switch, starting a Business (`POST /business/space`,
  `POST /business/spaces`) and accepting an ownership transfer need an account
  the allowlist or open sign-up admits on its own; an account admitted only by
  a Business invitation or grant gets `403 private_alpha_access_required`
  there. Inside the Businesses that admitted it, what it may do follows its
  role alone: an Admin who joined by invitation invites and resends like any
  other Admin, and those invitations die with the Admin's role. With the switch off, no account is
  admitted only by a Business, and these routes add no check.
- `POST /auth/signup` must apply that gate before calling Supabase Auth signup, so denied emails do not create auth users or profiles.
- `POST /auth/login` must also apply it before creating a browser session, so denied emails cannot enter the app.
- Authenticated API requests must also reject users the gate denies, so an existing session cannot keep using access the gate would no longer grant.
- `POST /api/v1/auth/access-requests` is public and sessionless. It accepts
  `{"email":"person@example.com","language":"en"}` where `language` is exactly
  `en` or `es-419`. Every syntactically valid new, duplicate, approved,
  disabled, or concurrent request returns HTTP `202` with
  `{"accepted":true}`; it must not reveal allowlist state.
- Access-request failures use RFC 9457 Problem Details: untrusted browser
  origins return `403` / `csrf_origin_rejected`, rate limiting returns `429` /
  `too_many_requests` with `Retry-After`, and unavailable persistence returns
  `503` / `access_request_unavailable`.
- An access request may insert only a missing `requested` row with normalized
  email and the requested language. It must never overwrite an existing
  requested, approved, privileged, or disabled row. `requested` and unknown
  roles grant no role elevation. While public registration is open they also
  withhold nothing, because admission needs only the absence of a disabled row;
  when the public gate is closed instead, neither role admits the email.
- `POST /internal/canary/requested-signup-denial` is an ops-token-protected,
  non-product operation excluded from the public OpenAPI artifact by exact
  method and path. It reports whether a supplied email would be denied by the
  private-alpha allowlist, without calling Supabase Auth signup. Missing or
  invalid ops authorization returns `404`.
- `GET /internal/client-ip` is an ops-token-protected, non-product operation
  left out of the generated OpenAPI document (`include_in_schema=False`), so it
  needs no entry in the exclusion list above. It exists
  for the forged-header check at the promotion that carries #674 (#694). It is
  off unless `CUADRAO_CLIENT_IP_ECHO_ENABLED` is true. It reads and changes
  nothing. It returns the address `argus.api.client_ip.resolve_client_ip`
  chose, the trusted header name, the socket peer, and the client IP headers
  and `Host` the request carried. Missing or invalid ops authorization, or the
  flag being off, returns `404`. Turn the flag off after the check.
- The allowlist remains intentionally narrow: `email`, `role`, `language`,
  `disabled_at`, `created_at`, and `updated_at`. The approval notification does
  not pre-create an Auth user or create an invite/password-setup flow.
- Access is not controlled by a frontend flag or comma-separated deployed env var.

**Browser session cookies:**
- Auth cookies are `HttpOnly`, `SameSite=Lax`, and path-scoped to `/`.
- Cookies must be `Secure` for HTTPS requests, trusted `x-forwarded-proto:
  https` requests, and production-like backend environments such as
  `APP_ENV=production`.
- Supabase's browser client owns password recovery, password changes, and
  scoped session revocation. Argus must not add a parallel recovery-session
  API or store session history in product tables.
- Every non-mock API request checks the access token's signature against the
  project's published ES256 or RS256 key, its expiry (30 seconds of leeway),
  issuer and audience, then reads the account in one database statement: the
  user exists, is not deleted, banned or anonymous, has an email, and the
  token's `session_id` is a live session of that user. A missing, revoked or
  ended session is unauthorized, including when an otherwise unexpired token
  remains in an `HttpOnly` cookie. An HS256 or unsigned token is unauthorized.
  When the published key set cannot be fetched and none is cached, the token
  is unauthorized.
- If the API cannot complete that bounded account read because its
  database connection, pool acquisition, or statement times out, every
  authenticated endpoint fails closed with `503
  auth_session_verification_unavailable`. Clients must keep the user on the
  current surface and offer retry; they must not reinterpret this transient
  failure as `401` or redirect to login.

**Chat browser ownership:**
- The signed-in chat view owns one Supabase Auth user identity. Conversation
  creation for a send, streamed turns and 404 create-and-resend recovery must
  obtain credentials for that same identity. Missing or changed identity stops
  the operation before dispatch; bound requests do not fall back to shared
  browser cookies.
- Auth identity changes and logout invalidate the existing request-session
  scope, cancel pending work and retire the private chat view. A stale draft
  must never be submitted or displayed in the replacement account's chat.
  Refreshing credentials for the same user does not change ownership.
- This is client-side ownership protection, not a replacement for server
  authentication or owner-scoped authorization.

**Account recovery:**
- `POST /api/auth/recovery` is a same-origin web route, not an Argus
  `/api/v1` endpoint. When the provider accepts a valid email-shaped request,
  it returns the same response whether or not the account exists.
- The web-route request and accepted response are:
  ```json
  {
    "email": "user@email.com",
    "captcha_token": "bounded-turnstile-token"
  }
  ```
  ```json
  { "accepted": true }
  ```
  The accepted status is `202`. For a valid email-shaped request,
  `captcha_token` is required, contains 1 to 4,096 bytes, and is passed to
  Supabase Auth without logging or persistence. A malformed email receives the
  same enumeration-safe `202` without provider work. Malformed JSON or an
  invalid CAPTCHA token returns `400`; a
  declared or streamed request body larger than 8,192 bytes returns
  `413 Payload Too Large`;
  a request whose media type is not `application/json` returns
  `415 Unsupported Media Type`; an unapproved browser origin returns `403`;
  missing production origin configuration returns `503`; and a local rate-limit
  returns `429` with `Retry-After`. A specifically classified provider CAPTCHA
  rejection returns a generic `502` so the form reports failure. Delivery,
  account-specific rate-limit, and unclassified provider failures retain the
  enumeration-safe `202`; public responses do not vary based on account
  existence.
- The recovery destination is the fixed `/auth/recovery` path on the configured
  Argus app origin. The request must not accept a client-supplied redirect URL;
  production uses one exact configured origin while local development allows
  the documented localhost origins.
- Supabase PKCE owns the recovery verifier. `/auth/recovery` exchanges the
  returned code once in the same browser, handles missing, expired, malformed,
  and reused codes with the same safe recovery message, and never logs the code.
- A successful reset signs out all sessions, clears both the Supabase browser
  session and Argus's mirrored cookies, and requires a fresh login.
- Recovery requests are rate-limited by normalized email and client address in
  addition to provider protections. The web route reads only
  `ARGUS_TRUSTED_CLIENT_IP_HEADER`, defaulting to `CF-Connecting-IP` when the
  setting is absent or blank. Missing or blank trusted values share one
  `unknown` bucket because web requests have no socket peer. Malformed trusted
  addresses return `400`. Neither `X-Forwarded-For` nor `X-Real-IP` is a
  fallback. The existing web IP validation remains unchanged; this does not
  adopt the API visitor key normalization policy. Rate-limit responses remain
  enumeration-safe.

**Staging Auth email delivery (#1117):**
- `POST /api/auth/send-email` is a server-only Supabase Send Email Hook, disabled
  by default. It accepts a bounded (65,536 bytes) signed raw JSON body only for
  staging project `skedzwocnmrhfigiwyzi`, the exact signed staging web origin
  and built-in Render service ID `srv-db5ihr7lot8c73f3b3h0`. Internal Next
  request URLs and forwarded headers are not deployment identity checks.
  Standard Webhooks signature and timestamp validation happen before parsing.
  Invalid signatures return generic `401`; invalid payloads or unsupported
  actions return `400`; oversized bodies return `413`; disabled returns `404`;
  configuration or delivery failure returns generic `503`. Success returns
  `{}` only after every recipient's provider request is accepted.
- Supabase still creates and verifies tokens. Verification links preserve PKCE
  prefixes, action types and empty redirect defaults. Nonempty redirects stay
  inside the staging web origin; nonempty recovery redirects use `/auth/recovery`.
  The existing recovery request, CAPTCHA, limits, generic `202`, PKCE exchange
  and session revocation contracts above do not change.
- Account renderers share the Spanish email layout with the personal waitlist.
  Signup subjects start with the unbroken provider code. Other account subjects
  contain no code. Account emails have no leave-list link or unsubscribe headers. Secure email
  change sends both addresses with the provider's hash mapping. Unknown actions,
  including currently disabled notifications, are refused rather than dropped.
- Recovery uses the shared Spanish account layout and preview. HTML and plain
  text derive from the same typed content. The canonical dependency-free renderer
  lives in `marketing/lib/email/account-layout.ts`; a checked generated copy keeps
  the web deployment independent of the marketing root. Sender is
  `Cuadrao <hola@mail.cuadrao.ai>` and Reply-To is `hola@cuadrao.ai`.
  Each recipient has a stable provider idempotency key; transport has one
  four-second total budget and no automatic retry or payload logging.
- Activation requires explicit staging approval, secrets, verified sender
  identity, current Supabase expiry `3600`, matching compatibility templates
  and all seven notification flags still disabled. The expiry setting and
  fixed approved copy must change together. See
  [activation and rollback](reports/2026-10-14-staging-reset-email.md).

**Password and session controls:**
- Normal password changes require the current password. Recovery-mode password
  changes require the one-time recovery code instead. These paths must not be
  silently substituted for one another.
- A successful normal password change signs out all sessions, clears both
  cookie owners, and requires a fresh login.
- Session scope labels map exactly to Supabase Auth scopes:
  `this browser` -> `local`, `other sessions` -> `others`, and
  `all sessions` -> `global`.
- `other sessions` requires confirmation and keeps the current Supabase and
  Argus cookies. `all sessions` requires confirmation, clears both cookie
  owners, and requires a fresh login.
- Browser-owned auth mutations rely on Supabase's authenticated client. The
  Argus cookie-clear bridge accepts only same-origin or configured CORS origins
  when an `Origin` header is present.

**Potential later modes:**
- username + password mapped to email-backed identity
- OAuth

## Account identity

Authenticated endpoints require a registered session. An anonymous identity,
including one issued before guest mode was retired, receives `401 unauthorized`.

The following guest authentication operations were removed in #2170.

| Method | Path | Status |
| --- | --- | --- |
| `POST` | `/api/v1/auth/guest` | Retired (404) |
| `POST` | `/api/v1/auth/guest/handoffs` | Retired (404) |
| `POST` | `/api/v1/auth/guest/handoffs/{handoff_id}/claim` | Retired (404) |
| `POST` | `/api/v1/auth/guest/signup` | Retired (404) |

`GET /api/v1/me` returns the registered profile, `account_kind: "registered"`,
`capabilities`, the `public_account_access_enabled` presentation permission
and the person's dismissed Business guide cards. It also returns nullable `apple_identity: {"subject": "..."}`
beside `user`. For registered owners it derives from the shared `auth.identities`
reader. A successful read without an Apple identity returns null; unavailable,
malformed or conflicting identity data returns `503 apple_identity_unavailable`.
The in-memory mock-auth development path has no provider identity. Native clients
hold this projection only in the current session snapshot and use it for Apple credential
validation on launch and foreground return. This is linked-account identity,
not evidence of the current sign-in method. The native session journal records
the successful grant method; its [validation contract](../native/Packages/ArgusSession/README.md)
keeps known email and Google sessions independent of a linked Apple identity.
It is not a profile preference.

`CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED` is `false` in production, so permanent
signup and login admit active allowlist roles and, while
`CUADRAO_BUSINESS_INVITE_ADMISSION_ENABLED=true`, the emails a live Business
invitation or grant names, as the private-alpha access rules above describe.
Production keeps the invitation switch false, and explicitly disabled rows stay
blocked. If the flag is true, unlisted ordinary accounts may authenticate
without role elevation. Before that flag may be enabled, founder-approved production-parity evidence
must prove that every enabled permanent Auth provider supplies a verified email
compatible with profile and allowlist-role rules. Phone, OAuth, or other
emailless permanent identities require a separate schema and Auth slice.

## Age confirmation for new entry

`POST /api/v1/auth/signup` accepts an optional
`age_confirmed_at`, a string containing an RFC 3339 timestamp with an explicit
timezone offset. The client sends that instant only when it has an attestation
to store. English says "I confirm I'm 18 or older." Spanish says
"Confirmo que tengo 18 años o más." The browser does not store the confirmation.

A missing `age_confirmed_at` and an explicit null are stored as null. Neither
returns `422` or `age_confirmation_required`. An invalid or unsavable value
returns `422` with code `age_confirmation_invalid`. That includes a boolean, a
number, a naive timestamp, a time more than five minutes ahead, and an instant
the clock cannot store. The provider is not called. The API normalizes valid
offsets to UTC. Admission, CAPTCHA and email-confirmation rules still apply.
The server stores the first real attestation in
`profiles.age_confirmed_at`; retries cannot replace it. Provider user metadata
carries the timestamp only to recover an interrupted initial profile write.
This is a client attestation, never verified age or an authorization claim.
No birthday or raw age range is accepted or persisted by this contract.
Existing profiles remain null until an explicit attestation exists.

## `POST /auth/signup`

Create account.

**Request:**
```json
{
  "email": "user@email.com",
  "password": "string",
  "captcha_token": "bounded-turnstile-token",
  "age_confirmed_at": "2026-10-17T12:00:00Z",
  "display_name": "Alex",
  "username": "alex",
  "language": "es-419"
}
```

**CAPTCHA:**
- `captcha_token` is required and must contain 1–4,096 characters.
- The browser acquires a fresh token for each signup submission through the
  existing Turnstile boundary. Argus passes it to Supabase Auth and never logs
  or persists it.

**Language persistence:**
- The private-alpha web client sends its selected `language` (`en` or `es-419`)
  in this request. The server validates it and derives `locale` (`en-US` or
  `es-419`); signup does not trust a separate client-supplied locale.
- Profile creation persists language and derived locale in the server-owned
  signup path. The client must not depend on a second profile patch.
- Omitted language may retain the canonical English fallback for compatible API
  clients, but omission is invalid for the private-alpha web signup contract.
- Unsupported language returns `422`. Allowlist and provider failures retain
  the generic private-alpha signup response below.

**Response:**
```json
{
  "user": {},
  "session": null
}
```

`session` is an auth-session object when signup immediately establishes a
session. It is `null` when email confirmation is required; the client must show
the existing localized check-your-email state and must not redirect to chat.

**Private-alpha blocked response:** signup intentionally returns the same
generic `400 auth_signup_failed` shape used for provider signup failures, while
still checking the allowlist before calling Supabase Auth signup. A caller must
not be able to tell a denied email from a listed email that failed provider
signup. Denial means an explicitly disabled row while the public gate is open,
and an unlisted email as well when it is closed.

When an optional username is supplied, the server trims and case-folds it and
serializes same-email and same-username signup attempts before checking profile
availability and creating the Auth user. A pre-provider username conflict uses
the same generic `400 auth_signup_failed` response, so it cannot distinguish
allowlisted emails from unlisted, requested, or disabled ones. The Auth provider
and profile write are not called for that conflict. If the Auth email already
exists, Argus preserves Supabase's public duplicate-signup response instead of
letting the username check reveal that account. An obfuscated response with an
empty identity list never creates a profile. After that response is sent, the
server emails the existing address at most once per clock hour, in the request
`language`, with a link to sign in. The response body, status and headers do
not change, and a failed send is logged without the address.

```json
{
  "type": "https://api.argus.app/problems/auth-signup-failed",
  "title": "Signup Failed",
  "status": 400,
  "detail": "Signup failed. Please try again.",
  "code": "auth_signup_failed",
  "request_id": "uuid"
}
```

## `POST /auth/login`

**Request:**
```json
{
  "email": "user@email.com",
  "password": "string",
  "captcha_token": "bounded-turnstile-token"
}
```

Username login is deferred unless explicitly implemented.

`captcha_token` is required and bounded to 1–4,096 characters. The browser
acquires a fresh token for each password-login submission; Argus forwards it to
Supabase Auth without logging or persistence. Login ignores any legacy guest
handoff cookies and returns the registered user's own session.

**Response:**
```json
{
  "user": {},
  "session": {}
}
```

**Uniform login failure response:** private-alpha denial, invalid credentials,
and a failed or unfinished server-side browser check all return the same generic
`401 unauthorized` shape so a caller cannot tell a denied email from a listed
email with a wrong password or from a rejected Turnstile token. Denial means an
explicitly disabled row while the public gate is open, and, when it is closed,
an email that is not listed and, while
`CUADRAO_BUSINESS_INVITE_ADMISSION_ENABLED=true`, not named by a live Business
invitation or grant either.

Supabase Auth still runs the Turnstile siteverify for admitted emails. When it
rejects the token, or the provider call does not finish within 30 seconds, login
returns the same `401 unauthorized` problem and does not create a session. The
check is not skipped. Response parity does not hide timing differences between
failures.

```json
{
  "type": "https://api.argus.app/problems/unauthorized",
  "title": "Unauthorized",
  "status": 401,
  "detail": "Invalid email or password.",
  "code": "unauthorized",
  "request_id": "uuid"
}
```

## `POST /auth/apple/authorization-code`

Default-off behind `CUADRAO_APPLE_REVOCATION_CAPTURE_ENABLED`. The native app
calls it right after a Sign in with Apple through Supabase Auth's ID-token
sign-in, under that new session, with Apple's one-time authorization code. The
API exchanges the code at Apple, checks that the returned identity token's
`sub` is the Apple identity Supabase linked to this user, and keeps only the
refresh token, sealed with `ARGUS_INGESTION_SECRET_KEY`, so account deletion
can revoke it (App Store Review Guideline 5.1.1(v)). The user id comes only
from the verified session; the body accepts no other field.

`auth.identities` owns the current linked Apple subject. Capture uses one
shared reader before exchange and inside the credential-write transaction.
Malformed or conflicting identities fail closed as unavailable. Only a
successful read with no Apple identity produces `apple_identity_missing`.
The saved credential records its verified subject as protected metadata.
An identity change, or replacement/removal of the credential during exchange,
prevents the capture from overwriting the current row. The code is exchanged
once per request; there is no automatic code replay or durable capture receipt.

**Request:**
```json
{
  "authorization_code": "Apple authorizationCode, 1–512 ASCII characters"
}
```

**Response:** `204 No Content`. No response carries a token.

| Status | `code` | Meaning |
| --- | --- | --- |
| 404 | none: body `{"detail": "Not Found"}` | Flag off. The plain answer of a route that doesn't exist, given before the body is read or the session checked, so invalid JSON, no session and a valid call all get it |
| 503 | `apple_sign_in_unconfigured` | Flag on, but an Apple client-secret input, the credential key or durable storage is missing. Fails closed |
| 401 | `unauthorized` | Missing or invalid registered session |
| 409 | `apple_identity_missing` | The account has no Apple identity |
| 409 | `apple_identity_mismatch` | The code belongs to another Apple ID, or the linked identity changed before storage. The returned token is not saved, and a single best-effort revoke is attempted. The answer remains 409 whatever that revoke returns |
| 400 | `apple_authorization_invalid` | Apple says the code expired, was used, or is malformed |
| 429 | `too_many_requests` | Five attempts per user per ten minutes |
| 503 | `apple_sign_in_unavailable` | Current identity is unavailable, malformed or conflicting; Apple refused the client or is unreachable; or the token could not be stored, including a credential replacement/removal during exchange. A returned token gets one best-effort revoke, and another attempt needs a fresh code. The answer remains 503 whatever that revoke returns |

A later sign-in replaces the stored token without revoking the old one,
because revoking any token ends the whole Apple authorization for the app.
The compensating revoke on the 409 and 503 paths is a single attempt with no
retry. Cleanup uses two-second HTTP phase timeouts and elapsed-time checks
after headers and chunks; the code exchange uses a 30-second HTTP timeout.
These controls do not guarantee a total wall-clock deadline across stalled
transport phases. The client must keep a waiting state until the request finishes
and must not replay an authorization code when the result is uncertain.
A delayed cleanup revoke can end a newer Apple authorization. Subject binding
and database locks do not cancel a revoke Apple has already received. Acceptance
of that recovery policy remains open in #803.

The binding proves the identity at credential commit. Later unlink/relink needs
a fresh authoritative read before use. Account-deletion admission, its terminal
receipt and missing-token recovery remain separate work in #800. The native
`/me` projection above establishes current linked identity, not those deletion
guarantees.

No route revokes or discards. Account deletion (Lane 6) calls
`AppleCredentialService.revoke`. It deletes the row after Apple answers 200
(`revoked`) or `invalid_grant` (`already_revoked`: the token is already dead),
and keeps it as the pending revoke otherwise. When revoke reports
`credential_unreadable` because `ARGUS_INGESTION_SECRET_KEY` was rotated, Lane 6
calls `AppleCredentialService.discard_unreadable`. It deletes the row only while
the token still can't be opened, and returns `discarded`, `nothing_stored` or
`readable`, so the user can be deleted. Apple's authorization for the app then
stays until the person removes it in their Apple ID settings. Lane 6 calls it
only when the token's stored key fingerprint (`secret_key_fingerprint`, set by
capture) equals this process's key's, so the key that sealed it is the one that
can't open it; `discard_unreadable` checks the same itself and raises
`key_unproven` otherwise. A different or missing fingerprint (a rolling key
rotation, a stale environment, a row stored before Lane 6), or no key, keeps the
row as a pending revoke and alerts. Storage is in
[DATA_MODEL.md](DATA_MODEL.md#apple-sign-in-credentials).

## `POST /auth/logout`

Revoke the presented session through Supabase sign-out with `local` scope,
then clear the mirrored access and refresh cookies. Other sessions are not
revoked. A supplied Authorization header takes precedence over cookies and
never falls back to browser refresh credentials. Browser requests resolve the
refresh cookie with the provider before revocation. An absent or unusable refresh
cookie falls back to the access cookie. Stale access-cookie claims do not block
revocation of a valid refresh session. No renewed cookies are returned by logout.

Cookie cleanup remains idempotent. The response below confirms cookie cleanup,
including when credentials are absent, already revoked, or revocation fails.
A failed revocation is logged without credentials and both cookies are still
cleared. During a provider failure, a copied refresh token may remain usable.
The browser client continues to clear its own stored session separately.

An untrusted browser `Origin` returns the standard `403
csrf_origin_rejected` problem response and does not clear cookies.

**Response:**
```json
{
  "success": true
}
```

## `GET /auth/session`

**Response:**
```json
{
  "authenticated": true,
  "user": {}
}
```

---

# 8. User / Preferences

## `GET /me`

Retrieve the current authenticated user profile and preferences.

**Response:**
```json
{
  "user": {
    "id": "uuid",
    "email": "user@email.com",
    "username": "alex",
    "display_name": "Alex",
    "language": "en",
    "locale": "en-US",
    "appearance_kind": "photo",
    "avatar_theme": "ocean",
    "country": "MX",
    "currency_override": null,
    "currency": "MXN",
    "is_admin": false,
    "onboarding": {
      "completed": false,
      "stage": "primary_goal_selection",
      "language_confirmed": true,
      "primary_goal": null
    },
    "created_at": "timestamp",
    "updated_at": "timestamp"
  },
  "photo_url": "https://.../object/sign/profile-images/people/<id>/<photo_version>.webp?token=...",
  "photo_version": "<names the stored photo>"
}
```

`user.appearance_kind` is the saved presentation: `photo` or `color`.
`photo_url` is a signed URL to the person's stored 256 px photo, even when
color is selected, or null without one. Re-read `/me` for a fresh URL, valid
for about an hour. If the selected photo cannot be served, show initials
with the saved `avatar_theme`. A photo stored before versions had addresses
is one such case until an API start has copied it
(`docs/ARCHITECTURE.md`, "Person photos at API start").
`photo_version` names the photo that `photo_url` downloads. It changes only
when the photo changes, never with the signature, and it is null exactly when
`photo_url` is. A client that holds the photo for a version does not download
it again; it never reads a version out of the URL. The server stores each
version at an address of its own and never stores another photo there, so a
held version is always the right photo and a client does not check it.

## `GET /me/usage`

**Retired (#2001).** The investing usage panel and its allowance projection are
removed. This endpoint is not served and returns 404. Business document-read
usage and budgets retain their existing owners.

## `GET /market/session`

**Retired (#1996).** The operation descriptions in this section are historical;
see the [retirement ledger](#retired-operations-1996).

Return which session US equities are in, and what the caller's own records show
interest in. Owner-authenticated read.

**Response:**
```json
{
  "session": {
    "phase": "closed_weekend",
    "is_market_day": false,
    "as_of": "2026-08-09T13:04:22-04:00"
  },
  "interest": {
    "markets": true
  }
}
```

**Interest semantics:**
- `interest` has one backend owner, `argus.api.demonstrated_interest`, and it
  reads only typed records the caller owns. It never classifies message text
  and never reads personalization memory.
- `markets` is `true` once the caller owns a completed backtest run.
- Guests are answered like anyone else. The empty chat greets a guest from the
  neutral pool regardless of `interest`, because that is a greeting rule, not a
  fact about the caller.
- `interest` is `null` when the caller's records are unreadable. Clients treat
  `null` as no shown interest, and the session is still returned.

**Session semantics:**
- `phase` is one of `pre_market`, `open`, `after_hours`, `closed_weekend`,
  `closed_holiday`, or `closed`. `closed` is the overnight lull on a trading
  day, which is neither a weekend nor a holiday.
- The session is resolved in Eastern time, never in the caller's timezone.
  Someone in London at 2pm is in US pre-market, and a local-time calculation
  reports that backwards.
- Closure comes from the trading calendar, never from a weekday check. The
  weekday is consulted only after the calendar has already ruled the day
  closed, and only to choose between `closed_weekend` and `closed_holiday`.
- `pre_market` runs from 04:00 Eastern to the session open, and `after_hours`
  from the session close to 20:00 Eastern. The regular open and close come from
  the calendar per session, because half days move them.
- One calendar read covers a whole day: a past or present calendar day's
  session never changes, so it is cached by date rather than on a TTL.
- `session` is `null` when the trading calendar is unreachable. Clients say
  nothing about the market rather than guessing an open or a holiday. Argus
  supports crypto and currency pairs, which do not close, so any client copy
  about a closure must stay true for those asset classes too.

**Error rules:**
- `401 Unauthorized`: authentication is missing or invalid.
- A provider or calendar failure is not an error response. It returns `200`
  with `session: null`.

## `PATCH /me`

Update profile preferences. Partial update semantics are supported.

**Request:**
```json
{
  "display_name": "Alexandra",
  "preferred_name": "Alex",
  "language": "es",
  "locale": "es-419",
  "appearance_kind": "color",
  "avatar_theme": "plum",
  "country": "DO",
  "currency_override": "USD",
  "table_density": "compacto"
}
```

**Response:**
```json
{
  "user": {}
}
```

**Partial Update Behavior:**
- Clients may send only the fields that changed.
- Null values are allowed where fields are unknown.
- Unsupported `language` or `locale` returns 422.
- Saving `language` sets `onboarding.language_confirmed` to `true`. It is the
  only onboarding field the server still writes, and clients cannot send it.
  The Business web shows an account language only once it is confirmed; until
  then it shows Spanish, or the language this device last showed.
- `preferred_name` is bounded at 40 characters; longer values return 422. An
  empty or whitespace-only value clears it rather than storing a blank name.
  Omitting it leaves it untouched, so editing another preference cannot wipe it.
- `appearance_kind` accepts `photo` or `color`. Saving `color` keeps the
  stored photo selectable in the editor. Selecting `photo` again does not
  re-upload it.
- `avatar_theme` accepts only `ocean`, `plum`, `teal`, `ember`, `gold`,
  `indigo`, or `slate`; it cannot be `null`, and invalid values return 422.
- `country` accepts an officially assigned ISO 3166-1 alpha-2 code in any
  case. A grouping or user-assigned region such as `EU` or `XK`, or a country
  name, returns 422. `null` or an empty value clears it, and a user with no
  country sends no research location.
- `currency_override` accepts an ISO 4217 code CLDR records in tender in some
  country with no end date; other codes return 422. The accepted codes change
  only with the installed CLDR data, never with the date, so the Settings
  picker's generated list and the API always agree within one build. `null`
  clears it, and `currency` returns to the one the country implies. A stored
  code the standards later retire still reads back; only an edit is held to
  the current codes.
- `table_density` accepts only `compacto`, `normal`, or `amplio`; it cannot be
  `null`, and other values return 422. Omitting it leaves it untouched.
- `currency` is derived and cannot be written; a patch that sends it is
  ignored.
- A legacy `onboarding` object or `theme` from an old client is ignored; the
  API cannot write either. The chosen theme stays in the browser, so the
  account holds no theme.

---

# 9. Language & Locale Resolution

Argus supports English and Spanish (Latin America) in Alpha.

## `POST /account/delete`

Deletes the signed-in person's account, in the app. Off unless
`CUADRAO_ACCOUNT_DELETION_ENABLED` is on; while off it answers `404` before any
authentication. The account is always the session's. The body requires a
confirmation and accepts an optional `apple_authorization_code` of 1–512 ASCII
characters. Any other field is a `422`:

```json
{ "confirm": true }
```

For a new Apple-linked deletion, the command requires a readable stored
credential bound to the current subject in `auth.identities`. Missing, unbound,
mismatched or unreadable credentials return `409 apple_reauthorization_required`
before any deletion run, ban, placeholder, product mutation, third-party
revocation or Auth deletion. An unavailable identity reader or required service
returns `503 account_deletion_unavailable` when durable state establishes that
no run has started. Non-Apple accounts follow ordinary admission only after
positively verifying that no Apple identity is linked.

A person can supply a fresh Apple authorization code in the same request:

```json
{ "confirm": true, "apple_authorization_code": "fresh-one-time-code" }
```

The current Argus JWT still identifies the account. The command awaits one
capture attempt, without another Supabase sign-in, identity/email overrides or
automatic replay of the code. A mismatched code can cause an Apple exchange and
compensating revoke; its refusal guarantees no Argus deletion effects, not no
provider effects. Capture and admission lock the Auth user, current identities,
credential and deletion run in that order, then admission rechecks the bound
readable credential before inserting the run. No database lock spans Apple HTTP.
Ordinary capture cannot commit once a deletion run exists.

The command runs the Lane 6 order (`docs/specs/lanes/account-deletion-fk-census.md`
and #787). It hands over or closes the person's households and plans, keeps their
amounts in other people's plans under a nameless former-member placeholder (one
per household or [standalone shared group](specs/lanes/account-deletion-fk-census.md#sharing-scopes-and-the-standalone-shared-group), shown as "Former member" or
"Exmiembro" in the viewer's language), deletes everything else of theirs,
revokes provider tokens, and deletes the auth user. A retry resumes the same run.

**Who may call it.** Every other route refuses a person whose run is in flight
(the account is locked). This route alone accepts them, so a retry resumes
their own run. The token and the account are checked as on every route
(signature against the project's published key; expiry; audience; `exp`,
`sub` and `session_id` must all be present; a live `auth.sessions` row for its
session that belongs to its subject, not past its `not_after`). The run bans
the account, and the ban does not close this route. A placeholder is always
`401`. Anyone not locked signs in as on every route. The route
is rate limited per account per API worker (6 a minute, `429 too_many_requests`
with `Retry-After`; N workers permit up to 6N).

**Response `200`:** everything is deleted, every third party has confirmed,
and the auth user is gone.

```json
{ "status": "done", "pending": [] }
```

**Response `202`:** deletion is in progress. The data step has run (or is
being retried), and the account is locked: its sessions are refused from the
moment the run opens and the auth user is banned, so clients sign out. A third
party hasn't confirmed yet, so the auth delete waits. `pending` names it
(`apple`, `gmail`, `plaid`, `analytics`, `storage` for retained document
sources, which is ours to fix and never operator-forced); it is empty when the data step
itself is being retried. Every third-party step (Sign in with Apple through
#793, Google/Gmail and Plaid tokens, PostHog personless event deletion) runs before the
auth delete. A repeat request resumes the run, and so does the operator-run
sweep (`scripts/ops/resume_account_deletions.py` inside
`scheduled_maintenance.py`; nothing runs it on a schedule, see
PRIVATE_LAUNCH_RUNBOOK.md for the cadence). `pending` is also empty when
another request holds the run at that moment. Clients sign out as soon as
this response (or `200`) arrives, keep showing "deletion in progress" as the
signed-out confirmation, and never show the finished state. The web signs out
once, on the result; closing the confirmation only clears local state.

```json
{ "status": "in_progress", "pending": ["plaid"] }
```

The default-off `CUADRAO_ANALYTICS_DELETION_ENABLED` adapter submits a project-scoped
personless event deletion request using the durable run UUID as its submission
UUID. Acceptance keeps `analytics` pending. Only a separate provider read with
matching request and submission UUIDs and status `completed` completes that step.
Pending, failed and operator-needed outcomes keep the account locked and the
auth delete waiting. User retries and the existing operator sweep resume the
same request. Provider approval, credentials and activation remain external
gates described in the [adapter evidence](reports/evidence/806-personless-deletion/README.md).

With that flag off, the step depends on whether the API service sends PostHog
events, read when this route opens the run. With no `POSTHOG_PROJECT_TOKEN`
there, the server sends none, so no event exists under the person's distinct
ID. The run then opens with `analytics` recorded as `not_applicable`, with
`analytics_evidence` set to `{"reason": "posthog_not_configured"}`, and the
step does not hold the run. It is never recorded as `deleted`. With the token
set, the step stays pending as `analytics_adapter_unconfigured` and keeps the
account locked. A retry or the operator sweep never records `not_applicable`
from its own environment, and never replaces existing `analytics_evidence`.
The existing `steps` JSON also records `analytics_origin` (`route_first_pass`,
`sweep`, or `force`) and `analytics_attempts`. A force run with no event token
leaves analytics pending until the adapter confirms deletion, even with operator
confirmation; missing configuration is not proof of erasure. Transient adapter
failures get at most three attempts per pass with bounded backoff and the same
submission identity, then remain pending with `last_error`. The flag-on
adapter runs whether or not the token is set. Lucas's
[decision 1B](specs/argus-decision-log.md#october-15-2026-account-deletion-analytics-step-without-posthog-events)
of October 15, 2026 makes this exception to decision 16 of the
[lane handoff](specs/lanes/mvee-five-lane-handoff.md).

Existing runs bypass new-run admission. A linked Apple identity without a
stored credential remains pending unless the existing run has a terminal Apple
receipt. A fresh recovery code can be stored only under that run's exact live
claim, verified after acquiring its locks. Failed recovery capture keeps the
`202 in_progress` classification, including invalid or mismatched codes. The
same unexpired JWT and live session are required; a device that already retired
its session cannot be promised interactive recovery. Missing or expired proof
remains `401`, with the existing operator path as the fallback.

After Apple confirms revocation, one local transaction verifies the live claim
and unchanged credential, removes that exact row and writes the existing run's
`apple_revoke` receipt. An interruption before commit keeps the credential for
retry; an interruption after commit leaves the receipt that explains its absence.
A replacement credential is preserved. Existing legacy-pending, key-fingerprint
and operator-force rules remain in effect.

A request after another one finished the run answers `200` `done`: the session
was verified, so the person existed a moment ago.

**Errors** (listed in `docs/api/openapi.yaml`):

- Before admission, `409 apple_reauthorization_required` requests fresh Apple
  authorization. A submitted invalid/expired/consumed code returns
  `400 apple_authorization_invalid`; a different linked subject returns
  `409 apple_identity_mismatch`. None admits deletion.
- `503 account_deletion_unavailable` means required deletion, identity or
  credential services could not be used and durable state establishes that no run
  has started.
- `503 account_deletion_incomplete` with `Retry-After` means a run may already
  be open, or its admission state could not be established. It is neither
  confirmed acceptance nor a promise that the account is intact. Retry the same
  command to resolve its durable state. A known pending caller also receives this
  code if the deletion service cannot be built.
- `401` means no valid session, including on resume; `403
  account_deletion_not_allowed` refuses an account placeholder or the current
  owner of an open Business. Transfer must be accepted or the Business closed
  before a fresh deletion run can start. A pending transfer still blocks deletion.
  This refusal creates no run, Auth lock, revocation, custody move, close date or mail.
  Business creation and reopening recheck deletion admission after locking the
  person's Auth row and refuse admitted deletion runs with the existing
  `404 business_record_not_found`. Transfer acceptance retains its existing
  deleting-target refusal. Existing deletion runs resume under their original run
  ID, including legacy runs that still own an open Business. Their retention
  recovery preserves any existing close date and deadline. `404 not_found`
  means the flag is off; `422` refuses invalid body fields or code bounds;
  `429 too_many_requests` carries `Retry-After`. The shared
  `503 auth_session_verification_unavailable` remains unchanged.

## `GET /account/deletion`

Says, before the person presses delete, whether `POST /account/delete` would
refuse and which closed Businesses are still inside their reopen window. The
delete command and this check read one rule (`eligibility.py`), so they agree.
It reads only: it starts no run, locks nothing and sends nothing. Same flag
and session as the command (`404 not_found` while
`CUADRAO_ACCOUNT_DELETION_ENABLED` is off, answered before any session check;
`401` without a session; 30 requests per account per minute per API worker,
`429 too_many_requests` with `Retry-After`). Ajustes reads it each time the Cuenta
section opens. The limit is counted apart from the command's (which
stays at six), so a screen that checks often cannot use up the delete's requests.

**Response `200`:**

```json
{
  "allowed": false,
  "blockers": [
    { "kind": "business_owner", "business_id": "<uuid>", "business_name": "Colmado Uno" }
  ],
  "notices": [
    {
      "kind": "closed_business",
      "business_id": "<uuid>",
      "business_name": "Colmado Viejo",
      "purge_at": "2026-12-03T15:30:00Z"
    }
  ]
}
```

- `allowed` is `true` exactly when `blockers` is empty. Notices never change it.
- `blockers` has one `business_owner` entry for each open Business the person
  currently owns (current owner, or a live owner grant), ordered by name. Any
  other refusal (an account placeholder) is one `{ "kind": "not_allowed" }` entry
  with no Business fields. An open Business owned takes precedence, as in the
  command. A person whose deletion run is already open is resumed, so nothing
  blocks them; neither does a person the database no longer knows.
- `notices` has one `closed_business` entry for each closed Business the person
  owns (same ownership as above) whose reopen window has not ended, ordered by
  name. `purge_at` is when the window ends and the Business and its records are
  purged, the reopen deadline `closed_at` plus `REOPEN_WINDOW`
  (`domain/business/lifecycle.py`, which the Business purge reads too), in ISO 8601 UTC. A Business past its window
  is not listed. `[]` when none.
- `503 account_deletion_unavailable` when the check cannot be made; it never
  answers `allowed: true` in that case. The shared
  `503 auth_session_verification_unavailable` is unchanged.

## `POST /account/deletion/request`

Files a support deletion request for a person the delete command refuses
because they own an open Business. Ajustes offers it as "Solicitar eliminación"
while the transfer and close controls are off in the web. The server decides
from the same rule as `GET /account/deletion`: the request is accepted only
while that check names at least one `business_owner` blocker. It deletes,
locks and starts nothing. Same flag and session as the command (`404 not_found`
while `CUADRAO_ACCOUNT_DELETION_ENABLED` is off, answered before any session
check; `401` without a session; six requests per account per minute per API
worker, `429 too_many_requests` with `Retry-After`). No request body.

**Response `200`:**

```json
{ "status": "requested" }
```

- The request is idempotent. The first accepted call writes one `feedback` row
  of type `account_deletion_request` with `context.source`
  `account_settings_business_owner`, the owned Business ids, and the same
  account fields as the feedback fallback, and emails support once. A later
  call finds that row, writes nothing, sends nothing and answers the same `200`.
- `409 account_deletion_request_not_needed` when no open Business blocks the
  account (it can be deleted in the app), including a person whose deletion run
  is already open.
- `503 account_deletion_unavailable` when the request cannot be filed. The shared
  `503 auth_session_verification_unavailable` is unchanged.


## Supported Values
- **language:** `en`, `es-419`
- **locale:** `en-US`, `es-419`

*Note: `language` controls the AI response language and the static UI preference. `locale` controls formatting (dates, numbers, currency).*

The profile response includes `picture_transport: {edge, media_types}`. For a
person photo, `edge` is the recommended short edge, derived from the saved
render size. The picker can prepare a smaller upload using these hints; if the
field is absent, it sends the original. The API validates the bytes it receives.

## `PUT /me/photo`

Replace the person's profile photo. The body is the picture bytes: JPEG, PNG,
WebP, HEIC or HEIF (case-insensitive), at most 10 MiB and 25 million pixels.
Provide an optional `crop` query parameter as a JSON object with
`{mode, zoom, x, y}`; when omitted the server uses a centered fill. The server
requires one still image of at least 64 pixels on each side, applies orientation
and crop, and saves a 256 px WebP square without EXIF, GPS, ICC or XMP.
The reply stays the `GET /me` document with the fresh `photo_url` and
`user.appearance_kind: "photo"`. Errors: 415 `image_media_type_unsupported`,
413 `image_too_large`, 422 `image_invalid` (see `context.reason`:
`undecodable`, `too_small`, `animated`, `too_many_pixels` or `invalid_crop`),
or 503 `profile_images_unavailable` or `profile_image_storage_unavailable`.
An API process converts at most two pictures at once; a picture that waits
more than 2 s for a slot also answers 503 `profile_image_storage_unavailable`.

## `DELETE /me/photo`

Remove the person's profile photo and select their saved color. 204, also when there is no photo.

## Runtime Language Contract
- User input may arrive in any supported language, currently English or Spanish (Latin America).
- LLM interpretation owns natural-language semantics and must return canonical machine fields; runtime code must not branch on localized whole-turn phrases before interpretation.
- Offline or degraded-mode recovery may apply typed action metadata such as button ids, `chat_action`, or `replacement_values`; it must not infer semantic choices from localized display labels, stop-word lists, or alias phrasebooks.
- User-facing assistant prose should follow the resolved `language`, while executable fields such as `strategy_type`, `asset_class`, `timeframe`, `cadence`, `date_range`, `date_range_intent`, and `comparison_baseline` remain language-neutral.
- Locale-specific rendering, such as compact dates and currency/number formats, belongs in locale-aware presentation code, not backend prose contracts.
- Capability registries may keep machine compatibility aliases such as snake_case legacy identifiers, but they must not become natural-language phrasebooks in English, Spanish, or future languages.

## Source of Truth Rules
- **Authenticated Users**: `profiles.language` and `profiles.locale` are the persisted source of truth. Profile preference wins over browser detection.
- **Logged-out Users**: Frontend may store pre-session hints in `localStorage`.
- Successful signup writes both profile values from the validated signup
  language before the authenticated application renders. Login, session
  hydration, and reload replace browser/local hints with the stored profile;
  pre-auth browser detection is never durable authority.

## Frontend Resolution Order
1. Authenticated user profile preference
2. Saved local preference (`localStorage`)
3. Browser language (`navigator.language`)
4. Fallback to English (`en` / `en-US`)

---

# 10. Legacy Onboarding Compatibility (Removed Flow)

The explicit private-alpha onboarding product (language/goal gate, chat goal
cards, and the hidden `__ONBOARDING_*` control-message protocol) is removed.
Authentication leads directly into normal chat; localized generic starter
prompts reduce blank-page friction; and the first successful backtest is the
meaningful onboarding milestone.

What remains is inert compatibility state only:

- `profiles.onboarding` stays as legacy JSON on existing rows (the applied
  migration's column default still materializes the historical shape on new
  rows). No product behavior reads it, and no API path can write it.
- `GET /me` keeps returning the deprecated `onboarding` object so deployed
  clients retain a stable shape during rollouts.
- Legacy persisted `__ONBOARDING_SKIP__` / `__ONBOARDING_GOAL__:<goal>` user
  messages must remain hidden from conversation history, previews, retry
  projections, and search. Read surfaces share one legacy filter
  (`argus.api.chat.legacy_onboarding_markers`); it cannot create, accept,
  route, or persist an onboarding turn. Marker-shaped text typed today is an
  ordinary chat message.

## Product & Architecture Notes
- **Frictionless**: Collect only the approved 18+ checkbox attestation; never a birthday, numeric age, phone number, or complex risk tolerance profile in Alpha.
- **Conversational**: Personalization happens contextually inside the chat.
- **Future Compatibility**: Richer preferences (watchlists, memory) may be added later as conversation-derived data.

---

# 11. Conversations

**Current route scope:** See the [active endpoint table](#active-conversation-endpoint-table).
The Personal chat, guest replacement and card-action descriptions below are
historical where they conflict with the #1996 or #2001 retirement ledger.

**Conversation surface (#2001).** Only `business` remains available, and it is
now the default for create, list, bulk delete, history and search. Explicit
`surface=personal` returns 404 without reading or modifying saved Personal data.
The server resolves Business scope through `resolve_business_scope`; the existing
Business availability and space-required refusals still apply. Reads, updates
and deletes by conversation id also refuse saved Personal conversations with 404.
Stored `Conversation.surface` values retain their historical type; no rows or
tables are migrated or deleted by this retirement. Business transcript and
preview responses keep their existing shape.

Personal artifacts never attach to a Business conversation. The decision,
computation re-run, evidence decision, sharing (`public-excerpt*`) and receipt
fork routes answer 404 `not_found` ("Conversation not found.") for a Business
conversation, or for evidence a Business conversation produced. A Business
chat turn recalls no saved memory, and `POST /memory/candidates` and
`POST /memory/candidates/saved-decision` answer 400 `invalid_memory_request`
when a source is a Business conversation, one of its messages, or evidence it
produced.

**Business conversation creation.** `CUADRAO_BUSINESS_CHAT_ENABLED` (older
`ARGUS_BUSINESS_CHAT_ENABLED`) remains default-off inside the Business pilot
switch. `POST /conversations` refuses with `business_chat_unavailable` while
it is off; the pilot check runs first and returns `business_unavailable` when
appropriate. `GET /business/workspace` reports `chat_available`. Reading,
renaming and deleting existing Business conversations remain available under
their existing scope checks. This capability does not restore retired stream,
starter-prompt or card-action endpoints. WhatsApp intake uses its separate
Business runtime, not a web chat endpoint.

## `GET /conversations`

**Query Params:**
- `limit`, `cursor`, `archived`, `deleted`
- `surface=business` (Optional; default `business`; `personal` is retired and returns 404)

**Response:**
```json
{
  "items": [
    {
      "id": "uuid",
      "title": "...",
      "updated_at": "timestamp",
      "activity": {
        "operation": {
          "status": "idle",
          "kind": null,
          "updated_at": null
        },
        "attention": {
          "status": "none",
          "cursor": null
        }
      }
    }
  ],
  "next_cursor": null
}
```

## `POST /conversations`

Create new chat thread.

**Request:**
```json
{
  "title": null,
  "language": "es",
  "surface": "business"
}
```
*Note: `language` is optional; if omitted, backend resolves from user profile or fallback.*
*Note: `surface` is optional (`business` by default); `personal` is retired and returns 404.*
*Note: If title is not provided, backend may use a system placeholder until AI-generated title is available.*

**Response:**
```json
{
  "conversation": {
    "id": "uuid",
    "updated_at": "timestamp"
  }
}
```

## `DELETE /conversations`

Soft delete all non-deleted conversations owned by the authenticated user on
the Business surface (`?surface=business`, the default), including
active and archived conversations. Deleting all in `/chat` leaves Business
chats alone, and the reverse. Already-deleted conversations are ignored so
repeated calls are safe and return `deleted_count: 0`.

**Response:**
```json
{
  "success": true,
  "deleted_count": 3
}
```

## `PATCH /conversations/{id}`

Rename, pin, archive, or restore a soft-deleted conversation.

**Request:**
```json
{
  "title": "New Name",
  "pinned": true,
  "archived": false,
  "deleted_at": null
}
```
*Note: User-provided title changes set `title_source = user_renamed`.*
*Note: Recently deleted restore actions clear `deleted_at` by sending `null`.*

Every emitted `Conversation` includes the additive `activity` projection,
including create, patch, and paginated list responses. The
schema field remains optional for wire compatibility, but this API version does
not omit it from emitted conversation records.

## Conversation activity

`GET /api/v1/conversations/{id}/activity` returns the current projection.
`PATCH /api/v1/conversations/{id}/activity` accepts exactly one of:

```json
{ "action": "mark_unread" }
```

```json
{
  "action": "mark_read",
  "through_attention_cursor": "opaque-cursor-or-null"
}
```

Both endpoints return:

```json
{
  "latest_message_id": "saved-message-uuid-or-null",
  "operation": {
    "status": "idle | queued | running | checking",
    "kind": "chat_turn | backtest_job | null",
    "updated_at": "timestamp-or-null"
  },
  "attention": {
    "status": "none | new_activity | manual_unread | needs_input | needs_attention",
    "cursor": "opaque-cursor-or-null"
  }
}
```

`latest_message_id` identifies the latest owner-scoped saved message in the
canonical message ordering (`created_at`, then `id`), excluding legacy onboarding
markers. It is null for an empty transcript. The same field appears in history
and conversation-list activity projections. It changes for an ordinary saved
reply even without a job or lifecycle row, and marking read does not clear it.
Clients compare this opaque identity with the last raw API message they loaded
and reload saved messages when it differs, including on focus/visibility
refreshes. Neither operation timestamps nor attention cursors represent
transcript freshness. A refresh preserves the current message anchor and scroll.

Operation precedence is `running > queued > checking > idle`; equal states use
the newest source timestamp, then prefer a backtest job. Accepted turns and
queued jobs are `queued`; running turns/jobs are `running`. A succeeded job is
`checking` until its result is hydrateable: for a backtest, its completed Run
and evidence identity; for a `chat.research` job, the answer message named by
`execution_metadata.research_result_message_id`. That rule has one owner,
`argus.domain.job_settlement`: the memory store evaluates it directly and the
SQL predicate `argus_private.backtest_job_result_hydrateable` (private to
`service_role`, never a PostgREST computed column) is rendered from it and
shared by the projection, the read-state mutation, and the baseline. Only a
succeeded row can hydrate; a research answer is persisted before its row
flips, so an early message never settles in-flight work. A settled research
job is therefore `idle` and its answer produces `new_activity` with the job as
the cursor source; clients treat `checking` as a working lock, so a research
job that never settled kept its conversation locked after the answer landed.

Completed turns and hydrateable succeeded jobs produce `new_activity` beyond
the read boundary. Existing typed `await_user_reply`, `needs_clarification`,
and `await_approval` outcomes produce `needs_input`. Existing terminal
lifecycle/job failures produce `needs_attention`; this contract adds no failure
taxonomy or recovery behavior. Classification never matches message prose.

`mark_unread` preserves the read-through boundary and is idempotent while the
manual flag is already set. It requires a registered account. `mark_read(null)`
clears only that manual flag. `mark_read(cursor)` also advances monotonically
through the server-verified terminal boundary; a newer completion therefore
remains unseen.

Attention cursors are versioned and opaque and encode only source kind and
UUID. The server reloads the timestamp and revalidates owner, conversation, and
terminal eligibility under lock. Missing, deleted or foreign conversations
return `404 not_found`. A Business grant without owner access returns 403.
An invalid or stale source returns `409 attention_cursor_conflict`. Malformed
actions or cursor shapes return 422. Errors use RFC 9457 Problem Details.

Activity reads may perform the existing evidence-based stale-turn
reconciliation, bounded to 20 rows across at most 100 supplied task ids. They
never mutate read state. Conversation ordering, pagination cursors, previews,
and `conversations.updated_at` are unchanged.

## `DELETE /conversations/{id}`

Soft delete conversation.

**Response:**
```json
{
  "success": true
}
```

## `GET /api/v1/conversations/{conversation_id}/run-dossiers`

**Retired (#1996).** The operation descriptions in this section are historical;
see the [retirement ledger](#retired-operations-1996).

Returns a lazy, newest-first page of finalized evidence-backed runs for one
owned conversation.

**Query Params:**

- `limit`: optional, defaults to `20`, minimum `1`, maximum `100`.
- `cursor`: optional opaque keyset cursor over the previous page's final
  `(completed_at, run_id)` row.

A row is eligible only when its BacktestRun is completed and has an owned
EvidenceArtifact in the same conversation. Failed, incomplete, or
evidence-less runs do not appear and do not contribute to `total_runs` or
`decided_runs`. `decided_runs` counts eligible runs whose selected evidence
artifact has a current DecisionNote.

The owner must match the conversation and every projected child record. A guest
may read only its active guest workspace conversation. Missing, deleted,
foreign, and out-of-workspace conversations all return the existing
non-leaking `404 Conversation not found` response. Malformed, stale, foreign,
or no-longer-eligible cursor pivots return `400 validation_error` with
`Invalid cursor.`

**Response:**

```json
{
  "items": [
    {
      "run_id": "uuid",
      "run_label": "Weekly GLD pullback",
      "completed_at": "timestamp",
      "result_message_id": "uuid-or-null",
      "tested": {
        "symbols": ["GLD"],
        "strategy_family": "indicator_threshold",
        "cadence": null,
        "timeframe": "1D",
        "start_date": "2025-01-01",
        "end_date": "2025-12-31"
      },
      "outcome": {
        "run_label": "Weekly GLD pullback",
        "completed_at": "timestamp",
        "benchmark_symbol": "SPY",
        "quick_take": "GLD held up better than SPY.",
        "metrics": [
          { "name": "total_return_pct", "value": 8.4 }
        ]
      },
      "decision": {
        "state": "watching",
        "note": "Hold through earnings.\nReview risk first.",
        "run_label": "Weekly GLD pullback"
      },
      "actions": [
        {
          "type": "decision",
          "availability": "available",
          "evidence_artifact_id": "uuid",
          "decision_state": "watching",
          "note": "Hold through earnings.\nReview risk first.",
          "run_label": "Weekly GLD pullback"
        }
      ]
    }
  ],
  "next_cursor": null,
  "total_runs": 1,
  "decided_runs": 1
}
```

`result_message_id` prefers the latest owned assistant message whose metadata
contains a non-empty `result_card` and points to that exact run through
`result_run_id` or `latest_run_id`. When no such result-card message exists, it
falls back to the latest owned assistant pointer for legacy history; it is
`null` when neither exists. Notes preserve internal whitespace and newlines
within the existing 2,000-character bound. Actions are deterministic, bounded
to two, and always target the same run/evidence pair as their row. The endpoint
stores nothing and makes no LLM, provider, or market-data call.

## `GET /conversations/{id}/messages`

**Query Params:**
- `limit`
- `cursor`
- `anchor_message_id`: optional owner-scoped message id. It is mutually
  exclusive with `cursor` and returns one bounded page beginning with the
  anchor (inclusive), followed by later messages in canonical
  `(created_at, id)` order. Missing, foreign, or cross-conversation anchors
  return `404` without revealing whether the message exists. Clients that need
  the complete later transcript must follow `next_cursor` without repeating
  `anchor_message_id`.

**Response:**
```json
{
  "items": [
    {
      "id": "uuid",
      "role": "user",
      "content": "...",
      "created_at": "timestamp"
    }
  ],
  "next_cursor": null
}
```

---

# 12. Retained conversation payload compatibility

The chat streaming and starter-prompt endpoints are retired (#2001) and are not
in OpenAPI. No flag enables them. The shared response/stream types remain in
the Business shell; stored result payloads remain readable through Business
history and search. The following legacy action metadata describes those stored
artifacts only, not available commands or a running investing interpreter.

### Structured Action Semantics

`action` payloads are structured product operations, not plain user text.

- `run_backtest` is valid only when the latest runtime state or safe metadata fallback contains a pending strategy that has already been shown as a confirmation card.
- `run_backtest` actions must include `payload.confirmation_id`; the backend
  rejects a missing id with `422 validation_error` and rejects a stale or
  header-mismatched id with `409 idempotency_conflict` instead of executing an
  older draft, as defined by `contract-run-action-reconciliation`.
- `change_asset`, `change_dates`, and `adjust_assumptions` patch the active pending strategy by asking for the replacement field while preserving all other known fields. New cards emit only `adjust_assumptions` (the one editing entry point); the two scoped types remain valid for durable transcripts.
- A scoped entry point accepts a broader edit: a reply that states more than the requested field routes through the edit planner and the whole request is served, never held to the field the button asked for.
- Missing-field answers patch only the requested field and must preserve prior known fields from the pending strategy.
- Confirmation eligibility requires semantic conservation: explicit date, asset, cadence, and money-role constraints from the user must survive interpretation, normalization, and default application.
- Defaults fill absent fields only. They do not override explicit user constraints.
- For DCA/recurring-buy drafts, `capital_amount` means the recurring contribution and `optional_parameters.initial_capital` means the starting capital that seeds the plan on day one. Both are executable and both are runnable together; neither may overwrite the other.
- A plan-wide budget, contribution ceiling, or maximum invested cap is still not executable, because it would have to stop contributions partway through the window. A DCA draft carrying one must route to clarification or simplification rather than a confident `Ready to run` card that silently ignores the cap.
- `pending_strategy` metadata is the public reload/recovery artifact for pending, ready-for-confirmation, and awaiting-approval turns. It is not an executable approval by itself.
- A runnable draft produced after a missing-field answer must emit confirmation before execution.
- `show_breakdown` requires canonical result run context. A stale
  `save_strategy` request also requires that context, but is non-mutating and
  returns the historical-run continuity response.
- `show_breakdown` composes complete model text from labeled headline run facts
  and searched historical context, without sending chart series or internal paths. New
  run readouts use the versioned `result_readout_content` transport described
  under Message. Declared run figures must match their fact keys within display
  rounding; missing references do not reject prose. Language, schema or declared
  figure failure selects the whole template; there are no quote/occurrence,
  required-mention, figure-count, benchmark-claim or internal-field regex checks.
  Generation failure selects the typed template and
  records `result_readout_source`, `result_readout_fallback_used`, and
  `result_readout_failure_mode`. Existing `result_breakdown_*` provenance is
  retained for compatibility. An older run can receive a newly requested,
  newly language-stamped Breakdown; readouts already saved before this lane
  remain on the current templates.
- `select_response_option` is valid only for typed response-intent options. Its
  payload must include the durable assistant `message_id` that presented the
  option as `source_assistant_id`, plus the exact `option_id` and
  `replacement_values` from that message's typed clarification metadata. Labels
  are display text only and must not drive runtime selection. Before persisting
  the action request or invoking LangGraph, the backend recovers the canonical
  pending-strategy context from that exact source. It then uses one serialized
  append/admit transaction to verify that the source belongs to the user and
  conversation, is still latest by `(created_at DESC, id DESC)`, has the same
  validated metadata snapshot, and contains the exact selected option. That
  transaction inserts the preallocated user request exactly once and assigns a
  timestamp strictly newer than the conversation's current latest message.
  Missing, malformed, foreign, mismatched, or superseded sources fail with `409
  artifact_action_invalid_state`; no request message is persisted and LangGraph
  is not invoked. Replaying the same accepted request id is a no-op, even after
  later messages exist, provided the immediately preceding source still matches.
  A valid action reaches LangGraph with the pending strategy and continuity
  artifacts recovered from that exact source message, not from a newer
  checkpoint draft.
- `calculation_offer` takes the calculation offered under the latest research
  answer (see Calculation turns). It carries no payload and its label is the
  display text; the offer itself is read from that answer's
  `metadata.calculation_offer`, and a tap without one runs nothing.
- `retest_run` replays a stored supported experiment through the latest
  available data while preserving its original start. New actions use a
  bounded v2 envelope containing exactly `source_run_id`,
  `window_policy: "preserve_start_ending_latest_available"`, and
  `contract_version: "argus_retest_run/v2"`. Admission also accepts the exact
  legacy pair `argus_retest_run/v1` + `same_duration_ending_today` for durable
  transcripts. Crossed pairs, unknown versions or policies, any extra key, or a
  `source_run_id` that is not a UUID are rejected. Client display copy is
  non-authoritative and never persisted. Before persisting the request or
  invoking the runtime, the backend verifies that the source run and its
  source conversation belong to the user, that the action conversation equals
  the source conversation, and that the run is completed with finalized
  evidence identity; it then reloads every executable field from the stored
  run rather than from any client value. Missing, malformed, foreign,
  unfinished, deleted, or cross-conversation sources fail uniformly with `409
  artifact_action_invalid_state`, so they stay indistinguishable from each
  other. The action itself makes no LLM, research, or discovery call. Before a
  runnable confirmation is persisted, admission performs a provider-backed
  coverage preflight. A failed preflight returns `503 market_data_unavailable`,
  `422 no_common_data_window`, or `422 insufficient_common_data` with no
  runnable card. After coverage succeeds, the action stops at a Ready-to-run
  confirmation and never executes a backtest; a transient materialization
  failure after the accepted user turn reuses the existing retryable
  `runtime_failure` recovery whose in-place Retry replays the persisted typed
  action.

### Conversation Artifact Continuity Contract

Chat turns that occur after a visible artifact must be interpreted against that
artifact before they are treated as a standalone idea. This applies to button
actions and to ordinary user text.

**Artifact anchor resolution order:**
1. `action.payload` artifact identifiers (`confirmation_id`, `run_id`,
   `strategy_id`, `failed_action_id`, or `conversation_id`).
2. Latest active confirmation metadata for the conversation.
3. Latest completed result/run metadata for the conversation.
4. Latest retryable failed-action metadata only when the user is retrying that
   failed action.
5. No anchor, which starts a new idea.

**Patch semantics:**
- The backend must build the next working draft from the anchor's canonical
  payload: `confirmation_payload`, `backtest_runs.config_snapshot`,
  saved-strategy state, or failed-action launch payload.
- The user's message supplies a patch over that draft. Explicit new values win;
  omitted values carry forward.
- A partial edit such as "change the date range", "use NVDA instead", "make it
  weekly", or "use $500" must not erase other canonical fields from the anchor.
- Date, asset, cadence, money-role, timeframe, benchmark, and strategy-type
  fields must preserve their prior canonical values unless the user explicitly
  changes them or deterministic validation requires clarification.
- If the patched draft is executable, the stream must return a new confirmation
  payload. If it is not executable, the stream must return a targeted
  clarification tied to the missing or invalid field.
- Generic guidance responses such as "try next" are valid only for open-ended
  result questions. They must not replace a patch response when the user is
  modifying, rerunning, or retrying a known setup.

---

# 13-14. Retired Strategy and Collection APIs

The dedicated Strategy and Collection CRUD/list/attachment endpoints are
removed. Existing database rows remain owner-scoped and readable through legacy
history compatibility. The direct backtest endpoint may still resolve an owned
historical `strategy_id`; no endpoint creates or mutates those records.

### Research Responses

This section records the former investing chat contract, including its historical
guest allowances. The chat operations were retired in #2001.

Behind `ARGUS_RESEARCH_RAIL_ENABLED` (enabled 2026-08-10; flag-off behavior is
byte-identical to the pre-rail router), a question turn the interpreter
classifies as a finance question is grounded through the Perplexity Agent
API's `finance_search` tool, selected by question shape with no user-visible
mode.

**One rail, not two (spec section 11b).** With the flag on, the primary
structured interpreter owns question shape through `research_query` for
everything previously split between grounded discovery and research. Both
rail entries consume that payload without a second raw-message classifier.
Typed `asset_discovery` turns enter the same router,
a comparison whose assets the user has all named becomes grounded
cross-company research, and discovery's asset-finding runs as the rail's
`find` operation. One Perplexity provider layer (`research.search` for the
direct Search API, `research.perplexity_agent` for the Agent API), one
shared public-discovery packet cache with the existing minutes-fresh movers
TTL, one meter: find turns record
capability-classed ledger rows (`peer_expansion` with anchors, `screening`
for categories) and their source-backed searches are gated by the shared
research ceiling instead of the separate discovery allowance. The discovery
sidecar, its typed action rows, and the guest experience are unchanged; find
turns additionally carry the `research` sidecar below with `shape: "find"`.
Flag off, the pre-rail act-gated discovery path runs byte-identically,
including its own allowance and ledger rows.

`research_query` is an internal interpretation contract, not a client request
or persisted research sidecar. It carries the existing research question
kinds, subjects, period and source requirements. An absent question payload
does not authorize a new classification call; typed discovery may still use
its existing find operation. Populated execution fields keep builder
ownership unless `field_provenance[field]` explicitly says `default` and no
user evidence span contradicts it. Missing or unknown provenance is never a
default, and no execution field is exempt merely because of its name.
Explicit strategy intent or a strategy turn act keeps builder ownership even
when all execution fields are defaults. Research admission derives that
decision from the same strategy-route predicate as the interpret stage. One
exception is typed: a strategy claim whose `date_range_intent` is a
`future_window` is not a runnable test, so it never outranks a question
payload. Forward-looking and valuation questions (what an asset will be worth,
what price it must grow into, fair value, analyst targets) are grounded on
publisher pages and answered as labeled scenarios, with the historical test
offered as a next experiment; the runtime records
`research_answers_future_horizon_question` on the interpretation when that
exception decided the route. A claim about crypto or a currency pair (a
forecast, a company story, why it moved) is grounded the same way with the
provider's finance tool left out of the request; a figure about them still
answers from Argus's own data with the `asset_class_not_covered` note.
For a find operation, `asset_discovery` owns the search parameters and
`needs_current_facts`. A missing discovery payload uses missing-target
recovery; it never implies that stale model knowledge is sufficient.

The assistant message may carry an additive `research` sidecar in its
final payload and persisted metadata:

```json
{
  "research": {
    "schema_version": "argus_research/v1",
    "capability_class": "balanced_lookup",
    "shape": "balanced",
    "sources": [
      {
        "title": "Netflix Q2 2026 shareholder letter",
        "domain": "example.com",
        "url": "https://example.com/filing",
        "source_date": "2026-07-16"
      }
    ],
    "rows": [
      {
        "subject": "Netflix",
        "symbol": "NFLX",
        "label": "Q2 2026 revenue",
        "value": 11079000000,
        "kind": "currency",
        "unit": "USD",
        "as_of": "2026-07-16",
        "source_url": "https://example.com/filing"
      }
    ],
    "retrieved_at": "2026-08-07T15:04:05Z",
    "anchor_symbols": ["NFLX"],
    "peers": [
      {"symbol": "DIS", "name": "The Walt Disney Company", "asset_class": "equity"}
    ],
    "usage": {"invocations": 1, "latency_ms": 640, "cost_usd": 0.005, "cache_status": "miss"},
    "follow_up": {
      "schema_version": "argus_research_follow_up/v1",
      "subjects": [{"symbol": "NFLX", "name": "Netflix, Inc.", "asset_class": "equity"}],
      "comparison_set": [],
      "peer_suggestions": ["DIS"],
      "open_thread": {"shape": "balanced", "period_of_interest": null},
      "questions": ["How did Netflix's margins change?", "What drove membership growth?"]
    }
  }
}
```

Contract rules:

- **Truth boundary (same standing as the S10 memory lock):** research informs
  the reader; Argus providers execute the simulation. No `finance_search`
  value may reach a backtest; a test launched from a research answer
  re-grounds through Argus market-data providers, and research turns never
  write strategy, confirmation, or execution state.
- `capability_class` is one of `fast_quote`, `balanced_lookup`,
  `thorough_research`, `screening`, `peer_expansion`, recorded per research
  turn on the cost ledger even for cache hits and degraded turns. The class
  describes the work, not the configuration tier it ran on: a market survey
  is `screening` whether it grounded on the balanced tier or the thorough
  one, so retuning a shape never moves its metering.
- Research capacity is claimed only after the shared cache misses and a
  provider is configured, immediately before provider work starts. The
  backend calls one atomic `claim_research_usage` transaction that checks the
  shared daily ceiling and the optional visitor-keyed guest allowance, then
  increments both or neither. Two concurrent turns from the same visitor can
  consume at most the slots that remained when they arrived. Guests receive
  three provider-backed research questions per UTC day. Signed-in users
  receive 15 provider-backed research questions per UTC day
  (`ARGUS_REGISTERED_DAILY_RESEARCH_CEILING`), claimed on
  `user:<account id>` in the same `claim_research_usage` transaction as the
  shared ceiling. A failed provider attempt refunds that per-account row
  through `release_research_usage`, the same way a guest question is
  returned. Every provider attempt also uses the shared ceiling.
  `ARGUS_RESEARCH_GLOBAL_DAILY_CEILING` defaults to `5000`.
  The retired `GET /me/usage` left signed-in `grounding` unbounded: the
  per-account research cap is anti-abuse, not an allowance window.
  The retired `GET /me/usage` projected this meter as the `grounding` operation class.
  Ordinary chat turns, cache hits, unconfigured-provider paths, and idempotent
  persisted thorough-job replays do not claim capacity. An unreadable or
  unwritable
  claim fails closed into the existing honest capacity-exhausted response.
  A failed provider attempt does not cost a guest a question: when the
  provider work a claim admitted fails with no usable response (an outage that
  outlasts the retries, a refused request, an unreadable answer, a failed
  background submission or discovery search) and no earlier provider call in
  the turn was served, the backend returns the guest's own claim through
  `release_research_usage` for the day it charged. The shared ceiling keeps
  counting the attempt. Only a confirmed release lets a later provider path in
  the same turn claim again; a release that fails or matches no charge, like a
  cancelled provider call, leaves the charge standing for the rest of the turn,
  so one turn never costs a guest more than one question.
- Pricing reconciliation does not gate a usable provider answer. Research
  `usage.cost_usd` is null when the invoice cannot be reconciled; it is never
  replaced with zero or an estimated charge. Provider billing evidence stays
  server-side. Each unreconciled provider response records an anomaly ledger
  entry, including discarded retries, independently of the public sidecar.
  An attempt the provider may have billed without answering, after a read
  timeout or a connection dropped mid-request, records the same anomaly with
  reason `unanswered_attempt` and a null provider response id.
  The existing turn ledger also receives null cost for an unpriced answer.
  Unpriced calls carry the reported invoice, expected range and discrepancy
  in ledger metadata and emit an ERROR alert. Transport, malformed answer,
  empty answer and missing required source evidence still fail closed.
- **A turn is billed for every response it read, not for the one it
  published.** `usage` describes the turn's provider work: a turn that called
  the provider twice reports both calls' `invocations`, `latency_ms` and
  `cost_usd` added together, whether it published the first response, the
  second, or neither. A count or cost the invoices did not all establish is
  null for the turn, never the part of it that was known. So a retry the turn
  discarded, a claim withheld for want of a public publisher, and a response
  billed and then rejected as unreadable all reach the cost ledger at what
  they cost; only a turn that reached no provider reports zero and
  `cache_status: "bypass"`. An eligible discovery cache hit reports zero
  invocations, the stored packet's latency, and no new cost. Because it spent
  nothing, its ledger row carries `billable_quantity: 0` with no cost and no
  latency. The retrieval is charged once, on the miss that
  stored it. A completed thorough run whose answer cannot be
  read posts no sidecar to a reader, so its spend is recorded on the ledger
  directly. None of this is reader-facing: `usage` is server-side evidence,
  and cost never appears on a public surface.
- Research-rail cost rows (`source = "research"`, `feature_area =
  "research_rail"`) carry SQL `status = NULL`, including capability-class
  turns and `invoice_reconciliation` anomalies. The shared insert normalizer
  stamps `metadata.research_ledger_contract = "argus_research_ledger/v2"`.
  Unversioned historical rows retain their original values; they are not
  correctly scored successes. `degraded_code`, `cache_status`, and
  `pricing_status` keep their existing meanings, and `degraded_status` carries
  the sidecar's `degraded.status` when there is one. Legacy discovery rows
  (`feature_area = "discovery"`) retain status derived from `fallback_code`;
  other sources retain their existing status contract. This is ledger-only:
  no provider-read channel, sidecar field, reader projection, or backfill.
- **A research provider failure reuses the retryable recovery** (#609). The
  research client types every failure: HTTP 5xx, HTTP 429, a timeout and a
  lost connection are transient; any other 4xx, a missing or rejected key
  (`not_configured`, including HTTP 401 and 403) and an answer that cannot be
  read are not. The HTTP status travels as a typed field, never only inside a
  log line. The client asks again automatically only when the provider cannot
  have started paid work: an HTTP 429, an HTTP 5xx response, or a connection
  that failed before the request was sent. It makes at most three attempts in
  all, waiting what the response's `Retry-After` asks (seconds or an HTTP date)
  or else a backoff that doubles from one second, and a retry starts only while
  at least half of the deadline is left. After a read timeout or a connection
  dropped mid-request it does not ask again: the turn ends on the retry notice
  so the reader decides, and the attempt is recorded as an unpriced anomaly
  with a null provider response id. Each attempt's httpx connect, read, write
  and pool timeouts are sized from what is left of the call's own timeout.
  httpx applies each one to a single operation, so an attempt can run past the
  limit: a stalled DNS lookup by as much as the system resolver's own timeout,
  and a provider that keeps sending bytes slowly for as long as it keeps
  sending. A background poll is not
  retried by the client; the poller already asks again until its own deadline.
  A call claims research capacity once, however many attempts it takes.
- When no attempt answers, the no-search answer replies where it can run
  (below, where a failed lookup never becomes the answer), and the lookup's
  recovery sits under it: `content` is that answer, any rows and
  `next_experiments` are its own, and the recovery adds `under_answer: true`.
  Where it cannot run (no model key, a survey, or voicing that failed), the
  recovery stands alone: the turn publishes no answer, no rows and no
  `next_experiments`, and the persisted `content` is English compatibility
  text. A no-search answer that asks for figures only the reader knows carries
  no recovery, since its question waits for the reply. A transient failure
  carries `recovery = {"code": "research_lookup_failed", "retryable": true}`
  and finalizes its chat turn as `recoverable_failed` with a durable
  `retry_last_turn` anchored to the persisted user request, the same
  settlement a retryable discovery recovery takes, whether or not an answer
  stands above it; the live final frame carries the message-shaped retry.
  Clients render the amber retryable notice, and Retry sends the persisted
  question again. Any other failure carries
  `recovery = {"code": "research_lookup_unavailable", "retryable": false}`,
  completes its turn with nothing to retry, and renders as the quiet failure
  notice. Clients render the notice in place of the reply, or under it when
  `under_answer` is true, in copy localized from the code. A thorough request
  whose background submission fails ends on the same recovery, alone: the
  no-search answer runs inside the turn, and a submission fails once the turn
  has composed. After a read timeout or a connection dropped mid-request the
  provider may already be running, and billing, that run, so that turn ends on
  the quiet notice with no Retry and the attempt is recorded as unpriced.
- That turn's `research` sidecar keeps `degraded.code =
  "research_unavailable_<reason>"`, where the reason is `http_error`,
  `timeout`, `transport`, `not_configured`, `malformed_response` or
  `empty_answer`, and adds `degraded.status` with the HTTP status whenever the
  provider answered with an error. Both reach the cost ledger, so research
  outages can be counted by kind.
- Retrieval evidence is independent of the invoice. The provider's returned
  output is the retrieval record: finance and web result items and the
  citations they carry. Survey grounding and the single survey retry read
  that record, plus any tool count the invoice did establish, so a usable
  answer whose invoice is missing or malformed is delivered without a second
  paid request. `usage.invocations` is the finance_search count the turn's
  invoices established, summed over every response it read. It is null when an
  invoice did not establish a count and is never spelled as zero unless the
  provider reported zero; an Argus-built turn that ran no provider call
  reports zero.
- A pure quote or market-data number may use `fast`; its public source list may
  be empty because provider provenance belongs to the route receipt rather
  than a publisher link. A narrative, causal, or explanatory clause is typed
  as requiring publisher evidence and can never use `fast`, even if it also
  asks for a current figure. Company reads require at least one public
  publisher, filing, investor-relations, or company page. If none survives
  the first balanced attempt, Argus retries once without the provider-only
  finance citation channel. If none survives sanitization and question-aware
  selection after that retry, Argus emits
  `research_unavailable_missing_public_sources` and does not publish the
  unsupported claim. A response that retrieved nothing at all has no page to
  select from and is `research_not_grounded` instead.
- Section 2's five shapes are one rail. Market pulse ("what's moving
  today"), screening ("semiconductor stocks under a 20 P/E"), and sector
  radar ("what's happening in cybersecurity") use the balanced tier and
  the `movers` retrieval recency policy, without shared answer caching. Screening
  carries every stated condition into the provider call and the answer names
  which condition each asset satisfies; a screen that silently drops the
  user's threshold is a defect, not a simplification. Sector radar answers
  with sector analysis, not a list of company descriptions. These shapes name
  no subject, so their runnable rows come from resolver-verified tickers the
  answer itself names. One- and two-character tickers count only when their
  notation is unambiguous, such as a cashtag, parentheses, a table cell, or
  the resolved company name on the same line.
- Survey grounding counts finance, web, and URL retrieval independently,
  reading returned tool output first and invoice counts second. A
  survey with no retrieval carries `degraded.code = "survey_not_grounded"`
  and replaces unsupported prose with the precise retrieval failure. A survey
  that retrieved but names no resolver-verified ticker, or whose typed
  answer states no cited figure at all, carries
  `degraded.code = "survey_synthesis_incomplete"` and says that sources were
  found but the requested assets could not be extracted; a survey is
  accepted only with a figure and a verified name, on the first attempt or
  after the one concrete retry. Neither failure renders subject-dependent
  figure or asset copy, and neither emits a runnable row. The same retrieval
  record decides every other research answer, inline or background, before
  any publisher requirement: a response that retrieved nothing carries
  `degraded.code = "research_not_grounded"`, replaces its prose with the
  retrieval failure and carries no rows, while the subjects the user named
  stay testable.
- Every `peers[]` entry passed provider-backed asset resolution before
  emission; unresolvable names never become actionable anywhere.
- `sources` carries the same typed shape grounded discovery emits
  (`{title, domain, url, source_date}`), and every rail shape renders through
  that one panel. The model never authors a citation line: prompts forbid
  source lines and links, and only URLs the packet returned can enter the
  typed path. Provider-owned hosts remain excluded. Parsing retains a bounded
  internal citation pool. A typed answer's candidates are only the pooled pages
  it cites, in the order it cites them: the pages it names in `source_urls`,
  each row's page and each page input of its calculations. A search hit the
  answer never cites, or a page the response never retrieved, is not
  published; prose names no pages, so its pool stands. The public selection
  step then drops an explicitly dated source published before the period
  implied by the question, keeps at most one page per publisher, and caps the
  drawer at five. An undated live
  page remains eligible because it can plausibly describe the current period.
  The question date is the date the question is asked on by the New York
  calendar, never the server's date or UTC's; one owner dates it for the
  inline turn and for the background job request, which carries it to
  completion. When a current market pulse, screen, or sector radar has no
  explicit period, the question date is its freshness lower bound. Wherever a
  lower bound applies, a source dated more than one day past the question
  date is dropped: no civil clock is a full day ahead of New York, so a
  publisher stamping pages in UTC can date a page one day ahead and no
  further. Classifier-supplied period lower bounds are ISO-date typed; a
  malformed value is rejected instead of turning a bounded question into an
  unbounded one.
- **Retrieval produces typed rows, never prose** (grounded-finance board,
  operating rule 4). Every provider call requests a strict `json_schema`
  response: the answer prose plus `rows`, one per figure the answer states,
  each `{subject, symbol, label, value, kind, unit, as_of, source_url}` with
  `value` a plain number, `subject` the entity the figure describes, and
  `kind` one of `currency`, `percent`, `multiple`, `count`; a currency row
  names its unit by an ISO 4217 code known to the maintained currency data
  Babel ships, never a copied list, or the answer is malformed, and an answer
  carrying more rows than the packet holds (64) is malformed rather than cut.
  A row's `source_url` is the citation the model wrote: the page it names is
  the figure's source, whether or not the same response retrieved that page,
  and it is `null` for a figure read from the provider's own finance data,
  whose evidence is the tool result and whose provider host is scrubbed at
  parse time. Fetched pages are typed sources too, without a publisher date.
  A row the model wrote with no citation at all is kept, with
  `source_url: null`, after the cited rows, and the turn says so beneath the
  answer, naming the figure from the row's own typed subject and label
  ("I couldn't tie Apple analyst target price to a source."). **A retrieved
  answer publishes.** No retrieved answer is withheld for a row or a missing
  row: the strict schema is what keeps a figure from memory unrepresentable,
  and composition does not second-guess it. A response that retrieved nothing
  has no source for anything it says, so it is withheld as
  `research_not_grounded`, or `survey_not_grounded` for a survey. `rows`
  is additive on the sidecar and may be empty; a degraded turn always
  carries an empty list, enforced by the sidecar builder. A JSON-shaped
  answer that is not the schema (an invalid row, an answer the output budget
  truncated) is a broken contract, never prose: it fails closed as
  `research_unavailable_malformed_response`, is never cached, and a
  completed background run carrying one fails its job. Genuine prose under a
  typed request is delivered and recorded as prose.
- **A withheld survey keeps its retrieval record on its own turn.** It is not
  shared with later requests. The withholding is the survey's own, unchanged from before
  the typed contract, and the same no-retrieval rule for every other answer:
  `survey_synthesis_incomplete` when the survey retrieved but its prose names
  no asset the resolver verifies, `survey_not_grounded` when a survey never
  retrieved, `research_not_grounded` when any other answer never
  retrieved, and `scenario_inputs_uncited` when a computed scenario
  (decision 10, `research_query.scenario_question`) retrieved but no input
  row cites a public page, on the inline and the background path alike; the
  scenario and ordinary answers both bypass shared storage because their
  requests contain unrestricted text. Whatever withholds the
  prose, the turn's `sources` are the pages the response actually retrieved,
  selected exactly as for a published answer (period-plausible, one page per
  publisher, retrieval order, at most five): no ranking, no content check,
  and nothing the packet did not return. `survey_synthesis_incomplete`
  carries them because it retrieved. `survey_not_grounded` and
  `research_not_grounded` never retrieved,
  the other `research_unavailable_*` codes have no packet,
  `research_capacity_exhausted` and `asset_class_not_covered` ran no provider
  call, and `research_unavailable_missing_public_sources` composes from its
  real packet but means no retrieved page survived selection; all of those
  carry an empty list by construction.
  Clients render a degraded turn's sources as where Argus looked, never as
  the sources of an answer: the same drawer, framed by the typed
  `degraded.code`, so a page that yielded no figure is never presented as
  having informed one.
- **Shared-cache eligibility precedes identity (#689).** Grounded inline and
  thorough answers contain unrestricted request text and may echo private
  amounts, criteria, or context. They are never read from or written to shared
  storage, even when requests match or cite public pages. Hashing those inputs
  would not make them public. Already-queued jobs carrying an older `cache_key`
  cannot write shared entries when they complete.
  Discovery retains reuse only for category-free, anchor-based searches whose
  symbols already have successful `provider_catalog` resolution provenance in
  runtime state, matching the search asset class. Missing or client-only
  provenance bypasses storage without additional resolver calls. Only the
  public search packet is shared; extraction and answer voicing remain per turn.
  This eligibility applies to the direct Perplexity Search API. Model-backed
  search adapters remain uncached because their model/configuration needs a
  separate complete identity contract.
  One adapter derives both lookup and write from the exact provider search
  query, provider ID, result limit, and `public-discovery-packet/v2` contract.
  The query builder owns normalization; the key does not lowercase prose, sort
  anchors, or erase punctuation. Legacy keys are incompatible. Cache expiry
  and bounded process-local eviction remain unchanged; no hosted purge occurs.
  Usage retains its existing accounting vocabulary: uncached provider work is
  `cache_status: "miss"`, cached public discovery is `"hit"`, and an unpaid
  path may report `"bypass"`. Storage ineligibility does not erase provider cost.
- **Retrieval parameters are configuration per question shape.** Each call
  sends a model fallback chain (`models`, the primary and the other priced
  model, served in order; the invoice names the model that served), the
  reader's language (`language_preference`, ISO 639-1 from the profile
  language), the shape's web search context size, a recency filter derived
  from the question's section 7 data class (current classes a week, analyst
  estimates a month, quarterly and closed classes none, so a closed window is
  never filtered to the past week), and the asking user's declared country
  as the reader's location on the web search tool (the profile's `country`,
  ISO 3166-1 alpha-2). A user without a country sends no location, and no
  deployment-wide country stands in for one. The research prompt names the
  same country and the resolved currency, and asks for an answer for that
  country unless the question names another, never asking where the reader
  lives; a user without a country gets no such line. A thorough job's typed
  request carries the country and currency, so the job sends the location and
  line of the user who asked, and so does a refresh of a computed answer.
  Each grounded request runs independently, preserving its country and
  currency without sharing its answer. No domain filter is sent.
- Current external facts ("why is NVDA moving this week") are claim-shaped:
  they ground through the balanced shape with publisher sources required and
  a one-week recency filter, and persist the ordinary `research` sidecar with
  typed, dated `sources`. Publisher URLs are never written into the prose
  (#545). Flag off, the pre-rail search-and-voice path is unchanged.
- Assistant prose never contains provider tool names. The guard derives from
  the `tools` tuples in `research.config`, so a newly configured tool is
  covered the day it is added, and it reaches the vocabulary families around
  those names (`finance_quotes` as well as `finance_search`). Degradation is
  told from the typed `degraded.code`, never from the model narrating which
  mechanism failed.
- A Try-next row never names a window longer than the coverage Argus resolved
  for its assets. A full window says so, a shorter one names its real start
  ("since March 2026"), and unknown coverage drops the window wording
  entirely. The row's `send_text` carries the same window it displays.
- `follow_up` is the typed producer seam for the personalization-memory
  program (spec section 11): research subjects, the comparison set when two
  or more subjects were compared, peer suggestions, and the open thread, in
  a consumable shape. It is not a memory record and carries none of the four
  memory categories. The rail only emits; nothing reads or writes memory
  here, and consumption ships in the memory lane. `follow_up.questions` holds the
  two to four questions the answer suggested the reader may ask next (empty on a
  degraded turn); the one next-steps owner builds the answer's `next_steps` from
  them and the answer's runnable rows. The app renders that list, never
  `follow_up` itself.
- `etf_constituents` questions ("what's inside SPY?", top holdings, weights)
  ground through the balanced shape; the provider's `etf_holdings` table is
  parsed deterministically, weight order preserved, and each named holding
  passes provider-backed resolution before becoming a peer or a runnable
  row. This is the exposure-vehicle grounding path: collision-prone tickers
  are verified through the holdings table instead of being dropped.
- `anchor_symbols` names the research subjects. The persisted sidecar is the
  **only** cross-turn home for researched peers: inline turns, the dev
  synchronous fallback, and the background job finalizer all persist it, and
  a later confirmation card offers remaining peers by scanning the transcript
  newest-first for the first sidecar whose anchors or peers overlap the
  basket. No runtime state key carries peers.
- Crypto and currency pairs never route to `finance_search` (probe-verified
  misresolution and empty-quote behavior); they answer from Argus's own data
  with `degraded.code = "asset_class_not_covered"` and still offer a runnable
  next step.
- Runnable next steps ride the existing typed `next_experiments` surface.
  Provider identity is absent from prose and sidecars; route receipts and the
  cost ledger own provenance.
  Research resolution preserves `asset_class_hint` through the shared class-aware
  resolver. An unhinted ticker found in multiple asset classes earns no test row
  and uses the existing honest no-next line. A comparison contains only the
  anchor subject's asset class, including its verified peers; an unresolved
  named subject is never replaced by a peer. Background research requests retain
  the requested symbols and class hint for the same publication behavior.
- Thorough-shape questions run in provider background mode through the
  existing job lifecycle: the turn ends with a `backtest_job` sidecar whose
  `operation_scope` is `"chat.research"`, and the finalized answer arrives as
  a new assistant message referenced by the succeeded job's
  `execution_metadata.research_result_message_id`, and records `metadata.request_message_id`, the user message that started the job, so a computed answer's dossier and refresh read that question. A succeeded research job
  has a null `result_run_id` by design; the polling `GET /backtest-jobs/{job_id}`
  response carries that message as `result_message`, the way a backtest's
  carries `run`, and clients render it in place after the job card instead of
  refetching the transcript. A failed run names its persisted failure note
  the same way, so the explanation paints in place too. A request message is
  the research job's idempotency key: re-adopting it (a response-option
  retry) returns the existing job whatever its status, with no second
  provider run. `operation_scope` rides every serialized job surface,
  including the polling payload; absent means an ordinary backtest.
- Thorough answers remain owner-scoped job results. A later identical question
  creates its own request through the existing admission and job lifecycle;
  shared-cache eligibility never replaces the job's existing idempotency rule.
- Runnable rows name assets in one vocabulary: a short display name derived
  from the resolver's own name (listing boilerplate like "Common Stock" or
  "Inc." stripped, share classes kept) plus the resolver-verified ticker.
  Rows carry an additive `label_parts` array of `{type: "text" | "ticker",
  value}` segments so clients can render the ticker as a badge; `label`
  remains the same sentence in plain text (`Test Netflix (NFLX) over the
  last 3 years`) and stays authoritative for aria labels, analytics, and any
  client that ignores parts. Row copy names the window it actually asks for;
  `send_text` is a prompt, not display copy, and is unchanged.
- Researched peers still outside the active basket ride the ordinary
  `next_experiments` surface of the card-bearing message as
  `research_add_peer` / `research_add_peer_set` rows, bounded by free asset
  slots; each row's `why.params.peers` carries the stored resolver-verified
  `{symbol, name, asset_class}` identities. `why.params.symbols` remains a
  legacy projection. The tap forwards symbol and class; the server selects
  the stored identity, including its name, without resolving the ticker
  again. The card itself never grows a peer section.
- The superseding card carries typed `assets_adjustment` data
  (`{code: "assets_added" | "assets_restored", added, previous_symbols,
  symbols, period_change?}`). Clients render it as motion on the freshly
  added chip and, when `period_change` is present, an inline note next to
  the period field. **Deliberate user actions are never narrated back**;
  only unpredictable consequences (a clamped shared-history window) are
  disclosed, inline where they land.

## `POST /conversations/{conversation_id}/confirmations/{confirmation_id}/peer-assets`

**Retired (#1996).** The operation descriptions in this section are historical;
see the [retirement ledger](#retired-operations-1996).

Grows or restores the active confirmation's basket **without spending a
turn**: no allowance, no interpretation, no LLM call. Available only
while `ARGUS_RESEARCH_RAIL_ENABLED` and `ARGUS_IN_PLACE_CARD_EDITS_ENABLED`
are both on (404 otherwise; the in-place surface ships default off until
the run-consumption guard lane closes).

**Request:** exactly one mode.
- Add: `{"peers": [{"symbol": "BTC", "asset_class": "crypto"}]}` (1-4
  identities; each must match a stored `research_add_peer` offer in the
  active confirmation's class). The client cannot replace the stored name
  or change the offered asset class.
- Legacy add: `{"symbols": ["DIS"]}` remains accepted against stored offers.
  For older rows containing only symbols, the owning confirmation supplies
  the asset class. No add, remaining-offer, or undo path resolves a ticker
  again.
- Undo: `{"restore_previous": true}` re-materializes the exact previous
  asset set from the active card's own `assets_adjustment` data.

**Response:** `{"message": Message}` where the message is the **same**
assistant confirmation message, updated in place: same `id`, same
`confirmation_id`, typed `assets_adjustment`, recomputed provider coverage,
and the remaining peer rows replacing `next_experiments` (removed once the
offer set is consumed). No turn was spent, so nothing new appears in the
transcript; see the record-creation rule under the direct-edit endpoint.

**Errors:** `409 artifact_action_invalid_state` uniformly for a stale or
non-active confirmation, non-offered identities, and restore with nothing to
restore; `409 confirmation_changed` when a concurrent writer changed the
card between this request's read and its write (nothing was applied; a
retry re-reads the current card); `422 asset_maximum_reached |
asset_class_mismatch | no_common_data_window | insufficient_common_data`
for baskets that cannot run as one test; `503 market_data_unavailable` when
the coverage preflight cannot reach provider data. Failures persist
nothing.

## `POST /conversations/{conversation_id}/confirmations/{confirmation_id}/direct-edit`

**Retired (#1996).** The operation descriptions in this section are historical;
see the [retirement ledger](#retired-operations-1996).

Edits the active confirmation's capital, dates, or costs **without spending a
turn**: no allowance, no interpretation, no LLM call, no backtest
row. Available only while `ARGUS_IN_PLACE_CARD_EDITS_ENABLED` is on (404
otherwise); the surface ships default off until the run-consumption guard
lane closes, and while dark, cards advertise no `direct_edits` so the
frontend renders no edit affordances. The typed values become the same edit operations the conversational
planner emits, applied by the same application code, and the real confirm
stage assembles the result, so a direct edit and the equivalent
conversational edit produce one canonical artifact. Direct edits obey the
same validation, coverage, and disclosure gates as a conversational edit;
nothing becomes runnable that would not have been runnable through chat.

**In place means in place.** This endpoint updates the card it edits: the
same `confirmation_id`, the same assistant message rewritten where it
stands, nothing new in the transcript. This is the record-creation rule of
the edit contract stated explicitly, and its dividing line is whether a turn
was spent, not which affordance was used: a turn-based edit supersedes with
a new card message because the conversation records the change; a non-turn
change (this endpoint, and peer add/undo above) spent nothing, so nothing
new appears; only run finalization mints an `IdeaVersion`. Every non-turn
producer writes through one backend path (`apply_pending_card_update`), so a
future producer cannot append by omission. That path is serialized and
guarded: the write locks the owned conversation row and applies only while
what the request read still holds, in two parts. The row guard compares the
card's metadata; the activity guard compares the conversation's latest
message id, so an interleaved append invalidates the request's
active-confirmation check. Either mismatch is `409 confirmation_changed`,
so concurrent writers conflict instead of silently rolling each other
back, and a retry re-reads and re-checks. When the card is the
conversation's latest message the denormalized `last_message_preview`
follows the rewrite, without touching `updated_at` or reordering recents.

**Pressing Run is a commitment.** The consumption lifecycle below is part
of the flagged in-place surface: while `ARGUS_IN_PLACE_CARD_EDITS_ENABLED`
is off nothing stamps, no non-turn writer exists, and the legacy
newer-message clause owns liveness exactly as before the contract. While
on: at run admission the card's own row is
stamped `confirmation_state: "consumed"` through the same guarded writer,
before dispatch and idempotently on replays, and that row is the single
source of liveness truth: every reader (action admission, the non-turn
routes, recovery fallback, the runtime's live-confirmation check) derives
from one oracle over it. A consumed card refuses every non-turn mutation
as `409 artifact_action_invalid_state`, with no race required, so a
background run can never complete under a card claiming different values.
A run that dies without a result (canceled, expired, failed before
finishing) restores the card to `"active"` through the same writer: the
user who cancels a queued run edits and runs again, losing nothing. A
cancelled or superseded card is never restored. When the card changed
between the click and admission (its launch payload hash no longer matches
the admitted run), the run refuses with failure code
`confirmation_changed` instead of executing values the card no longer
shows.

**A state the card was restored from can never become a result.** This
half of the lifecycle is unflagged correctness, independent of the
in-place surface: every write that attaches `result_run_id` to a backtest
job, in every finalizer configuration, passes the one lifecycle statement
(`argus.domain.backtest_job_lifecycle`), so a dead or unknown job refuses
the link and the proof machinery cannot revive one. Publication derives
from what the link write actually did. When the link is refused, the turn
publishes no result: it settles as a completed turn carrying the standard
`recovery` object with code `run_result_withheld` (not retryable), plus a
`result_link_refused` metadata record
(`{"job_id", "job_status", "unpublished_run_id"}`) naming the standing
job state and the run id that was withheld. The just-computed finalized
tuple is removed rather than left readable, because each part surfaces
without a link check: the run row through History and latest-result
reads, the evidence artifact and idea through the Omnisearch leaves.
One transactional database function
(`public.delete_withheld_backtest_result`, service-role only) owns the
removal for every gateway, so product reads can never observe a partial
tuple: the minted idea version and its evidence go first (decisions
cascade), an idea left versionless goes with them while one with earlier
published versions is repointed to its latest remaining version, and the
run row goes last. The API process evicts the same tuple from its
in-memory finalization cache, because fallback readers scan that cache
after an authoritative empty read. The refusal record on the job's execution metadata
and the turn's message is the audit trail. The withheld terminal is only
composed after the removal succeeds: if the removal itself fails, the
turn fails as an ordinary runtime error instead, so the transcript never
claims there is no result to show while one remains readable. A failed
removal also writes a durable `result_cleanup_pending` marker onto the
job's execution metadata naming the leaked run; on the worker path the
task run fails and its retry finishes the removal at entry before
anything else, and the marker stays queryable for operators either way. The final
frame of a withheld turn carries no `run`, `result_card`, or result
continuity ids, so clients render the localized recovery text instead of
a result, and the simulation allowance stays settled at admission per the
usage rules above.

**Request:** at least one field.
- `capital`: positive number. Starting capital, or the recurring
  contribution when the pending strategy is a recurring-buy plan, matching
  the money-role semantics of the conversational path. Rejected with `409`
  when the confirmation sizes by `position_size`.
- `date_window`: `{"start": "YYYY-MM-DD", "end": "YYYY-MM-DD"}`, ordered
  ISO dates. Explicit calendar endpoints only; relative or semantic windows
  stay on the conversational path where the interpreter owns them.
- `fee_rate`, `slippage`: decimal rates at or above zero (`0.002` is
  0.2 percent); zero explicitly clears a cost. The shared edit resolver is
  the one cost gate, so a rate above the engine cap (five percent for either
  cost) is refused as `422 unsupported_cost_value` and the card is
  untouched.

**Response:** `{"message": Message}` where the message is the **same**
assistant confirmation message, updated in place: same `id`, same
`confirmation_id`, edited payload and card (recomputed provider coverage,
`period_adjustment` when the requested window clamps). All other metadata
the message carried, peer rows included, is preserved. The card stays the
latest active confirmation, and its `run_backtest` action runs the edited
values.

**Errors:** `409 artifact_action_invalid_state` for a stale or non-active
confirmation and for capital on a position-sized confirmation;
`409 confirmation_changed` when a concurrent writer changed the card
between this request's read and its write (nothing was applied; a retry
re-reads the current card and composes cleanly);
`503 market_data_unavailable`; every other refusal is a typed `422` carrying
the exact code, including `invalid_starting_capital`, `future_end_date`,
`invalid_chronological_date_range`, `invalid_date_window`,
`provider_history_start_unavailable`, `no_common_data_window`,
`insufficient_common_data`, `unsupported_cost_value`,
`invalid_recurring_contribution`,
`dca_requires_starting_capital_or_contribution`,
`dca_contribution_zero_is_buy_and_hold`, `contribution_period_exceeds_window`,
`capital_role_conflict`, and `capital_role_not_applicable`. Failures persist
nothing.

### Confirmation card editing surface

- The active card advertises `capabilities.direct_edits` (`"capital"` when
  the launch sizes by capital, `"dates"` always, and `"costs"` when the
  engine can model execution costs). The frontend renders the edit
  affordances only from this backend truth; all three share one in-place
  behaviour.
- The card also advertises `capabilities.edit_constraints`, the engine's own
  accepted-value envelope: `capital.min`/`capital.max` (the run-time
  starting-capital band), `fees.max` and `slippage.max` (decimal rate caps),
  and `date_window.max_end` (today by the New York calendar) plus a
  per-asset-class `date_window.min_start` provider history floor. The client renders and pre-checks against these
  values and never restates them; the confirm preflight enforces the same
  imported constants, so a card whose `validation.status` is `ready_to_run`
  can never violate run-time validation.
- A recurring card advertises its two money roles instead of the shared
  bankroll band: `starting_capital.min`/`.max` (floor `0`, because `$0` is the
  seed's default) and `contribution.max` plus `contribution.periods`, the
  periods that fit this card's own window at least once. Neither `capital.min`
  nor `contribution.min` appears on a recurring card: the bankroll floor is not
  the plan's rule, and the contribution's rule is "some money" rather than a
  number a client could restate.
- The direct-edit request names the roles it is editing. `capital` is the
  one-time starting capital of a non-recurring plan; `starting_capital`,
  `recurring_contribution`, and `contribution_period` belong to a recurring
  plan. Sending `capital` alongside either plan role is `422
  capital_role_conflict`; sending a role to a card that does not have it is
  `422 capital_role_not_applicable`. Nothing is guessed at, so no value can
  arrive in the wrong role.
- `display_facts.capital` carries the typed number seeding the capital
  editor. A recurring card seeds its editor from `display_facts.starting_capital`,
  `display_facts.recurring_contribution`, and `display_facts.contribution_period`
  instead. Card rows remain display strings and are never parsed back.
- The card carries exactly three actions: `run_backtest` (when ready),
  `adjust_assumptions` (labelled "Change assumptions"), and
  `cancel_confirmation`. The `change_dates` and `change_asset` action types
  remain valid inputs for durable transcripts and still patch the pending
  strategy as before, but no new card emits them.
- A compound edit turn applies every requested change or surfaces each
  unapplied one with a reason; there is no third outcome. When part of an
  edit could not be applied, the superseding card carries typed
  `edit_disclosure` (`{"unapplied": [{"op", "target", "reason"}], "note"?}`)
  and clients render it as a lead-in above the card. The disclosure
  describes one transition and never persists onto later cards.
- Shared artifact edit accounting owns this guarantee for normal and recovery
  card paths. A requested target that does not materialize carries
  `reason: "not_materialized"`. When nothing changes and there is no specific
  refusal, the receipt is `{"op": "edit", "target": "requested_change",
  "reason": "no_change_applied"}`. Clients localize that receipt and prioritize
  it over planner prose; they never guess which unextracted change was intended.

---

# 15. Backtests

## `POST /backtests/run`

**Required Header:**
- `Idempotency-Key`: 1-128 visible ASCII characters (required to prevent
  duplicate engine runs)
- Missing or blank keys return `400 idempotency_key_required`.

Run from an owned historical strategy reference or inline config.

Private-alpha chat execution should prefer the durable `backtest_jobs` flow
instead of executing heavy backtests synchronously inside the API process. This
direct endpoint remains a compatibility/manual execution path with the existing
successful response shape. Before direct synchronous compute begins, it must
use the same atomic durable admission, idempotency collision check, per-user and
global capacity limits, and unique-simulation charge as chat-launched work. Its
durable job owns running/terminal state and the stable finalized Run identity.
After every queued and running ceiling passes, a conforming direct job starts in
`running` within that admission transaction and never enters `queued`.

**Request: Saved Strategy**
```json
{
  "strategy_id": "uuid",
  "conversation_id": "uuid",
  "symbols": ["TSLA"],
  "timeframe": "1D",
  "start_date": "2025-04-23",
  "end_date": "2026-04-23",
  "starting_capital": 1000
}
```

**Request: Inline**
```json
{
  "conversation_id": "uuid",
  "template": "rsi_mean_reversion",
  "asset_class": "equity",
  "symbols": ["TSLA"],
  "timeframe": "1D",
  "start_date": "2025-04-23",
  "end_date": "2026-04-23",
  "side": "long",
  "starting_capital": 1000,
  "allocation_method": "equal_weight",
  "parameters": {},
  "benchmark_symbol": "SPY"
}
```

**Validation Rules:**
- `symbols` required (1-5 symbols)
- all symbols must share same `asset_class`
- mixed asset requests rejected with **422**
- unsupported templates/timeframes rejected with **422**
- `starting_capital` outside range [10, 100000000] rejected with **422**
- A non-consuming quota exhaustion check runs before provider-backed coverage
  preflight. Coverage rejection consumes no backtest allowance; the definitive
  admission check and increment run only after coverage succeeds.
- `config_snapshot.requested_date_range` records the submitted period, while
  `config_snapshot.effective_date_range` records the common period actually
  simulated. The response card and chart use the effective period.

**Example 422: Mixed Asset Error**
```json
{
  "type": "https://api.argus.app/problems/mixed-asset-not-supported",
  "title": "Mixed Asset Simulation Not Supported",
  "status": 422,
  "detail": "Alpha supports grouped symbols within the same asset class only.",
  "code": "mixed_asset_not_supported",
  "request_id": "uuid",
  "context": {
    "conflicting_symbols": [
      {"symbol": "AAPL", "asset_class": "equity"},
      {"symbol": "BTC", "asset_class": "crypto"}
    ]
  }
}
```

**Response:**
```json
{
  "run": {
    "id": "uuid",
    "conversation_id": "uuid",
    "strategy_id": "uuid",
    "status": "completed",
    "asset_class": "equity",
    "symbols": ["NVDA", "BYD"],
    "allocation_method": "equal_weight",
    "benchmark_symbol": "SPY",
    "metrics": {
      "aggregate": {},
      "by_symbol": {}
    },
    "conversation_result_card": {}
  }
}
```

Exact replay behavior:
- succeeded job: return the same `200 {"run": ...}` response;
- running job: return `409 idempotency_in_progress` with
  `Retry-After: 1` and `context.backtest_job_id`;
- failed/canceled/expired job: return the same terminal Problem Details;
- same key with a different identity: return `409 idempotency_conflict`.

## `GET /backtest-jobs/by-action/{confirmation_id}`

Return the current owner-scoped durable job for one chat Run action identity.
The lookup is restricted to `operation_scope = chat.run_backtest`; it never
searches another user's jobs or direct/manual keys.

**Response:** the same `BacktestJobResponse` shape used by job-id lookup.

**Error rules:**
- `404 Not Found`: the owner-scoped reservation does not exist for that action
  identity at read time. This is not proof of business failure; one exact replay
  remains safe.
- `409 idempotency_conflict`: the owner-scoped reservation exists but its
  stored identity does not match the immutable confirmation artifact. No job
  details are returned and automatic replay must stop.
- `500 internal_error`: durable persistence is unavailable or the existing job
  lacks its required valid confirmation artifact. This is not replay-safe; the
  client retries only the lookup.

## `GET /backtest-jobs/{id}`

Return one user-owned durable backtest job, whether workflow-backed or a direct
compatibility job, and, once available, the canonical immutable run linked by
`result_run_id`.

This endpoint is the current private-alpha polling transport for durable job
state and will remain the recovery fallback if Supabase Realtime is later added.
Supabase `backtest_jobs` remains the source of truth, and API SSE must still end
with the current chat turn instead of staying open for workflow-duration
execution.

For completed workflow-backed jobs, legacy `result_readout` remains private
in storage and is always null in the public response. New jobs expose
`result_readout_content`, the closed, language-tagged envelope derived from the
canonical run card, through the same presentation boundary used for in-stream
and reloaded results. Readers show its complete text only when its language
matches the workspace; missing, null, invalid, or mismatched envelopes use the
current template. `result_readout_source`, `result_readout_fallback_used`, and
`result_readout_failure_mode` record whether composition succeeded or selected
the template fallback. A reader-language mismatch does not change these saved
creation-time diagnostics or trigger another model call.

For a terminal `chat.research` job, `run` is null and `result_message` is the
message the job produced: the persisted answer on success, the persisted
failure note on failure (the ordinary `Message` shape, projected with the same
redactions as `GET /conversations/{id}/messages`); it is null for every other
job and status, and null, never an error, when the message cannot be read at
that moment. The frontend projects it after the job card through the same
hydration a reloaded transcript uses, so the open view paints it without a
refetch, and keeps polling a succeeded research job until the message arrives.

Completed jobs may also carry `next_experiments`, the same versioned Try next
sidecar attached to in-stream results (`version: "argus_next_experiments/v1"`,
`rows` capped at three). Each row is
`{kind, label, label_key, why?, detail?, send_text?}`: `label_key` selects the
localized row label, `why` is a typed reason (`code` + `params`, e.g.
`beat_benchmark` with `points`), and prebaked rows add `detail` (a short
suffix such as the pre-resolved peer symbol) plus `send_text` (the exact
localized sentence a tap submits as an ordinary user turn). Reason params are
one-decimal display figures the backend rounded: `points` is the magnitude of
the run's shown benchmark gap (the `figures` `delta_vs_benchmark_pct`) and
`drawdown` is its `max_drawdown_pct`; a
gap inside the in-line cut carries no benchmark reason. The client prints them
verbatim in the workspace locale, so the reason never quotes a different
number than the card above it. The frontend
renders rows only from this sidecar and never invents rows; `null` or an
unknown `version` means no Try next section.

A result follow-up (`semantic_turn_act: "result_followup"`) is answered by the
model on a plain assistant message: `assistant_response` is the answer in the
workspace language, and no `response_intent` heading is attached. Under the
answer, `next_steps` carries one ordered list of three to five steps
(`version: "argus_next_steps/v1"`) in the order the answer recommends them. Each
item is either `{type: "test", kind}`, a runnable test Argus attaches from the
latest result's Try next offer, or `{type: "question", text}`, a question the
reader could ask next. The same message's `next_experiments` carries exactly the
listed tests' rows, in list order and without `why` (the answer gives the
reasons), and names its run as `source_run_id`. A tapped test submits what its
row submits under a card, including the `refine_strategy` action with that
`run_id` for `change_date_range` and `compare_buy_and_hold`; a tapped question
sends its text as an ordinary user turn. The frontend renders one Try next
section from `next_steps`, resolving each test to its row and dropping items it
cannot resolve. A message without `next_steps` shows its `next_experiments` rows
alone, which is the shape under a result card before any follow-up answer. When
the reader asked what to try next (`result_followup_focus: "next_experiment"`)
and the answer lists no steps, or no model answered and the retryable
`recovery.code = "latest_result_followup_unavailable"` is shown, the list holds
the result's tests alone (#590). `next_steps` is not specific to results: a
research answer, inline or finished by a background job, ends with the same list,
its runnable tests and calculations first and then two to four of the questions
its research suggested (`research.follow_up.questions`), at most five items.

```json
"next_steps": {
  "version": "argus_next_steps/v1",
  "items": [
    {"type": "test", "kind": "recurring_monthly_buys"},
    {"type": "question", "text": "What drove DOCN's drop between February and August 2025?"},
    {"type": "test", "kind": "change_date_range"}
  ]
}
```

When the user selects `change_date_range` or `compare_buy_and_hold`, the web
client submits a result-presented `refine_strategy` action whose payload carries
the source `run_id` and `next_experiment_kind`. The backend seeds the follow-up
from that owner-scoped canonical result draft. Buy-and-hold applies its typed
patch immediately; a date-range row opens a date-only clarification and applies
the user's bounded date answer to the anchored draft. All omitted,
still-applicable owned facts carry forward, including modeled fees, slippage,
and their provenance. Other Try next kinds keep the ordinary conversational
turn path. The action label remains localized presentation copy; it is not the
source of recommendation semantics. The date-only question follows the normal
model-voiced clarification path with `prompt_source = llm_generated` when the
clarifier succeeds. Deterministic copy is limited to the existing typed offline
path and must declare `prompt_source = degraded_fallback`.

```json
"next_experiments": {
  "version": "argus_next_experiments/v1",
  "rows": [
    {
      "kind": "same_setup_peer_asset",
      "label": "Test the same setup on a similar asset",
      "label_key": "chat.next_experiments.labels.same_setup_peer_asset",
      "why": {"code": "beat_benchmark", "params": {"points": 29.1}},
      "detail": "MSFT",
      "send_text": "Test the same buy and hold setup on MSFT from 2023-01-03 to 2023-12-29 with $1000."
    }
  ]
}
```

**Response: queued/running**
```json
{
  "job": {
    "id": "uuid",
    "conversation_id": "uuid",
    "request_message_id": "uuid",
    "confirmation_message_id": "uuid",
    "status": "running",
    "result_run_id": null,
    "failure_code": null,
    "failure_detail": null,
    "retryable": false,
    "queued_at": "timestamp",
    "started_at": "timestamp",
    "finished_at": null,
    "created_at": "timestamp",
    "updated_at": "timestamp"
  },
  "run": null,
  "result_readout": null,
  "result_readout_source": null,
  "result_readout_fallback_used": null,
  "result_readout_failure_mode": null,
  "next_experiments": null
}
```

**Response: succeeded**
```json
{
  "job": {
    "id": "uuid",
    "conversation_id": "uuid",
    "request_message_id": "uuid",
    "confirmation_message_id": "uuid",
    "status": "succeeded",
    "result_run_id": "uuid",
    "failure_code": null,
    "failure_detail": null,
    "retryable": false,
    "queued_at": "timestamp",
    "started_at": "timestamp",
    "finished_at": "timestamp",
    "created_at": "timestamp",
    "updated_at": "timestamp"
  },
  "run": {
    "id": "uuid",
    "status": "completed",
    "conversation_result_card": {}
  },
  "result_readout": null,
  "result_readout_source": "llm_explain_stage",
  "result_readout_fallback_used": false,
  "result_readout_failure_mode": null,
  "next_experiments": {
    "version": "argus_next_experiments/v1",
    "rows": [
      {
        "kind": "change_date_range",
        "label": "Test a different date range",
        "label_key": "chat.next_experiments.labels.change_date_range",
        "why": {"code": "beat_benchmark", "params": {"points": 2.3}}
      }
    ]
  }
}
```

**Response: failed/canceled/expired**
```json
{
  "job": {
    "id": "uuid",
    "conversation_id": "uuid",
    "status": "failed",
    "result_run_id": null,
    "failure_code": "market_data_unavailable",
    "failure_detail": "market_data_issue",
    "retryable": true,
    "finished_at": "timestamp"
  },
  "run": null,
  "result_readout": null,
  "result_readout_source": null,
  "result_readout_fallback_used": null,
  "result_readout_failure_mode": null,
  "next_experiments": null
}
```

**Error rules:**
- `404 Not Found`: job is missing or not owned by the authenticated user.
- `500 Server Error`: durable persistence is unavailable in a non-dev path.

## `GET /backtests/{id}`

**Response:**
```json
{
  "run": {
    "id": "uuid",
    "conversation_id": "uuid",
    "strategy_id": "uuid",
    "status": "completed",
    "asset_class": "equity",
    "symbols": ["NVDA", "BYD"],
    "allocation_method": "equal_weight",
    "benchmark_symbol": "SPY",
    "metrics": {
      "aggregate": {},
      "by_symbol": {}
    },
    "conversation_result_card": {},
    "chart": {},
    "trades": []
  }
}
```

*Note: `chart` and `trades` are detail-only and must not be returned in list endpoints (e.g. History).*

Completed chat-launched backtests auto-capture P1 evidence sidecars. The
result-card metadata may include `idea_id`, `idea_version_id`,
`evidence_artifact_id`, `evidence_lifecycle`, `artifact_type = "backtest"`,
and after explicit decision capture, `decision_note_id` and `decision_state`.
The two decision fields are derived on each transcript read from
`decision_notes`, which owns them; the stored card copy is not the source.
These are stable ids/enums and must not be localized.

## `POST /evidence-artifacts/{id}/decision`

**Retired (#1996).** The operation descriptions in this section are historical;
see the [retirement ledger](#retired-operations-1996).

Create or update the current explicit user decision attached to a user-owned
evidence artifact. P1 stores one canonical current `DecisionNote` per
`user_id + evidence_artifact_id`; repeated POSTs and retries update that
canonical decision instead of appending history. Append-only decision history is
deferred until a later product slice.

This is the P1 commitment surface; automatic evidence capture alone does not
mean the user has committed to the idea.

Server behavior:
- The endpoint is idempotent for `user_id + evidence_artifact_id`.
- Durable Supabase mode uses a service-role-only RPC so the current
  `DecisionNote`, backing `EvidenceArtifact`, parent `Idea`, and active
  `IdeaVersion` lifecycle update as one database operation.
- Clients must render the returned stable ids/enums and localize labels in the
  frontend; backend semantic layers must not emit localized UI labels for this
  lifecycle state.

**Request:**
```json
{
  "decision_state": "promising",
  "note": "Worth revisiting after the next earnings cycle."
}
```

`note` is optional and accepts at most 500 characters on every new or repeated
write. Read projections continue to return previously accepted notes up to the
existing 2,000-character transport bound so tightening authoring does not hide
or corrupt legacy user text.

`decision_state` enum:
- `watching`
- `promising`
- `rejected`
- `revisit_later`

**Response:**
```json
{
  "decision": {
    "id": "uuid",
    "idea_id": "uuid",
    "idea_version_id": "uuid",
    "evidence_artifact_id": "uuid",
    "source_conversation_id": "uuid",
    "source_message_id": null,
    "computation": null,
    "decision_state": "promising",
    "note": "Worth revisiting after the next earnings cycle.",
    "created_at": "timestamp",
    "updated_at": "timestamp"
  },
  "evidence_artifact": {
    "id": "uuid",
    "idea_id": "uuid",
    "idea_version_id": "uuid",
    "source_conversation_id": "uuid",
    "source_run_id": "uuid",
    "artifact_type": "backtest",
    "lifecycle": "decided",
    "title": "AAPL, MSFT Buy and Hold",
    "digest": "AAPL and MSFT were tested against SPY.",
    "payload": {},
    "created_at": "timestamp",
    "updated_at": "timestamp"
  }
}
```

**Error rules:**
- `404 Not Found`: evidence artifact is missing or not owned by the user. The
  response follows the standard RFC 9457 Problem Details shape with
  `code = "not_found"`.
- `422 Validation Error`: malformed body or unsupported `decision_state`. The
  response follows the standard RFC 9457 Problem Details shape with
  `code = "validation_error"` and validation details in `context.errors`.
- `500 Decision Capture Failed`: durable decision capture failed after request
  validation. The response follows the standard RFC 9457 Problem Details shape
  with `code = "decision_capture_failed"`. Clients should show a retryable
  failure state and must not invent a saved decision locally.

## Decisions on computed answers

**Retired (#1996).** The operation descriptions in this section are historical;
see the [retirement ledger](#retired-operations-1996).

A decision attaches to a computation and carries what a re-run needs. Every
`DecisionNote` has exactly one attachment:

- A backtest decision attaches to its evidence artifact: `evidence_artifact_id`,
  `idea_id`, and `idea_version_id` are set; `source_message_id` and
  `computation` are `null`. Its computation is derived on read from the run
  behind the artifact, `{"kind": "backtest", "inputs": {"source_run_id": "<run
  id>"}}`, because that immutable run owns the inputs.
- A computed-answer decision attaches to the assistant message that carried the
  answer: `source_message_id` and `computation` are set; the three lineage ids
  are `null`. The computation is stored on the decision, so the decision keeps
  its inputs after the message is gone.

A computed answer declares its computation in message metadata:
`metadata.computation = {"kind": "<registered kind>", "inputs": {...}}` for one
calculation, and `{"calculations": [{"kind", "inputs"}, ...]}` for an answer
that weighs options, one per card in order (two to four); both shapes read
alike, and a computation stored in the first shape keeps reading. Each `kind`
is a lowercase slug of at most 80 characters; each `inputs` is a JSON object of
at most 32 keys that serializes to at most 8,192 characters. The answer stays
the unit: one decision stores the whole computation, and opening it re-runs
every calculation. Only the backend writes this field. On every transcript read, the backend derives
`decision_note_id` and `decision_state` for the message from `decision_notes`,
the one owner of that fact, exactly as it does for a result card; a stored copy
on the message is never trusted, and a decision the owner no longer holds is
not shown. Clients render that state instead of inferring one. A message
without a valid declaration offers no decision.

### `POST /conversations/{conversation_id}/messages/{message_id}/decision`

Create or update the current decision on an owned computed answer. Registered
accounts only (`can_save_decision`); guests receive `403
account_conversion_required` with `context.reason = "save_decision"`. The body
is the same `DecisionNoteCreate` as the evidence-artifact route, with the same
500-character note bound. One current decision exists per owned answer
message; a repeated write updates its state and note and keeps the first stored
computation and `created_at`.

**Response:** `{"decision": DecisionNote}` with `source_message_id` and
`computation` set and the lineage ids `null`.

**Error rules:**
- `404 Not Found`: the message is missing, not owned, not in the named
  conversation, or not an assistant message. `code = "not_found"`.
- `409 Decision Attachment Unsupported`: the message declares no valid
  computation. `code = "decision_attachment_unsupported"`.
- `500 Decision Capture Failed`: `code = "decision_capture_failed"`, same
  client rule as the evidence route.

### `GET /decisions/{decision_id}`

Open an owned decision. The backend re-runs every calculation of its
computation from the stored inputs and returns the decision, the effective
computation, and one outcome per calculation in `reruns`, in order.
The re-run happens only when the decision is opened; nothing reaches out.

```json
{
  "decision": { "...": "DecisionNote" },
  "computation": { "kind": "backtest", "inputs": { "source_run_id": "uuid" } },
  "reruns": [
    {
      "kind": "backtest",
      "inputs": { "source_run_id": "uuid" },
      "status": "confirmation_required",
      "result": null,
      "retest": { "type": "retest_run", "source_run_id": "uuid", "...": "..." },
      "reason_code": null
    }
  ]
}
```

`reruns[].status`:
- `computed`: `result` carries the kind's typed result; `retest` is `null`.
- `confirmation_required`: the backtest kind. `retest` is the same typed
  `retest_run` action the run dossier offers, because a backtest earns its
  confirmation by cost and never executes on open.
- `unavailable`: nothing ran, and `reason_code` says why, as a code and never
  prose: `kernel_unavailable` (the kind is not registered),
  `invalid_inputs` (the stored inputs no longer satisfy the kind),
  `inputs_not_editable`, `run_unavailable`, or `retest_unavailable`.

`404 Not Found` when the decision is missing or not owned.

### `POST /decisions/{decision_id}/rerun`

Re-run with changed inputs. Body: `{"inputs": {...}, "calculation": 0}`,
overrides merged over the stored inputs of the calculation at that index
(default `0`) under the same bounds as a declared computation, while every
other calculation re-runs from its stored inputs. Returns
`DecisionOpenResponse`. A re-run never changes the decision or its stored
computation. Overrides that fail the kind's typed inputs, or an index with no
calculation, return `422 validation_error` with the field errors in
`context.errors`. The backtest
kind's inputs are not editable: overrides answer `unavailable` with
`inputs_not_editable` rather than minting a run.

### Search and dossiers

A computed-answer decision joins the same decision index as a backtest
decision. It matches by its note, its state, and the text of the answer it
attaches to; the conversation carries its state in `decision_states`; the
`decision_state` filter and ledger groups count it. `dossier` stays `null`
unless the conversation also has an evidence-backed run, and
`GET /conversations/{conversation_id}/run-dossiers` is unchanged: it projects
runs, so only backtest decisions appear there.

### Free calculations

A free calculation is a declared tool that is local, never confirmed, makes no
external call and has editable fields (`argus.domain.calculations`). Each is
exactly four artifacts: its `ToolDeclaration`, its compute function, its tests
and its presenter. The retired rerun route used a decision kernel that called
the declaration's one compute function.
Its computed answer declares `{"kind": <tool name>, "inputs": <the card's
arguments>}` in `metadata.computation` for each of its cards, derived from the
cards by the marker owner.
The computation may carry `symbols`, at most five upper-case asset identities
derived from typed `symbol` inputs; a computation about no asset omits the key,
so earlier computations serialize unchanged.

For a calculation kind, a rerun's `status` is `computed` and its `result` is the
declaration's tool result card (`kind: "tool_result"`, identity
`decision_rerun`), including its `outcome`: inputs with no solution are a
computed card whose outcome is `invalid` with the field and any typed repair,
never a `500` and never a guess. Overrides merge through the declaration's
recompute rules: the retained unknown stays blank, an edited input is marked as
stated by the user, and an override that changes the unknown or fails the typed
model answers `422 validation_error`. The registered kinds are `time_value`,
`growth_projection`, `bond_value`, `discounted_cash_flow`, `price_multiple`,
`income_yield`, `effective_rate`, `debt_to_income`, `expense_ratio`,
`ranked_comparison` and `valuation_scenarios`. Money inputs and outputs carry
the calculation's `currency`, an ISO 4217 code in use; zero is a known input.

### `POST /conversations/{conversation_id}/messages/{message_id}/computation/rerun`

**Retired (#1996).** The operation descriptions in this section are historical;
see the [retirement ledger](#retired-operations-1996).

Re-run an owned computed answer from Search, decided or not, without touching
it. Body: `{"inputs": {...}, "calculation": 0}`, overrides merged over that
calculation of the answer's declared computation under the same rules as a
decision re-run; an empty object re-runs the stored inputs. Returns
`{"computation": DecisionComputation, "reruns": [DecisionRerun, ...]}`, one per
calculation, and stores nothing: the answer, its card and its marker are
never rewritten. In-chat edits of the latest answer keep the tool-results
recompute route, which does rewrite the card. `404 not_found` when the message
is missing, not owned, not in the conversation or not an assistant message;
`409 decision_attachment_unsupported` when the message declares no computation;
`422 validation_error` when overrides fail the kind. No model, retrieval or
provider call.

### Calculation turns

The answer step owns the math. Where Argus already answers, the answering model
returns its prose and a short list of typed calculation requests, one per option
the reader weighs (at most four, bounded at parse time), and Argus computes each:
the research provider under the strict answer schema
`argus_typed_answer_calculations` for a question that needs published figures,
and the no-search voicing answer (`CalculatedVoicedAnswer`) when the user's own
figures are enough. A response recorded under the one-calculation schema reads
as a list of one. Each request is `{name, kind, solve_for, inputs: [{name,
value, source, source_url, as_of, currency}]}`: `name` is the calculation's
short name, `kind` is a registered calculation, `solve_for` names the one
blank for a kind with an unknown rule, and each input's `source` is `page` (read
from a page retrieved for this answer, with its URL and date), `market_data` (a
current price Argus fills from its own market data), `user` (the user's words)
or `assumption` (a figure the answer states plainly as an assumption). The
interpreter maps no calculation and its response schema carries none; no
phrase, pattern or language check runs before either answering model. When a
choice turns on a future figure nobody can cite, such as an exchange rate or a
price, the research instructions ask for no projection: the answer shows what the
recent past did, with cited and dated figures in a calculation Argus computes,
labeled as history rather than a forecast. A scenario answer's instructions do
not carry this rule, so a forward-valuation question keeps its computed
scenarios (decision 10).

Routing uses the primary read's existing research query. A question whose
figure a page must supply (a product's price, a lender's or bank's rate or
fees, local inflation or exchange rates, an asset's price or earnings) is a
research turn, including a scenario with no subject when its kind names a
published figure. A computed answer on the user's own numbers (the scenario bit,
no subject, kind `none`, no other owner) is the no-search answer. A concept
question takes the grounded balanced research path
(`research_answers_concept_question`), and an out-of-scope verdict that typed no
question, no refusal payload, no pending need and nothing to run is researched as
a current external question (`research_answers_unsupported_verdict`), so a money
question is never refused as out of scope. An educational question the primary
read left with no research query, and with no capability focus, pending need or
anything to run, is researched as a concept question
(`research_answers_unkinded_question`), where the reader's country and the
no-advice boundary apply rather than the interpreter's own prose. Typed fields cannot tell a money
question from any other request with nothing to run, so the research answer does:
for a request that is not a money question, or that asks Argus to place a trade,
move money or act on an account, the typed answer sets `declined`, retrieves
nothing, and its one or two plain sentences are published as they stand, with no
figures, calculation or next steps (`research_declined_not_a_money_request`). When the rail still declines a
knowledge-shaped read, its intent, act, kind and scenario bit are logged. A reply
to the answer's one question completes its pending calculation through the
no-search answer unless the primary read routed the reply to an action of its
own. A capability turn spends no extra call.

Each input is held to its source before the declaration computes, and every
guard records a reason code on the turn: a page this answer did not retrieve
feeds nothing (`answer_input_page_uncited`); `market_data` fills only a price,
from Argus's own latest close (`answer_market_price_unavailable`,
`answer_market_data_not_a_price`); a money input in another currency than the
calculation feeds nothing (`calculation_input_currency_mismatch`); an
undeclared name is dropped (`answer_input_undeclared`); an unknown kind or a
malformed request computes nothing (`answer_calculation_kind_unknown`,
`answer_calculation_malformed`); and money counts in the currency the request
names, else the profile's resolved currency, else `USD`
(`calculation_currency_defaulted`).

The prose states each calculation's figures only as references to its card's
answer, rows and inputs, `{{name}}` with one calculation or
`{{calculation.name}}` with several, filled from the computed cards; a reference
more than one card could fill is never guessed, and nothing publishes until
every calculation computes. A cited figure a page published may stand in digits
beside them, held to its row. A reference
that does not resolve replaces the prose with Argus's own lead
(`answer_figures_replaced`); a plan that does not solve keeps its card under
that lead. An assumed input the prose never names leaves the prose standing:
`metadata.answer_assumptions = [{artifact_id, name}]` names each one, the app
lists them in one plain line under the answer from each card's own label and
value in the reader's language, the recompute route derives the list again,
and `answer_figures_replaced` is still recorded when one of them drives the
result. Separately, every research or no-search answer's prose is audited:
each figure written in digits that is neither a cited row nor a value of its
calculation is recorded with `answer_figures_unsourced` and a log line with the
count only, without the figures or question text, and nothing is replaced. Dates, years, a day number beside its year,
numbers inside words and a number that names a cited product or a model are not
counted. A computed answer answers `ready_to_respond`:
`final_response_payload.tool_result_cards` holds one card per calculation, the
stored message carries `tool_result_cards`, the `metadata.computation` derived
from them and `metadata.answer_text_template = {cards: {<calculation name>:
<artifact_id>}, text, language}` (a template stored as `{artifact_id, text,
language}` reads as its one card), the prose with its references, which the
recompute route re-renders into `content` from the current cards. When the reader stated the starting amount or monthly deposit (a looked-up or assumed amount offers no row) and the inputs give a whole-year horizon,
`next_experiments` offers one `calculation_market_counterfactual` row that runs
only when tapped, and `next_steps` lists it. A loan offers no row, and neither
does a plan with both a starting amount and deposits, stated or solved. The test's asset is the card's own symbol, or the S&P 500 proxy when the card names none. The test runs in dollars: an amount
in another currency is converted at Argus's own latest close for its pair with
the dollar, and the label states the amount as asked, the rate and its date. A
currency with no such close offers no row, and
`market_counterfactual_no_dollar_rate` is logged.

A figure only the user knows answers `await_user_reply` with Argus's own one-line
lead as `assistant_prompt`, `requested_field` naming the first missing argument,
no card, and `clarification = {kind: "clarification", reason_code:
"calculation_input_missing", prompt_source: "degraded_fallback", requested_field,
requested_fields, missing_inputs: [{name, label}], semantic_needs: [], payload:
{calculations, requested_field, requested_fields, requested_by_calculation, evidence, retrieved}, options:
[]}`; a payload stored with one `calculation` reads as a list of one. Each missing input carries the declaration's `LocalizedText` label key and
the app writes the question from them (`tools.calc.missing_inputs.ask`), so the
question names exactly the figures only the user knows. `retrieved` keeps the
pages the answer read and `evidence` the figures it cited from finance data, so
the reply may still cite them (`calculation_pending_reply`). The stored calculations stand: the reply fills only the blanks each calculation asked for under `requested_by_calculation`, keyed by its reference name (a null input, or a requested field it never listed; a payload stored without that map applies `requested_fields` to every calculation), with a figure that is not an assumption, and a voiced reply that changed a figure they held is recorded as `calculation_pending_reply_kept_stored`. That question belongs to the no-search
answer; a research turn whose lookup failed and whose fallback asks keeps its
`research` sidecar, so the packet it read reaches the ledger, and a background
job in that case stores the same `clarification` and `requested_field` on its
message with `last_stage_outcome = "await_user_reply"`.

A research answer never turns into a question. When a calculation needs a
figure only the reader knows, the answer keeps its prose, with any reference to
an input it already holds filled (a sentence or table row that leans on a result the offer cannot show is left
out, `offer_prose_results_dropped`; only prose with nothing left is not
published: `calculation_inputs_not_found`), stores
`metadata.calculation_offer = {calculations, requested_field, requested_fields,
requested_by_calculation, evidence, retrieved}` with the
cited inputs and the pages it read, records `calculation_offered`, and leads its
`next_steps` with a `calculation_offer` row. Tapping the row sends the typed chat
action `calculation_offer` with the row's label as its display text: the turn asks
one plain question for every figure only the reader knows
(`calculation_offer_taken`) through the pending clarification above, and the
reply completes the calculation with the cited inputs kept. A tap whose latest
answer carries no offer answers with a short note and runs nothing. A background
answer stores the same offer on its message.

A failed lookup never becomes the answer and never names the conversation.
When research is unavailable, retrieves nothing (`research_not_grounded`),
returns a scenario without a calculation (`scenario_inputs_uncited`) or a
calculation whose inputs were not found (`calculation_inputs_not_found`), the
no-search answer replies from Argus market data for the named subjects and
stated assumptions and says what could not be looked up; the degraded code stays
on the `research` sidecar. When research is unavailable, the lookup's recovery
sits under that answer (`under_answer`, #609 above). An answer that only restates the question is never published
(`answer_restated_question`). Only when that answer cannot run does the honest
note stand in, or, when research is unavailable, the lookup's recovery alone,
and no card with blank inputs ever renders. Thorough runs compute
and attach the same card. The research contract is frozen by the recordings
under `docs/reports/evidence/545/probes` and
`docs/reports/evidence/grounded-math/probes/scenario_inputs_balanced.json`.

### Computed answers outside a turn

**Retired (#1996).** The operation descriptions in this section are historical;
see the [retirement ledger](#retired-operations-1996).

Every route is owner-scoped. Listing, comparing and continuing call no model,
retrieval or provider.

| Method | Path | Purpose |
| :----- | :--- | :------ |
| `GET`  | `/computations/answers?kind=&exclude_message_id=&surface=` | **Retired (#1996).** The owner's newest computed answers of one kind in live conversations of one surface (`personal` by default, or `business`), at most 10 |
| `POST` | `/computations/compare` | **Retired (#1996).** Two answers of one kind side by side |
| `POST` | `/conversations/{conversation_id}/messages/{message_id}/continue` | **Retired (#1996).** A new chat carrying only this result |
| `POST` | `/conversations/{conversation_id}/messages/{message_id}/computation/refresh` | **Retired (#1996).** Look the answer's cited inputs up again |

Listing returns `{items: [{conversation_id, message_id, kind, asked,
computed_at, symbols}]}`. Only an answer with one calculation is listed: an
answer that weighs options is not a result of one kind.

Compare takes `{left, right}`, each `{conversation_id, message_id}`, and
returns `{kind, left, right, differences}`. Each side is `{conversation_id,
message_id, asked, computed_at, card}`; each difference is `{section: "answer"
| "row" | "input", name, label, unit, left, right, difference}`. A difference
exists only for a fact both cards state as a number in the same section and
unit, so money in another currency has none. `difference` is right minus left,
computed once in Python and rounded as the card rounds that unit; the client
only formats it. The same answer twice, two kinds, two rankings of different items or by a
different measure or preference, or an answer with more than
one calculation answer `422 invalid_selection`; a missing or foreign answer answers `404 not_found`; a
message with no computation answers `409 decision_attachment_unsupported`.

Continue creates a conversation and one assistant message whose metadata
carries every card under a new `artifact_id` at input revision 0, the
`computation` derived from those copies, the answer's `answer_text_template` and
`answer_assumptions` pointed at those copies so a recompute there re-renders the
prose, and `continued_from: {conversation_id, message_id}`. The source
conversation is unchanged. It returns `{conversation, message_id}` and is for
registered accounts only (`can_create_additional_conversation`); a guest
answers `403 account_conversion_required`.

Refresh looks up again only the inputs whose `source.kind` is `page`, on the
balanced research configuration under the scenario contract. It is claimed
under the research allowance before any provider work and recorded in the cost
ledger. Stated inputs keep their values, and a cited input no page states today
keeps its stored value and date. An answer with several calculations asks for
each one's cited inputs under the calculation name its template gave it and
takes each looked-up calculation back by that name. It returns `{computation,
status, reruns, sources}`: `refreshed` carries one recomputed card per
calculation in `reruns[].result` (identity `decision_rerun`), and
`inputs_not_found` carries none. The stored answer, its
card and its marker are never rewritten. It answers `409 nothing_to_refresh`
when no input is cited, `429 research_capacity_exhausted` (context
`guest_exhausted`) when the allowance refuses, and `503 research_unavailable`
(context `reason`) when the provider cannot answer.

### Answer dossiers in Search (retired #2001)

The following describes retired investing hydration. Business search no longer
attaches computed-answer dossiers or adds computed answers to asset rollups.
Its existing scoped conversation results and previews remain unchanged.

A computed answer gets a dossier beside the run dossier, which is unchanged. A
`conversation` search row carries `answer_dossier`, `null` or the newest
assistant message in the conversation whose marker and card agree:

```json
{
  "message_id": "uuid",
  "conversation_id": "uuid",
  "asked": "Is Apple expensive at this P/E?",
  "computed_at": "timestamp",
  "symbols": ["AAPL"],
  "cards": [{ "kind": "tool_result", "...": "..." }],
  "decision": { "state": "watching", "note": "Wait for earnings.", "run_label": null },
  "decision_id": "uuid",
  "actions": [
    { "type": "answer_decision", "availability": "available", "message_id": "uuid",
      "decision_state": "watching", "note": "Wait for earnings." }
  ]
}
```

`asked` is the owner's own user message just before the answer, bounded to 500
characters, and the only prose in the dossier. `cards` holds the answer's tool
result cards, one per calculation in order: what Argus used, each input with
its source, and what came out.
`decision` and `decision_id` come from `decision_notes`; `actions` carries at
most one `answer_decision` whose `availability` follows the same client
capability negotiation as the run dossier's decision action and which posts to
the message decision route. Recompute from the dossier goes through the message
computation rerun route and never rewrites the stored answer. The dossier is
hydrated after the search read in both persistence modes from the message's
marker alone; the preview and opening a dossier make no model or retrieval
call. When a conversation has both, the run dossier keeps precedence in the
palette and the answer dossier still travels on the row.

The asset row counts computed results involving the asset, not only runs:
`asset_rollup.result_count` is completed runs plus computed answers whose
computation names the symbol, `run_count` may now be `0`, `decision_counts`
adds the current decisions on those answers, and a symbol known only from
computed answers still resolves by exact match or unique prefix. Its copy says
results in both languages.

---

# 16. History / Recents

## `GET /history`

Mixed recent activity feed.

**Query Params:**
- `limit`
- `cursor`
- `type=all|chat|strategy|collection|run`
- `asset_class=equity|crypto|currency_pair` (Optional filter)
- `archived=false` (Optional; archived conversations are excluded by default)
- `deleted=false` (Optional; soft-deleted items are excluded by default)
- `surface=business` (Optional; default `business`; `personal` is retired and returns 404). Business returns
  only Business chats and the runs of Business chats; strategies, collections
  and runs without a conversation are Personal.

**Response:**
```json
{
  "items": [
    {
      "type": "chat",
      "id": "uuid",
      "title": "Tesla dip thread",
      "title_source": "ai_generated",
      "subtitle": "",
      "preview": { "kind": "result", "symbols": ["TSLA"], "text": null },
      "pinned": false,
      "created_at": "timestamp",
      "conversation_id": "uuid",
      "expires_at": "timestamp or null",
      "activity": {
        "operation": {
          "status": "idle",
          "kind": null,
          "updated_at": null
        },
        "attention": {
          "status": "none",
          "cursor": null
        }
      }
    }
  ],
  "next_cursor": null
}
```

`title_source` is present on `chat` items only (`system_default | ai_generated
| user_renamed`, mirroring the conversation record). While it is
`system_default`, clients should render a localized "New chat" placeholder
instead of the stored default title.

`activity` is present on every `chat` item and omitted from `run` items and
read-compatible legacy `strategy` and `collection` items. The API projects activity
in one owner-scoped batch after selecting the page, preserving order and cursors.

---

# 17. Search

## Retired conversation search

`GET /api/v1/search` is retired under #2001 and returns 404. Conversation recall,
investing dossiers, decision groups, and run retest actions are no longer served
by this endpoint. Business record matching remains owned by
`GET /api/v1/business/search`; its request and response contract is unchanged.

---

# 17.1 Private Alpha Observability Envelope

### Internal question/outcome evidence (retired)

Historical. The Refusal log evidence writes for terminal chat replies and
rejected artifact actions were removed, and the backing `refusal_log` view and
`refusal_observations` table were dropped by
`20261030220000_drop_refusal_observations.sql`. No public endpoint, request
field, response metadata, SSE frame, or model-facing text changed.

### Product event envelope

P1 defines a stable measurement envelope for product analytics, future cost
accounting, and eval readiness. PostHog capture happens only when
`POSTHOG_PROJECT_TOKEN` and an explicit PostHog region or host are configured.
If the token is missing, capture is suppressed with
`reason = "posthog_not_configured"`. If the region/host is missing or
unsupported, capture is suppressed with
`reason = "posthog_region_not_configured"`.

Event envelope schema version: `argus_observability_event/v1`. Analytics
events (below) carry `argus_analytics_event/v1`.

Core fields:
- `schema_version`
- `event_id`
- `occurred_at`
- `environment`
- `privacy_mode`
- `event_type`
- `event_action`
- `feature_area`
- `actor_hash`
- `session_id`
- `conversation_id`
- `turn_id`
- `message_id`
- `job_id`
- `backtest_run_id`
- `route_receipt_id`
- `provider`
- `model`
- `provider_request_id`
- `upstream_id`
- `status`
- `latency_ms`
- `usage`
- `cost`
- `error_category`
- `sampling_rate`
- `retention_class`
- `attributes`
- `analytics_event` and `internal_account`, which exist only on the frozen
  `AnalyticsEnvelope` the registry builds; the generic envelope cannot carry them

### Product analytics events

One closed registry, `src/argus/observability/analytics_events.py`, owns every
event the sink receives. Each event is one Pydantic model (`extra="forbid"`,
strict) whose fields are the event's exact properties, typed only as literal
values, booleans, a bounded integer, or the hashed Business id. An amount, a
name, an email, question or answer text, or any other free text cannot be
represented. Events are sent only through
`capture_analytics_event()`: only the frozen `AnalyticsEnvelope` the registry
builds can carry an event, and the sink validates it again before sending,
including that its timestamp is the build time (aware UTC, not backdated or in
the future). Anything else, including an
envelope that only names an event, is suppressed with
`reason = "not_an_analytics_event"`, so nothing else reaches PostHog.

PostHog receives each event under its own name as the PostHog `event`. The
event names and properties are documented in `docs/DATA_MODEL.md` section
12.1.1. They are the Business events: `business_document_received`,
`business_document_read`, `business_document_needs_review`,
`business_record_approved`, `business_record_recorded`, and
`business_records_exported`. The wave 1 names (`first_answer_shown`,
`signed_in`, `card_saved`, `goal_created`, `checklist_step_completed`,
`reminders_opted_in`, `reminders_opted_out`, `session_started`,
`installed_app_opened`, `landing_viewed`, `receipt_shared`) are not registered.

Each PostHog capture carries only the event's own properties plus these
technical properties: `$process_person_profile` (always `false`),
`schema_version`, `event_id`, `environment`, and `internal_account` (a boolean
every caller must state). The sink checks each technical value is exactly what
the registry sets. `distinct_id` is `actor_hash_for_user(<user id>)`. Hashed
conversation, message, or run ids,
`status`, `latency_ms`, and nested `attributes` are never sent.

Privacy posture:
- Default mode is `metadata_only`.
- The sanitizer removes raw prompts, transcripts, context packets, route
  receipts, provider/model metadata, auth tokens, API keys, broker credentials,
  account balances, exact holdings, exact dates/capital, email, display name,
  private titles/previews, URLs, cookies, headers, IP addresses, payment
  identifiers, and similar sensitive payloads from envelope attributes.
- Raw identifiers never reach PostHog. `distinct_id` is a one-way hash.
- PostHog capture is server-side only. The browser has no PostHog key and no
  analytics endpoint of its own: `POST /analytics/guest-events` and its two
  browser events (`starter_action_selected`, `conversion_prompt_shown`) were
  removed in SPEC 0 package 0C-1.
- Frontend PostHog, autocapture, session replay, and product behavior reads
  from analytics remain out of scope.
- Person profiles are disabled per event with `$process_person_profile = false`.
- Current PostHog region is US Cloud, selected deliberately for the private
  alpha compliance posture via `POSTHOG_REGION=us` / `https://us.i.posthog.com`.

Retired events (clean break, SPEC 0 package 0C-1). None of these reaches
PostHog any more: the earlier product events (`evidence_capture`,
`decision_capture`, `recall_usage`, `continuity_mismatch`, `compare_started`,
`next_experiments_offered`, `next_experiment_selected`, `eval_readiness`, the
`receipt_*` funnel, and `account_registration_completed`), every guest funnel
event, and the research settlement event. `decision_capture`,
`receipt_created`, and `account_registration_completed` still have call sites
inside the old chat evidence path. Those calls stop at the sink. The auth and
share-link call sites no longer emit them. Research work kind and outcome stay
on the cost ledger and the research sidecar (`capability_class`), which are not analytics.

Implemented operational surface:
- The append-only first-party `cost_ledger_entries` table is the server-owned
  spend-attribution source. API chat turns, Render workflow result-readout
  calls, and eval-harness judge calls may append entries through the existing
  gateway. There is no frontend write/read API and no update, upsert, or delete
  product path.

Deferred surfaces:
- Durable eval run/case result persistence.
- Product dashboards or feature decisions based on analytics.

---

# 17.2 Memory (registered, role-gated)

User-confirmed memory for registered accounts. Assisted, not
automatic: Argus proposes, the user confirms, and only confirmed content
becomes a durable `MemoryRecord`. Memory never influences interpretation,
routing, or simulation truth; it may only inform post-interpretation surfaces
such as explanations and recall notes.

Exposure model, checked in this order on every endpoint:

1. A verified registered session is required before any memory code runs.
2. The default-off `ARGUS_ENABLE_PERSONALIZATION_MEMORY` flag, a wired
   process service, and a `private_alpha_allowlist` role of `admin` or
   `developer` are all required. Any missing piece returns
   `404 personalization_memory_unavailable`, so ordinary registered accounts
   see exactly the flag-off state. Current production rollout (flag, roles,
   semantic recall) is owned by
   [PRODUCT.md Current production availability and planned changes](PRODUCT.md#current-production-availability-and-planned-changes);
   this section owns only the request exposure checks.

`GET /memory/availability` is a presentation probe returning
`{"available": bool}` so clients can hide the surface entirely; it never
touches the memory subsystem.

Sensitivity is backend truth:
- No request accepts a sensitivity claim; any attempt is a 422.
- The backend classifies candidate content with one structured LLM call
  against the nine canonical sensitivity flags. Any flag forces restriction;
  `broker_credential` and `raw_conversation` are never storable regardless of
  claimed status or user confirmation.
- Classifier failure returns `503 memory_assessment_unavailable` and nothing
  is stored. Restricted edits return `400 memory_sensitivity_restricted`.

Endpoints (all under `/api/v1`):

- `POST /memory/enable` `{categories[], idempotency_key?}` -> consent settings.
- `GET /memory/settings` -> `{enabled, enabled_categories[]}`.
- `POST /memory/candidates` -> propose an explicit-request candidate;
  `{created, candidate?}`; suppressed proposals return `created: false`.
- `POST /memory/candidates/saved-decision` -> propose remembering a saved
  decision (the first earned opt-in moment).
- `POST /memory/candidates/{id}/confirm` `{context?}` -> mints one record and
  one consent receipt from exactly the assessed content that was proposed.
- `POST /memory/candidates/{id}/decline` -> `{declined}`.
- `GET /memory/records` -> inspectable records with provenance and consent.
- `GET /memory/records/{id}/explanation` -> why and where it was stored.
- `PATCH /memory/records/{id}` `{label?, value?}` -> re-assessed edit.
- `DELETE /memory/records/{id}` -> delete with provider reconciliation state.
- `POST /memory/retrieval` `{query, purpose, limit?}` -> bounded recall.
- `POST /memory/disable` -> off, existing records kept.
- `POST /memory/reset` -> everything deleted.
- `GET /memory/export` -> readable portable
  `argus.personalization-memory-export/v1` document as an attachment.

Stored chat metadata compatibility (no live chat endpoint):
- Completed ordinary turns may carry `memory_recalls` (record id, label,
  value, category) in the final stream payload and assistant message
  metadata. It is an annotation added after the turn finishes; it never
  feeds back into a request.
- Try next rows in `next_experiments` may carry `label_short` and
  `label_short_key` beside `label` and `label_key`. The short form is the
  same ask written for a narrow screen; the backend owns both, and the
  client never derives one from the other.

---

# 17.3 Financial accounts (first slice)

Registered users record the financial accounts that make up their picture:
create one, reopen it, edit its details, and record or correct its starting
balance with preserved history. Spec:
[`docs/specs/lanes/financial-accounts-first-slice.md`](specs/lanes/financial-accounts-first-slice.md).
The original account slice is extended by the complete financial loop below.
Transfers, refunds, imports, plans, extra spaces and household remain outside this batch.

Behind the default-off `ARGUS_FINANCIAL_ACCOUNTS_ENABLED` flag. While it is
off, or when durable mode has no `DATABASE_URL`, every route below returns
`404 financial_accounts_unavailable` before authentication, so the surface
does not exist for anyone. When enabled, each route requires a registered session
and returns `401 unauthorized` if authentication fails.

## Account shape

```json
{
  "id": "uuid",
  "type": "checking",
  "nature": "asset",
  "currency": "DOP",
  "currency_fraction_digits": 2,
  "nickname": "Cuenta nomina",
  "archived": false,
  "ownership_share_bps": 10000,
  "version": 1,
  "created_at": "2026-09-01T13:00:00Z",
  "updated_at": "2026-09-01T13:00:00Z",
  "balance": {
    "state": "known",
    "amount_minor": 1250000,
    "amount": "12500.00",
    "as_of": "2026-09-01T09:00:00-04:00",
    "basis": "opening",
    "activity_since_tracking_minor": 0
  },
  "opening": {
    "record_id": "uuid",
    "revision": 1,
    "amount_minor": 1250000,
    "amount": "12500.00",
    "as_of": "2026-09-01T09:00:00-04:00",
    "time_zone": "America/Santo_Domingo",
    "reason": null,
    "recorded_at": "2026-09-01T13:00:00Z",
    "revisions": [
      {
        "revision": 1,
        "amount_minor": 1250000,
        "amount": "12500.00",
        "as_of": "2026-09-01T09:00:00-04:00",
        "time_zone": "America/Santo_Domingo",
        "reason": null,
        "recorded_by": "uuid",
        "recorded_at": "2026-09-01T13:00:00Z"
      }
    ]
  }
}
```

- `type` is one of `cash`, `checking`, `savings`, `investment`, `credit_card`,
  `other_debt`, `property`, `vehicle`, `other_asset`. `nature` derives from it
  (`credit_card` and `other_debt` are liabilities) and is never stored.
- `currency` is an ISO 4217 code. Creates and currency edits accept only codes
  in the CLDR tender set the profile's `currency_override` already uses;
  unknown codes are `422 currency_unsupported`. Reads format the stored code's
  CLDR exponent without re-checking tender membership, so a later CLDR
  retirement cannot break GET or list (same stored-currency contract as the
  profile). Every stored amount is an integer count of minor units
  (`amount_minor`); `amount` is the same value as a dot-decimal string. The
  client formats separators for its locale and sends dot-decimal strings back.
- A balance is the signed value to the owner. The person types a liability as
  the positive amount owed; the server flips the sign once. A liability above
  zero is credit in the person's favor.
- `balance.state = "unknown"` means the account has no opening or balance check. It has
  no amount and is never presented as zero. `activity_since_tracking_minor`
  is the signed total of recorded activity in the complete financial loop.
- `nickname` is optional, trimmed, at most 60 Unicode code points; blank
  clears it. `ownership_share_bps` is 1 to 10,000 (default 10,000) and is a
  fact about the item, never a permission.
- `as_of` values render in the revision's stored IANA `time_zone` (default
  `America/Santo_Domingo`) so a later zone change never reinterprets a date.
  Projected `balance.as_of` and Home freshness use the stored zone of the
  observation or activity that supplies that latest timestamp, not the
  opening's zone.
- `version` increments on every write that touches the account or its
  records. `opening.revision` increments on every opening write.

## `POST /api/v1/financial-accounts`

`Idempotency-Key` is required with the
[contract grammar](#contract-idempotency-admission): missing or blank is
`400 idempotency_key_required`; whitespace or bad length is
`422 validation_error`. The reservation key is
`(user_id, "financial_accounts.create", Idempotency-Key)` and the identity is
the canonical hash of the validated body (type, currency, trimmed nickname,
share, and the opening's minor units, explicit `as_of`, and zone). Same key
and identity returns the original account with `200` and writes nothing; same
key with a different identity is `409 idempotency_conflict`. Keys are scoped to
the user; another user's identical key is a different reservation.

**Request:**
```json
{
  "type": "checking",
  "currency": "DOP",
  "nickname": "Cuenta nomina",
  "amount": "12500.00",
  "as_of": "2026-09-01T09:00:00-04:00",
  "time_zone": "America/Santo_Domingo",
  "ownership_share_bps": 10000
}
```

- `amount` is optional. Omitting it on a Personal money account records an
  opening of 0 at `as_of`, so the balance reads 0.00. Property, vehicle and
  other assets, and Business accounts, keep an omitted value unknown. Accounts
  saved without an opening before this rule keep their unknown balance. More fraction
  digits than the currency allows is `422 amount_precision`; anything but
  digits with one optional dot and leading minus is `422 amount_invalid`; a
  value whose minor units exceed what storage holds (signed 64-bit) is
  `422 amount_out_of_range`. Input is never rounded.
- `as_of` is optional and defaults to the creation instant. A future instant
  is `422 date_in_future`; a missing UTC offset is `422 date_invalid`. An
  unknown zone is `422 time_zone_invalid`. A nickname over 60 code points is
  `422 nickname_invalid`.

**Response:** `201` with the account shape on first write, `200` on an exact
replay.

## `GET /api/v1/financial-accounts`

**Response:** `{"accounts": [...]}` with every account the caller owns, oldest
first, archived accounts included and flagged.

## `GET /api/v1/financial-accounts/{id}`

**Response:** the account shape. An account that does not exist, belongs to
another user, or has an id that is not a UUID is
`404 financial_account_not_found`; the shape never differs. The same rule
applies to `PATCH` and `PUT …/opening`.

## `PATCH /api/v1/financial-accounts/{id}`

**Request:**
```json
{
  "expected_version": 1,
  "nickname": "Nomina",
  "type": "savings",
  "currency": "USD",
  "archived": false,
  "ownership_share_bps": 5000
}
```

- `expected_version` is required. A mismatch is `409 stale_version` and
  changes nothing. A successful edit increments `version`.
- Fields are optional and independent. `nickname: null` or blank clears it.
- Currency locks once the account has a record: `422 currency_locked`. Type
  locks once an expense, balance check, or value update exists (`422 type_locked`);
  with only an opening, a change inside the same nature is allowed and a nature
  flip is `422 nature_change_requires_empty_account`.
- `archived` is organizational. It changes no record and no balance, and the
  account stays in the owner's list and totals. Restore is `archived: false`.

**Response:** `200` with the account shape.

## `PUT /api/v1/financial-accounts/{id}/opening`

Record the starting balance on an account that has none, or correct it.

**Request:**
```json
{
  "expected_version": 1,
  "expected_revision": 1,
  "amount": "12000.00",
  "as_of": "2026-09-01T08:00:00-04:00",
  "time_zone": "America/Santo_Domingo",
  "reason": "typo in starting balance"
}
```

- `expected_version` is required and is the account `version` from the
  GET/list/edit response the caller is acting on. A mismatch is
  `409 stale_version` and writes nothing. Binding the opening write to that
  caller-visible version makes a concurrent currency or type edit between the
  client's read and this PUT unrepresentable as a successful write: the amount
  is signed and scaled only under metadata the caller already saw.
- `expected_revision` is the current opening revision, or `null` when the
  account has no opening yet. A mismatch is `409 stale_version` and writes
  nothing. Storage re-checks both the caller-supplied account version and the
  opening revision under lock.
- A first opening needs `amount`; `reason` is optional. A correction needs a
  non-empty `reason` of at most 200 code points (`422 reason_required`,
  `422 reason_invalid`) and at least one of `amount`, `as_of`, `time_zone`
  (`422 field_missing`). Unchanged fields carry forward.
- Every write appends a revision with the acting user and server instant and
  increments both `opening.revision` and `version`. Earlier revisions stay in
  `opening.revisions`; nothing is rewritten. With no activity in this slice a
  date change reorders nothing, and the revision is still stored.

**Response:** `200` with the account shape.


## Complete financial loop (authorized September 29, 2026)

This extends the same registered-owner surface with expenses, corrections, checked
balances and Home. All requests use the existing flag, identity, money parsing and
account version. This is the bounded first financial loop, not the complete MVEE.
This paragraph describes the original #745 scope. The current personal-money
extension below authorizes income, transfers, card payments and refunds; ingestion,
household and plans remain separate assignments.

### Activity and preview

`POST /financial-accounts/{id}/activity/preview` and
`POST /financial-accounts/{id}/activity` accept:

```json
{
  "expected_version": 1,
  "amount": "2000.00",
  "occurred_at": "2026-09-02T12:00:00-04:00",
  "time_zone": "America/Santo_Domingo",
  "note": "Groceries",
  "category_id": null,
  "coverage": []
}
```

The original account-scoped command records expense only; the canonical personal-money command below adds the other kinds. `amount` must be positive; its balance movement
is negative for both assets and liabilities. `note` is optional, at most 200
Unicode code points. `category_id` is optional and accepts the server catalog IDs
from `GET /financial-categories`. Its envelope is `{categories:[{id,kind:"expense"}]}`
with IDs `other`, `groceries`, `dining`, `transport`, `housing`, `health`, `shopping`,
`interest_fees`, matching the locked design. Clients localize these IDs, never invent money
meaning from labels. `occurred_at` requires an offset and cannot be in the future.
The stored IANA zone is retained independently of the server zone.

`coverage` is a list of `{observation_id, included}` answers. An opening and a
balance check are both observations. For an activity on or before an observation's
local calendar day, the preview asks whether it was already included. On the
observation's own day, an activity dated the day it was recorded carries its real
entry time: when that time is after the observation, no question is asked. A
backdated activity on that day has no real time and always asks. Answers stored under
the earlier same-day rule stand. Each affected account lists
`skipped_observations: [{observation_id, reason}]` where `reason` is
`after_observation_day`, `entered_after_observation` or `blank_opening` (an opening
recorded as 0 because the balance was left blank never covers activity, so all
activity counts on top of it), so a skipped question is
never silent; the same reasons are stored on the activity revision. The server
decides the entry day from its own clock at preview and again at confirm, and returns
it as `entered_on` in `reviewed_request`; a client value is ignored. A preview made
before midnight and confirmed after it is refused, because the reviewed request no
longer matches the previewed token, so a midnight crossing never flips "same day"
silently. Balance checks and opening corrections keep the by-day
rule: they include or ask about every activity on or before their day. An included expense remains included in every later eligible
observation. Contradictory answers are rejected. Expenses after an observation day
cannot be included in it. Amount equality never establishes inclusion.

Preview returns `{account_version, ready, observations, before, after, preview_token}`.
Each observation has `{observation_id, kind, as_of, time_zone, amount_minor, amount, included}`;
`time_zone` belongs to that stored observation, independently of the activity or other accounts.
`included` is null when an answer is needed. `before` and nullable `after` are
BalanceResponse. A ready preview supplies a token over the validated complete
input and account version. Confirmation adds `preview_token` and requires
`Idempotency-Key`; a missing answer cannot be committed. The token is recomputed
server-side under the account lock. A stale account returns `409 stale_version`
without writing anything. Preview itself is read-only and reserves nothing.

Corrections use `POST /financial-accounts/{id}/activity/{record_id}/preview` and
`PATCH /financial-accounts/{id}/activity/{record_id}` with the same complete input
plus `expected_revision` and a required `reason` of at most 200 code points. The
preview makes the proposed current balance visible before confirmation. A date or
amount change is reviewed again; previous revisions and confirmations remain.

Create/correct returns `{account, activity, replayed}`. Activity is:

```json
{
  "record_id": "uuid", "revision": 1, "kind": "expense",
  "amount_minor": 200000, "amount": "2000.00",
  "balance_movement_minor": -200000,
  "occurred_at": "2026-09-02T12:00:00-04:00",
  "time_zone": "America/Santo_Domingo", "note": "Groceries",
  "category_id": null, "reason": null,
  "recorded_at": "2026-09-02T16:01:00Z", "recorded_by": "uuid",
  "coverage": []
}
```

`GET /financial-accounts/{id}/activity?limit=20&cursor=...` returns
`{items, next_cursor}` ordered by occurred_at and record ID, descending. Limit is
1..100. Cursors bind account and account version; a write requires refreshing the
list instead of mixing pages from different snapshots. Activity detail at
`GET /financial-accounts/{id}/activity/{record_id}` returns the current item.
`GET /financial-accounts/{id}/activity/{record_id}/history` has the same bounded
page envelope for revisions, newest first. Account GET does not embed these lists.

### Checked balance

`POST /financial-accounts/{id}/balance-checks/preview` accepts:

```json
{
  "expected_version": 2, "amount": "7500.00",
  "as_of": "2026-09-03T12:00:00-04:00",
  "time_zone": "America/Santo_Domingo", "source": "manual", "note": null
}
```

It returns `{account_version, currency, currency_fraction_digits,
expected_amount_minor, observed_amount_minor, difference_minor, as_of,
time_zone, preview_token}`. The amount uses the existing account sign convention,
including positive typed debt owed. Expected/difference are null for unknown
prior position. The confirmation POST to `/balance-checks` adds `preview_token`
and `Idempotency-Key`; it atomically stores expected/observed/difference, reviewed
account version, source, author, time and covered expense revisions. Response is
`{account, check, replayed}`. A check has `{record_id, revision, kind, as_of,
time_zone, source, expected_amount_minor, observed_amount_minor, difference_minor,
unexplained_minor, note, recorded_at, recorded_by}`. `kind` is `balance_check` or
`value_update` for recorded valuation accounts. Neither is spending or income.
A zero difference is a check with zero adjustment, not fabricated activity.

`GET /financial-accounts/{id}/balance-checks?limit=20&cursor=...` returns
`{items,next_cursor}`. Original confirmation values never change. `unexplained_minor`
is current explanation after explicit late activity/corrections, and never claims
source matching from arithmetic alone. A partial included expense leaves a partial
discrepancy. The latest observed position remains authoritative for included
activity; excluded/new activity changes current balance.

For this implementation batch, new checks must be at or after the latest
observation's local day. Earlier insertion returns `422 check_before_latest_observation`
and must be presented as unsupported in this build. This is a visible technical
limitation, not an approved MVEE deferral. Same-day checks have an explicit server
confirmation order; date-only expense input never supplies that order.

### Opening with activity

Existing opening PUT remains compatible for accounts without activity. With
activity, `POST /financial-accounts/{id}/opening/preview` uses WriteOpeningRequest
plus an explicit `as_of` for a new opening and `coverage` entries `{activity_id,included}` for each existing expense on or
before the proposed opening day. It returns `{account_version,ready,activities,
before,after,preview_token}`. Confirmation PUT supplies the token and answers.
Unknown-to-known opening and corrections must not silently double-charge earlier
expenses. Changing an opening behind a check changes its current explanation,
not the immutable observed amount. An opening after an existing check is rejected
as `422 opening_after_check`. New and corrected openings participate in the same
account lock and preserve their existing append-only revision history.

### Home and shared balance read

BalanceResponse adds basis `balance_check` alongside `opening`, and the signed
`activity_since_tracking_minor` is populated even when position is unknown.
No opening/check still means unknown after recording expenses. There is no amount
for an unknown balance. A checked balance does not imply complete expense coverage.

`GET /financial-home` returns:

```json
{
  "currencies": [{
    "currency": "DOP", "currency_fraction_digits": 2,
    "assets_minor": "750000", "cash_minor": "750000",
    "other_assets_minor": "0", "debts_minor": "0", "net_worth_minor": "750000",
    "known_accounts": 1, "unknown_accounts": 0,
    "recorded_spending_minor": "200000", "as_of": "2026-09-03T12:00:00-04:00"
  }],
  "recent_activity": [], "recorded_at": "2026-09-03T16:01:00Z"
}
```

All Home aggregate `*_minor` fields are exact decimal-integer strings, so valid
account totals cannot overflow a native Int64 decoder. Per-account/activity amounts
remain Int64. `debts_minor` is a nonnegative magnitude. `cash_minor` sums positive
cash/checking/savings position; `other_assets_minor` sums other positive position.
`assets_minor` is their sum. `as_of` is the latest underlying recorded financial
date, distinct from response `recorded_at`. Unknown balances are excluded from
known subtotals and explicitly counted; zero known balances remain known.

Totals derive from the same account projection, include archived accounts and
remain separate per currency. Personal ownership shares apply to position with
integer half-even minor-unit rounding once per account. Positive position is an
asset, negative position a debt, including bank overdrafts and credit-card credit.
Spending is the recorded expense total, not complete spending or an affordability
forecast. Recent activity is bounded to five rows. Each item is the activity response plus
`account_id`, `account_nickname`, `currency`, and `currency_fraction_digits`.
Opening preview `activities` items contain `activity_id`, `amount_minor`, `amount`,
`occurred_at`, `note`, and nullable `included`. Check `note` is optional, at most
200 Unicode code points, and persists without becoming correction provenance.

### Replay, isolation and failure

Activity, check and activity-aware opening writes are atomic with their scoped
idempotency receipt. Same key and complete body replays the accepted record/revision
before stale-version validation, even after the account advances. The returned
account is the current projection, while the operation item identifies the accepted
revision. A changed body returns 409 idempotency_conflict. No partial record,
coverage or receipt survives a failed transaction. One account row lock serializes
metadata, opening, activity and check writes. Reads use one coherent snapshot.
All relation keys enforce the same owner/account. Cross-owner requests retain
the existing refusal shape. No production client holds a direct write grant.

---

# 18. Feedback

## `POST /feedback`

**Request:**
```json
{
  "type": "bug",
  "message": "Search is slow",
  "context": {
    "surface": "chat"
  }
}
```

**Types:**
- `bug`
- `feature`
- `general`

`message` is capped at 5,000 characters.

Authenticated feedback submissions are quota protected through Supabase usage
counters: 50 submissions per day and 20 submissions per hour. Exceeding either
limit returns `429` with `code: "too_many_requests"` and `Retry-After`.

Feedback context is privacy-sanitized by the backend before persistence. The
backend keeps only known scalar artifact/app keys such as `source`, `surface`,
`message_id`, `conversation_id`, `artifact_id`, `artifact_type`,
`evidence_artifact_id`, result, confirmation, backtest-job, rating, tag, timestamp,
and attachment-count
metadata. Raw browser URLs are not persisted; when a URL or legacy
`metadata.path` is provided, the backend stores only a queryless `page_path`
with UUID-like path segments redacted. Unknown nested blobs, prompts, emails,
tokens, and arbitrary browser metadata are dropped.

A one-tap rating, from message thumbs or the chat's feedback ask,
carries the identifiers of the message it rates. Written feedback from the
feedback dialog attaches conversation and artifact identifiers only after the
user opts in. Raw transcript content is never attached.

The chat's feedback ask sends `context.source: "feedback_ask"` with a one-tap
`context.rating` of `positive`, `neutral`, or `negative`, plus the identifiers
message thumbs send for the result it follows, such as `conversation_id` and
`message_id`. Its optional detail goes through the feedback dialog under the
opt-in above. The detail keeps the ask's `source` but carries no rating, so only
the tap's row holds the rating. Message thumbs send `positive` or `negative`.

Every accepted submission is emailed to
the support address (`shared/cuadrao_shared/support_contact.json`) after
the response is sent, through the Resend SMTP
credential the access welcome email already uses
(`CUADRAO_APPROVAL_EMAIL_SMTP_PASSWORD`). The email carries the type, account kind,
profile language, message, and the sanitized context above, and adds no contact
details the submission did not already carry. A missing credential or a failed
delivery is logged and never changes the response or the saved feedback.

`account_deletion_request` is the support-ticket fallback while the in-app
command (`POST /account/delete`) is off: the web sends it when that route
answers `404`. The API adds `source` (default `profile_modal`), the account
email, profile language, user id and request time to its context.
`POST /account/deletion/request` writes the same type for a Business owner the
command refuses, once per account (see that route).

---

# 19. Feature Flags

Feature flags may be returned in session/profile responses.

```json
{
  "flags": {
    "notifications": false,
    "subscriptions": false
  }
}
```

*Feature-disabled endpoints should return 403.*

For Alpha, the Settings "Upgrade" button may be shown behind a feature flag as a visual placeholder only. No billing, entitlement mutation, or upgrade API behavior is implemented.

Backend runtime flags may also control internal engine behavior. Execution realism
is active by default behind `ARGUS_ENABLE_EXECUTION_REALISM`, while modeled costs
remain opt-in per idea. An explicit `false|0|off|no` value is the kill switch: it
forces zero modeled costs and hides the cost surfaces, and nothing else. Metric
math is one path in both flag states, so a kill-switch run is byte-identical to
a flag-on run with no stated costs; the switch does not restore the
pre-baseline arithmetic that existed before #468 (see "Pre-trade baseline").
Runs without stated fees or slippage stay canonical "no fees/slippage". With the
kill switch engaged, confirmation cards omit
`capabilities.execution_costs_editable` and result cards omit `execution_costs`.

---

# 20. Non-Negotiable Rules

## Frontend
Never assume undocumented fields.

## Backend
Never silently change shapes.

## AI Agents
- Must follow supported strategy templates.
- Ask for missing required user intent when needed.
- Use backend defaults when appropriate and explain them in plain language.
- Never claim shorting is supported in Alpha. Describe fees or slippage only from
  backend-provided execution-cost capability or result evidence; otherwise retain
  the canonical no-fees/slippage assumption.
- Never use unsupported timeframes or invent unsupported metrics.

## Product
If contract changes, docs update first or immediately after.

---

# 21. Deferred From Alpha

Not in current contract:
- billing
- native mobile APIs
- advanced portfolio systems
- real brokerage execution
- websockets
- team accounts
- advanced quota systems
- cross-asset strategy runs
- custom benchmarks (Alpha uses SPY/BTC defaults, or the tested pair for currency pairs)
- DCA plan-wide budgets, contribution ceilings, and maximum invested caps (starting capital and the recurring contribution are both executable, together)

---

# 22. Contract Decision Filter

When adding endpoints ask:

> *Does this keep run facts reproducible, provider/source metadata explicit, and user-facing language separate from machine contracts?*

If no, it likely should wait.

---

> [!NOTE]
> Keep `summary` out entirely and use `metrics` everywhere. “Summary” can later become an AI-written explanation, while `metrics` stays machine-readable.

## Personal money activities (authorized September 29, 2026)

Canonical routes, all under `/api/v1` and the existing registered-owner/default-off gate:
- `POST /financial-activities/preview`, `POST /financial-activities`
- `GET /financial-activities/{id}`, `GET /financial-activities/{id}/history`
- `POST /financial-activities/{id}/preview`, `PATCH /financial-activities/{id}`
- `GET /financial-activities/options`: `{accounts:[FinancialAccountResponse],eligibility:{kind:[account_type]},destination_eligibility:{paired_kind:[account_type]},categories:[string],sources:[string]}`.
- `GET /financial-activities/purchases?currency=DOP`: `{items:[Activity]}`; each purchase adds `refunded_minor` and `refundable_minor`.

The full command is `{kind,account_id?,source_account_id?,destination_account_id?,amount,destination_amount?,principal?,interest?,fees?,reversal_of_activity_id?,occurred_at,time_zone,note?,category_id?,source_id?,purchase_activity_id?,expected_revision?,reason?,expected_versions,coverage,preview_token?}`.
Kind is `expense|income|transfer|card_payment|refund|debt_payment|payment_reversal`, immutable on correction. Loan splits and payment-return references follow the connected debt-payment contract below.
Singles use account_id; pairs use source/destination. Irrelevant non-null fields fail.
Amount is a positive decimal string; occurred_at requires an offset and cannot be
future. Zone defaults to America/Santo_Domingo. Note/reason max 200 characters.
Correction requires current expected_revision and nonempty reason. Expense/refund
category is optional; income source is `salary|remittance|interest|other` or null.
Linked refund category normalizes from purchase; an explicitly different value fails.
Explicit `purchase_activity_id:null` unlinks; omission on a refund correction preserves
the existing link and preview emits it explicitly. Cap errors never silently unlink.
Expected_versions maps UUID to account version. Coverage is
`[{account_id,observation_id,included}]`.

Preview is `{ready,expected_versions,affected_accounts,reviewed_request,preview_token}`.
Each affected account is `{account_id,currency,currency_fraction_digits,before,after,
observations,skipped_observations,unexplained_before,unexplained_after}`. Before/after use BalanceResponse;
after/unexplained_after are null until ready. Unexplained maps check UUID to nullable
signed minor units. Observations use existing ObservationQuestion. Include all old/new
leg accounts and old/new linked purchase accounts, even unchanged dependencies.
Preview validates supplied version hints and returns the entire required version map.
Ready reviewed_request is the normalized full command, with canonical category,
complete expected_versions and preview_token null. Confirm sends exactly this command
with the token and Idempotency-Key. Complete exact account-version set, activity
revision and token must match under locks; stale writes change nothing.

Activity is `{activity_id,revision,kind,amount_minor,amount,currency,
currency_fraction_digits,occurred_at,time_zone,note,category_id,source_id,
purchase_activity_id,purchase_revision,principal_minor,interest_minor,fees_minor,reversal_of_activity_id,reversal_of_revision,reason,recorded_at,recorded_by,legs}`.
Leg is `{record_id,record_revision,account_id,role,amount_minor,amount,currency,currency_fraction_digits,balance_movement_minor,coverage}`;
role is `single|source|destination`; coverage uses legacy CoverageAnswer.
Write returns `{activity,accounts:[FinancialAccountResponse],replayed}`: accepted
historical revision plus all affected accounts' current projections. History is
`{items:[Activity],next_cursor:null}`, newest first. Account activity additionally
exposes activity_id, role and active; retired legs have zero movement and active false.
Home recent activity shows each paired operation once.

Income admits cash/checking/savings/investment; expense/refund cash/checking/savings/
credit_card. Transfer connects distinct cash/checking/savings/investment accounts;
card payment uses those sources and credit_card destination. Payments, returns and linked refunds
require the same currency. Transfers follow the paired-amount contract below. No FX conversion. Loan principal, interest and fees use the explicit
`debt_payment` split below; no missing allocation is inferred. Positive card balance exposes credit_minor
in BalanceResponse. Unknown remains unknown after activity.

### Paired transfer amounts, default-off (#820)

`amount` retains the source amount. `destination_amount` is an optional decimal
string of at most 40 characters. Only transfers accept a non-null destination
amount. Mixed currencies require both positive actual amounts, independently
parsed in each canonical account currency. No exchange rate is supplied or stored.
Same-currency transfers without the field keep equal legs. An explicit pair in
one currency must be equal in minor units. Each visible response leg owns its
formatted amount, minor amount, currency and fraction digits. When the source is
hidden, the legacy top-level amount stays null and its required currency fields
derive from the first visible leg. Hidden source denomination is not disclosed.

`CUADRAO_CROSS_CURRENCY_TRANSFERS_ENABLED` defaults to false and rejects mixed-currency
preview and confirmation with `cross_currency_transfers_disabled`. While enabled
locally, a missing received amount fails with `destination_amount_required`; an
unequal same-currency pair fails with `transfer_amount_mismatch`. Non-transfer
second amounts fail with `field_not_applicable`. Existing precision, range,
positive-amount, access, revision and preview errors retain their contracts.

A null or absent `destination_amount` is omitted from request serialization,
including nested Household and Plan commands. Other explicit nulls are preserved.
A supplied amount participates in existing preview and receipt hashes. Corrections
replace the complete pair under the existing atomic revision and retry rules.
Current Plan eligibility and credits require every leg to have the Plan currency.
Mixed-currency Plan credit needs a separate accepted contract. Native entry,
readback, correction and retry acceptance must pass before hosted activation.
See [the accepted transfer contract](specs/lanes/cuadrao-cross-currency-transfers.md).

Linked refunds target owned expenses, cannot precede purchase local financial date,
and cumulative current linked refunds cannot exceed purchase. Purchase corrections
cannot reduce below refunded amount, move after a linked refund, or change category
while refunds are linked. Error directs explicit refund correction/unlink then purchase
correction and optional relink. Purchase account correction preserves identity/links.

`GET /financial-home?month=2026-09&time_zone=America/Santo_Domingo` adds
`period:{month,time_zone,start_at,end_at_exclusive}`, `coverage:"recorded_only"`, and
currency string integers gross_income_minor, gross_purchases_minor, refunds_minor,
net_spending_minor. Default month uses the clock in the requested zone. Omitted
zone uses the saved Plan reporting zone, initially America/Santo_Domingo. The
half-open monthly interval controls received-month refund attribution. Net
may be negative. Transfers and card payments contribute zero. Loan payments contribute
only interest plus fees to gross_purchases_minor; returned loan costs contribute
to refunds_minor in their actual return month. Principal never counts as spending.
The compatibility field recorded_spending_minor remains lifetime gross active expense
activity only, excluding refunds and loan-payment costs; it is distinct from the
shared monthly gross/net spending fields. Activity uses full transaction amounts;
position retains personal shares. Archived accounts remain in summaries.

Legacy expense URLs, IDs and request receipt hashes stay replayable through the same
planner/projection. Moved/retired legs cannot be independently corrected. Existing
check/opening coverage behavior stays exact-revision and append-only.

## Connected personal Plan and Home (September 29, 2026)

All `/api/v1/financial-plan` routes reuse the financial-account exposure and registered-owner
boundary. Cash expectations do not write balances. There is no FX conversion;
connected debt-payment plans extend this same projection as specified below.

`GET /financial-plan?start_date=YYYY-MM-DD&end_date=YYYY-MM-DD` returns the shared
Plan/Home projection. Defaults are today through 30 days later in the saved time zone;
start must be today and end is inclusive, at most 366 days later. A request without
parameters always receives that default window, whatever longer `end_date` an earlier
request used. Home's rolling next-30-days Coming up must read this route with no
parameters, and Plan may request a longer `end_date` for its own exploration from the
same projection service. Native Home adopts this independent window through #824's
connected Upcoming work. The response is:

```
{home:HomeResponse,selection:{version,account_ids:[uuid],time_zone},accounts:[FinancialAccountResponse],
 expectations:[Expectation],occurrences:[Occurrence],currencies:[ForecastCurrency],
 start_date,end_date,coverage:"recorded_and_expected",has_expectations:boolean}
```

`Expectation` is `{id,version,kind:"income"|"bill",title,currency,currency_fraction_digits,
amount_minor,amount,account_id:uuid|null,schedule:Schedule,archived:boolean,
earliest_effective_date:date}`. Title is trimmed, 1..100 characters. `amount` is the
existing positive dot-decimal string; `amount_minor` is an integer. Account is optional,
but if selected must be owned cash/checking/savings in the same currency.
`Schedule` is `{cadence:"once"|"weekly"|"every_two_weeks"|"monthly"|"twice_monthly",
start_date:date,end_date:date|null,month_days:[integer]}`. Monthly defaults to the start
day; twice-monthly requires two distinct days from 1..31, where 31 means month end.
Short months clamp each anchor without drift and deduplicate coincident dates.
All dates use the owner's saved reporting zone. Expectations retain their scheduled
calendar dates when that zone changes. An explicitly bounded schedule spans at most ten years; no end date repeats until edited.

`POST /financial-plan/expectations` accepts
`{kind,title,currency,amount,account_id:null|uuid,schedule}`. `PATCH /financial-plan/expectations/{id}`
accepts `{expected_version,title?,amount?,account_id?,schedule?,effective_date?,archived?}`.
Kind/currency are immutable. Every write requires `Idempotency-Key`. Response is
`{expectation:Expectation,replayed:boolean}`. A full structural edit means schedule or
account changes. Its cutover defaults to `earliest_effective_date`, the later of today
and the day after the last explicitly fulfilled occurrence, including future prepaid
occurrences. An earlier cutover returns `422 plan_cutover_unsafe` with
`earliest_effective_date` in the problem. New schedule start must be on/after cutover.
Older schedule segments end before cutover. Title/amount edits update pending
occurrences only and preserve every linked occurrence's snapshot and identity.
Archiving hides pending movements but retains fulfilled history; restoring reuses it.
No operation removes actual activity or changes its immutable kind.

`PUT /financial-plan/selection` accepts `{expected_version,account_ids:[uuid],time_zone}`
and returns `{selection,replayed}`. Version starts at zero with an empty selection and
America/Santo_Domingo. Explicit empty stays empty. No account is silently included.
The UI may propose eligible accounts and then save the reviewed selection.

`Occurrence` is `{id,expectation_id,expectation_version,kind,title,currency,
currency_fraction_digits,amount_minor,amount,account_id:uuid|null,due_date,projection_date,
status:"planned"|"fulfilled"|"needs_review",activity_id:uuid|null,activity_revision:integer|null,
exclusion_reason:null|"account_unassigned"|"account_not_selected"|"link_needs_review"|"account_changed",
overdue:boolean}`. IDs are opaque stable strings. Linked snapshots survive edits.
An activity account/currency mismatch yields needs_review and excludes that ambiguous
occurrence from projection until explicitly relinked. Amount/date correction keeps
explicit fulfillment. Refunds never reopen paid bills. Read status derives from the
current canonical activity, not a stored completion flag.

`POST /financial-plan/occurrences/{id}/fulfillment/preview` accepts
`{expected_version:integer,activity:MoneyRequest}`. It returns
`{occurrence:Occurrence,money:MoneyPreviewResponse}`. Use money.reviewed_request with
money.preview_token in the confirmation body at the same path without `/preview`.
Confirmation requires Idempotency-Key and returns
`{occurrence:Occurrence,activity:MoneyActivityResponse,accounts:[FinancialAccountResponse],replayed}`.
The entry must use the occurrence's selected cash account, currency and corresponding
kind (bill becomes expense). Actual amount/date may differ and use existing money
preview, observation coverage and correction rules. Activity and link commit together.

`GET /financial-plan/occurrences/{id}/candidates` returns `{items:[MoneyActivityResponse]}`
for current owner/direction/currency/account matches not linked elsewhere. Explicit
linking uses `POST /financial-plan/occurrences/{id}/link` with
`{expected_version,activity_id,activity_revision}` and Idempotency-Key. It returns
`{occurrence,replayed}`. The selected activity detail is the review; no second preview
route is needed. A changed activity revision is stale. Relinking replaces only this
occurrence's link, preserves its expectation snapshot and never creates activity.
One actual activity may fulfill only one occurrence. A different new activity cannot
be created for an already linked occurrence; use its original entry or explicit relink.

`ForecastCurrency` is `{currency,currency_fraction_digits,account_ids:[uuid],
unknown_account_ids:[uuid],known_starting_minor:string,starting_minor:string|null,
expected_income_minor:string,expected_bills_minor:string,net_cash_change_minor:string,
ending_minor:string|null,first_shortfall_date:date|null,as_of:datetime|null,
points:[{date,occurrence_id:uuid|null,change_minor:string,known_balance_minor:string,balance_minor:string|null}],
order:"bills_before_income"}`. Points always begin with a zero-change baseline at start_date
and null occurrence_id. Account-only edits retain cadence and choose the next scheduled
date on/after the safe cutover automatically. Signed starting cash includes overdrafts. Any unknown
included balance makes starting/ending/points totals null while known subtotals remain.
Unfulfilled overdue movements project at start_date with their actual due_date retained.
Same-day bills precede income, conservatively exposing a possible intraday shortfall;
order is date-only, not a claim about transaction times. No expectations is incomplete
coverage, never a claim future expenses are zero. Actual totals remain separate in the
existing financial-home response. Both native Home and Plan consume this one projection.

Pending expectations whose selected account changes type/currency expose account_changed.
A selection that no longer identifies a cash account stays visible but contributes no
cash total. Archived cash accounts remain included, consistent with recorded Home.

`home` reuses the complete existing financial-home response, including recorded monthly
totals and recent activity, derived from the same repeatable-read snapshot as the
forecast. Native Home consumes this field with the forecast. The standalone financial-home
route remains compatible for other callers.

Forecast positions use the same per-account ownership attribution and rounding as
recorded Home. Each expected whole-account movement changes that account's projected
whole balance before attribution; its attributed delta supplies forecast totals.
This keeps fulfillment continuous even at fractional-share minor-unit boundaries.
Unknown account starting balances remain unknown and are excluded from known
subtotals; their expected attributed movements remain visible without inventing a
starting position. Saved selected accounts remain removable if archived or no
longer eligible. Expectation UUID paths normalize before lookup and receipt scoping.

## Connected financial Search

`GET /api/v1/financial-search` uses the financial-accounts exposure and registered
owner gate. It does not search conversations or legacy collections. Parameters are
`q` (0–512 characters, default empty), `kind` (`account`, `activity`,
`expectation`, or omitted for all), optional ISO `currency`, `limit` (1–50,
default 20), and opaque `cursor` (maximum 2048 characters).

The response is `{items, next_cursor}`. Each item is a discriminated union:
`{kind: "account", account: FinancialAccountResponse}`,
`{kind: "activity", activity: MoneyActivityResponse, archived: boolean}`, or
`{kind: "expectation", expectation: Expectation}`. IDs, money, currency, notes,
state and archive status derive from those existing domain projections. Activity
IDs are logical activity IDs, never transfer legs or obsolete correction revisions.
An activity is labeled archived when any current participating account is archived.

Empty queries browse grouped results in account, activity, expectation order.
Within a group, normalized title/note then canonical ID supplies stable ordering.
Text matching is case/accent insensitive; punctuation in a query is literal, never
a SQL wildcard. Only current owned records participate, including archived ones.
Cursors bind owner, normalized query, kind, currency and a digest of the complete
matching snapshot. Changed snapshots return `409 financial_search_stale_cursor`;
malformed/mismatched cursors return `422 financial_search_invalid_cursor`. Clients
refresh from page one and replace their retained visible range atomically, with at
most one automatic stale-cursor restart before showing Retry. Response pages are
bounded; database loading currently reuses the full owner snapshot and is not
claimed to be bounded database work.

This route reads only Personal records. The same matching, given a Business
space as its scope, serves `GET /api/v1/business/search` (Business pilot below).

`GET /api/v1/financial-plan/expectations/{expectation_id}` returns the existing
`Expectation` projection, including archived or out-of-forecast-window records.
Missing and other-owner IDs both return the existing financial-record 404.

The iPhone keeps only an owner-scoped origin descriptor (query, kind, currency,
loaded-page count and visible-row ID) across relaunch. Results are memory-only and
refetched before restoration. Sign-out clears the descriptor; owner/generation
guards reject stale results. Existing financial detail/edit controls retain domain
ownership. Accepted changes invalidate Search and return refreshes its loaded range
while preserving the origin and surviving row anchor.

## Connected personal spending budgets (September 29, 2026)

Budgets use one calendar month (`YYYY-MM`) in the saved Plan reporting time zone,
one currency, explicitly selected owned accounts and expense categories, and an
explicit `include_uncategorized` choice. There is no rollover. Changing the Plan
zone re-evaluates the month boundaries without changing activity timestamps.

`POST /api/v1/financial-plan/budgets` accepts
`{name,limit,currency,month,account_ids:[uuid],category_ids:[string],include_uncategorized}`.
`limit` is a positive decimal string parsed with the canonical currency exponent.
Accounts must support expenses in that currency, including credit cards. At least
one account and one category or Uncategorized must be selected. Duplicate scope
members fail. `PATCH /financial-plan/budgets/{id}` accepts `expected_version` and
any definition fields above, or `archived`. Both commands require Idempotency-Key
and return `{budget:BudgetDefinition,replayed}`. Exact active scope duplicates
return `409 budget_scope_conflict`, including restoration conflicts. Removal is
reversible archive, never deletion of activity. Missing and other-owner IDs share
the existing financial-record 404. Replay precedes version checks. Archiving
retains ownership checks but tolerates an account whose type/currency changed;
restoring validates the current eligible scope before activation.

`BudgetDefinition` is `{id,version,name,limit_minor,limit,currency,
currency_fraction_digits,month,account_ids,category_ids,include_uncategorized,archived}`.
`GET /financial-plan/budgets/{id}` returns `BudgetProgress`, including archived
budgets. `BudgetProgress` is `{budget,period,gross_purchases_minor,refunds_minor,
spent_minor,remaining_minor,over_budget_minor,contributors}`. Period uses the
existing `{month,time_zone,start_at,end_at_exclusive}` shape. Aggregate minor-unit
amounts are signed decimal strings. `remaining_minor` is limit minus spent;
`over_budget_minor` is max(spent minus limit, zero). The UI shows overage when
remaining is negative. Contributors are current `MoneyActivityResponse`
rows; their matched collection owns both the totals and detail navigation.
`GET /financial-plan` adds `budgets:[BudgetProgress]`; nested and standalone Home
add the same active budget projections as `budgets`, from the same owner snapshot.

Recording owns actual spending. Expenses add their full recorded amount. Refunds
subtract it, and net spending may be negative. Transfers and card payments add
zero. A linked refund uses the current original purchase's account and category
for scope, even when deposited elsewhere or when the purchase was in a previous
month. The refund counts in its received month. Unlinked refunds use their own
recorded account and category. Corrections re-evaluate the current activity and
scope. Budget limits never change balances, cash forecasts, or bill fulfillment.

Financial Search adds `kind=budget` and `{kind:"budget",budget:BudgetDefinition}`
hits with the existing owner/filter/snapshot cursor contract and live detail
route. The iPhone reuses the owner-scoped exact-command write journal for budget
commands and retains budget/contributor navigation within its originating tab.

## Connected personal savings goals

Goals reuse the registered-owner `/financial-plan` gate, owner transaction and
Idempotency-Key receipt replay before version checks. Inputs use decimal strings;
stored amounts use integer minor units; derived aggregate amounts use strings.
Currency is immutable. Goal commands never change money except an explicitly
reviewed new contribution recorded through the existing Money command.

`POST /financial-plan/goals` accepts `{name,currency,target,target_date?,
destination_account_id?,contribution_plan?}`. The optional plan contains
`{source_account_id,amount,schedule:Schedule}` and requires a destination.
`PATCH /financial-plan/goals/{id}` accepts `{expected_version,name?,target?,
target_date?,destination_account_id?,contribution_plan?,effective_date?,archived?}`.
Null clears optional setup. Schedule cutover protects fulfilled/prepaid dates.
Both return `{goal:GoalProgress,replayed}`. `GET /financial-plan/goals/{id}` returns
GoalProgress. Plan adds `goals` and `goal_pools`; Home adds active `goals`.
Search adds `kind=goal` with the same current goal detail projection.

GoalProgress includes definition, assigned_minor, supported_minor,
independently_backed_minor, remaining_minor, state, reasons, pools, contributions,
planned_minor, projected_minor and projection_end_date. Unknown or shared-disputed
support is null. Independently backed partial support is separately labeled.
Reached requires resolved support at target with no review issue.

`PUT /financial-plan/goals/allocations` accepts `{changes:[{goal_id,
expected_version,account_id,amount,release_claim_ids:[]}],expected_account_versions}`.
Version keys are account UUIDs. Each amount replaces that goal/account's assigned
total. Explicit released links stop counting; retained linked components determine
the remaining unlinked residual. All changes commit together and return
`{goals,pools,replayed}`. Increased claims need known sufficient backing. Reductions
remain allowed during a deficit. No allocation posts activity or changes balances.

`GET /financial-plan/goals/{id}/contributions/candidates` returns eligible unclaimed
current transfers. `POST /financial-plan/goals/{id}/contributions/link` accepts
`{expected_version,activity_id,activity_revision,treatment:"add"|"included",
occurrence_id?,expected_account_versions}` and returns `{goal,replayed}`. Included
partitions unlinked assignment. Assigning 600 then including a transfer of 200
leaves residual 400 plus current 200. Correction to 150 yields 550. The reviewed
original amount is provenance only. One full destination personal amount belongs
to one goal; its own occurrence can share that same claim without another credit.

`POST /financial-plan/goals/{id}/contributions/preview` and `/contributions` accept
`{expected_version,activity:MoneyRequest,occurrence_id?}`. Preview returns
`{goal,money:MoneyPreviewResponse}`. Confirmation uses reviewed_request and
preview_token and returns `{goal,activity,accounts,replayed}`. Recording and claim
commit atomically. `POST /financial-plan/goals/{id}/contributions/{claim_id}/release`
accepts `{expected_version}` and returns `{goal,replayed}`. Stop counting never
changes money or reopens a fulfilled occurrence.

Backing uses known current personal Recording position in same-currency cash,
checking and savings. Account and goal archive retain backing/claims; goal archive
suspends pending schedules. Pools report backing, assigned, available, shortfall
and affected goals. Shared shortages make affected support null. One claimant
supports min(claim,backing) with Needs review. Unknown cannot fund a new positive
claim. Current original corrections propagate; incompatible or missing originals
require review, never a stale-amount fallback. No general activity removal API is
added. Reverse transfers change backing without inferring cancellation.

Goal occurrences use kind `goal_transfer`, goal_id, nullable expectation_id and
source/destination_account_id. The existing Schedule/occurrence owner handles
recurrence and cutover. Forecasts apply selected signed account legs with current
personal-share rounding and report transfer_effect_minor separately from income,
bills and spending. Fulfilled and disputed links exclude another forecast payment.
Planned/projection values remain separate from supported actual savings.

Each GoalProgress also supplies `components:[{account_id,assigned_minor,
supported_minor}]`. Allocation editors display these server-derived current
per-account assignments and send explicit replacement intentions; clients do not
reconstruct linked amounts or pool support. `GoalPool.account_name` is nullable,
matching the existing optional Recording nickname.

Contribution preview also returns `pools:[GoalPool]` for the reviewed projected
account snapshot. The native money review shows supported goal progress after the
contribution and any affected source-account shortfall before confirmation.


## Connected personal debt-payment plans

Registered owners use `POST /financial-plan/debts`, `GET/PATCH /financial-plan/debts/{id}` and `GET /{id}/payments/candidates`, `POST /{id}/payments/link`, `POST /{id}/payments/preview`, `POST /{id}/payments` under that debt prefix. Writes require `Idempotency-Key` and use existing owner-serialized Plan receipts. Debt creation takes `debt_account_id`, `name`, `source_account_id`, exact decimal `amount`, existing `schedule`, optional `assumptions`. Currency derives from the immutable debt account. Edits take `expected_version`, optional name/funding/amount/schedule/archive/assumptions and `effective_date`; schedule cutover preserves every claimed occurrence.

Optional scenario assumptions take `annual_rate_percent`, explicit `recurring_fees`, `first_period_start`, `no_new_borrowing:true`. This is a fixed monthly arrears model for the recorded amount owed, including cards; it does not reproduce card billing rules. Unknown balance/terms, unsupported cadence, ambiguous period boundaries, overdue/review-needed payments or insufficient scheduled payments produce typed `payoff.state=unavailable` and a reason. Conditional payoff never records payment splits or clears actual debt. Explicit zero rate and fees are supported; absent values are not zero.

Payment record/preview takes `expected_version`, canonical `activity`, optional `occurrence_id`. Linking takes `expected_version`, `activity_id`, `activity_revision`, optional `occurrence_id`, `expected_account_versions`. Linking changes no balances. Multiple payments can fulfill one debt occurrence. Extras reduce recorded debt without fulfilling future dates. Debt progress returns `debt`, Recording `balance`, `state` (`active`, `unknown`, `recorded_clear`, `needs_review`), `payoff`, `payments`, `occurrences`. Each debt occurrence carries `debt_plan_id`, `paid_minor`, `remaining_minor`. Shared Home/Plan forecasts use only that remainder. Known zero/credit is recorded clear; a later current correction/return reopens it. Archive suppresses future intentions and preserves actuals/history. Claimed debt occurrences remain readable with their current paid/remainder amounts and `exclusion_reason: plan_archived`; their remainder is excluded from forecast totals until restoration.

Money activities add `debt_payment` and `payment_reversal`. A loan payment requires explicit decimal `amount`, `principal`, `interest`, `fees`, two same-currency accounts and ordinary preview/confirm coverage. Total must equal the nonnegative split. Funding loses total; other debt gains principal. The existing `interest_fees` category is the default cost scope; an existing explicit category override is retained. Card payment remains an equal-leg movement with no spending. A real return is a NEW dated `payment_reversal` referencing `reversal_of_activity_id` and original accounts. Loan return components are explicit; card returns use amount only. Cumulative returns are capped component by component against the current original. Original and return corrections enforce current linked caps and dates. Returns restore cash, increase debt and reverse costs in their own period. They never erase or zero the historical payment.

Canonical activity responses add `principal_minor`, `interest_minor`, `fees_minor`, `reversal_of_activity_id`, `reversal_of_revision`. Spending contributors also expose `counted_spending_minor`, the contextual amount counted by the shared Recording spending owner. Payment total remains visible independently. Registered financial Search adds a typed `debt` hit carrying canonical debt progress and the existing owner-scoped snapshot/cursor rules.

## Connected personal assets and net worth

Property, vehicle and other-asset accounts retain their account identity and
whole-value observations. `FinancialAccountResponse.asset` is null for other
types. For optional assets it contains `personal_position_minor`, a nullable
`current_estimate` and `estimates` in original observation order. Each estimate
has `record_id`, `revision`, `kind` (`opening` or `value_update`), whole
`amount_minor`, `amount`, `as_of`, `time_zone`, optional `estimate_basis`,
`reason`, `recorded_by`, `recorded_at`, and its immutable `revisions`.
The current estimate names exactly the canonical position's selected revision.
Unknown has no current estimate and null personal position. Zero is known.
The server applies the account's ownership share once using existing rounding.

`POST /financial-accounts/{id}/asset-estimates/preview` reviews a new estimate
or correction. `POST /financial-accounts/{id}/asset-estimates` confirms the same
body with `Idempotency-Key` and the returned `preview_token`. Both require `expected_version`, `amount`, `as_of`,
`time_zone`, optional `estimate_basis` (200 characters), and optional `reason`.
To correct, also provide `record_id` and `expected_revision`; both are required
together, and a correction requires a reason. Without them a new value-update
observation is appended. Corrections append a revision to the selected opening
or value-update identity and retain original observation order. The response
contains the canonical `account`; confirmation also returns `record_id`,
`revision` and `replayed`. These commands create no income, expense or transfer.

`PUT /financial-accounts/{id}/asset-details` requires `Idempotency-Key`,
`expected_version`, `ownership_share_bps` (1 through 10,000), and
`related_debt_account_id` (existing owned liability ID or null). It atomically
updates the account share, its one optional debt link, accepted change history
and receipt. The response contains `account`, accepted `change_version` and
`replayed`. `asset.related_debt_account_id` is the canonical original account
ID; clients fetch/open that detail. `asset.changes` lists accepted versions,
old/new share and old/new debt ID, author and recording time. Share changes to
optional assets use this endpoint; generic PATCH rejects an actual share change
for these types. Generic nickname/archive edits remain supported. Type changes
cannot invalidate an asset/debt link or discard recorded estimate or accepted
asset-details provenance (`422 type_locked`), even if the estimate is unknown
and the debt link is null. These non-money details do not prevent recording the
first estimate later.

Each write replays its accepted operation before comparing the current version.
A reused key with different content conflicts. An accepted retry returns the
original accepted record/revision or change version plus the current account.
A stale fresh write changes nothing. Observation writes use the existing
financial-operation receipt. Details use their accepted change as the receipt,
without a fake financial record. Initial create keeps its existing body and
receipt, and the native owner-scoped write journal retains pending creates
across relaunch. Initial estimate basis is unspecified until explicitly recorded.

Linking never changes money, currency, debt plans or access. Multiple assets
may independently reference the same debt; Home still counts that debt account
once. Currency totals stay separate. Archive preserves position and history.
Unknown assets and debts may link. Omission never withdraws a known estimate.

---

# 17.4 Households (canonical membership and financial adapters)

Registered-only, default-off `CUADRAO_HOUSEHOLDS_ENABLED`. The landed
`households`, `household_members`, `household_invitations`, and
`household_account_grants` remain the only Household authority. Personal
financial endpoints remain strict-owner. While disabled, Household routes
return `404 households_unavailable` before authentication. Responses are
`Cache-Control: no-store`. The [permission policy](specs/lanes/household-permission-policy.md)
owns member powers; local links are synthetic and never deliver messages.

Native availability derives from the server response, without a client feature
flag. Discovery must succeed before Household controls or destinations appear.
The typed `households_unavailable` problem hides Household controls, returns to
Personal, dismisses management/editors and clears protected in-memory reads. It
preserves the actor's saved selection and exact pending command journal; it is
not membership loss. Foreground and authenticated identity changes re-probe the
surface. Re-enabling restores accessible selection and exposes explicit retry;
it never automatically submits a pending command. Failed network discovery
shows a scoped retry on Personal without claiming access ended. Actual scoped
membership/access failures clear the saved selection; an invalid invitation or
an unrelated 403/404 does not imply departure.

## Lifecycle commands and recovery

All lifecycle mutations require `Idempotency-Key` (1–128 visible ASCII
characters), and commands against an existing household require body
`expected_version` >= 1. The existing default-off #763 wire is extended here;
mutations now return a `CommandResult`, including leave/revoke/remove:

```json
{"household_id":"uuid","membership_id":"uuid","state":"active",
 "replayed":false,"invitation":null}
```

`state` is `active` or `departed` for the original membership. A receipt replay
never creates another household or membership, never reactivates a departed
membership, and returns no protected household snapshot. Key reuse with another
body returns `409 idempotency_conflict`; stale versions return `409` through
Recording's canonical stale-version error. Exact bytes are retained by the
native actor-partitioned journal until a definite response. Invitation creation
returns `invitation: {id,household_id,expires_at,state,token,code,link}`; token,
code and link appear only in the first response. Lost-response retry returns metadata with `token:null`:
revoke and replace that invitation to obtain a usable link. Receipts do not
store token plaintext or financial payloads.

| Endpoint | Body in addition to `expected_version` when scoped |
| --- | --- |
| `POST /api/v1/households` | `name` optional <=80; `display_name` 1–60; no version |
| `POST /api/v1/households/{id}/invitations` | none; current admin only |
| `POST /api/v1/households/{id}/invitations/{invitation_id}/revoke` | none; current admin only |
| `POST /api/v1/household-invitations/preview` | exactly one of `token` or `code`; no version/key or consumption |
| `POST /api/v1/household-invitations/accept` | exactly one of `token` or `code`, `display_name`; no version |
| `POST /api/v1/households/{id}/leave` | none; admin must explicitly transfer or close first |
| `POST /api/v1/households/{id}/members/{user_id}/remove` | none; admin removes another current member |
| `POST /api/v1/households/{id}/transfer-admin` | `user_id` of a current member |
| `POST /api/v1/households/{id}/close` | none; admin only |

Preview returns `{name,expires_at,available}`. Invitations expire after seven
UTC days, can be revoked, and have one acceptor. Same-recipient acceptance
retries return their original membership outcome even after departure/closure
or later rejoin. A fresh invitation creates a new membership incarnation.

The `code` is 12 Crockford base32 characters (60 bits) shown as
`XXXX-XXXX-XXXX`; input ignores case, spaces and dashes and folds look-alike
letters. Only a keyed digest is stored, outside every client-readable table,
with the same single use, expiry and revoke rules (see
[Invite code security](#invite-code-security)). `link` is
`https://cuadrao.ai/invite#<token>` when `CUADRAO_INVITE_UNIVERSAL_LINK_ENABLED`
is on, otherwise today's `argus-household://invite#<token>`. The QR is drawn on
the device from `link`; no QR image is stored. Accepting a household invitation
also admits the person to the beta and marks the who-invited-whom record
accepted. Household invitations never use the beta invite quota.

`GET /api/v1/households` returns `{households:[HouseholdRecord]}`; GET by ID
returns one current authorized record, otherwise 404. A HouseholdRecord retains
`id,name,status,admin_user_id,created_by,created_at,closed_at,members` and adds
`version,membership_id,admin_membership_id,invitations,shares`. Each current
member contains `user_id,membership_id,display_name,role,joined_at,is_self,is_admin`.
Only admins receive invitation metadata. `shares` contains only the caller's
own account consent, grouped as `{account_id,recipients:[{membership_id,permission}]}`.

## Beta invites, founder group link and code gate

Registered-only, default-off `CUADRAO_BETA_INVITES_ENABLED`, durable PostgreSQL
only. While disabled, or in memory mode, every `/api/v1/invites` route returns
`404 invites_unavailable` before authentication. Responses are
`Cache-Control: no-store`. Decisions: [October 2 lane locks](specs/argus-decision-log.md#october-2-2026-cuadrao-lane-locks);
lane: [Household invitations](specs/lanes/mvee-five-lane-handoff.md#lane-1-household-invitations).

| Endpoint | Who | Body / result |
| --- | --- | --- |
| `GET /api/v1/invites/access` | any registered | `{gate_enabled,admitted,waitlist_url,testflight_url}`. Gate off means `admitted:true` |
| `GET /api/v1/invites` | sender | `{quota:{limit,used,remaining},invitations:[{id,kind,invitation_id,state,sent_at,expires_at,accepted_at}]}`; beta and household invites the caller sent. `accepted_at` is the in-app "invitation accepted" record |
| `POST /api/v1/invites` | any registered | `Idempotency-Key`; `{}`. Returns `{invitation:{id,kind,expires_at,token,code,link},quota}`. Secrets appear once; a replay returns `replayed:true` and none |
| `POST /api/v1/invites/{id}/revoke` | sender | `204`; an accepted invite answers `409 invitation_consumed` |
| `POST /api/v1/invites/preview` | any registered | exactly one of `token` or `code`; `{kind,available,expires_at,household_name}` |
| `POST /api/v1/invites/redeem` | any registered | exactly one of `token` or `code`; `{admitted,outcome,kind,replayed}`. A household code answers `409 household_invitation_requires_accept` |
| `POST /api/v1/invites/group-links` | founder | `Idempotency-Key`; `{source_label,cap,expires_at}` with expiry inside a year |
| `GET /api/v1/invites/group-links` | founder | `{links:[{id,source_label,cap,redeemed,overflow,expires_at,revoked_at,state}]}` |
| `POST /api/v1/invites/group-links/{id}/revoke` | founder | `204` |
| `POST /api/v1/invites/quota-grants` | founder | `Idempotency-Key`; `{user_id,extra}` adds beta invites |
| `GET /api/v1/invites/network` | founder | the three numbers for `beta` and `household` separately, and per group link |

Each user has 10 beta invites; a live or accepted invite uses one, a revoked or
expired unaccepted invite returns it. The eleventh answers
`409 beta_invite_quota_exhausted`. A beta code admits one person; a person who
is already admitted does not use it up (`outcome:already_admitted`). The founder
is `CUADRAO_INVITE_FOUNDER_USER_ID`; anyone else gets `403 founder_required`. A
group link is the one exception to single use: redemption increments the count
in one guarded update, so concurrent taps cannot pass the cap. Over the cap the
answer is `409 group_link_full`, the overflow is counted, and redeem failures
carry `context.waitlist_url` when `CUADRAO_WAITLIST_URL` is set. A group link is
beta-only and never creates a household membership; its record rows name the
link, not a person, as the inviter. With `CUADRAO_BETA_INVITE_GATE_ENABLED` on, a
caller who has not redeemed a beta code, a household invitation or a group link
gets `admitted:false` from access and `403 beta_invite_required` when sending a
beta invite. The gate is read by the native app; it does not change
`CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED` or web sign-up. Accounts that existed when
the migration ran are admitted. The caller is always the verified JWT subject;
a missing or null subject (as under `service_role`) owns nothing, is never the
founder, and is refused with `401 verified_user_required`. Row-level security on
the new tables likewise matches no row when `auth.uid()` is null.

## Invite code security

Applies to household invitation codes and to beta and group-link codes (#789).
Without it, none of `CUADRAO_HOUSEHOLDS_ENABLED`, `CUADRAO_BETA_INVITES_ENABLED` or
`CUADRAO_BETA_INVITE_GATE_ENABLED` may be turned on in a hosted environment.

**Keyed digests.** A code is stored only as HMAC-SHA-256 under
`CUADRAO_INVITE_CODE_SECRET` (at least 32 characters, and not an obvious
placeholder such as one repeated character: at least 10 distinct characters and
about 96 bits by a per-character entropy estimate; generate with
`openssl rand -base64 48`), written `v2.<key id>.<hex>`, where the key id is
derived from the secret and does not reveal it. The digests live in
`argus_private.invite_code_digests`: anon and authenticated cannot reach the
schema, the table has row-level security with no policy for any role, and no
privilege for anon, authenticated or service_role, so no select policy can ever
expose a digest. A database check refuses any other digest shape. Link tokens
are 256 random bits and stay plain SHA-256 digests on the invitation rows; a
key would add nothing to that much entropy.

**Fail closed.** With any of those three flags on and the secret missing,
shorter than 32 characters or a placeholder, the surface does not start (households answer
`404 households_unavailable`, invites `404 invites_unavailable`), and
`/internal/readiness` reports an `invite_codes` check as `degraded` (503), so
the release warmup (`.github/warmup-render.sh`) fails. `/health` is unchanged. If the secret disappears while running, making or
looking up a code answers `503 invite_codes_unavailable`. There is no unkeyed
fallback. Link tokens keep working.

**Rotation.** Set `CUADRAO_INVITE_CODE_SECRET_PREVIOUS` to the old secret and
`CUADRAO_INVITE_CODE_SECRET` to the new one, then deploy. New codes use the new
secret; a code is looked up under the new secret first and then the old one, and
a code found under the old secret is re-hashed to the new one on that lookup
(`rehashed_at`). Keep the old secret for at least the longest remaining code
lifetime: seven days when no group link is live, otherwise until the last live
group link expires (at most a year), or revoke and re-issue those links. Then
remove `CUADRAO_INVITE_CODE_SECRET_PREVIOUS`; any code still under the old key
stops working, and its link keeps working. If a secret leaks, rotate without the
previous secret: every outstanding code stops at once and links still work.
Digests still under a key: `select split_part(digest,'.',2), count(*) from
argus_private.invite_code_digests group by 1`. The 8-character `v1` digests of
#788 were unkeyed and cannot be re-hashed (a digest cannot be turned back into
its code), so migration `20261003150100` drops them. Those invitations keep
their links.

**Lookup limits.** Household preview and accept and beta preview and redeem,
by code or token, are limited per client IP (`resolve_client_ip`, the trusted
`CF-Connecting-IP` header) and per account, with no founder or admin bypass:

| Budget | Per IP | Per account |
| --- | --- | --- |
| Lookups of any outcome | 30 per minute | 30 per minute |
| Lookups that named no invitation | 20 per hour, 60 per day | 10 per hour, 30 per day |

Each lookup reserves one failure in every budget before it runs, and the
reservation is given back once it found an invitation (even an expired, revoked
or used one) or never ran (an idempotent replay), so concurrent guesses cannot
run past a budget. A spent budget answers `429 invite_rate_limited` with
`Retry-After`, before the lookup. The counters are per process and in memory, like
every limiter in this API, so they reset when the process restarts or a deploy
rolls out. Production runs one Render instance with one worker;
with N processes an attacker gets at most N times the budget, which the code
length absorbs.

**Why 12 characters.** 32^12 = 2^60, about 1.15 x 10^18 codes. Assume an
attacker with 10,000 IP addresses (and about 20,000 accounts) holding every IP
at its daily failure cap on 4 processes for a year: about 8.8 x 10^8 guesses.
Against 100,000 live codes the expected number of hits is about 8 x 10^-5 a
year. With #788's 8 characters (40 bits) the same attack would expect about 80
hits; with 10 characters (50 bits), about 0.08. Hitting one particular
seven-day household code that way has odds of about 1.5 x 10^-11. Even with no
limiter at all, 1,000 guesses a second for a year expects about 0.003 hits. So
the limiter is defense in depth, and per-process counting is enough. The shape
stays in the `XXXX-XXXX` family as three groups of four.

## Explicit account consent

Each grant names one current recipient membership and binds its original owner
membership. `permission` is `view` by default or explicit `edit`. This one stored
permission authorizes activity editing, never account metadata, ownership,
membership administration, or resharing. Joining/rejoining alone grants nothing.
Departure withdraws outbound shares and recipient access immediately; closure
ends all grants without deleting financial records or legitimate activity.

- `POST /api/v1/households/{id}/account-grants`: owner body
  `{expected_version,account_id,recipient_membership_id,permission}`.
- `PATCH /api/v1/households/{id}/account-grants/{grant_id}`: owner body
  `{expected_version,permission}`.
- `DELETE /api/v1/households/{id}/account-grants/{grant_id}`: owner/admin body
  `{expected_version}`.
- `PUT /api/v1/households/{id}/accounts/{account_id}/grants`: owner atomically
  replaces chosen recipients with `{expected_version,recipients:[{membership_id,permission}]}`.
  Empty recipients withdraws sharing. This is separate from account creation.
- `GET /api/v1/households/{id}/accounts`: authorized identification rows only,
  deduplicated per account even when several recipient grants exist.

## Financial scope and projections

Financial adapters require durable PostgreSQL authorization; the memory-only
lifecycle test adapter answers 404 on these financial routes.

`GET /api/v1/households/{id}/snapshot` returns
`{household_id,membership_id,authorization_version,accounts,activities,positions}`.
Archived authorized accounts remain in positions and unknown counts; archive
changes organization only.
An account wraps the canonical account projection with `owner_name,permission,is_owner`.
An activity wraps canonical activity with `author_name,can_edit,private_counterpart`.
Hidden counterpart IDs, linked private purchases/reversals, private primary
amount/note, and private payment breakdowns are redacted after full canonical
owner rendering. Historical reads, Search, and receipts use that same projection.
Raw author IDs are null in Household projections; Personal author fields retain
their existing contract. Household asset change authors are likewise nullable.

Positions contain `currency,currency_fraction_digits,amount_minor,unknown_count`.
Only granted recorded owner shares contribute, once per account, without FX.
An incomplete currency shows Balance unknown primarily and its canonical Known
subtotal separately. No private plan data is included.

- GET `/{id}/accounts/{account_id}` returns `{account,activities}`.
- GET `/{id}/activities/{activity_id}/history` returns `{items}`.
- GET `/{id}/search?q=&cursor=&limit=` returns `{items,next_cursor}`; each hit
  has `id,kind,title,account_id,activity_id`. Cursor identity binds actor,
  membership, current authorization version, query and visible records.
- GET `/{id}/activity-options` derives eligible editable accounts and canonical
  categories/sources/activity rules from Recording.
- POST `/{id}/activities/preview` and POST `/{id}/activities/{activity_id}/preview`
  accept `{membership_id,expected_version,activity:<MoneyRequest>}`.
- POST `/{id}/activities` and PATCH `/{id}/activities/{activity_id}` accept that
  same envelope with the reviewed request/token and `Idempotency-Key`.

The service locks Household authorization, then canonical owner/account locks.
It checks all old/new/reverse refund or reversal dependencies before the money
planner and before replay. Every participating account needs a live edit grant
and one original owner. An exact committed receipt replays after those live
checks even if an unrelated Household command advanced the authorization
generation; stale generations still reject new previews and writes. Recording
owns calculations and owner-qualified rows;
`recorded_by` is the actual authenticated actor. Receipt identity includes actor,
household and membership incarnation. Native changes of identity, membership,
permission generation or scope discard protected reads; denied reads return to
Personal, preserving uncertain command recovery. The landed account-sharing
package did not expose Household Plan or Argus. The worker extension below
adds shared Plan; Household Argus remains outside its scope.

## Shared Household planning contract sketch

**Status:** Worker implementation contract for the [assigned shared planning lane](specs/argus-execution-board.md#connected-shared-household-planning-lane), October 1, 2026, published in [PR #773](https://github.com/lagarcess/argus/pull/773). The connected four-kind native journey, committed-response-loss recovery, three identities and disabled-feature checks passed against real isolated local Auth/API/Postgres at source `41cd27ac`; independent affected review is clean. Publication CI gates remain on the PR. This is local verification, not hosted enablement or physical-iPhone delivery. The manifest owns the exact verification state.

The canonical Recording resolver owns complete original transaction revisions
before disclosure. The scoped shared adapter composes independent plan consent
with original account/activity authority. Household exposure remains server
default-off; the isolated synthetic local stack alone enables it for acceptance.

### Canonical definitions and consent

A shared plan references one existing owner-qualified budget, bill expectation,
savings goal, or debt plan. It retains that definition's ID, owner, version,
currency, archive state, and recurrence. Sharing does not copy the definition,
create another ledger, transfer ownership, or grant access to funding accounts.
Creation in Household creates the canonical definition and its sharing binding
atomically. Sharing an existing Personal definition binds that same record.

The `PlanRef` is `{kind:"budget"|"bill"|"goal"|"debt",id:uuid}`.
The server resolves its original owner. Clients cannot supply another owner's
identity to impersonate that owner. One canonical definition has at most one
active Household binding. The binding is authorization metadata, not another
editable financial definition.

Named recipients use their current `membership_id`. The plan owner alone
chooses or replaces recipients. A recipient's sole stored permission is `view`
or `edit`; the owner's edit and sharing powers derive from ownership. Account
grants never grant plan editing. A plan editor never gains account editing,
private activity correction, ownership, membership administration, or resharing.
A named view-only participant may record/link and correct their own
contributions. This grants neither definition editing nor another participant's
contribution or private funding account access. The server enforces these
separate powers; original activity/account authorization remains mandatory.

Responsibilities contain `{membership_id,amount:decimal-string|null}` and
exactly one scope: `period` (YYYY-MM), `occurrence_id`, `schedule_id`, or
`agreed_date` (YYYY-MM-DD). Amounts
are explicit, may be unequal, and describe intentions only. Null is unassigned,
not zero. A bill or debt responsibility belongs to a stable occurrence. A goal
responsibility belongs to its contribution schedule or explicit agreed date. A
budget responsibility belongs to its calendar month. Responsibilities do not
force equal shares or change the canonical amount. Existing domain rules still
validate actual partial and extra payments. A budget limit remains a spending
cap, not an expected cash movement. Responsibility changes use the plan version
and preserve linked occurrence snapshots and safe schedule cutovers.

### Safe shared projection

The response is a dedicated discriminated `SharedPlan`, never a
Personal `GoalProgress`, debt progress, Home response, or Plan receipt with
fields removed afterward:

```text
{ref:PlanRef,version,household_id,membership_id,authorization_version,
 owner:{membership_id,display_name},permission:"view"|"edit",is_owner,
 definition:<SharedBudget|SharedBill|SharedGoal|SharedDebt>,
 participants:[{membership_id,display_name,is_self,permission}],
 responsibilities:[{person,amount_minor,period?,occurrence_id?,schedule_id?,agreed_date?}],
 occurrences:[SharedOccurrence],contributions:[SharedContribution],
 progress:<kind-specific shared progress>,archived,read_only,archive_reason,can_restore}
```

Shared definitions expose only deliberately shared name, currency/exponent,
limit or target or agreed payment, dates, categories when relevant, and
schedule. Account references appear only when the caller has a live independent
account grant. Private funding setup is absent. A debt definition does not
implicitly share the debt account balance, terms, or payoff model. Those facts
require their own explicit account visibility. Missing backing or debt facts
produce unknown progress, not zero or a reconstructed Personal dashboard.

Every definition includes `earliest_effective_date` (YYYY-MM-DD), computed by
the canonical scheduling owner. Scheduled edit forms use this cutoff for their
apply-from date and may choose a later date. Recorded occurrences remain
preserved; clients never infer a cutoff from visible contributions. An existing
goal schedule may edit its separate `planned_contribution_amount` alongside
its schedule. This changes intentions only and grants no private funding setup.

`SharedContribution` is `{id,person:{membership_id,display_name},amount_minor,
applied_minor,currency,currency_fraction_digits,date,status,purpose,occurrence_id,
can_correct,can_release,original:null|AuthorizedOriginal}`.
Its full amount derives from the current canonical activity; `applied_minor`
separately reports the canonical value counted by this purpose. It is not a
second editable total. Unknown current/support facts remain null. `AuthorizedOriginal`
contains the typed activity destination only when the caller can currently
inspect that original. Other callers receive null, not an activity ID or a
private account ID. Source, destination, note, category detail, coverage,
revisions, original history, pools, private goal IDs, and private totals are
absent from this public contribution projection.

Shared goal credit uses only explicitly consented canonical claims. A fully
supported claim discloses its agreed current amount. Unsupported backing
produces null support and `needs_review`; it never discloses a partial value
such as `min(private_balance,claim)`, a shortfall amount, or affected private
goals. A reached state requires all counted claims to have resolved support.
Private allocations that were not shared never enter shared totals. This
public rule does not change Personal's existing partial-support projection.

Goal claim amounts retain the existing destination ownership-share rounding.
The full recorded transfer and its supported allocation are distinct facts.
Other plan purposes retain their existing canonical full-activity or explicit
principal/cost treatment; a shared projection cannot choose another amount from
a partial visible leg.

Shared budgets derive actual spending through Recording's existing spending
reducer using explicitly shared account scope and consented spending claims.
An activity reached by both paths counts once. Expenses, received-period
refunds, and explicit loan interest/fees retain their canonical rules. Shared
bill and debt progress derive linked current actuals, with partial payments
and residual obligations exposed separately from responsibility intentions.
Transfers never become spending, income, bill fulfillment, or debt principal
payment merely because they are contributions.

### Routes and commands

All routes reuse registered-only `CUADRAO_HOUSEHOLDS_ENABLED`, server discovery,
`Cache-Control: no-store`, and live membership checks. They are additive under
`/api/v1/households/{household_id}/plan`:

| Route | Request and result |
| --- | --- |
| `GET /` | One authorized snapshot for Household Home, Plan, and Search detail, with scope identity, shared definitions, occurrences, and currency-separated progress. No Personal dashboard totals. |
| `GET /options` | Actor-private eligible Money options, live named members and existing owned definitions; `owned_account_ids` distinguishes canonical definition setup from separate account edit grants. |
| `GET /{kind}/{id}` | One current `SharedPlan`; missing, private, and unauthorized IDs all return the same 404. |
| `POST /{kind}` | Scoped command with the canonical kind-specific create fields and explicit recipients/responsibilities. Canonical definition and consent commit together. |
| `POST /{kind}/{id}/share` | Owner-only explicit binding of an existing canonical definition. Explicit sharing retains the canonical definition and previews named recipients/rights; only consented definition history becomes readable. |
| `PATCH /{kind}/{id}` | `expected_plan_version` plus allowed definition or responsibility edits. Canonical CAS; archive/restore preserves activity and claims. |
| `PUT /{kind}/{id}/participants` | Owner-only named recipient replacement. Empty recipients withdraws sharing. Permission and responsibility are distinct fields. |
| `GET /{kind}/{id}/contributions/candidates` | Only the caller's authorized current activity candidates, subject to canonical claim conflicts. Private candidates are visible only to that caller. |
| `POST /{kind}/{id}/contributions/link` | Current plan version, original activity ID/revision, explicit purpose and optional occurrence. Links canonical activity without posting money. |
| `POST /{kind}/{id}/contributions/preview` | Current plan version, explicit purpose/occurrence, and canonical `MoneyRequest`. Only the recording actor receives its private Money review. |
| `POST /{kind}/{id}/contributions` | The exact reviewed Money request and token. Activity, claim, scope receipt, and plan CAS commit atomically. |
| `POST /{kind}/{id}/contributions/{claim_id}/release` | Current plan version. Stops the explicit attribution without deleting or reversing original money. |
| `GET /{kind}/{id}/history` | Definition history within the caller's consent bounds, using the same safe projection. Private pre-sharing revisions are excluded. |
| `POST /{kind}/{id}/contributions/{claim_id}/preview` and `PATCH /{kind}/{id}/contributions/{claim_id}` | Own-contribution correction through the same original Money review/token, revision and account versions; view permission alone never authorizes another person's activity. |
| `PUT /{kind}/{id}/allocations` | Explicit own known savings allocation, account version and amount; uses the same canonical Personal/shared account pool and never posts Money activity. |

Every scoped write includes `{membership_id,expected_authorization_version,
expected_plan_version?}` and requires `Idempotency-Key`. Contribution purpose
is explicit. `funding` links a real transfer but fulfills no expense or debt;
`spending`, `bill_payment`, `goal_saving`, and `debt_payment` require the matching
canonical activity kind and direction. A goal transfer can also fulfill its own
scheduled occurrence through the same claim, never another credit.

Mutation receipts retain command hash and canonical result identities, never a
full Personal result or reusable financial snapshot. Replay rechecks live
membership, binding, permission, and every original dependency before returning
the current safe projection. A committed exact retry may precede stale-version
rejection after those checks. Revocation, departure, or feature unavailability
cannot turn an old receipt into access. New writes require current versions.
An ordinary archived plan may restore only with `can_restore`; owner-departure
archives never restore through remaining recipients. Released unscheduled
extras may be reassigned under canonical active-claim uniqueness while released
history remains retained; occurrence-bound claims preserve existing lifecycle.
Corrections require the original activity authorization, its revision CAS, and
all affected account versions. Existing correction controls retain the actor
and append-only revision history. Current originals determine progress; accepted
amounts are provenance only.

### Canonical extension required for private-source posting

Linking a caller-owned same-owner transfer already has a valid Recording fact.
Recording a transfer from B's private account to A's authorized shared account
requires the additive multi-owner Recording extension described in
[DATA_MODEL.md](DATA_MODEL.md#shared-household-planning-storage-sketch).
One logical transfer posts source and destination legs under their actual
owners. It uses the existing Money planner, explicit preview/coverage, sorted
owner locks, sorted account locks, and atomic revision/claim persistence.
The actor must own or hold a live edit grant for every affected account. Plan
permission alone is insufficient. A contribution link may disclose only the
consented amount while its source stays private.

Household Search adds typed `budget`, `bill`, `goal`, and `debt` destinations.
Account IDs are nullable for plan hits. Query/cursor identity binds actor,
household, membership incarnation, authorization version, and the authorized
visible snapshot. Private funding values never participate in matching, count,
ordering, summaries, or cursor content. Detail reopen rechecks current access.
Native protected reads and navigation origins bind the same scope plus the
authenticated session generation. Scope changes clear protected reads. Exact
pending command bytes remain actor-partitioned for explicit recovery and never
auto-submit under another membership or after access loss.

### Founder-approved permissions and departure

Approved October 1, 2026. The existing detail's People & permissions controls
use named recipients, view by default, explicit edit, and unequal optional
planned amounts. A participant reviews the person, amount, currency, date and
status they disclose when recording/linking their own contribution. Their
private source account, balance, notes and history stay private. View-only
participation allows their own contribution commands and correction through
original authorized activity; it does not permit plan editing or another
participant's contribution commands.

Before an owner leaves, the native flow explains that their shared plans become
archived and read-only for remaining authorized members. Those members retain
previously shared history and linked transactions through the safe projection.
Archived plans contribute no future forecast movement. Departure never deletes
financial activity, exposes private funding, or transfers ownership. The owner
retains their original records. Remaining members still need live membership
and their existing explicit plan consent; removal or revocation ends access.
Rejoining creates no automatic consent or ownership transfer.

A contributing member's departure also ends access to that person's future
private financial changes, even when another member owns the active plan. Pin
the last authorized original and related activity revisions for previously
shared history; later Personal corrections must not alter another person's
disclosed history. Remaining current members' contributions continue to update.
Historical expenses and payments do not disappear or reverse on departure.
Retained savings assignments do not establish current backing after consent
ends: current supported credit is unknown and `needs_review`, while last
authorized amounts remain history. No private withdrawal, correction or pool
shortfall may be inferred from later changes. New membership and consent cannot
overwrite the old authorized history.

Allocation/schema/RLS source, migration/backfill code and synthetic tests on a
new isolated disposable local database are expressly authorized. Remove legacy
JSON allocations only after complete validated backfill and migration of all
readers/writers to the canonical allocation owner. No fallback may hide an
incomplete cutover. Production, shared hosted databases and existing demos are
not migration targets. The implementation must prove that boundary and preserve
Personal behavior.

### Recording consumer handoff for ingestion, October 1

The ingestion owner consumes these contracts from its own branch; this lane
does not edit ingestion. Migration versions `20261002120000`–`20261002120300`
are reserved for ingestion and unused here. The older #772 migration version
`20261001190000` collided with this lane's allocation cutover. Its owner
renumbered all four ingestion migrations into this reserved range at verified
#772 head `5608a83ef7a28c3359195e947acc12c428cbe4f0`; no collision remains.

- `MoneyService.preview`, `write`, `detail` and `history` keep their existing
  keyword signatures, including optional `activity_id` and the write's
  `idempotency_key`. Personal writes remain same-owner; plan participation
  grants no account editing or automatic posting authority.
- `MoneyActivityResponse.amount_minor` and `amount` may be null for an
  authorized destination-only view of a cross-owner transaction. Private
  primary notes, reason, source/category, authors and cost breakdown remain
  redacted; only authorized legs are disclosed. Null is unknown, never zero.
  Do not reconstruct the full transaction from one visible leg.
- `PostgresRepository.list_accounts`, `money_reads.activity` and
  `current_activities` retain their signatures. Current-group resolution
  precedes visibility. Returned accounts remain list-compatible; `.canonical`
  and `_canonical_*`, `_shared_links`, `_pool_external` are internal protected
  facts and must never be serialized to an import candidate or client.
- `money_postgres.persist` adds optional `leg_owners` keyed by account ID.
  Its default retains same-owner posting. Only the authorized Household Money
  adapter uses cross-owner legs; ingestion continues through Recording rather
  than writing legs or memberships directly. Canonical `Membership` adds
  optional `record_owner_id`; `ResolvedGroups` retains original group owners.
- Keep exact reviewed request bytes, idempotency key, actor and account CAS
  across retries. Committed exact retries return the original outcome; changed
  content conflicts. Household adapters additionally bind membership and
  recheck live account/plan authority before replay; leaving, removal or
  revocation never resurrects access through a receipt.
  Shared-plan history pins ended contributors at their last authorized facts;
  this does not change ingestion's owner-authorized current activity reads.
- Goal allocation load/persist signatures remain unchanged and use the
  normalized relation, with stable consent IDs. Shared and Personal savings
  consume the same `pool_assignments` / `pool_facts` owner. Import intake does
  not create another allocation, spending total or financial ledger.

## Connected financial sources (default-off)

Registered-only, behind `ARGUS_INGESTION_ENABLED` nested inside
`ARGUS_FINANCIAL_ACCOUNTS_ENABLED`. The flag is checked before authentication:
while either is off every route answers 404 `financial_connections_unavailable`.
Enabled routes require a registered session. Lane spec and the shared
import-candidate contract:
[financial-ingestion-connectors](specs/lanes/financial-ingestion-connectors.md).

Connector-specific routes (Plaid Link, Gmail OAuth, Shortcuts device setup)
and the review queue are documented with their packages. Imports are drafts
until the person confirms them; no route here writes financial activity.

Connection shape:
`{id,source,status,label,last_success_at,last_attempt_at,last_error_code,attention_code,attention_at,created_at,disconnected_at}`.
`source` is `plaid|gmail|shortcuts|statement`; `status` is
`active|needs_reauth|error|disconnected`. A failed refresh keeps the previous
`last_success_at`. `attention_code` is a warning that outlives successful
refreshes (for example consent expiring soon) and clears only on
re-authorization or disconnect. Credentials, cursors and sync leases are never returned.

- GET `/api/v1/financial-connections` returns `{items}` for the caller only,
  oldest first.
- POST `/api/v1/financial-connections/{id}/disconnect` returns
  `{connection,provider_revocation,unreviewed_removed}`.
  `provider_revocation` is `revoked|failed|not_applicable`; it is `failed`
  when a provider grant exists but its connector is switched off. The stored
  credential and cursor are deleted even when provider revocation fails, and
  unreviewed drafts from that connection are removed; confirmed activity stays.
  Repeating the call returns the ended connection with `not_applicable` and `0`.
  Another person's or an unknown id answers 404 `financial_connection_not_found`.
  While `ARGUS_INGESTION_ENABLED` is off this route still disconnects a saved
  document (`statement`) and erases its stored original, so a person can
  always delete one. Any other source answers 404
  `financial_connections_unavailable`, since no connector runs to revoke it.

### Plaid connector (default-off)

Mounted under `/api/v1/financial-connections/plaid`. Available only while the
connected-sources surface above is on, `ARGUS_INGESTION_SECRET_KEY` is set and
Plaid is configured (`PLAID_CLIENT_ID`/`PLAID_SECRET`, `PLAID_ENV`
`sandbox|production`); otherwise every route, including the webhook, answers
404 `financial_connections_unavailable`. User routes are registered-only like
the routes above. Access tokens, cursors and provider payloads are never
returned or logged; the only Plaid value returned is a Link token. Evidence and
verification levels:
[ingestion-plaid evidence](reports/evidence/ingestion-plaid/README.md).

- POST `/plaid/link-token` with optional `{language: en|es}` returns
  `{link_token, expiration}` for Link with `products=["transactions"]`, the
  configured `PLAID_COUNTRY_CODES` and an opaque per-person `client_user_id`.
- POST `/plaid/exchange` `{public_token}` (`public-...`) exchanges server-side,
  seals the access token, labels the connection with the institution name and
  returns 201 `{connection, created: true}`; the first sync runs after the
  response. A retried exchange or a re-link of an Item the caller already has
  returns 200 with the existing connection and `created: false`. An Item
  connected by someone else (checked first and enforced by the global live
  `(source, external_ref)` index under races) answers 409
  `plaid_item_unavailable` and is left in place. Any other failure after the
  exchange removes the new Item at Plaid before the error is returned.
- POST `/plaid/{id}/sync` runs one bounded sync and returns
  `{connection, sync: {status, added, modified, removed, error_code}}`.
  `status` is `synced|not_ready|busy|no_sink|failed|sink_failed|superseded`;
  `busy` means another sync holds the lease; `no_sink`/`sink_failed` mean
  nothing was recorded (including candidates the sink reports as `ignored`)
  and the cursor did not move; `superseded` means the lease was lost (for
  example a webhook recorded `needs_reauth`) or another writer moved the
  cursor, so this run changed nothing. Only a complete update is handed over;
  if it exceeds 200 pages or 8 minutes the sync fails with
  `plaid_sync_incomplete`, keeps the status and cursor, and hands nothing
  over. A disconnected connection answers 409
  `financial_connection_disconnected`.
- POST `/plaid/{id}/link-token` creates a Link update-mode token for a
  connection in `needs_reauth` or `error`, or one carrying an
  `attention_code` (the Item is named server-side); otherwise 409
  `financial_connection_not_reauthorizable`.
- POST `/plaid/{id}/reconnected` re-checks the Item after update mode. A
  healthy Item returns the connection `active` with its cursor and
  `last_success_at` kept, clears `attention_code`/`attention_at` and resumes
  syncing; a still-broken Item keeps its status and actionable
  `last_error_code`.
- POST `/plaid/webhook` takes no user session. It accepts only a valid
  `Plaid-Verification` JWT (ES256, key from `/webhook_verification_key/get`,
  `iat` within 5 minutes, `request_body_sha256` equal to the raw body hash) and
  returns 200 `{received: true}`; anything else answers 400
  `plaid_webhook_rejected` with no reason. When the key cannot be fetched
  now (Plaid unreachable, 5xx, 429 / `RATE_LIMIT_EXCEEDED`, or the process's
  key-fetch budget of 10 per minute is spent) it answers 503
  `plaid_webhook_unverifiable` so Plaid redelivers. Stale or body-mismatched
  tokens are refused before any key fetch; unknown kids are remembered for 5
  minutes and keys are cached for 10 minutes. Transactions updates sync the
  Item's live connections after the response; Item errors such as
  `ITEM_LOGIN_REQUIRED` set `needs_reauth`, `USER_PERMISSION_REVOKED` sets
  `error`, and `LOGIN_REPAIRED` re-checks and resumes. `PENDING_EXPIRATION`
  and `PENDING_DISCONNECT` keep the connection `active` and set
  `attention_code` (`plaid_pending_expiration`, `plaid_pending_disconnect`),
  which successful syncs keep and only update mode or disconnect clears.
  Unknown Items and other environments are acknowledged and ignored.

`last_error_code` for Plaid failures is `plaid_<lowercased Plaid error code>`
(for example `plaid_item_login_required`); transient provider failures keep
the connection's status. Plaid errors from Link routes answer 422
`plaid_request_invalid` or 502 `plaid_unavailable` with
`context.plaid_error_code`. Disconnect calls Plaid `/item/remove`, retrying
transient failures (unreachable, 429, 5xx) up to 3 attempts with backoff; an
Item Plaid no longer knows counts as revoked.

### Gmail connector (default-off)

Mounted under `/api/v1/financial-connections/gmail`. Available only while the
connected-sources surface above is on, `ARGUS_INGESTION_SECRET_KEY` is set and
the Google OAuth web client is configured (`GOOGLE_OAUTH_CLIENT_ID`,
`GOOGLE_OAUTH_CLIENT_SECRET`, `GOOGLE_OAUTH_REDIRECT_URI`); otherwise every
route answers 404 `financial_connections_unavailable`. Registered-only like the
routes above. Google tokens, the mailbox address, cursors and message bodies
are never returned or logged; the only Google value returned is the consent
URL. Verification level is **mocked provider** until a Google Cloud OAuth
client and an authorized test inbox exist:
[ingestion-gmail evidence](reports/evidence/ingestion-gmail/README.md).

- POST `/gmail/authorize` returns `{authorization_url, expires_at}`: Google's
  consent URL for scope `https://www.googleapis.com/auth/gmail.readonly` only,
  with `access_type=offline`, `prompt=consent`, `include_granted_scopes=true`,
  PKCE `S256` and a sealed, single-use `state` bound to the caller that
  expires after ten minutes.
- POST `/gmail/callback` `{code, state, senders?}` is posted by the web app
  page at `GOOGLE_OAUTH_REDIRECT_URI` with the caller's session. It exchanges
  the code with the PKCE verifier, requires the granted scopes to include
  `gmail.readonly`, reads the address with `users.getProfile`, seals the
  refresh token and returns 201 `{connection, created: true, senders}`. The
  connection `label` is the masked address (`j***@gmail.com`). Authorizing the
  same mailbox again returns 200 with `created: false` and the same
  connection, now `active` with the new credential and its cursor and
  `last_success_at` kept. `senders` (optional, at most 20) sets the allowlist;
  omitted keeps it. Problems: 400 `gmail_oauth_state_invalid`
  (`context.reason` `invalid|expired|replayed`), 429
  `gmail_oauth_rate_limited` (this person redeemed more than 20 states in ten
  minutes; others are unaffected), 400 `gmail_authorization_code_invalid`, 422
  `gmail_scope_not_granted` (partial consent; the grant is revoked and nothing
  is stored), 422 `gmail_sender_invalid` (the state stays usable), 409
  `gmail_mailbox_unavailable` (another person holds this mailbox, including
  when both callbacks race; never revoked), 502 `gmail_refresh_token_missing`
  or `gmail_unavailable`. Any other failure after Google issued the grant
  (profile refused, Google or database unavailable) revokes that grant before
  answering; if the connection was already stored, a new one is disconnected
  with its senders removed and a reconnected one moves to `needs_reauth`
  (`gmail_token_revoked`).
- GET `/gmail/{id}/senders` and PUT `/gmail/{id}/senders` `{senders}` return
  `{senders: [{sender, kind: address|domain, created_at, backfilled_at}]}`.
  Entries are lowercased email addresses or domain names (a domain covers its
  subdomains); anything else answers 422 `gmail_sender_invalid`. A sender added
  later is searched over the 90-day lookback on the next sync
  (`backfilled_at` stays null until then). PUT on a disconnected connection
  answers 409 `financial_connection_disconnected`.
- GET `/gmail/{id}/sender-suggestions` returns `{suggestions: [{sender,
  domain, messages, authenticated}]}`: the most frequent senders among up to 50
  messages of the last 60 days, read from headers only (`From`,
  `Authentication-Results`), excluding senders already allowed. It does not
  decide which senders are banks.
- POST `/gmail/{id}/sync` runs one bounded sync and returns `{connection, sync:
  {status, mode, messages, candidates, ignored, skipped, attachments,
  attachments_skipped, more_pending, scan_truncated, error_code}}`. `status` is
  `synced|busy|no_sink|no_senders|failed|sink_failed|superseded`; `mode` is
  `initial|incremental|recovery`. `skipped` counts `not_allowlisted`,
  `unverified_sender` (Gmail did not authenticate the `From` domain),
  `hidden_label`, `gone`, `too_large` and `unreadable`; `attachments_skipped`
  counts `media_type`, `too_large`, `empty`, `signature`, `limit` and
  `unreadable`. A message or attachment Gmail refuses on its own (oversized,
  malformed, another per-item 4xx) is skipped and the cursor moves past it;
  401/403, 429 and 5xx fail the sync. `ignored` counts candidates the sink
  refused without recording; any ignored candidate makes the sync
  `sink_failed`. Nothing is recorded and the cursor does not move for
  `no_sink`, `no_senders`, `failed` or `sink_failed`. A disconnected connection answers 409
  `financial_connection_disconnected`.

Each relevant message becomes one draft candidate with `source=gmail`,
`external_id` = the Gmail message id (attachments as `<message id>:<part id>`
references with SHA-256 and size), `observed_at` = Gmail's `internalDate`,
`account.institution` = the sender domain and a capped inert `excerpt` (subject
and visible text). Amount, currency, dates, direction and account are left for
the person to resolve, and `evidence` is `unclassified` (the person says what
it is) because no content is interpreted in this wave.

When Google issues a time-limited grant (`refresh_token_expires_in` in the
token response), the connection stays `active` and carries
`attention_code=gmail_access_time_limited` until the person authorizes again.

`last_error_code` for Gmail is `gmail_token_revoked` (revoked or expired grant,
or a refused access token) and `gmail_scope_missing` or `gmail_access_denied`
(status `needs_reauth`; authorize again), `gmail_unavailable` after bounded
retries of 429/5xx and `gmail_oauth_client_invalid` (status `error`), or
`gmail_credential_unavailable`. Other routes map the same Google failures to 409
with that code or 502 `gmail_unavailable`. Disconnect posts the refresh token to
Google's revocation endpoint (a token Google no longer knows counts as revoked);
after the local disconnect the adapter's `forget` hook deletes the sender
allowlist, whether or not revocation succeeded. While the Google OAuth client
or the sealing key is missing, the routes answer 404 yet a cleanup-only adapter
still forgets the allowlist on disconnect; it also revokes at Google while the
sealing key is set (without it revocation reports `failed`).

Not end-to-end import: every Gmail draft is `unclassified` until the person
fills it in, and drafts reach review only once reconciliation provides the
candidate sink; without it sync answers `no_sink`.

### Apple Shortcuts connector (default-off)

Available whenever the connected-sources surface above is on; it stores no
provider credential, so it does not need `ARGUS_INGESTION_SECRET_KEY`. While
the surface is off both routes below, including intake, answer 404
`financial_connections_unavailable`. Capabilities, setup and verification
levels: [ingestion-shortcuts evidence](reports/evidence/ingestion-shortcuts/README.md).

- POST `/api/v1/financial-connections/shortcuts/devices` `{device_name}`
  (1-80 characters; registered-only like the routes above) creates a
  `shortcuts` connection labeled with the device name and returns 201
  `{connection, device_token, intake_url}`. `device_token`
  (`sct1.<device id>.<secret>`, 256-bit secret) is returned only here; the
  server keeps its SHA-256 digest and can never show it again. At most five
  live devices per person; a sixth answers 409 `shortcuts_device_limit`, also
  under concurrent enrollment (counted and stored under one per-person lock).
  Disconnecting the connection through the shared disconnect route deletes the
  digest (`provider_revocation: revoked`) and the token stops working.
- POST `/api/v1/ingestion/shortcuts/events` takes no user session: only
  `Authorization: Bearer <device_token>`. A missing, malformed, unknown,
  forged or disconnected token answers the same 401
  `shortcuts_device_unauthorized` with `WWW-Authenticate: Bearer`, also when
  the device is disconnected while its capture is in flight. Body (at most
  4 KiB, unknown fields refused; empty strings count as missing):
  `{event_id?, kind, source_app, captured_at, amount?, currency?, merchant?,
  card?, card_last4?, sender?, text?}`. `kind` is `transaction` (only with
  `source_app: wallet`; no `sender`/`text`) or `message_capture` (with
  `source_app: messages|notifications`; `text` required; no money fields).
  `captured_at` carries a time zone and must be within 10 minutes ahead and
  30 days behind the server clock (else 422 `shortcuts_event_out_of_window`).
  Returns `{receipt_id, external_id, outcome}` only when the capture is held:
  `outcome` is `recorded|unchanged`. Re-sending the same `event_id` (or,
  without one, the same content captured in the same second) returns the same
  `receipt_id` and `external_id` with `unchanged`. A malformed body answers
  422 `shortcuts_event_invalid` with `context.fields`; content the evidence
  contract refuses, 422 `shortcuts_event_invalid`; over the cap, 413
  `shortcuts_event_too_large`. If the sink fails or does not hold the capture,
  503 `shortcuts_events_not_saved` (`context.retryable: true`,
  `Retry-After`); sending it again is safe. Until the reconciliation sink
  exists every valid request answers 503 `shortcuts_intake_unavailable`
  (`context.retryable: true`, `Retry-After`) and nothing is saved.
- POST `/api/v1/ingestion/shortcuts/events/batch` `{events: [...]}` (1-200
  events, at most 256 KiB) sends captures saved while offline. Same
  authentication and rules, but every event gets a receipt in request order,
  `{receipts}`, with `outcome` `recorded|unchanged` (held), `out_of_window`
  or `rejected` (never saved; sending again does not help) or `not_saved`
  (send again). One malformed event refuses the whole batch with 422 before
  anything is saved. A sink failure part-way answers 503
  `shortcuts_events_not_saved`: earlier events may already be held, and the
  retry records only what is missing.
- Limits (process-local; each API process counts separately and a restart
  forgets): 30 failed device tokens per client address per 10 minutes,
  checked before authentication; per device 20 requests a minute, 300
  requests a day and 500 events a day (a batch spends one per event). Past any
  of them: 429 `too_many_requests` with `Retry-After`.

A Wallet `transaction` becomes `transaction` evidence with `status: unknown`
and `direction: unknown`; `amount` is read from the formatted text only when a
single value is possible, and `currency` only when the text names one
(`RD$`, `US$`, `€`, an ISO code) or an explicit `currency` settles a bare `$`.
Otherwise the field stays empty and is listed as uncertain. `card` becomes the
account hint name and `card_last4` its mask; nothing else is inferred. A
`message_capture` becomes `unclassified` evidence: inert text (`excerpt`,
`sender` as description) with `kind` and every money field unresolved. An
explicit `currency` settles only a bare `$` or an unmarked amount; any other
marker it cannot vouch for (`R$`, `€` with `DOP`, `¥`) leaves currency
unresolved. A sign or parentheses on the amount adds `direction` to the
uncertain fields, and more than 18 digits leaves the amount unresolved.

## Import review queue (default-off)

### Document capture, preparation and review

**PR #776 founder clarification, October 2: CAPTURE → SAVE → PREPARE → REVIEW → APPROVE.**
A successful upload saves the supported source and an owner-scoped durable draft
before extraction. It creates no expense, balance change, amount owed or sharing
grant. The same connection ID reopens the draft from Chat or Plan. These are
backend contracts under implementation in the default-off lane, not hosted or
native availability claims.

No route saves a Personal document or asks for its read. `POST /api/v1/financial-documents`,
`POST /financial-documents/{connection_id}/prepare`, its `/resume` and
`PATCH /financial-documents/{connection_id}/proposal` are retired; the three
`GET` routes below remain, read-only. A read is dispatched only for a Business,
or for a held WhatsApp file. Each is charged before the provider call: the
Business read budget, or the held daily cap. A dispatch for any other Personal
draft is refused with `document_reading_not_allowed` and the draft stays saved.

An upload (`POST /api/v1/business/receipts`) accepts bounded PDF, JPEG, PNG, TXT,
CSV, XLSX, XML or EML bytes and an optional `X-Document-Filename`, percent-encoded
UTF-8 (`encodeURIComponent`); raw UTF-8 is also accepted and undecodable bytes
become replacement characters. Capture does not require a model, provider key,
OCR tools, successful extraction or candidate sink. Existing
registered-owner/accounts/ingestion/document feature gates remain. The model
stays `ARGUS_VISION_MODEL`; no fallback or retry is implied by capture or recovery.

Each person has three counts a minute, kept in process memory by
`require_document_context` in `src/argus/api/documents.py`. The next call past
a count answers `429 document_rate_limited` with `Retry-After`.

- **Uploads:** `CUADRAO_DOCUMENT_UPLOADS_PER_MINUTE` a minute, so a 300-file
  batch fits in one minute. Every other POST behind the same gate shares this
  count: adding an account, rebinding a receipt's preparation and the email
  receiving POSTs but a delivery retry, which counts as a prepare.
- **Prepare:** five a minute, shared by every POST whose path ends in
  `/prepare`, `/resume` or `/retry`.
- **The receipt-reading setting:** five changes a minute, counted on its own.

A person may also have `CUADRAO_DOCUMENT_UPLOADS_IN_FLIGHT` calls of the
upload count in flight at once; the next one answers `429
document_rate_limited` with `Retry-After: 1` before its body is read. The web
client sends four files at once, keeps a refused file and sends it again after
the wait; a capture is never refused for either limit. The default of each
setting has one owner, `src/argus/domain/ingestion/documents/config.py`. There
is no daily upload cap: uploading is cheap, and the Business read budget below
guards the reads.

`ARGUS_DOCUMENT_EXTRACTION_ENABLED` is the document gate, default off. It
accepts the same true values as the other default-off surfaces (`1`, `true`,
`yes`, `on`). Unset, `false`, `0`, `no`, `off`, a blank value, or an
unrecognized value leaves the document surface off. A document setting that
cannot be read, including a non-integer or out-of-range max-bytes value (0,
negative, or above the 10 MiB cap), also leaves it off, with one warning per
process. While the document surface is off, intake stops: upload and `prepare`
answer 404 `financial_connections_unavailable`
with `Cache-Control: no-store` and no extraction runs; with preparation jobs on,
a queued draft waits, unchanged, until extraction is back. What the owner already
saved stays theirs: list, `GET /financial-documents/{connection_id}`, its
`/source` and disconnect keep working. They also keep working while
`ARGUS_INGESTION_ENABLED` is off, as long as financial accounts are on; then
no preparation job starts and no model can be called. Without financial
accounts every route answers 404 `financial_connections_unavailable`. Plaid,
Gmail, Shortcuts and `GET /api/v1/financial-connections` keep their own gates.

Capture validation and source persistence run in a worker thread. One process
runs at most four captures at once, from every person and channel, and never
more than its Business pool holds less one: a capture keeps a connection while
its bytes go to storage. That is four in transaction mode and two in session
mode (`captures_at_once` in `src/argus/domain/ingestion/documents/config.py`).
The next capture waits without an error. Request cancellation waits
for an active capture to settle before releasing its slot. On Postgres a
capture holds its own file alone and the owner's stored files shared, so
different files are written together, the same bytes are written by one capture
at a time, and an erase of the owner's files waits for the captures in flight.
The same bytes sent twice at once make one document; the later answer is the
replay. The store that holds the file decides the type conflict, so the same
bytes sent at once as a sale and as a purchase keep the first type saved and
the other answers `409` `document_type_conflict`. EML upload, preparation
and received-message intake share the existing 20,000,000-pixel image cap across
all image attachments in one email. Dimensions are checked before full decoding;
an aggregate overflow is `document_email_limit`, before any source is saved.
Existing per-image, byte, MIME depth/part and preparation page limits still apply.

Every upload answer, success or problem, is `Cache-Control: no-store`. The stored
filename drops control and format characters (bidi overrides included) and is
at most 80 characters; an empty result is stored as `document`. A draft's `status`
is preparation state (`saved|queued|preparing|review_ready|needs_attention`), never
an approval flag. Approval remains owned by reconciliation events on that connection.

Held WhatsApp files wait privately in the sender's Personal scope. Their
`resolution.whatsapp_held` provenance marker excludes them from the collection
before pagination, even while intake is off. A held read creates no import event
or record. Its daily refusal code is `whatsapp_held_read_budget_day`: the draft
stays saved and unread, and the existing resume pass can queue it on the next
Santo Domingo day while intake is ready. `CUADRAO_WHATSAPP_HELD_READS_PER_DAY`
defaults to 100. W8 adds no held-file endpoint or webhook caller.

- `GET /financial-documents?limit=50&offset=0` returns bounded draft metadata and
  `next_offset`; maximum limit is 100. Full preparation is not included in lists.
- `GET /financial-documents/{connection_id}` returns source metadata, lifecycle,
  version, consent, proposal and optional `preparation`. Preparation contains typed
  observations, receipt detail, candidates, completeness/readability and projection
  issues. Internal provider/route metadata is excluded. The connection ID links to
  existing import review; no duplicate approval state is stored here.
  `preparation.receipt.issue_date_printed` (string or null) is the issue date
  exactly as the receipt prints it, copied before it is interpreted.
  `preparation.receipt.buyer_rnc` (string or null) is the RNC of the buyer as
  printed. `preparation.receipt.buyer_name` (string or null) is the name of the
  buyer as printed. A Business read uses the buyer's RNC and name to type the
  draft and to name a sale's client; no server code reads the printed issue
  date. A read saved before any of these existed returns null for it.
  `preparation.receipt.payment_form` (`01` to `07` or null) and
  `preparation.receipt.expense_type` (`01` to `11` or null) are the DGII Forma
  de pago and Tipo de gasto codes the reader read. Null means it read none, and
  a read saved before they existed returns null for both. A Business dossier
  offers them in `declaration_suggestions` with the source `receipt` for Forma
  de pago and `reading` for Tipo de gasto.
  `preparation.receipt.receipt_kind` (`goods`, `services`, `mixed` or
  `unknown`) is the reader's kind of the whole purchase, judged from the store
  and any visible lines. `unknown` means neither made it clear, and a read
  saved before the field existed returns `unknown`. A Business dossier offers
  it in `declaration_suggestions.amount_side` with the source `reading`.
- `GET /financial-documents/{connection_id}/source` returns verified original
  bytes for PDF, text, CSV, XLSX, XML and EML. PNG/JPEG images return a rebuilt
  JPEG, made on first download if missing and reused on later downloads. The
  original remains retained; there is no bulk rebuild or original-image fallback.
  Responses are attachments with a safe generic filename, their download media
  type, `Cache-Control: no-store` and `nosniff`. Missing or unreadable images
  return 422 `document_source_unavailable`. The API proxies private Storage
  bytes; no signed URL leaves the server. Another person's connection is 404.
  A Storage outage is a retryable 503 `document_storage_unavailable`.

All draft/source reads are owner-only and `no-store`. Missing retained source on
an older checkpoint, or a stored object that is gone, is explicit
(`source_available=false`); an identical reupload can attach or restore source on
that same checkpoint without repeating extraction.

**Deploy order.** Apply migration `20261008100000_financial_document_source_objects`
(bucket and reference columns) before deploying an API that contains #778; the
API writes those columns on capture and reads the run table to refuse captures
during account deletion.

The existing document checkpoint owns retained source, preparation lifecycle and
prepared evidence. Owner-authorized draft and source reads support close/reopen.
Queued intent is durable. A process interruption leaves recoverable work.
Explicit prepare recovers from retained source; completed preparation
is replayed without another model call. Identical owner/file captures reuse
the same draft.

There is one read path and no setting turns it off. Capture and `/prepare`
record one attempt before responding and leave the draft `queued` on
its row. The API never reads it: `python -m workflows.document_worker` is the
only reader, and it takes the oldest waiting attempt from the database; two
workers never take one attempt. At most
`CUADRAO_DOCUMENT_JOBS_MAX_READS` (default 3) reads run at once across every
worker. A waiting attempt costs nothing and never expires: it
counts as lost only after a puller took it. Before an attempt can reach the
provider it durably records that its provider call started. An attempt cut off
after that record (a deploy, a restart or a crash mid-read) is run again once,
paid again; a rerun cut off the same way waits for the owner. A sweep in every
worker, once at start and every `CUADRAO_DOCUMENT_JOBS_SWEEP_SECONDS` (default
30), settles an attempt whose process died as follows:

- No provider-call record, and the draft's claim names the current attempt
  (or nothing claimed it yet): the provider was never reached, so the sweep
  re-dispatches it automatically, at most three attempts per explicit
  preparation. The draft may return to `queued` meanwhile. Past the bound it
  becomes `needs_attention` with `document_preparation_interrupted`.
- A saved preparation exists: the sweep replays its delivery automatically.
  That makes no provider call and needs no consent.
- A provider-call record, the draft's claim names the current attempt and no
  preparation is saved: the provider may have been reached. The sweep runs the
  read again once, as a new attempt through the same admission, so the Business
  read budget is charged per provider call. A rerun that dies the same way
  becomes `needs_attention` with `document_preparation_outcome_unknown`.
- Any other dead `preparing` draft (a claim that does not name the current
  attempt): the outcome is unknown. The draft becomes `needs_attention` with
  `document_preparation_outcome_unknown` and nothing is re-dispatched.
- A reported provider failure keeps its own code and is not retried.
- A saved preparation is first-writer-wins and every write is fenced by the
  attempt's lease, so a receipt is saved once, and delivered once, however many
  attempts complete.

Only `/prepare` with `X-Extraction-Consent: true`
starts a new paid attempt from `needs_attention`. A superseded attempt's late
result is refused. Workers coordinate through the database, so one attempt is
taken once. Settings are `CUADRAO_DOCUMENT_JOBS_MAX_READS`,
`CUADRAO_DOCUMENT_JOBS_SWEEP_SECONDS` and `CUADRAO_DOCUMENT_JOBS_DRAIN_SECONDS`
(older `ARGUS_` names). `CUADRAO_DOCUMENT_JOBS_ENABLED`,
`CUADRAO_DOCUMENT_JOBS_PULL_ENABLED` and `CUADRAO_DOCUMENT_JOBS_WORKFLOW_TASK`
no longer exist. Design: `docs/specs/lanes/cuadrao-document-preparation-jobs.md`.

`/prepare` of a saved preparation returns the draft to `queued`
until a puller replays it. A stopping worker (SIGTERM on a deploy or a restart)
takes no new read, waits for a sweep already running, and gives reads in flight
`CUADRAO_DOCUMENT_JOBS_DRAIN_SECONDS` (default 210: one provider call at its
180 s timeout, plus local work) to finish. The host's 300 s shutdown limit
cannot hold a second call, so the drain does not cover the retry after a
timeout. A read still running then is cancelled, which releases its lease, so
the next boot's first sweep reruns it. An attempt recorded while a puller stops
waits on its row for the next puller. The worker's shutdown delay must cover
the read drain and the 5 s cancel wait: 215 s at the defaults, and the host
allows at most 300 s. The API drains no reads.

Preparation preserves extracted observations and receipt itemization separately
from canonical candidate projection. Receipt payment evidence is `paid|pending|unknown`,
with missing evidence treated as unknown on a new read. Payment evidence does not
gate projection: an unpaid bill or order confirmation keeps its read amount, which
Business preparation leaves unverified for a person to approve.
`receipt.tax` holds final tax only; `receipt.estimated_tax` retains a printed
estimate without promoting it to final tax or ITBIS. Existing saved
batches are not reinterpreted or reread automatically. Compatible observations enter existing
reconciliation; incompatible observations remain on the draft with review issues.
Opening, closing, available and running balances remain distinguishable; unknown
scope is unresolved, never guessed. Receipt items, subtotal, tax/service, tip and
total remain review detail, not independent purchases. Missing fields stay unknown.
Only explicit confirmation through existing reconciliation and MoneyService
creates canonical activity, with existing strict amount/currency/account checks.

Destination, payer, participants, equal-split proposal and shared item assignments
are draft proposals. Attaching a plan reference does not authorize access or
sharing; canonical Plan ownership and fixed currency remain authoritative. Full
Chat actions, native UI, group authorization and split approval are subsequent
integration work, not implemented financial effects of this foundation.

**Retention amendment:** the former transient-source/re-upload contract is
superseded by this explicit founder assignment. Supported source files stay in the
private, service-role-only Storage bucket until explicit disconnect/deletion;
disconnect deletes the connection's objects and account deletion the person's.
Rendered pages and OCR intermediates stay transient. Draft/source
reads are owner-only and uncached. Disconnect removes retained source and draft
without deleting already accepted activity. Source and extracted contents never
belong in logs, analytics, public evidence or automatically shared household data.

Same gate as connected sources: `ARGUS_INGESTION_ENABLED` inside
`ARGUS_FINANCIAL_ACCOUNTS_ENABLED`, flag before authentication, registered
only. Reconciliation is the single sink for every connector, so this is the
one place imports are reviewed. Nothing here writes activity except `accept`
and `accept-batch`, which record through the existing money service
(`MoneyService.preview`/`write`, the same rules, receipts and coverage
questions as `/financial-activities`).

Event shape: `{id,state,evidence,version,attention,attention_detail,
possible_duplicates,existing_activity_matches,recorded_duplicates,activity_id,
facts,resolution,unresolved,account_shared_with_household,observations,
created_at,updated_at}`.

- `state`: `open|accepting|accepted|dismissed`. Open drafts affect no balance,
  budget, goal, Home or search.
- `facts`: `{amount,currency,direction,occurred_on,account_id,kind}`; for an
  accepted event the recorded activity's facts first (they outlive redacted
  evidence), then the person's resolution, then the most authoritative live observation
  (posted before pending; statement, Plaid, Gmail, Shortcuts). `kind` may be a
  proposal from the source's hint or direction; the person confirms it in
  preview. Amounts are positive decimal strings; currency is never guessed.
- `unresolved`: fields that must be supplied before preview
  (`amount|currency|occurred_on|account_id|kind`, the other leg of a
  two-account kind, and anything the source marked uncertain). For a
  two-account kind the observed account is the destination when the money
  arrived in it (`direction=inflow`, such as a card payment seen on the
  card), so `source_account_id` is asked for; otherwise it is the source and
  `destination_account_id` is asked for.
- `attention`: `source_changed` (a source revised an accepted event's
  amount, currency or date beyond the window, and not back to what was
  recorded; a person's correction at review never counts; detail carries
  `before`/`after`), `source_removed`, `possible_duplicate`,
  `ambiguous_match` (several events matched equally; none was linked).
  `possible_duplicates` is symmetric: both events carry the warning until the
  person merges them or acknowledges that they differ.
- `existing_activity_matches`: recorded activity on the same account with the
  same amount and currency within five days that no import points to yet
  (linkable). `recorded_duplicates`: other import events whose recorded
  activity matches the same way (merge into them instead of recording again).
- `account_shared_with_household`: whether the resolved account is explicitly
  shared, shown before confirming; importing never creates a grant.
- `observations[]`: each source's own view (`source,connection_id,external_id,
  evidence,status,live,revisions,observed_at,occurred_on,posted_on,due_on,
  amount,currency,direction,merchant,description,excerpt,balance_scope,
  institution,account_name,account_mask,attachments,redacted`). Text is inert
  provider content. `live=false` means removed or superseded (pending replaced
  by posted). `redacted=true` keeps only provenance after a disconnect.

Routes under `/api/v1/financial-imports`:

- GET `?state=open|accepted|dismissed` returns `{items}` (default `open`,
  which includes `accepting`).
- GET `/{id}` returns one event.
- PATCH `/{id}` `{version,changes}` sets the person's resolution. Allowed keys:
  `kind,account_id,source_account_id,destination_account_id,amount,currency,
  occurred_on,direction,category_id,source_id,purchase_activity_id,note,
  time_zone`; `null`
  clears one. Setting `account_id` remembers the mapping for that source's
  account hint, so later imports from it resolve automatically. Re-checks
  possible duplicates only when a matching fact changes (amount, currency,
  date, account, direction, mask), so a note or category edit keeps the
  person's earlier answer.
- POST `/{id}/merge` `{version,into_event_id,into_version}`: the person says
  two events are the same purchase; both versions are checked. Refused when
  one source reported both (`import_merge_same_source`), both are already
  recorded (`import_merge_two_records`) or either is dismissed
  (`import_dismissed`). An accepted event survives and takes over the other's
  open duplicate questions.
- POST `/{id}/dismiss|reopen|acknowledge` `{version}`. Dismissing, by the
  person or because every source withdrew it, also clears the event from its
  partners' possible duplicates. `acknowledge` clears a
  source warning after the person checked the record, or records that a
  possible duplicate is a different purchase (cleared on both events).
- POST `/{id}/link-activity` `{version,activity_id}`: the purchase is already
  recorded (manual, voice, earlier import). One import per activity
  (`activity_already_linked`); refused with `import_accept_in_progress` while
  another import is being recorded.
- POST `/{id}/preview` `{overrides?}` returns `{event,preview}` where `preview`
  is the money service preview (`reviewed_request`, `preview_token`, affected
  accounts and coverage questions). Refused for `import_unresolved`,
  `import_currency_mismatch` (no conversion), `activity_invalid` (overrides
  that do not form a valid activity), `import_not_activity` (balances,
  due-date and statement notices are evidence, not money that moved).
- POST `/{id}/accept` `{version,request}` with `Idempotency-Key` (at most 80
  characters) records the reviewed request. The event is claimed first and the
  claim stores the reviewed request: a retry with the same key replays the
  claimed request and its activity (whatever the retry's body says); another key first completes an interrupted claim by
  replaying its stored request under its own key, then answers 409
  `import_already_accepted`. Only refusals the money service raises before
  writing release the claim, as does a stored claim that no longer
  validates. Warnings raised while an acceptance was in flight (a source
  withdrew or changed it) stay on the accepted event.
- POST `/accept-batch` `{items:[{event_id,version}]}` (at most 100) with
  `Idempotency-Key` (at most 40 characters) records each item that has no open
  question and returns `{items:[{event_id,outcome,activity_id?,replayed?,code?}]}`.
  `needs_review` codes: `stale_version`, `import_unresolved`,
  `import_possible_duplicate` (any duplicate warning or matching record),
  `balance_coverage_required`, the preview refusals above, and any money
  service refusal (its own code) for that item alone. Retrying the same batch
  key replays recorded items.

Problems: 404 `financial_import_not_found`; 409 `stale_version` and the
conflicts above; 422 validation codes (`activity_invalid`, `kind_invalid`,
`category_unknown`, `source_unknown`, `time_zone_unknown`, `*_id_invalid`);
recording errors use the existing financial-accounts problems. Evidence a
connector submits after its connection ended is ignored (`SubmitResult.ignored`),
so an in-flight sync cannot recreate drafts a disconnect removed. A source
revision that changes an open event's matching facts re-checks its possible
duplicates on both sides, as a new observation would. A disconnect that
removes one source from an event other sources still back gives that event a
new version (an earlier `version` is stale) and re-checks its duplicates.
`context.plaid_error_code`. Disconnect calls Plaid `/item/remove`, retrying
transient failures (unreachable, 429, 5xx) up to 3 attempts with backoff; an
Item Plaid no longer knows counts as revoked.
allowlist, whether or not revocation succeeded. While the sealing key is set
but the Google OAuth client is not, the routes answer 404 yet a revoke-only
adapter still revokes and forgets on disconnect.

Not end-to-end import: every Gmail draft is `unclassified` until the person
fills it in, and drafts reach review only once reconciliation provides the
candidate sink; without it sync answers `no_sink`.
`sender` as description) with `kind` and every money field unresolved. An
explicit `currency` settles only a bare `$` or an unmarked amount; any other
marker it cannot vouch for (`R$`, `€` with `DOP`, `¥`) leaves currency
unresolved. A sign or parentheses on the amount adds `direction` to the
uncertain fields, and more than 18 digits leaves the amount unresolved.

### WhatsApp receipt intake (default-off)

Off unless `CUADRAO_WHATSAPP_INTAKE_ENABLED` is true, its credentials are set and
the document surface above is on. While off, every route below except
`DELETE /api/v1/whatsapp/link` answers
404 `whatsapp_unavailable`. The link belongs to the registered person. Linking
requires at least one open Business where the person has current `prepare`
permission, the Business has an RNC or cédula, and automatic reading is on. A WhatsApp receipt becomes a document draft with
`consent: false` and `status: saved`; AI preparation still waits for the
owner's consent on the web. Spec and activation:
[cuadrao-whatsapp-intake](specs/lanes/cuadrao-whatsapp-intake.md).

People send or forward receipts from their linked number to the receiving number. A
forwarded message (`context.forwarded` or `context.frequently_forwarded`) or
one with a caption is captured exactly like a direct send. A caption is kept
verbatim (at most 1024 characters) as the document's `source_text`, returned on
the receipt summary. It is never read as an instruction and never chooses an owner. The adapter makes two kinds of request to Meta. It GETs the delivered
media id from Graph, then the download URL Graph returns. Outbound replies are
a third kind, and they are off by default. It never reads message history,
contacts or profiles.

Intake is on only while the Business pilot (below) is on too. A receipt lands
in the sender's default Business, resolved through `resolve_business_scope`.
The sender needs a live `prepare` permission there at capture and publication.
Link setup considers the person's Businesses across grants. The Business selected
in the app does not change the result. A capture whose
sender link ended before settlement is recorded as `rejected` with
`sender_link_revoked`. The claim has no document connection, and the sender gets no reply.

Text from a linked sender without a file gets the `whatsapp_receipt_missing`
reply, even when the text looks like a link code. The owner can unlink through
`DELETE /api/v1/whatsapp/link`. For an unlinked sender, the webhook looks up
at most four code-shaped tokens (eight characters from the code alphabet) by
digest. A code can receive a linked or expired-code reply, at most once per
Santo Domingo day. Other unlinked text is silent.

- GET `/api/v1/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=…&hub.challenge=…`
  answers 200 `text/plain` with the challenge when the verify token matches,
  else 403 `whatsapp_webhook_verification_failed`.
- POST `/api/v1/webhooks/whatsapp` takes no session. `X-Hub-Signature-256`
  must be `sha256=` HMAC-SHA256 of the raw body under the app secret, checked
  in constant time before parsing: else 401 `whatsapp_webhook_rejected`. A body
  over 512 KiB is 413 `whatsapp_webhook_too_large`; a signed body that is not
  a WhatsApp `messages` change is 400 `whatsapp_webhook_invalid`. With
  intake off, the route answers 404 `whatsapp_unavailable` before a claim.
  The request claims each message, checks its sender link and saves accepted
  media in the sender's default Business. When the sender is still linked and
  Business reading is on, the read job and captured claim commit together.
  The webhook then acknowledges the sender. With reading off, the file waits
  saved and unread. Media and ordinary text from an unlinked sender settle
  silently. Code-shaped text can receive one link-flow reply per
  Santo Domingo day. The API answers 200 `{received: true}` after processing.
  A settled replay returns 200 without repeating work. A live claim or an
  interrupted request returns 503 `whatsapp_webhook_retry` when a response
  is possible. Redelivery can reclaim a lapsed lease.
  The document worker reads queued files and sends due grouped failure replies.
  Post-read replies are off until W11. The webhook query string is redacted
  from access logs.
- GET `/api/v1/whatsapp/held-files` returns the signed-in sender's pending files,
  newest first. Each row includes `id`, `reason`, `reading`, `held_at`, `expires_at`,
  `media_type` and a relative `preview_url`. The expiration is seven days after
  receipt. `receiving_businesses` contains the current eligible destinations with
  their `space_id` and `name`. A sender can recover files after unlinking.
- GET `/api/v1/whatsapp/held-files/{held_id}/preview` serves a PDF or a
  metadata-free JPEG to the sender while the file is held. An unknown, assigned,
  expired or other sender's file returns 404 `held_file_unavailable`. Listing
  and preview use `Cache-Control: private, no-store`. Preview leaves the
  draft, extraction job and read budget unchanged.
- POST `/api/v1/whatsapp/held-files/{held_id}/assign` takes `{business_id}`.
  Adoption rechecks the sender's grant and returns 204 after the file reaches
  the selected Business. A completed read travels with the file. A held read
  that was cut off travels too: the file lands `needs_attention` with
  `document_answer_cut_off` and is not read again. Its original
  charge moves to the Business in the same transaction when capacity permits.
  At the Business limit the sender retains the charge. A lost grant returns
  403 `business_permission_denied` and a read in progress returns 409
  `document_busy`. Retrying a completed assignment to the same eligible
  Business returns 204. A different eligible destination for that file
  returns 409 `held_file_already_assigned`.
- POST `/api/v1/whatsapp/link-codes` (registered-only) takes `{language, disclosure_token}`.
  The token must match the notice returned for this person and language. A stale
  notice returns 409 `whatsapp_consent_disclosure_stale`. Success returns 201
  `{code, message_text, expires_at, wa_me_url, qr_data_url}`. The PNG data URL
  encodes the same one-tap link. Both URLs are null without a display number. The link the code creates keeps
  that language for every WhatsApp reply. The code is single use, lives
  10 minutes and replaces any unused code for that person. When they send
  the code, they must still hold `prepare` in an open Business. The signed
  sender number replaces the person's previous number only after that check.
  `message_text` is `CUADRAO <code>`; `wa_me_url` is null until
  `CUADRAO_WHATSAPP_DISPLAY_PHONE_NUMBER` is set. Five codes per 10 minutes, then
  429 `whatsapp_link_code_rate_limited`.
- GET `/api/v1/whatsapp/link` takes a `language` query parameter (`es-419` by
  default, or `en`). It returns the localized consent notice in `disclosure` and
  its `disclosure_token`. The panel shows the returned text and sends the token
  when the person requests a code. Redeeming the code records that exact text
  on the new link's consent row. The response also includes `linked`, `last4`, `linked_at`,
  `reply_language`, `receiving_businesses` (each with `space_id`, `name` and its fiscal profile’s
  `tax_id: {type, value}`, only for Businesses where this sender can upload and reading is active),
  and `held_count` for the signed-in person. An active link or held file keeps this account panel available
  after the person loses their last prepare grant. A preparer whose Businesses still
  need setup receives an empty list. A link-code request with no eligible
  Business returns 409 `whatsapp_setup_required`.
- DELETE `/api/v1/whatsapp/link` revokes the signed-in person's active link and
  every unused code, and answers 204, also when nothing was linked. It is never
  gated: it works with the Business pilot, intake or the document surface off,
  and before a space exists, so a person can always unlink. With intake off it
  writes the WhatsApp tables directly. It answers 503 `whatsapp_link_unavailable`
  only when Postgres cannot be reached; in memory mode without intake nothing
  holds a link and it answers 204. Unauthenticated calls answer 401.

The webhook handles linked text directly, including when the legacy Business
agent switch is enabled. Unlinking through `DELETE /api/v1/whatsapp/link` always
ends the receipt-reading permission.

Replies are sent only when `CUADRAO_WHATSAPP_OUTBOUND_ENABLED` is true, always as
a free-form answer to the person's own message, in one language: the sender
link's `reply_language`, or Spanish for a sender with no active link. A new message
whose bytes the owner's inbox already holds gets the duplicate reply. A message whose WhatsApp
timestamp is more than 24 hours old is still captured but gets no reply, so
nothing is sent outside the service window.

#### Linked-number consent for held reads

Pressing the link button accepts the notice displayed for the current language.
The active link is that consent. A file from a linked number is read when at
least one Business it can go to has an RNC or cédula and automatic reading on,
within the read limit. The link's consent record keeps the notice the person
accepted and the reading route in use when the number linked. Reads never
compare them with today's notice or route, so a new notice or reading model
does not stop reading. Unlinking ends the consent. A file that arrived on an
earlier link is not read after that link ends.
Business automatic reading continues to use the Business’s own receipt-reading consent.

### Business accepted dates (#2175, part 1)

`src/argus/domain/business/accepted_dates.py` owns acceptance at fresh input:
`PastBusinessDate` accepts the inclusive interval from ten calendar years before
`ledger.today()` through that Dominican day. The leap-day floor clamps to
February 28. `DueDate` uses the same floor with no future ceiling. Query filters
are not record input and keep their existing behavior.

Receipt fact patches and typed purchases, settlement updates, invoice writes
and normalized bank imports use these types. Fiscal reviews accept date shapes
at the request boundary, then compare payment/withholding dates with the stored
declaration inside the authorized review transaction. Only changed values use
the accepted range; clearing a date is allowed. Both full fiscal reviews and
partial purchase reviews preserve unchanged legacy dates when other fields are
edited. Internal previews likewise retain saved declarations without validating
them as fresh input.
Stored declarations, QR evidence, read purchases and response projections remain
readable even when an old date would no longer be accepted as fresh input.
`covered_through` is a derived response value, not a writable date field.

| Refusal code | Meaning | Metadata |
| --- | --- | --- |
| `business_date_after_today` | A past-event date is later than the Dominican day. | `min_date`, `today` |
| `business_date_before_minimum` | A date precedes the accepted floor. | `min_date`, `today` |

Request validation returns HTTP 422 with the code in
`context.errors[].type`, the field path in `loc`, and bounds in `ctx`.
Bank import and changed fiscal-date refusals carry the code and
`context.{field,min_date,today}`. Fiscal refusal metadata is retained in the
action receipt, including an idempotent replay.
The web renders those bounds; it does not calculate another rolling range.
The two locale files own the refusal sentences.

An out-of-range receipt read remains evidence on the draft. Its `occurred_on`
blocker carries the same code and `min_date`/`today`, and its list anchor is null.
The dossier asks for correction and retains the upload-year shortcut. Approval
requires that correction; the read itself succeeds. No extraction prompt changes.
Amounts remain outside this change (#2176).

### Business document deletion and restore

`POST /business/drafts/{draft_id}/delete` and
`POST /business/drafts/{draft_id}/restore` require `Idempotency-Key` and the
`approve` permission held by Dueño and Admin. The identifier is a draft
UUID or the receipt connection UUID already used by the Bandeja when no draft
exists. No body is required. Both return `{document_id, deleted,
inbox_counts}` and `Cache-Control: no-store`. `inbox_counts` is the
`ReceiptActivityCounts` object `GET /business/receipt-activity` returns, read
after the action from the same function, so the web shows the new counts from
this answer and needs no second read. The counts are read when the answer is
made. A soft-delete reply includes `purge_at`, the server's restore deadline.
A replay of that delete returns the original deadline; restore and permanent
delete omit the field. An accepted record's delete or restore also returns `registros_count`,
the count of all current Registros rows in the selected Business. It matches
`matching_count` for an unfiltered `POST /business/reports/query`.
A repeat of the same key returns the saved outcome with current counts.
Reusing the key for another action or document returns 409 `business_action_conflict`.

A member with `approve` may delete an open draft, an unlinked accepted Business record, or
a document without a draft that has finished reading. Delete returns 422
`business_document_linked` for an accepted record linked to a refund, credit
note, settlement or active bank match. Other ineligible states return 422
`business_document_not_open`. A read in progress returns 422
`business_document_reading`. A member without `approve` receives 403 `business_permission_denied`.

Restore requires a deletion marker. A missing marker returns 422
`business_document_not_deleted`. At `purge_at`, restore returns 422
`business_document_restore_expired` until the worker purges the document.
After purge, delete and restore return 404 `business_document_purged`.
During the restore window, an accepted record keeps its comprobante reserved.
An attempt to approve another purchase or sale with that identity gets the
existing duplicate-comprobante error.

Receipt summary, detail and dossier responses expose `deleted`,
`delete_available` and `restore_available`. Registros reads `delete_available`
from the accepted record's dossier. The deletion metadata contains
`actor: {actor_id, display_name, email, shown_as}` (named live for the reader, as in the dossier), `at`, `key`, and `previous_state: {state, group}`,
plus `reason: "duplicate"` when the actor deleted it as a duplicate (absent
for a plain delete).
The previous group is `attention` or `listo` for a Bandeja row and null for an accepted
record. For several generic read candidates, `previous_state.events` retains their IDs and prior states for
restore under the document's one marker. Server availability uses the
current permission and document state: a document being read or being approved
is not available. Row trash follows `delete_available` in every group but
`listo`, a read the read limit holds included; an eligible `listo` document is
deleted from its review menu.

The Bandeja adds the server group `eliminados` and
`bandeja_eliminados_count`. `GET /business/captures?view=eliminados` returns
deleted standalone typed documents with the same metadata and availability.
`limit` and a nonnegative `offset` page this feed in stable newest-first order;
`has_more` reports whether another page exists. Eliminados loads all pages so
search and restore also reach older deleted documents.
Notes attached to a receipt remain part of that receipt and are not counted
again. Deleted documents leave every other Bandeja group,
its Inicio counts, and month-close pending work. Deleting an accepted record
also removes its money from period totals, Registros, Inicio, and exports,
including the 606 and 607. Restore brings back the same money activity and
document facts. The delete confirmation points to Eliminados for restoration.
Eliminados shows the deadline from each document’s `purge_at` and offers
restore when `restore_available` is true.

An exact-byte repeat upload returns the existing deleted document with its
deletion metadata and restore availability. It neither creates another item
nor restores the existing one. Activity records `delete_document` and
`restore_document` through the action ledger. Their links open Eliminados and
the restored document respectively.

### Business document purge

A deleted document stays in Eliminados for 7 calendar days, then the server
purges it for good. The deletion metadata adds a read-only `purge_at`, which
is the deletion `at` plus 7 days; the stored marker does not hold it.

`POST /business/drafts/{draft_id}/purge` purges one deleted document at once.
It requires `Idempotency-Key`, the `approve` permission and a person
actor, takes no body, and returns `{document_id, deleted: true,
inbox_counts}` with `Cache-Control: no-store`; `inbox_counts` is the same
object delete and restore return. The identifier rules match delete and restore. A
document outside Eliminados returns 422 `business_document_not_deleted`;
shared attachments return 422 `business_document_ambiguous`; a Business whose
owner account is being deleted or whose files are being moved returns 422
`business_document_purge_busy`. A repeat with the same key returns the saved
outcome. A purge of an already purged document returns 200 and changes
nothing, so the button and the expiry can race safely.

A purge removes the stored file, the read, the draft with its revisions,
questions and source links, and the draft's own message sources. A message
source that another draft also uses stays. Purging an accepted record also
erases its reversed activity and its own money records and revisions.
The Activity entries stay. A purge
by a member adds `purge_document` and the expiry adds `expire_document` with
the Cuadrao actor; neither names the document or links to it. Older entries
of the purged document keep their `object` with `purged: true` and `label:
null`, so the client says "un documento" and opens nothing. After the purge every
document route answers its usual not-found error, and delete and restore
answer 404 `business_document_purged`.

The database part runs in one transaction and records the purge with the
stored objects still to erase. The objects are then erased; when Storage fails,
the record keeps them and the next expiry run finishes the erase. The expiry
is a step of the documents worker's purge pass, which runs the document purges
at most once a day, with extraction on or off. The cadence is the default of
`purge_every_seconds` in `src/argus/domain/ingestion/documents/config.py`.
`CUADRAO_DOCUMENT_PURGE_EVERY_SECONDS` overrides it, 0 turns the pass off,
and no hosted file sets it. Each run finishes left-over erases, then purges
deleted documents older than 7 days in batches of 25, at most 500 per run.

### Business guide cards

`GET /api/v1/me` returns `dismissed_guide_cards`: the IDs of the guide cards
the signed-in person dismissed, in card ID order. It is `null` when the server
could not read them; `/me` still answers, and the web then shows no guide.
`PATCH /api/v1/me` and `PUT /api/v1/me/photo` return the same field; other
responses with this shape return `null`. There is no per-card read.
`POST /api/v1/business/guide-cards/{card_id}/dismiss` takes no body. After a
dismissal commits, it returns `{dismissed: true}`. Repeating the request keeps
the first dismissal time.

The card IDs are `actividad-intro`, `bandeja-intro`, `exportar-guardar` and `registros-intro`. An unknown ID returns 422. The preference
follows the registered person across Businesses and sessions. The server takes
the person ID from the session and ignores `X-Business-Grant` for the dismiss
route. Its response uses `Cache-Control: no-store`. If storage is unavailable,
it returns 503 `business_guide_unavailable` with a request reference.

### Business receipt automatic reading and attention

A member with `approve` can enable or disable scope version 3 `business_receipt_reading` for email, WhatsApp and upload together. The server stores the consenting member's identity, Business, consent generation and acceptance time. Existing WhatsApp consent does not satisfy it. Turning reading off revokes that generation and prevents new dispatch and result use. Receipt intake still saves the source unread. Reading never approves financial records.

`GET /business/workspace?language=en|es-419` returns the setting and disclosure in `receipt_reading`. Its `can_change` field reflects the caller's `approve` permission. The disclosure is the one sentence the Recepción card shows under its title, and the web shows it as the server sends it. The web also shows it once, under the reading row of the upload panel, the Bandeja and the dossier, before the first enable, while `consented_at` is null. For a Business with an earlier consent the row enables reading without showing it again: it sends the current `disclosure_token`, and the server stores the current words as the new generation's record. `DISCLOSURES` in `src/argus/domain/business/receipt_consent.py` owns its words. A new scope version is required when the processing changes; scope 3 names invoices, receipts and PDFs. The consent stores the scope version, configured route and exact words shown as its acceptance record. `enabled` requires an active consent generation from a member with live approval authority. A change of model, gateway, scope version or disclosure keeps reading on with the same consent ID and never asks for consent again. An accepted ownership transfer or loss of the consenting person's approval authority ends that generation. A member with `approve` can enable reading again. `POST /business/receipt-reading` takes `{enabled,scope_version,disclosure_token,language}` and `Idempotency-Key` from a member with `approve`. `scope_version` is the version in `receipt_reading` (3); any other version is refused with 422 `business_receipt_consent_changed`. The displayed disclosure and current processor/model route bind acceptance. Every enable, no-op enable and disable command is replay-safe; a delayed command cannot reverse a later choice. Enable queues saved unread receipts with no prior failure or extraction under the newly accepted generation. Failed and provider-unknown outcomes require explicit recovery. The existing document job and preparation binding remain the only reader. Email originals with attached receipt files provide context and are not read or counted twice.

The stored setting is the only consent for a Business read, on every path: web upload, the legacy `/prepare`, email, WhatsApp, and the reader (`python -m workflows.document_worker`). A receipt is queued under the setting's current generation and read only while that generation is still on. Each read asks again before it reads the source and again just before the provider call; a setting turned off in between leaves the receipt `saved`, unread, with no provider call. A reader built without the setting never reads a Business receipt. `X-Extraction-Consent` on `POST /business/receipts` is ignored for every caller, owner or grantee: the receipt is `queued` while the setting is on and `saved` while it is off.

Receipt summary/detail add `activity:{state,unread,completion_cursor}` after canonical Business draft overlay. State is `saved_unread|reading|ready|read_failed|blocked|inactive`; blocked is reserved for a security denial. `GET /business/receipt-activity` returns server `reading_count`, `unread_count`, `presentation:working|unread|none`, `pending_review_count`, `ready_to_review_count`, `bandeja_listo_count`, `bandeja_attention_count`, `bandeja_eliminados_count` and `por_igualar_count`. A saved receipt counts as unread until this person opens it. A completed read has a new cursor and counts as unread until opened. Security-blocked receipts and context originals do not count. Existing completions before the migration baseline start read. A new completion on an older receipt is unread.

The Bandeja's counts each have one meaning and one name. `unread_count` is new activity this person has not opened; the web shows it as the badge's activity dot, never as the Bandeja number. `pending_review_count` is every row the Bandeja lists, opened or not: each receipt that is neither `confirmed` nor `dismissed` and is not an email original, plus each draft awaiting review (`open` or `accepting`) with a saved note and no receipt source (the drafts `GET /business/captures?view=inbox` lists), plus each email the caller may read whose `standing` is not null, while email receiving is available (see email deliveries). `reading_count` also counts each email whose `standing` is `reading`, and `presentation` is `working` while any receipt or email is being read. An email's `standing` is `null` when it is no row of its own: it saved a new file (one no earlier email and no earlier upload brought), so that receipt is the row; it saved its own text as the original and no attachment, so that original is the row; or it settled with every saved file a repeat and nothing refused. Otherwise it is `reading` while the delivery is `received` or `processing` or any part is `pending`, and `no_receipt` once it settled and it is `rejected`, has no parts, or has a refused part. Mail from a blocked sender is `no_receipt`. Once a retry saves a new file, the email stops counting and that receipt counts instead, so nothing counts twice. `ready_to_review_count` is the "por revisar" number, the web's `porRevisar` rule: each receipt that is not `confirmed`, not `dismissed`, not an email original, not still being read (`queued`, `preparing`, `read_pending`, or `activity.state` `reading`) and whose `attention` is not `unreadable`, plus each draft awaiting review (`open` or `accepting`) with a saved note and no receipt source, one per draft. An email never counts here, whatever its `standing`. `por_igualar_count` is the Transacciones "Por igualar" number: every bank movement whose state is `sugerencia` or `falta_comprobante` plus every `sin_movimiento` document, from any period, by the movements read rule (`docs/contracts/business-bank-matching.md`). It is null while bank matching is off. `GET /business/email/deliveries`, `/{id}` and `/inbox` return `standing` on each delivery. `GET /business/receipts` returns the same object as `activity` for either view, and `GET /business/overview` returns the same `ready_to_review_count` from the same server projection. The sidebar badge and the Resumen's "En tu bandeja" render `pending_review_count`. An unknown count renders no number, never 0. The in-memory app keeps no notes and counts none. Each receipt item of `GET /business/receipts` (either view) and of `GET /business/receipts/{id}` carries `bandeja: {por_revisar, con_problema, leyendo}`, its membership in three buckets: `por_revisar` is the `ready_to_review_count` rule for that receipt, `con_problema` is true while the receipt is `needs_attention` and no count sums it, `leyendo` is the `reading_count` rule (its `activity.state` is `reading`). A `confirmed` or `dismissed` receipt and an email original have all three false. So `ready_to_review_count` equals the receipts flagged `por_revisar` plus the notes, and `reading_count` the receipts flagged `leyendo` plus the `reading` emails. The web renders the flags; it does not recompute them. `ReceiptActivityCounts` also carries `confirmed_count` and `dismissed_count`, the receipts that left the Bandeja each way (never the email original), counted over every receipt of the Business whichever `view` is read, so `view=inbox` says what it does not list and the web needs no second fetch of `view=all`.

One server module, `bandeja_group`, puts each Bandeja row in one group and gives it one label. Each receipt item of `GET /business/receipts` (either view) and of `GET /business/receipts/{id}`, each note of `GET /business/captures` and each delivery of `GET /business/email/deliveries`, `/{id}` and `/inbox` carries `bandeja_group: {group, reason, label, draft_id, version}`. `group` is `listo`, `attention`, `reading` or `eliminados`; it is null for a `confirmed` receipt, an unmarked `dismissed` receipt and an email original. A dismissed receipt with `resolution.deleted` belongs to `eliminados` and does not enter the open groups or counts. A `dismissed` receipt with no deleted mark is a legacy import's: it has no label and `GET /business/receipts` does not list it in either view, while `dismissed_count` still counts it. A receipt row is in `reading` while its own read is pending, while another original receipt on its open draft is being read, or while the Business read limit holds its read (`attention` `read_budget_day` or `read_budget_month`), and its `reason` is `reading`; a failed read is `attention`. A receipt whose one draft is being approved (`accepting`) is `listo` with null `draft_id` and `version`, so it shows as ready and a list approval cannot name it; naming it anyway is refused with `business_draft_not_open`. `reason` is null for `listo` and otherwise one word, and the first gap below names it. `draft_id` and `version` are what an approval of this row names; they are null while the row has no open draft.

`label` is the one word the Bandeja list shows, from `bandeja_group.bandeja_label`, and the web renders it without a rule of its own:

| `label` | The row |
| --- | --- |
| `reading` | `group` is `reading`: a read that runs or will run, a read the read limit holds, or an email whose `standing` is `reading` |
| `cant_read` | `group` is `attention` and `reason` is `unreadable`, `ai_unavailable`, `interrupted`, `outcome_unknown`, `source_unavailable`, `read_deadline_passed`, `answer_cut_off` or `not_a_receipt` |
| `needs_attention` | every other `attention` row, an open note and an email whose `standing` is `no_receipt` included |
| `ready` | `group` is `listo`, a receipt or a note being approved included |
| `accepted` | a `confirmed` receipt, or a note whose draft is `accepted` |
| null | an `eliminados` row, an unmarked `dismissed` one, an email original, and an email that is no row of its own |

A note is `attention` with `reason` `not_read` while its draft is `open`, `listo` while it is `accepting`, and has no group once it is `accepted`. An email's group follows its `standing`: `reading` is the `reading` group, `no_receipt` is `attention` with a null `reason` (its cause is `no_receipt_reason`), and a null `standing` has no group. The existing `bandeja`, `status` and `attention` fields keep their meaning.

A receipt is `listo` only when the server confirms all of these, in this order:

| Condition | `reason` when it fails |
| --- | --- |
| The read finished | `reading` while a read runs or will run; `not_read` for a saved receipt nobody read; `attention`'s own word (such as `unreadable` or `ai_unavailable`) for a failed read; `check_details` for a read that left an issue, a receipt on several drafts, or a draft with several attachments |
| One purchase | `several_purchases`, `no_purchase_found` |
| No duplicate | `duplicate`, for a possible repeat no person settled, or another open, accepting or accepted purchase with the same supplier RNC and comprobante |
| Not a credit note | `credit_note` for a refund or a B04 or E34 number |
| The other party, date, total and currency | `missing_merchant` for a purchase with no supplier, `missing_client` for a sale with no client, `missing_date`, `missing_amount`, `missing_currency`. A sale on a consumer-final comprobante (B02 or E32, `fiscal_identity.consumer_final`) under the DGII limit names no client and is not held for one; from the limit up it is held like any other sale, by the rule the 607 export applies (`fiscal_identity.client_required`) |
| An issue date whose year is likely | `check_details`, for a year to check: the reader wrote the date (origin `extracted`) and its year is not the upload year |
| A comprobante, unless a person said there is none | `sin_comprobante`, for a record a person stated has no comprobante fiscal (`sin_comprobante` true), in place of the `missing_rnc` and `missing_ncf` a read gap gives. Such a record stays in `attention` and is accepted alone, over that gap |
| An RNC or cédula with a valid check digit | `missing_rnc`, except on a consumer-final sale under the DGII limit; `invalid_rnc` when it is not 9 or 11 digits, or its check digit fails and the DGII register does not list it, the rule the 606 export applies |
| A valid NCF or e-CF | `missing_ncf`; `invalid_ncf`; `ecf_check_failed` for a failed check on the e-CF or its QR, or a file that names an e-CF the record does not hold |
| ITBIS | `missing_itbis` |
| No other review flag | `review_flag`, for a warning such as `itbis_high`. A flag an earlier row names (`rnc_check_digit`, `ncf_malformed`) is that row's gap alone |
| Nothing else blocks approval | `blocked`, such as an open question. A possible repeat is `duplicate` alone |
| A verified sender, if it came by email | `unverified_sender` |

The upload year is the year, on the Business calendar (America/Santo_Domingo), when the record's first file or message reached the Business. A date from the QR (`qr_decoded`) or from a person is never a year to check, so a person's edit of the date ends it. `bandeja_group.year_to_check` owns the rule. The dossier carries its two answers, `upload_year` (null with no source) and `year_to_check`. The review calendar offers the date in the upload year exactly when `year_to_check` is true and the date field holds no edit; the web compares no years. Both fields are excluded from the model-facing dossier.

`BusinessDossier` carries the same standing for its one record. `bandeja_group: {group, reason, label}` holds the three values the rule above gives the row of a receipt linked to this draft alone; the dossier's own `draft_id` and `version` name the record. An `accepted` record has a null `group` and `reason` and the `label` `accepted`. A record being approved is `listo` with `ready`, a deleted record is `eliminados` with a null `label`, and a record whose receipt is being read is `reading`. `listo_gaps` lists each distinct reason once, in the rule's order, when `group` is `attention`, and is empty for every other record. `confirmable` lists the subset the person may accept over, in that same order, as defined by `bandeja_group.RULE`. For a record in attention, `reason` is always one of its gaps: it is the first gap, except that a possible repeat no person settled shows `duplicate` before an earlier gap, as the list does. `bandeja_group.group_of` and `bandeja_group.listo_gaps` own both values, and the web renders them without a rule of its own. The dossier's `blockers` still decide `approval_available`; they are not the Listos gaps.

The dossier's `missing` lists the accepted record's Registros reason codes in the order returned by `readiness()`. A draft or a complete record has an empty list. For each code in `missing` or `listo_gaps`, `reasons[code]` gives the registry's `field` (null when there is no single field to fix) and `words` (the locale key).

`BusinessDossier.rnc_registry_status` is what the DGII register says of the supplier RNC or cédula the record holds. The dossier uses one answer from `DgiiRncRegistry.read` for both the status and the check-digit flag. A listed number clears the flag. SQL verification gives an active number the status `verificado`. For other listed numbers, `RncRecord.mapped` returns `suspendido`, `dado_de_baja`, `cese_temporal`, `anulado`, `rechazado`, or `desconocido` when the publisher text has no matching status. `not_found` is a number the loaded register does not list; it is never `desconocido`. The field is null when the record holds no RNC or no register is loaded, so the web then shows no register status. The read is not behind `CUADRAO_BUSINESS_SUPPLIER_FAST_PATH_ENABLED`. The three fields are excluded from the model-facing dossier.

A Venta, a receipt marked Personal and one in a foreign currency are `listo` when nothing above fails, and a list approval records a Venta with its own approval (`record_income`). Every other open receipt is `attention`, except one in `reading`, which is in neither tab until its read settles. A group decides nothing by itself: no read, worker, model or schedule approves.

A single accept (`POST /business/drafts/{draft_id}/approve`, every action) follows the same rule, read again in the transaction that claims the draft. A `listo` record is accepted as it is. A record in `attention` is accepted only when a person may accept over every gap in `listo_gaps` and the request names each one in `accept_gaps`. Every other accept is refused with 422 `not_listo`, and `context` carries `gaps` (every gap, in the rule's order; the group's `reason` alone for a record that is not in `attention`) and `confirmable` (the ones a person may accept over). Aceptar opens the dossier header’s problem list. It offers acceptance only when every gap is confirmable and the dossier supplies an available approval action. Otherwise it explains which problems need attention. Opening the list from the header shows the same rows without an approval action. The approval names those gaps in `accept_gaps`. After a `not_listo` refusal the list shows the gaps and confirmable subset from the response. A new approval uses a new idempotency key. A name whose gap is gone is ignored. The stored approve command keeps `accept_gaps`, so the decision is in the action receipt. A refusal that has its own code keeps it and comes first: a blocker's code (such as `fact_required`, `possible_duplicate` or `business_questions_unresolved`), `duplicate_comprobante`, and 403 `email_sender_unauthorized`. `approve-listos` takes no `accept_gaps`, so a list never takes a record with a gap.

`bandeja_group.RULE` owns which gaps a person may accept over (`bandeja_group.CONFIRMABLE`), and `bandeja_group.refusing` owns the decision:

| `reason` | A person may accept over it | Why |
| --- | --- | --- |
| `not_read` | yes | The record has no document: a person wrote its facts, and no edit adds a read |
| `check_details` | yes | The server could not confirm the read or the year, and the person's own look settles it |
| `several_purchases` | yes | The person chose the purchase this record is, and settles the rest after it is recorded |
| `no_purchase_found` | no | The record has no amount |
| `duplicate` | yes | Another open record holds the same comprobante. The second accept is still refused with `duplicate_comprobante`, and a possible repeat no person settled is still refused by its blocker, `possible_duplicate` |
| `credit_note` | yes | A credit note is never Listos by its kind, and a person records it alone |
| `missing_date`, `missing_amount`, `missing_currency` | no | The money record cannot be written without them |
| `sin_comprobante` | yes | A person stated there is no comprobante, and the DGII packet leaves the record out |
| `missing_merchant`, `missing_client`, `missing_rnc`, `missing_ncf`, `missing_itbis` | yes | Data the document may not carry; the record is written without it |
| `invalid_rnc`, `invalid_ncf` | yes | A number to look at again, stored exactly as read; the 606 export still refuses it |
| `ecf_check_failed` | yes | A failed check on the e-CF that no edit of the record clears |
| `review_flag` | yes | A warning, such as `itbis_high` or `amounts_mismatch` |
| `blocked` | no | Something else refuses the approval, with its own code |
| `unverified_sender` | no | A security gate: the sender is authorized first |

`ReceiptActivityCounts` also carries `bandeja_listo_count` and `bandeja_attention_count`, the Bandeja's Listos and Por resolver tabs. `bandeja_listo_count` equals the rows whose `bandeja_group.group` is `listo`, a note being approved included. `bandeja_attention_count` is every other row the Bandeja lists outside the `reading` group: receipts in `attention`, open notes, and emails whose `standing` is `no_receipt`. A receipt with `bandeja_group.group` `reading` (and `reason` `reading`) and an email whose `standing` is `reading` are in neither number and show only on Todos. `reading_count` counts those being read now. A receipt the read limit holds is in the `reading` group and nothing is reading it, so `reading_count` and `presentation` leave it out and only `pending_review_count` counts it: the two tabs plus `reading_count` plus the held receipts sum to `pending_review_count`. `ready_to_review_count` keeps its own rule and still counts a held receipt. A failed read is in `attention`. `GET /business/receipt-activity`, the `activity` of `GET /business/receipts` and `GET /business/overview` return the same pair, from one function. Bandeja, Inicio and the sidebar render this pair and no other count for these two tabs. `ready_to_review_count` stays the "por revisar" number. `overview.needs_review` of `POST /business/reports/query` is a different count: the records of a period that have an approval blocker, for the Registros card.

`POST /business/receipts/{receipt_id}/read` takes `{completion_cursor}` and returns current activity under the caller's live read grant. Only the current server cursor advances that person's boundary. A stale cursor leaves newer content unread. Seeing is separate for each person and Business. GET, opening a panel and seen mutations never change financial records or list ordering. Automatic web acknowledgement requires hydrated saved or ready content intersecting the visible, focused record viewport. Explicit mark read is also supported.

The web discovers arrivals every 15 seconds while Inbox is visible and polls every 5 seconds while reading is known or files upload. Hidden and unmounted views stop polling. Requests are scoped to the selected Business. One row marker shows a reading ring or an unread dot. The sidebar badge and collapsed icon share the server projection.

### Business bank matching (default-off)

Bank tables are server-only. A client reads or writes through these HTTP routes,
which check its live Business grant and lock that grant and Business until all
bank reads and writes finish. Closure, grant expiry or revocation, issuer loss,
and anonymous identity deny access. A bound financial account must belong to the
same Business and its record custodian (`spaces.created_by`), which can differ
from its current owner after a transfer. An existing invalid binding is retained
but bank reads and imports refuse it with the existing `account_not_in_space`
error. The shared bank count refuses an invalid binding with the existing
`business_record_not_found` outcome instead of reporting zero. HTTP request and
response shapes are unchanged.

Statement import, suggested matches, the unmatched charge count, the Transacciones movements read (`GET /business/bank/movements`: every line of a period with a server-owned state, the documents with no movement, totals per currency, the period's counts across currencies, and an optional `currency` filter that reports how many rows the other currencies hold), and the decisions on a line (igualar, which also writes the document's cobrado or pagado; desigualar, which restores it; decline; no lleva comprobante) for one Business space. The route shapes, statuses, errors, and UI string keys live in `docs/contracts/business-bank-matching.md`. The switch is off unless the Business pilot is on and `CUADRAO_BUSINESS_BANK_MATCHING_ENABLED` is true. While off, the routes answer 404.

### Business pilot (default-off)

#### Hosted Business contract foundation (October 10, 2026)

This assigned contract is implemented as domain types under
`argus.domain.business.contracts` and persistence migration
`20261010223000_business_contract_foundation.sql`. It does not claim that the
handlers, agent declarations, WhatsApp worker or web wiring below are delivered.
The existing pilot behavior remains documented after this section. The hosted
adapter must adopt this contract before exposing the new flow.

The canonical draft is `financial_import_events`. Its `resolution.business`
contains `{schema_version: 1, facts: BusinessFacts}`. No other table owns current
facts. Every fact is `known` with a typed value, origin, verification flag and
source IDs, or explicitly `unknown`/`owner_does_not_know` with null value and
`verified: false`. An explicit unknown masks older extraction in every legacy
projection. Only currency may default, to DOP with `origin: default` and
`verified: false`. There is no default activity date, account, kind or fiscal
treatment. Exact money values cross the wire as decimal strings.

The existing recording flow supports expense approval. The M1 income extension
adds the human-only `ApproveIncome` request `{version, action: "record_income"}`
and server `IncomeApprovalCommand` `{action: "approve_income", draft_id, request}`.
Its version is an exact positive JSON integer; booleans, strings and floats are
rejected. It belongs only to the human command union, never `BusinessAction` or
`TurnPlan`. Both commands use the same existing
`POST /business/drafts/{draft_id}/approve`, with an `action`-discriminated
`ApproveExpense | ApproveIncome` body (`record_expense` or `record_income`).
Handler, readiness and MoneyService adoption are separate Actions work until
verified. `record_expense` retains its existing wire behavior
and cannot approve an income draft; `record_income` cannot approve an expense.
Income is never coerced to expense. Other kinds remain draft proposals.

Income approval uses the current canonical facts, original sources and exact
reviewed revision, with the same live named `approve` grant and human provenance.
Readiness requires known income kind, positive amount, currency and activity
date. A receiving account is optional: one a person states must be an eligible
Business account belonging to that client, and with none the income records with
no account and no funding (see below). Other unknown material facts remain
blockers; no account, category, income source, receipt or allocation is invented.
Existing Business allocation and unresolved-question checks still apply.
`owner_funds` cannot fund income.
An expense category is not silently relabeled as an income source; the sole
MoneyService validates applicable fields and receiving-account eligibility.
The command contains no replacement facts, account or caller authority.

Income receipts preserve the existing scoped key/hash/result contract. Replay
uses the same original actor/grant/issuer, target and revision; drift conflicts,
revocation denies, and a concurrent edit remains stale. The permission/version
check and acceptance claim commit before the canonical MoneyService effect;
recovery uses the persisted request/key, with no second ledger or blind retry
of an unknown effect.
`funding={kind: owner_funds}` records one expense only after human approval. It
must not debit a Business bank account or decide whether capital or debt is owed.

Approval needs no account and no payment answer. `funding` is a `fact_required`
blocker only for a refund and for a document with a credit note number (B04 or
E34), and `business_share` for nothing; a `partial` share stays refused with
`business_allocation_unsupported`. Any other expense or income whose
`funding` is `unknown` or `owner_does_not_know` records one row with a null
`account_id` and a null `funding`. It moves no account and states nothing about
who paid. It is `pendiente` until a person marks it through
`PATCH /business/month-close/documents/{activity_id}`, which needs a method and
no account. A record with no account is never a refund candidate, and a refund
that names one answers 422
`recorded_correction_unsupported`. An open funding question still blocks with
`business_questions_unresolved`, as every open question does.

`POST /business/drafts/approve-listos` lets a member with `approve` accept a named list
of Listos receipts. It takes `{items: [{draft_id, version}]}` and an
`Idempotency-Key`, and the versions are the ones `bandeja_group` listed. A list
holds at most 50 items, each draft once. Each item is its own approval, run in
turn, so a longer selection is sent as several requests. An empty list, a longer
list or a repeated draft answers 422 `validation_error` and approves nothing. A
missing key answers 400 `idempotency_key_required`. A caller without `approve`
answers 403 `business_permission_denied` before any item runs.

The answer is 200 with `{results: [{draft_id, outcome, code, activity_id,
existing_record_id}], inbox_counts}`, one result per item in the order named.
`inbox_counts` is the `ReceiptActivityCounts` object
`GET /business/receipt-activity` returns, read after every item ran; a replay
returns the counts of now. `outcome` is
`applied`, `refused` or `outcome_unknown`. A partial failure leaves the rest:
every item runs whatever the one before it answered, and a refused receipt stays
open. Each item runs `record_expense` on the same approval path as
`POST /business/drafts/{draft_id}/approve`, in its own transactions, and leaves
the same per-record trail: its own action receipt, revision and activity row.
Each item's key comes from the request key and its draft. Replaying the request,
or part of it, returns each item's stored answer and never posts money twice.
The same key with another version is `refused` with `business_action_conflict`,
and an `outcome_unknown` item settles on replay.

The transaction that claims a draft reads the Listos rule again. An edited
receipt is `refused` with `stale_version`. A receipt that is no longer Listos with
its version unchanged, such as a sender no longer authorized, is `refused` with
`not_listo`; its row says why. Other refusals keep the single approval's codes,
such as `duplicate_comprobante` with `existing_record_id`. A draft of another
Business or an unknown id is `refused` with `business_record_not_found` and leaves
no ledger row. The route takes no `accept_gaps`, and nothing but a person's
request reaches it.

Members with `approve` can correct accepted records through `PATCH /business/drafts/{draft_id}/review`.
The record stays accepted and keeps its money activity ID. Each save writes one
draft revision and one action receipt. A correction to the posted amount, date,
currency, counterparty or document type also writes one revision to the existing
money activity. Reporting and exports use the current corrected facts and their
source evidence. Replaying the same command key has one effect.

The dossier's `editable_fields` lists the fields the caller can change through
review in the current state. Accepted records require `prepare` and `approve`.
A linked money posting or an activity the draft did not record does not offer
money edits. An account-backed posting keeps its currency; a posting with
funding keeps its expense type. A linked sale and credit note keep their fiscal
number and the original number the credit note names. Fiscal and amount details
that do not alter those links remain editable. An accepted expense
with an incorrect refund flag offers `actual_refund` so the reviewer can clear it.
`declaration_editable` and `payment_split_editable` still govern the separate 606
choices and 607 payment split. A new value must still pass the review rules,
including required total, currency and transaction date. The server returns
`fact_required` with the field name if a required value is cleared.

The draft reopen endpoint is retired. Historical `reopen_draft` receipts
remain visible in Actividad.

The seven Business tool action names remain `business_read_context`,
`business_propose_activity`, `business_attach_source`,
`business_propose_allocation`, `business_find_related`, `business_ask` and
`business_explain_status`. They are Business-only read/prepare actions. Their
arguments contain no actor, space, grant, approval, money write or fiscal
decision. Trusted invocation context supplies actor and authorized client.
The domain action service re-resolves live capabilities and scopes every draft,
source, question, account and match ID. A role name never grants permission.

The durable execution plan is distinct from model semantic input. For a supplied
existing draft, server dispatch may bind `{draft_id, base_version}` from its
authorized context snapshot. Every action on that draft in the plan must retain
the same binding. The domain derives subsequent expected versions only from
successful earlier receipts for that exact binding in the same turn, client and
actor. Concurrent external edits remain stale-version failures. This additive
execution reference is server-owned; the model does not supply it or predict
future versions. Existing `{draft_id, version}` references retain their exact
version behavior, and `{from_action}` still names only an earlier draft creation.
Neither reference grants authority or changes the human approval payload.

The existing record view gains `GET /business/drafts/{draft_id}/dossier`.
`draft_id` always identifies `financial_import_events`, never a connection.
Existing `ReceiptDetail` gains `draft_id: UUID | null` as an explicit bridge
after preparation and the trusted `RecordContext` fields `space_id`, `space_name`,
`accounts: BusinessAccount[]`, and `capabilities: (read|prepare|approve)[]`.
Both receipt detail and dossier derive these from the record's client and live
grant. Direct links never bootstrap a viewer's own Business space or fall back to
that space's accounts. The owner can still prepare or enter an unprepared receipt
using its authorized account choices and prepare capability. A saved unprepared
receipt has no Business dossier and keeps
its prepare/hand-entry flow (`draft_not_prepared`, 409 when preparation is needed).
Its legacy version is not an approval version. The same record panel accepts
a typed receipt target or draft target; the existing
`/biz?receipt=<connection-id>` and new `/biz?draft=<draft-id>` preserve that
distinction. There is no fallback lookup guessing which kind a UUID names.
`BusinessDossier` returns
`space_id`, `space_name`, same-client `accounts`, `draft_id`, `version`,
`review_state`, typed `facts`, `sources`, `questions`,
immutable before/after `history`, live `capabilities`, `blockers`,
`approval_available`, `approval_action`, `approval_result`,
`fiscal_inclusion_available` and `refund_candidates`. `approval_action` is the
approve action this draft takes, by its kind (`record_expense`,
`record_income`, `record_refund`, the `action` the approve route's body
discriminates on), and null while `approval_available` is false.
The dossier's `origin` gives the original upload's `channel`, `sent_by`, `received_at`,
`filename` and `size_bytes`. The receipt summary carries the same five fields directly.
`record_origins` reads both from the saved upload and its intake history for the current
viewer. Arrival is the time the first file or message reached the Business. A later
file save or a repeat delivery keeps the original arrival.
`original_connection_id` names the retained original upload. It is null for a
message or when the stored copies are missing. The record keeps its origin.
`retained_source_ids` lists the evidence files with stored content, including supporting files.
A disconnected source can retain its file identity in the dossier. Opening it returns HTTP 410.
Supporting files cannot supply the record's origin. For a message written on the web,
`origin.channel` is `note`. A WhatsApp message keeps `whatsapp`. A message has no filename
or size, and a record without a source has a null origin. The dossier, receipt and saved record responses share `record_title`. It takes a linked draft's
known counterparty, or the stored read's merchant when the receipt has no draft. It uses
the original filename when the merchant is absent and returns null when both are absent.
The dossier exposes `facts_editable` for review writes. Open drafts require
`prepare`. Accepted records also require `approve`. `document_type_editable` follows
the same permission. `declaration_editable` also requires a purchase eligible
for the 606. `payment_split_editable` requires a sale. `sale_payment` is null
on anything but a sale; on a sale it holds `form`, the one bucket of the 607
payment split that holds the sale's whole total (null with no split, one across
several, or one bucket that is not the total, so any pick is a new one), and
`options`, the forms `sale_payment_form` takes. An incompatible fiscal
form returns 422 `fiscal_direction_unsupported`.
`declaration_suggestions` holds one suggestion for each 606 answer a person
gives one by one, under the declaration's field name: `category` (tipo de
gasto, `01` to `11`) and `payment_method` (forma de pago, `01` to `07`). Each
is `{value, source}` or null. `source` says where the value came from:
`last_choice` is the answer a person last gave for this draft's supplier RNC
in this Business, on another open, accepting or accepted purchase; `receipt`
is the forma de pago the reader read on this draft's receipt, and `reading`
is the tipo de gasto the reader picked from it. The best source wins: for
`payment_method`, `receipt` then `last_choice`; for `category`, `last_choice`
then `reading`. A suggestion is read fresh: it
is null unless the draft is an open expense whose approval writes a 606
declaration (`declaration_editable` true, and a saved purchase declaration or
an RNC and a 606-reported fiscal number), null where the draft has that answer
of its own, and it never reads another Business.
`amount_side` is a third suggestion in the same shape: the side Servicios and
Bienes follow while linked. Its `value` is `goods` (the whole net is Bienes),
`services` (the whole net is Servicios) or `mixed` (both, by the receipt's
lines). Its sources are `last_choice` then `reading`. `last_choice` is the
side a person typed on another open, accepting or accepted purchase of the
same supplier RNC in this Business: `fiscal_overrides` holds that side, it has
an amount and the other side has none. A side that followed a suggestion, the
Tipo de gasto or the rest of the net is no choice. `reading` is the
`receipt_kind` the reader gave this draft's receipt; `unknown`, or a read
saved before the field existed, gives no suggestion. The Tipo de gasto never
picks the side. `amount_side` is not a declaration field and has no blank
answer: it is offered on every open expense that takes suggestions, and a
person answers it by typing Servicios or Bienes, which holds that side apart.
With no suggestion and no typed amount both sides stay null, and the record
reads `billed_amount_zero` in `missing` until a person gives one. A suggested type on a
declaration (`category_suggested`) is no answer, on this draft or as a memory:
that answer reads blank. The approval is what saves a suggestion. The approve
request's `suggestions` carries the ones the person saw, in the same shape;
the approval saves each into its answer with its source. It refuses with 422
`suggestion_stale`, and saves nothing, when an answer it names is no longer
blank or the approval writes no 606 declaration (`amount_side` is refused only
for the second reason). The approval saves `amount_side` as the Servicios and
Bienes amounts it gives, with no entry in `suggestion_sources`; a changed version is 409
`stale_version` as before. A value outside the codes or the sources is 422
`validation_error`. Approving a list of Listos receipts
(`POST /business/drafts/approve-listos`) saves the server's own suggestion,
read at approval time, into each blank answer. Neither path writes over an
answer a person gave, and neither field blocks approval. The saved source
stays on the declaration as `suggestion_sources`, `{category?,
payment_method?}` with the same source values, in the approval's revision
under the approver. A person's write that changes an answer drops its source;
nobody writes a source, and one sent on a review is replaced by the stored
one.
`fiscal_inclusion_available` is true when the caller may answer
`POST /business/drafts/{id}/fiscal-inclusion` now, by the gate that action
enforces: a member holding `prepare` without `assign_owner`, on an `open` or
`accepted` draft whose facts make the 606 question apply (a personal receipt
with a fiscal number). It is false for the current Dueño. `refund_candidates` is the
server's list of purchases this draft may refund, `[{id, merchant,
occurred_on, amount, currency}]` with `id` the activity the declaration's
`purchase_activity_id` names: empty unless the draft's kind is `refund` or its
fiscal number is a credit note (NCF type 04 or 34) and its date and currency
are known; otherwise the approved expenses in the draft's currency dated
within the 30 days up to the draft's date (the 606 rule), restricted to the
draft's supplier when its RNC is known, and never a purchase paid from the
owner's own money (the refund approval refuses one with 422
`recorded_correction_unsupported`, so the list and the approval agree),
newest first, at most 20. The web renders the list; it no longer picks a
window of its own. Sources expose original text or the
existing authorized attachment connection, channel and receipt time; receipt
time does not become activity date. A human form submission has source kind
`web_action`, channel `web`, and immutable canonical submitted command text in
`text` (1–20,000 characters). The server derives its stable source key from the
scoped idempotent command and assigns `member_set` fact provenance with the
actual human actor; browser requests never supply source IDs or provenance.
It is neither extracted evidence nor an agent proposal. Questions can reference
that web action as their answer source. Questions carry stable IDs, field, recipient,
channel, state, prompt and allowed answer states. History includes the actor and
issuer with grant provenance, time and before/after facts. A failed history read
is an error, never an empty successful history.

People are named live for the reader (#2219). A ledger row stores who acted
(`actor_id`, `issuer_id`), never a label a reader sees; the stored
`display_name` and `issuer_display_name` slots stay empty on new rows. Every
response that names a person reads the profile at response time and says how
the person shows in `shown_as`:

- `name`: the person has a profile name, in `display_name`, for every reader.
- `former`: no name, and the person holds no live grant on this Business (they
  left), or the departure flow erased the account.
- `email`: no name, a live grant, and the reader manages the Business (owner or
  admin, the roles with `manage`) or is that person. The email is in `email`.
- `member`: no name, a live grant, and any other reader (editor or viewer).

`display_name` is set only for `name` and `email` only for `email`; both are
`null` otherwise, so an editor or viewer never receives a teammate's email. A
name added later shows on past rows. The client picks the words: the name, the
email, its member word or its former-member word. No response uses a fixed
stand-in such as "Member". The dossier's `history[].actor` and
`approval_result.actor` are `{actor_id, actor_kind, grant_id, issuer_id,
display_name, email, shown_as, issuer_display_name, issuer_email,
issuer_shown_as}`.
A recorded `approval_result` carries `activity_id`, the approving `actor`,
`reviewed_version` (the draft version the approval named, which also counts
approvals and settlements), `approved_revision` (the latest `history` version
at or below `reviewed_version`: the facts revision the person approved) and
`approved_at` (when the approval receipt was written). Corrections, marks and 606 answers
after approval add `history` revisions without changing either field. So does
an expense approval whose draft holds no 606 declaration, or whose saved
declaration leaves the Tipo Id or the Forma de Pago unknown: it adds one
revision at the next version with the declaration built from the reviewed
facts, or the saved one with only those two filled in. A value a person saved
is never replaced. The built declaration leaves the expense type unknown, and
the payment form unknown unless a person stated a cash (01), bank (02) or credit
card (03) Business account. Forma de Pago is never defaulted: with no stated
account it stays blank until a person sets it, marking the record paid does not
set it, and the 606 reports `fiscal_fact_required` until a person answers.
Neither blocks approval. No declaration is built without a
supplier RNC or for a consumer B02 or E32 number. When the money write then
fails, the draft returns to open and gets one more revision that puts the declaration
back as it was before the approval: the one a person saved, or none. If that
undo cannot run, the next approval writes from that earlier declaration
instead of keeping the failed approval's.

Human review commands that repeat the saved answers leave the draft version and
history unchanged. Historical revisions publish `before_net_amount` and
`after_net_amount`, calculated by the server from each immutable snapshot, so a
restored subtotal displays its resulting amount. Raw audit facts remain intact.

`reviewed_declaration_fields` names the changed declaration fields explicitly
submitted by the person, recovered from the revision's saved web command. Linked
fields that moved only because their source changed are excluded. In a full
fiscal review, a linked field counts when the server saved the value the person
sent; one saved at another value followed its source. A purchase or
payment-split answer the person cleared counts: its review command text keeps
that null and carries `"cleared_kept": true`. Null preserves legacy history when
command evidence is unavailable, or when older evidence without that marker
cannot tell an omitted answer from a cleared one; an empty array means no
explicit declaration changes.

`reviewed_fact_fields` names, from the same saved command, the changed facts the
person submitted: patched facts, typed subtotal or legal tip, and the fiscal
facts of a fiscal review. It is null when the revision has no command
evidence. A document type switch displays one type change, plus only the fact
and declaration fields these lists name; the activity kind the type sets is not
a second change. Without a fact list, the switch also displays every other
changed fact. The switch replaces the other form's declaration, so a null
declaration list adds no declaration change. These four display fields are
excluded from the model-facing dossier.

A revision that writes a declaration records as `before_dgii` the declaration
the review showed, so its history entry holds only what the write changed. Each
suggested answer the write gives starts from the suggestion the review showed
beside it, with its source: a person who changes a suggested Forma de pago
changes it from the suggestion, never from a blank. An approval's revision holds
the suggestions it saved as answers, or nothing. A write that changes the
document type starts from the other form's declaration it replaces.
`before_dgii` is therefore not the stored declaration. The undo of a failed
approval reads the stored one from `after_dgii` of the revision before the
approval's.

`approval` is true on the revision an approval wrote, read from the approval's
receipt: the revision at the version after the one the approval reviewed, with
no source of its own. That revision saves the declaration the review showed,
the answers the app filled in included, so it holds no edit of the person's.
History shows the approval's own line in its place. The field is excluded from
the model-facing dossier.

`POST /business/drafts/{draft_id}/duplicate-resolution` takes
`{version, other_draft_id, other_version, decision}` and `Idempotency-Key`.
`decision` is `different_purchase` or `same_purchase`. Both versions are
strict positive integers. A live human with `prepare` may decide
`different_purchase` for one existing receipt-fact duplicate pair in the same
Business. The target must be open; the comparison may be open or accepted and
is read-only. A stale version answers 409; a foreign or personal ID answers
404 without disclosing its state. A bank or source-change warning cannot be
cleared through this action. Two purchases with one supplier RNC and fiscal
number, or two sales with one fiscal number regardless of buyer RNC, are one
comprobante, which approval accepts once, so
`different_purchase` on such a pair answers 422 `duplicate_same_comprobante`.

`same_purchase` deletes the target document as a duplicate. It follows every rule of
`POST /business/drafts/{draft_id}/delete`: it needs `approve`, an open
document that is not being read and shares no attachment, and it answers the
same refusals. The pair must be a pending receipt-fact pair or share one
comprobante (supplier RNC and fiscal number for purchases, fiscal number alone
for sales); any other pair answers 422 `duplicate_pair_not_available`. The document goes to Eliminados with
`deleted.reason = "duplicate"`, restorable until the purge. The other
document is not changed. It writes no revision. A repeat with the same key
replays the result; a repeat with a new key on a document already deleted for
this reason changes nothing. The Activity entry is `resolve_duplicate` with
`decision`.

The returned `BusinessDossier` carries `duplicate_candidates` (empty by
default) for an open draft; model-facing views omit this human control. Each
candidate is `{draft_id, version, basis, decisions, comparison}`:

- `basis` says why the two look like one: `read_facts` (the read gave both the
  same merchant, date, amount and currency) or `fiscal_number` (both purchases
  carry one supplier RNC and fiscal number, or both sales carry one fiscal
  number regardless of buyer RNC). `fiscal_number` wins when both
  hold. A `fiscal_number` pair needs no `possible_duplicate` blocker.
  A `read_facts` pair settled with `different_purchase` is no candidate on
  either side until either document's read facts, live evidence or attached
  files change. A `fiscal_number` pair is one comprobante: it stays a
  candidate on both sides, and Bandeja's repeated-comprobante reason stays,
  whatever answer a document stored before. Approval reads the same rule.
- `decisions` lists what this reader may decide now: `different_purchase` for
  a pending `read_facts` pair with `prepare`, never for a `fiscal_number`
  pair, and `same_purchase` when `delete_available` is true. A client offers
  no other decision.
- `comparison` is `{document, other, differences, recommendation}`.
  `document` is the reviewed draft and `other` the candidate, each
  `{draft_id, counterparty, occurred_on, amount, currency, fiscal_number, file: {connection_id, filename, media_type, channel, received_at} | null, received_at, approved_at, state}`
  with null for an unknown value. `fiscal_number` is the NCF, else the e-CF
  number. `file` is the first attached file; its `channel` (`web`,
  `whatsapp` or `email`) and `received_at` follow the same rule as the
  dossier's attachment sources, so the stored `web` becomes `whatsapp` or
  `email` at the API boundary. `state` is `accepted` once the document is
  approved, else `open`; the reviewed document is always `open`. `differences` lists the fields that differ, of `counterparty`,
  `occurred_on`, `amount`, `currency`, `fiscal_number` and `file` (the file is
  compared by its stored digest); a field not listed is equal.
  `recommendation` follows the fiscal number alone: `same_purchase` when both
  carry the same one, `different_purchase` when they differ, null when either
  has none. The server owns `differences` and `recommendation`; a client
  renders them and computes neither.

A successful `different_purchase` decision adds one revision, source and action receipt and clears
only the selected pair. That revision's `history` entry carries
`duplicate: {decision: "different_purchase", other_draft_id, other_counterparty, other_filename}`,
read from the command its web action source recorded, with the other
document's merchant and first file name as they read now (null when unknown).
Every other entry carries `duplicate: null`. The web shows that entry as one
Historial line and never infers it from the facts. It creates no financial activity. The durable decision
binds both normalized merchant/date/amount/currency keys, live import evidence,
and attached source IDs, source hashes and saved extraction batches. Ordinary
review and unchanged preparation retry preserve it; changed facts or attached
evidence reopen the approval blocker. Approval checks current evidence again,
including comparison changes. Replay requires current human `prepare` authority
and the still-valid pair decision; changed input under the same key answers 409.
Every other review and approval condition remains in force.

`PATCH /business/drafts/{draft_id}/review` takes `{version, facts: BusinessFactPatch}`
and `Idempotency-Key`. The body's `purchase` carries the 606 fields a person
confirms (`PurchaseReview`: every field of the 606 declaration but `form`, so
`id_type`, `modified_ncf`, the amounts, the taxes, the withholdings, the tip,
`category`, `payment_method`, `paid_on`, `actual_refund` and
`purchase_activity_id`); absent fields stay as they were, and a confirmed
`category` with neither amount fills the services or goods side from the total
less ITBIS, selective tax, other taxes and tip, the tip and taxes of the same
write included. An amount filled this way stays the server's: every later
revision works it out again from the current total, ITBIS, taxes, tip and
`category`, on the side the `category` names, whichever write moved them, and it
reads null while the total or the `category` is unknown or the result does not
fit a 606 amount. A person's amount ends that, on `purchase` or as a change to the amounts in
`dgii.declaration`: it is not rewritten, and on `purchase` that holds even when it
equals the rule's result. An unchanged amount sent in `dgii.declaration` stays
derived. The export holds a split that does not add up to the total with
`fiscal_invoice_total_conflict`. `purchase` on a record that takes no 606 (a `venta`, with a
607 or with nothing), open or approved, is 422 `fiscal_direction_unsupported`
and writes nothing. A `dgii.declaration` whose `form` is not the type's own
is the same 422. A declaration saved for the other form is no declaration of
the record: `purchase` and `payment_split` start the type's own form afresh
and replace it, and an expense approval writes its 606 over it. The body's `payment_split` carries the 607 payment split
(`SalePaymentSplit`: `cash`, `bank`, `card`, `credit`, `gift`, `barter`,
`other_payment`), on the same terms: absent buckets stay as they were, a null
clears a bucket, and a sale with no declaration starts one holding only
the split. The server fills no bucket and does not check the sum when it writes;
the export holds a split that does not equal the total with
`fiscal_payment_total_conflict`. `payment_split` on anything but a `venta` is
422 `fiscal_direction_unsupported`. The body's `sale_payment_form` is the one
way a sale was paid: one of the split's bucket names (`cash`, `bank`, `card`,
`credit`, `gift`, `barter`, `other_payment`) and no amount. The server puts the
record's whole total in that bucket and clears the other six, in the same
revision as any `facts` the body carries, and keeps the rest of the 607 as it
was. It is 422 `fiscal_direction_unsupported` on anything but a `venta`, 422
`fact_required` (`field`: `amount`) while the total is unknown, and 422
`fiscal_amount_precision_or_limit` for a total no bucket holds exactly. After
that, a write that changes the total and sends no declaration moves the
bucket with it: the one bucket that held the old total holds the new one. A
split across buckets, or one that was not the total, is never moved. `purchase` sits beside `facts`, not inside
it: `BusinessFactPatch` is the patch the interpreter fills, and a tax field is
never the model's to fill. The
identifiers in `dgii.fiscal` (`rnc`, `ncf`) and `modified_ncf` are normalized on
the server before their shape applies: the dashes and spaces printed between
digit groups are removed and `a` to `z` upper-cased, so an RNC printed
`1-23-45678-9` saves as `123456789` and `b0100000001` as `B0100000001`.
Nothing else is folded: a word typed in the field (`no tiene`), a separator
beside a letter (`ab-123`) and a letter that upper-cases to two (`ß`) are still
a 422 `validation_error`.

On an accepted record a member with `approve` can send `facts`, `document_type`, `montos`,
`dgii`, `purchase`, `payment_split`, `sale_payment_form` or `due_on` through this route. A prepare
grant alone returns 403 `business_permission_denied`. Total, currency and the
transaction date must have values. Clearing one returns 422 `fact_required`.
ITBIS and subtotal may be empty or zero. A money-changing edit to a linked
record returns 422 `business_document_linked`, including when a refund names
the purchase.

Type changes include `history[].before_document_type` and `after_document_type`.
Older revisions may omit both values. An accepted save commits its draft
revision and action receipt together. Changing the total, currency, transaction
date, counterparty or document type advances the revision of the same money
activity. An accepted review that changes the funding account or ledger
category directly returns 422 `recorded_correction_unsupported`. The 606
expense type is a declaration field and can be corrected. A declaration-only
edit keeps the money revision. Historial shows the change. Actividad names
the action and actor. The original approval stays in
history. The same request and idempotency key replay one result. A new request
must name the current draft version. Period totals, Registros, the 606 or 607,
and the next export use the corrected values. If an edit commits while an
export prepares its files, the export rebuilds the snapshot once. A second
concurrent change returns 409 `stale_version`. A downloaded copy keeps the
values it held when generated.

The existing refund checks still apply. A `purchase`
that changes `purchase_activity_id` or `actual_refund` on an approved refund, or
that changes either one and leaves `actual_refund` true on any record is refused. The
approval checked a refund and its purchase against the money and the money keeps
them, so an approved credit note cannot move to another purchase, and no record
gains a refund claim the money does not hold. An approved expense holds no refund
in the money, so a `purchase` may clear a wrong `actual_refund` or
`purchase_activity_id`. A link with `actual_refund` false also writes on one, and
the export holds it as `fiscal_credit_reference_not_applicable`. The same values
answer 200, and `modified_ncf` stays writable, with a number that disagrees with
the linked purchase held by the export as `fiscal_credit_reference_conflict`.
It may also carry `document_type` (`recibo` or `venta`),
alone or with facts and `dgii`, for a document from an upload, a note or a
chat. A change
is one revision: a `venta` becomes income and loses a payable bill mark, a
`recibo` becomes an expense, and a declaration saved under the other type is
cleared unless the same request saves one. A change names the record's other
party again by the read's rule, from the draft's newest stored read:
`counterparty` and `fiscal.rnc` become the buyer's on a `venta` and the
issuer's on a `recibo`. A name or RNC a person gave stays, and a draft no
read reaches keeps its parties. The printed NCF and ITBIS stay as read. Setting the type, changed or not, ends `document_type_detected`. A member with `approve`
can change the type after approval. A stale `version` is still `409`
`stale_version` first.

The type is the one answer to purchase or sale; a known `facts.kind` is always
a kind the type admits. A `venta` admits `income`. A `recibo` admits `expense`
and `refund`. A known `facts.kind` in a review, a chat or an agent proposal
states the type: `income` sets `venta`, with the same effects as
`document_type`, and `expense` or `refund` keeps a `recibo`. A `venta` is an
issued invoice, so only a named `document_type` moves it: a stated `expense`
or `refund` on a `venta` is `422` `activity_kind_unsupported` and changes
nothing. Any other kind, and a kind and a `document_type` that disagree in one
request, are also `422` `activity_kind_unsupported`. Setting the type answers an unknown kind with the
type's own kind: `income` for a `venta`, `expense` for a `recibo`. A read
follows its type: a read kind the type does not admit becomes the type's own
kind, and a read unsure of the direction leaves the kind unknown for a person.
An open draft saved with a kind its type does not admit carries the blocker
`activity_kind_unsupported` on `kind`, and its approval is `422`
`activity_kind_unsupported`. A review that states neither a kind nor a
`document_type` leaves it as it was, blocked; a stated kind or a named type
settles it.

The same review may carry `due_on`, alone or with other review input.
`{"state": "known", "value": "YYYY-MM-DD"}` sets the due date and
`{"state": "unknown"}` clears it. Absent, the due date stays as it is. Only a
person sets it: no read, default or issue date fills it. A change is one
revision, and each `history` entry carries `before_due_on` and `after_due_on`.
A member with `approve` can also set or clear the due date after approval. `BusinessDossier.due_on`, `ReceiptDetail.due_on` and every
month-close and open-items line carry the date as `YYYY-MM-DD`, or `null` while
it is unknown. Open items list the soonest due date first (see the
[month-close contract](contracts/business-month-close.md)).

`GET /business/month-close` and `GET /business/open-items` both carry `today`,
the server's day in the recording time zone, so no client reads its own clock
for overdue or for a default `settled_on`. The in-memory app keeps no
documents: both reads answer 200 with the full shape and nothing in it
(`currencies`, the lists and `reasons` empty, every count zero, `closed` true,
`earliest_month` null, both `dgii_forms` `no_operations`), once the caller's
Business exists; the settlement write stays 404 `business_unavailable`. Month close adds `earliest_month`
(`YYYY-MM` or `null`), `payment_methods` (the PATCH's accepted methods, in
order) and `dgii_forms` (`{"606": status, "607": status}`, the DGII summary's
own status words for that calendar month: `no_aplica`, `needs_review`,
`summary_only`, `no_operations` or `prepared_candidate`; only the last means
every line of the form is ready) and `missing_payment_form` (the document lines of the
purchases the 606 holds until a person sets Forma de Pago, marked paid or not,
each with `payment_form` null; it adds no `reasons` code and does not read into
`closed`) and `missing_fiscal_data` (every document the 606 or 607 holds this
month, as a document line plus `missing`, the export's own words for what it
still needs, first fix first, a missing value before a wrong one:
`expense_type_missing`, `income_type_missing`, `missing_rnc`, `invalid_rnc`,
`invalid_ncf`, `missing_date`, `missing_ncf`, `payment_method_missing`,
`payment_date_missing`, `duplicate_document`, `own_rnc_required`,
`billed_amount_zero`, `itbis_cost_over_itbis`, `payment_after_month`,
`credit_note_reference`, `credit_note_too_late`, `credit_note_payment_form`,
`modified_ncf_not_allowed`, `modified_ncf_invalid`, `date_in_future`,
`date_too_old`, `payment_date_in_future`, `payment_before_invoice`,
`itbis_over_limit`, `itbis_proportionality_over_itbis`,
`itbis_withheld_over_itbis`, `tip_over_limit`,
`purchase_receipt_needs_cedula`, `minor_expense_has_itbis` or
`detail_missing`, the same words Registros shows as `export_missing`. The
server may add a word; a client shows `detail_missing` for one it has no text
for) and `missing_fiscal_rows` (those documents counted for
the legacy fiscal rows as `{family, currency, count,
by_currency}`, Compras then Ventas: one row per family, split by currency only
when that family's held documents span more than one, so each row opens exactly
the Registros list it counts). `not_ready_rows` uses the same row shape and
ordering for Inicio's "Faltan datos" line, but its counts come from the current
report projection and `ready: false` selection in the requested month. Each
row opens Registros with that month, family, currency and `ready: false`;
its count matches `overview.not_ready` for that selection. `[]` means no
not-ready rows; `null` means projection refused with `business_report_too_large`,
so Inicio shows unknown while the other month-card fields remain available. Legacy fiscal
lists remain unchanged. `filing_ready` is removed. Each currency block
carries `documents_counted`, `documents_total` and `documents_in_bandeja`
(ints): of the month's documents in that currency, from the same list as the
figures, how many the figures count, how many there are in all (approved ones
the close admits, so not those marked personal and left out, plus the drafts
the Bandeja still holds in the month), and how many the Bandeja still holds. A
Bandeja draft counts in the currency its read or review named; one that names
none yet (a note nobody reviewed, a read in flight) counts in the Business's own. A currency only the Bandeja holds gets its
own block, with zero figures. `unreviewed_movements_count` is the sum of the
blocks' `documents_in_bandeja`. `more_than_one_currency` (bool) says the
Business holds documents in more than one currency in some month (approved ones
it admits in any month, or this month's Bandeja drafts), so Inicio keeps the
currency choice in view in a month of one currency. Each currency block carries `itbis_charged`
(ITBIS on the month's approved sales)
and `itbis_paid` (ITBIS on its approved purchases, the 606 lines) as two plain
totals, with no balance between them: the real ITBIS position needs facts the
server does not hold. It adds `itbis_cobrado_minor` and
`itbis_cobrado` (ITBIS charged on the sales marked `cobrado`) and
`net_result_final` (true while no document of that currency in the month is
`pendiente`, and always while settlement is off; a block's net is in its own
currency, so no exchange rate holds it: a rate matters only where the 606 and
607 convert to pesos, as `dgii_foreign_currency` says). Each open-items list adds `overdue: {count, totals}` over every
pending document in it, not only the page: pending with `due_on` before
`today`; no due date is never overdue. Every document counts in its own
currency's block; only the DGII files and `dgii_forms` are DOP-only.
`dgii_foreign_currency` sits beside `dgii_forms`:
`{"606": {pending_rate_count, reason}, "607": {pending_rate_count, reason}}`.
`pending_rate_count` (int, default 0) counts the month's non-DOP expense,
refund and income lines, not personal and not sin comprobante, that the export
holds back for a rate. A declared line counts once, on its declared form; a
line with no form declaration counts on both forms. Transfers and other money
movements never count. A form whose status is `no_aplica` (no RNC) counts 0.
`reason` is `"Moneda extranjera: pendiente de tasa"`
when the count is above 0, else null. The handover package's `manifest.json` `dgii` carries
the same per-form `foreign_currency_pending_rate_count` and, when above 0,
`foreign_currency_note`; each held-back reconciliation line keeps
`reason: "fiscal_conversion_required"` and adds `note` with the same words.

The invoice response (editor save, read and list item) adds
`fiscal_blockers`: `["foreign_currency_pending_rate"]` for a non-DOP draft,
`[]` for DOP. The draft stays saved and valid. Renamed: the issue-time refusal
of a non-DOP invoice now returns `field_errors.currency =
"foreign_currency_pending_rate"`, formerly `fx_basis_required`.

The same existing
`POST /business/drafts/{draft_id}/approve` takes the action-discriminated union
`ApproveExpense | ApproveIncome`: `{version, action: "record_expense"}` or
`{version, action: "record_income"}`, with the existing required
`Idempotency-Key`. `record_expense` also takes `suggestions`, the dossier's
`declaration_suggestions` the person saw, which the approval saves (see
`declaration_suggestions`). Every action takes `accept_gaps`, the Listos gaps
the person saw and accepts the record over (see the Listos rule); without it a
record with a gap is refused with 422 `not_listo`. The route resolves the actual actor and live named grant from
the canonical draft, then dispatches to the matching human command; the caller
supplies no actor, space or grant. A document that arrived by email from a
sender who is not yet authorized is refused with 403 `email_sender_unauthorized`
until that sender is authorized. Nothing in the message is approved by receiving
it. Both approval variants and unchanged human
review return the authoritative `BusinessDossier` with `Cache-Control: no-store`.
An approval's answer also carries `inbox_counts`, the `ReceiptActivityCounts`
object `GET /business/receipt-activity` returns, read after the approval; review
answers carry none.
The same no-store problem responses and refusal mapping apply to both variants.
Human review and approval remain separate from model actions. This contract
extension does not claim delivery of the pending income handler.
The existing `/source` route applies the same live read grant. Foreign resource
IDs return 404 without revealing existence; a readable in-scope record with a
missing write capability returns 403. Stale versions and same-key/different-input
requests return 409; invalid facts or unresolved approval blockers return 422.
An uncertain action result (`outcome_unknown`) returns HTTP 409 with its existing
code, such as `business_recording_unsettled` or
`business_approval_reconciliation_required`, and `Cache-Control: no-store`.
This applies to draft review, duplicate resolution, Personal marks, fiscal
inclusion, approval and remainder settlement. The route does not read
or return a dossier for that result, and the result does not make a retry safe.
Approval returns HTTP 200 only when the dossier has a recorded
approval with the activity ID named by the applied or replayed action result.
Replaying an old approval returns 409 `stale_version` if its recorded activity
is absent or different, including while the accepted record is in Eliminados.

`GET /business/exports?start=YYYY-MM-DD&end=YYYY-MM-DD&draft_id=<optional UUID>` returns a no-store `application/zip` containing `records.csv`, `records.xlsx`, `unresolved.csv`, original non-image attachments and rebuilt image JPEGs under the existing `originals/` archive folder and `manifest.json`. Dates are required and inclusive, covering 1–366 days. The optional canonical draft anchor selects its Business through existing `context_for_draft` and the actual caller's live named export permission; absent anchor selects only the authenticated owner's existing Business. There is no space bootstrap, guessed accountant destination or caller authority. Missing/foreign/inaccessible anchors return 404 `business_record_not_found`; no own Business returns 404 `business_space_missing`; existing capability/availability refusals are preserved. Invalid ranges return 422 and bounded collection/archive overflow returns 413 with the specific export code. A single authorized canonical snapshot supplies current recorded money, exact funding/source links and separately labeled unresolved/undated drafts. Image copies are built lazily outside snapshot locks. Source reads and final response release recheck the same grant and source identity, with existing grant/Business/source locks; authorization failure aborts the response. Missing downloadable copies and source links are explicit in the manifest and never counted as complete evidence. Unresolved or undated drafts never contribute to recorded-money totals. Amount/kind/date/account/category/receipt facts are not invented or converted, and the export writes no ledger, draft or permission. `records.csv` and the first `records.xlsx` sheet hold one row per recorded activity with the columns `Fecha`, `Proveedor`, `RNC`, `NCF`, `Tipo de gasto`, `Forma de pago`, `Subtotal`, `ITBIS`, `Total`, `Moneda`, `Estado`, `Pago`, in that order. The supplier and fiscal facts come from the latest accepted correction or the original approved revision, the expense type and payment form from its 606 declaration (a suggested type stays empty), `Subtotal` is the total less a known ITBIS, and `Estado` is the activity's DGII reconciliation disposition. `Pago` is the stored settlement status of a recorded income or expense (`pendiente`, `pagado` or `cobrado`, the same words month close and bank matching write): `pendiente` until a settlement or a confirmed bank match stores one, and empty for a transfer. The second sheet keeps the internal ids and canonical fields without the note, the third the unresolved drafts; `manifest.json` `records` keeps the canonical rows. A record that carries the owner's Personal mark (`business_share` none, stated by a person) is not a business row: it leaves `records.csv` and the first sheet and is listed in `personal.csv` and the fourth sheet `Personal` with the columns `Registro`, `Fecha`, `Total`, `Moneda`, `Originales` (the `originals/` paths of its included sources). Its originals stay under `originals/`, its canonical row stays in the second sheet and in `manifest.json` `records` with `personal` `yes`, and `manifest.json` `files` hashes `personal.csv`. In the DGII summary such a record has disposition `excluded` with reason `personal` unless it is a purchase the accountant answered `include_606` yes, the same rule month close applies; that answer also puts the purchase back among the business rows of `records.csv` and the first sheet, while a personal sale stays out whatever the answer. The mark and the 606 answer are read from the draft as it stands when the package is built, not from the approved revision: both change after approval, and month close, Registros and this package read them from the same place, so one mark moves the record on every surface at once.

**DGII summary in the package.** The ZIP carries no DGII file: no 606 or 607
TXT, no DGII workbook and no `dgii/` entry. The one DGII output is the Registros
"Formato DGII" file (`POST /business/reports/export`, `mode: "dgii"`).
`manifest.json` `dgii` keeps the DGII summary the records sheet's `Estado`
column reads: per-form status, the reconciliation line of each record, issues
and totals. The filer may be a nine-digit RNC or eleven-digit cédula, preserved
as text. A Business without a configured RNC has `No aplica` for both forms. A
form is a `prepared_candidate` when its records have complete reviewed fiscal
facts within one calendar month, open or partial: Cuadrao may not hold the whole
month. A range across months reports `fiscal_single_month_required`.
`period_status` is `closed_month_candidate` only for one complete, closed
calendar month, otherwise `DRY RUN`; it labels the period and blocks nothing.
The summary states that official prevalidation is `NOT RUN` and no tax
return has been submitted. The download writes nothing: it no longer records
lines in `business_dgii_export_lines`.
A record's fiscal facts come from its latest accepted correction, or from the
original approved revision until the first correction, and its evidence (`source_ids` in the manifest
`reconciliation` and the `Conciliación` sheet) is every source those facts
name. A note edit, the approval's own 606 revision and its undo after
a failed money write attach no document and change no fact, so none of them
removes evidence. A record with no approval, or whose approved facts name no
source, is held with `fiscal_approval_evidence_missing`.

Human `PATCH /business/drafts/{id}/review` accepts `dgii: FiscalReview` alongside
or instead of `facts`. It holds explicitly entered fiscal identity and ITBIS plus
a typed `606` purchase or `607` sale declaration. Blank required facts remain
unknown. The review always carries the RNC, the fiscal number and the ITBIS, and
only a value that differs from the record is written, as `member_set`. A value
that matches keeps its origin, `verified` and sources. Printed dashes and spaces
do not make an RNC differ, letter case and surrounding spaces do not make a
fiscal number differ, and trailing zeros do not make the ITBIS differ. A changed
fiscal number replaces both the NCF and the e-CF, and a null one clears both.
Fiscal writes use the same review permissions, expected version, web-action
source and review receipt as other edits. Tax fields never enter the
model-facing `BusinessFactPatch` or `TurnPlan` schema. A person may send an
optional top-level `purchase` review, any field of the purchase declaration but
`form`: the 606 expense type, payment form, payment date, goods and services
split, withholdings and the rest. That object is stored on the purchase
declaration, which remains the only 606 column owner. A suggested
expense type is not confirmed and stays out of the export column. The 606
manifest keeps blocking problems in `issues` and lists warn-only gaps in
`warnings`, including an unverified or inactive supplier RNC. An RNC registry
state never blocks approval or the export file. A member with `approve` can correct fiscal facts and declarations on an accepted record
through the review route above.
The existing approval endpoint also accepts human `record_refund`, requiring an
explicit actual refund linked to an original purchase. Other credit-note
settlements remain unsupported. A Dueño or Admin can approve income, expense or refund. Under the existing per-owner transaction lock, fiscal duplicate approval
is refused before money recording. A purchase or refund whose supplier RNC and
NCF match one already approved or being approved in the Business is refused with
422 `duplicate_comprobante`, and the problem's `context.existing_record_id` names
that record's draft; a replay with the same key returns the same refusal. One
without a known supplier RNC never matches. Issued
sales use the Business plus NCF regardless of buyer identity and keep
`fiscal_duplicate_document`. Printed identifier spaces
or hyphens and NCF letter case normalize for identity without changing sources.

Montos uses `purchase_review.net_amount` for the dossier's Subtotal and the
export archive's Subtotal column; fiscal defaults, Registros and month close
take `net_after_discount`, below. `BusinessFacts.amount` remains the gross
amount paid. The dossier adds `net_amount: {amount, source, calculated}`.
`amount` is an exact decimal string or null. `source` is `read`, `calculated`,
`edited`, or null when the total is unknown. A known `facts.net_amount` retains
the read subtotal or a person's edit. Otherwise the function subtracts the
components in `AMOUNT_PARTS`: ITBIS, legal tip, ISC and other taxes, and adds
back a known `facts.discount`, so a calculated Subtotal is the amount before
the discount. `calculated` is the result of that calculation whatever `source`
is, or null when the total is unknown. It is the Subtotal that a read or edited
one goes back to, and it equals `amount` while `source` is `calculated`. The
read's `service` is the legal tip; `tip` is used only when `service` is absent.
The read's `discount` is the discount printed on the receipt, a positive amount
or unknown; it is never calculated. These values live in existing fact JSON
and revision history. No database migration is required.

`purchase_review.net_after_discount` is the Subtotal less `facts.discount`
(the Subtotal itself with no discount). It is the one amount Monto facturado
(`services_amount` or `goods_amount` by the side the record follows, and the
607 `billed_amount`), the 606 net check, month close and the Registros net take.
A negative result leaves Servicios and Bienes blank. The Montos check is
Subtotal − discount + ITBIS + legal tip + ISC + other taxes = Total, with the
same 0.01 tolerance. `includes_extra_charges` on `amounts_mismatch` is true
when a discount or any part other than ITBIS is non-zero.

`POST /business/drafts/{id}/amounts-preview` takes `version` and optional
`amount`, `itbis`, `net_amount`, `legal_tip` and `discount` fact inputs. It also takes
the unsaved fiscal form: an optional `declaration`, and the
`override_inherited` and `restore_inherited` field names a review accepts in
`montos`. A name in both lists is refused with 422, and so is a name that
follows no source (`business_amount_inheritance_invalid`). It requires the
same selected Business, human actor, permission and current version as amount
review. A prepare holder can preview an open draft. A member with `approve` can also
preview an accepted record. The response contains `net_amount`, `mismatch`
(the existing `amounts_mismatch` review flag, or null) and `inheritance`: the
map the dossier shows once that draft is saved, with the same entries. It also
contains `dgii_calculated`, the same two amounts the dossier shows once that
draft is saved, from `purchase_calculated`, or null as on the dossier. It uses the review's fact mutations,
inheritance, net owner and shared parts check without saving facts, sources,
revisions or action receipts. Responses are `no-store`.
The web discards a preview when its draft, version or typed values change.
The fiscal form shows its linked fields from this `inheritance` while it has
unsaved changes. "Restaurar" changes only the form, on the field and the
fields its entry lists in `paired_with`: Guardar sends the declaration with
`montos.override_inherited` and `montos.restore_inherited` in one review
request.

Human review also accepts top-level `montos`, with optional `net_amount`,
`legal_tip` and `discount` fact inputs and `override_inherited` or `restore_inherited` field
names. These inputs do not enter the interpreter's fact patch. Changing a
main amount or its fiscal inheritance follows the review permissions and
version checks above.

`legal_tip` is source-owned (`amount_inheritance.SOURCE_OWNED`): Montos is its
one editor, so the declaration's `legal_tip` always follows `facts.legal_tip`.
The server drops a `legal_tip` named in `override_inherited` and a
declaration `legal_tip` that differs from the fact. An override an older save
recorded is ignored on an open draft and removed by the record's next save;
an approved record exports its saved declaration unchanged until that save.
A record saved before Montos carried the tip (`facts.legal_tip` unknown with
no origin) has no source: its declaration keeps and takes its `legal_tip`.

A purchase's `id_type` is source-owned in the same set: the supplier's RNC in
General is its one editor, so the 606 `id_type` always follows the length of
`facts.fiscal.rnc`. The server drops an `id_type` named in
`override_inherited` and a declaration `id_type` that differs from the RNC's.
An override an older save recorded is ignored on an open draft and removed by
the record's next save. An approved record keeps its saved `id_type` until a
save corrects the RNC. A sale's `id_type` follows no source, and a person
gives it.

The dossier lists these fields in `source_owned_fields`, for the record's own
form: `id_type` on every purchase, and `legal_tip` once the record carries the
tip fact. `amount_inheritance.source_owned` owns the list. A review shows each
of them read-only, with no restore.

The dossier and Registros rows expose `inheritance`, keyed by fiscal field.
Each entry holds `{field, value, inherited, paired_with}`; `value` is the
current source value to restore, not a copy calculated by the browser.
`paired_with` names the other fields that restore together with
this one: `goods_amount` and `services_amount` list each other, from
`purchase_review.AMOUNT_SIDES`, and every other entry is empty. `field` is the
source in the table below, except on `goods_amount` and `services_amount`,
where it is `receipt_lines` while the receipt's lines state the split and
`net_amount_remainder` on the side left linked beside a typed one. The single
mapping is
`amount_inheritance.INHERITANCE`:

| Fiscal field | Main source |
| --- | --- |
| `billed_amount` (607) | `net_amount`, less `discount` |
| `goods_amount` (606), by the side followed | `net_amount`, less `discount` |
| `id_type` (606) | `rnc`: 9 digits is `1`, 11 digits is `2` |
| `itbis` (606 and 607) | `fiscal.itbis` |
| `legal_tip` (606 and 607) | `legal_tip` |
| `modified_ncf` (606), on a credit note tied to a purchase | `original_ncf` |
| `paid_on` (606), by payment form | `occurred_on` |
| `services_amount` (606), by the side followed | `net_amount`, less `discount` |

An explicit override stops inheritance even when the typed value equals the
source. Goods and services are overridden one at a time and restored together.
While one side is held apart with an amount and the other is not, the other
follows `net_amount_remainder`: the net after discount less the typed side
(`purchase_review.remaining_amount`), or null when nothing is left, so the two
add up to the net and neither is negative. A typed side larger than the net
leaves the other null and the 606 check `fiscal_invoice_total_conflict`
reports it. A side held apart with no amount moves nothing to the other.
Holding both apart keeps both as typed. Restoring either restores both sides
to their rule. Their sum must equal the net amount before export.

The rule for the two sides is `purchase_review.side_amounts`, from the side
the record follows. An open review follows `declaration_suggestions.amount_side`;
with none, both sides are null. Nothing suggested is saved on an open draft:
its stored declaration holds only the sides a person typed and, beside one
typed side, the `net_amount_remainder` on the other. The approval
saves the amounts its review showed. From then on the record follows the side
its saved amounts state (`purchase_review.saved_side`), so a corrected net
moves on that side and a record approved before this rule keeps its amounts.
The Tipo de gasto picks no side, for any record. An approved record saved
with neither amount reads `billed_amount_zero` until a person types one.
`goods` and `services` put the whole net after discount on that side. `mixed`
splits it by the receipt's lines. A receipt whose read printed both goods and
services carries `facts.lines`: each line's `kind` (`good` or `service`),
`amount` and `itbis_rate` (`18`, `16`, `exento` or null). The reader fills
`kind` and `itbis_rate` on a receipt item only when the line prints or clearly
implies them, and the fact is known only when every line has a kind and an
amount and both kinds are present (`purchase_review.mixed_lines`).
`purchase_review.line_split` gives Servicios and Bienes from the line amounts
before ITBIS when they add up to the net after discount to the cent: as
printed, or with each line's ITBIS taken out when every line states its rate.
When they do not, `purchase_review.share_split` applies only if the lines add
up to the receipt's total (lines printed with ITBIS, with a rate or not): Servicios is
the net times the services' share of the lines, rounded to the cent, and
Bienes is the net less Servicios. `field` is `receipt_lines` for both. A
`mixed` receipt whose lines do neither leaves both sides null, as with no
suggestion. The rate is used only for the exact check; the 606 has no new
field and stays one line. No model reads `facts.lines`. The fiscal declaration's
optional ITBIS override does not rewrite the main ITBIS fact. Main amount
updates refresh inherited fields on every revision.

With no declaration saved, the dossier of an open expense starts `dgii` from
the declaration its approval writes, so a fresh read shows every linked field.
Nothing is saved until a person saves or approves. While a person has given
no expense type or payment form, the links read the answer in
`declaration_suggestions`: the dossier shows Servicios and Bienes on the
suggested `amount_side` and the payment date that approving would save. The suggested answer itself stays out of
`dgii`, a saved declaration holds no value that came from a suggestion, and
the export still reads an unconfirmed expense type as missing.

The `dgii` of an open draft takes each answer from its first source, in this
order: what a person answered or overrode, a linked field they left blank
included; the suggestion in `declaration_suggestions`; then, for a blank
payment form with no suggestion, the form of the account that paid, whether
or not a declaration is saved. Each linked field follows from those answers.
An approval saves that `dgii`, with each suggestion saved as its answer.

The dossier of a purchase with a 606 declaration adds
`dgii_calculated: {billed_amount, itbis_advance}`, the two amounts the 606
calculates and no person enters. `dgii_validation.purchase_calculated` owns
both; the 606 line and the dossier read it, so the values match the line.
`billed_amount` is Servicios plus Bienes and `itbis_advance` is the declared
ITBIS minus ITBIS llevado al costo, each an exact two-decimal string. A blank
Servicios, Bienes or llevado al costo counts as zero, as on the line, so
`billed_amount` is never null and reads `0.00` with no amount. `itbis_advance`
can be negative. It is null only while the purchase has no ITBIS: the export
holds that record and writes no line. `dgii_calculated` is null for a sale and
for a record with no 606 declaration: Monto Facturado on the 607 is an answer
linked to the net amount, and the 607 line calculates nothing.

`paid_on` follows the payment form. For `01`, `02`, `03` and `07` it is
`occurred_on`. For any other code, or none, it is null for a person to give.
`modified_ncf` inherits only on a credit note (type 04 or 34) whose
`purchase_activity_id` names an approved purchase: its value is that
purchase's e-NCF or NCF. A debit note, or a credit note with no purchase, has
no entry and a person types it. An explicit fiscal date remains an override. An `occurred_on` outside
the accepted date range is never inherited as `paid_on`: the inherited value is
null, the fact keeps its evidence, and its date blocker stays. The existing monthly
sin-comprobante purchase cost remains the gross amount because its ITBIS is
not creditable; all other monthly net calculations use the same net owner.

`id_type`, `paid_on` and `modified_ncf` follow their source only while the
draft is open. An approval saves what the review showed. After that the
dossier and Registros carry an `inheritance` entry for the amounts alone, and
the 606 and 607 export the saved declaration as saved: no export or snapshot
recomputes a linked value. A declaration saved before `fiscal_overrides` was
recorded (null) keeps the fill its export has always had: a blank `itbis` or
`legal_tip`, or a 607 `billed_amount`, from the approved facts, never a 606 side, and a blank `paid_on` from `occurred_on` when the
stored bill mark is `Factura pagada`.

An accepted expense can have no saved declaration. The
dossier and the 606 read the declaration its facts state, the one an open
review builds: `id_type` from the RNC, the payment form of the stated Business
account (archived or not), each linked field at the value it follows, and every answer a person
never gave blank. The dossier carries the `inheritance` entries of an open
draft for it. It is built on each read and never stored; the first 606 write
on the record starts from it and saves it. A saved 606 declaration whose
`id_type` is null reads the Tipo Id its RNC states.

An accepted sale with no saved declaration shows a 607 line on read. Its
`billed_amount`, `itbis` and `legal_tip` follow their approved sources.
Unanswered fields stay blank. Full 607 validation reports the specific fields
it still needs. Reading the dossier or export summary does not save the line.
A purchase refund belongs to the 606 and requires its original purchase link.

`amounts_mismatch` is a warning review flag with `field: amount`, `confirm:
false`, `computed_sum`, `difference` and `includes_extra_charges`. The exact
decimal sum adds the net amount less `facts.discount` and the same
`AMOUNT_PARTS` components. The signed difference is gross minus that sum. The
boolean is true when a discount, or a nonzero tip, selective tax or other tax,
contributes to the sum. With ITBIS known it appears when
the absolute difference exceeds 0.01. With ITBIS unknown that part counts as
zero, and it appears only when the difference is below -0.01: ITBIS is never
negative, so it cannot close that gap. It is recomputed for every read and revision. The
existing `itbis_high` warning remains. New Montos fields and declaration ITBIS
overrides are excluded from the model-facing dossier and source text.

The dossier states the same check as `amounts_check: {state, difference}`.
Both views use the same server comparison: `difference`, with the signed
`difference` of the flag, exactly when the flag is present; `adds_up` when the
Total, a Subtotal and the ITBIS are known and no flag is present; `unchecked`
for a record with no fiscal facts, without a Total or a Subtotal, and while
the ITBIS is unknown, because an unknown ITBIS lets a gap pass. `difference` is null on the other two states.
A review shows the Total check on `adds_up` alone.

`net_amount.source` says who gave the Subtotal: `read`, `calculated` while the
server derives it, or `edited` once a person typed one. The Subtotal stays in
`editable_fields` in every state. A `montos.net_amount` of
`{state: "unknown"}` takes the person's Subtotal away, and the server derives
it again.

The dossier carries `note_kind`: `credit`, `debit` or null.
`fact_blockers.record_note` owns it. The comprobante number says it first,
the e-CF, else the NCF: types 04 and 34 are a credit note and types 03 and 33
a debit note, from `fiscal_identity.NOTE_KINDS`, the table the 606 and 607
checks read through `dgii_validation.is_credit` and `is_debit`. A record with
no note number is `credit` when its kind is `refund`, or when its declaration
holds `actual_refund` or a `modified_ncf`. Any other record is null. A review
shows NCF modificado on a note and the refund question on a purchase's credit
note.

The draft dossier carries `review_flags`, a list of `{code, field, confirm}`
objects, with the comparison fields above on `amounts_mismatch`,
computed on every read from the stored facts; nothing is written. `rnc_check_digit`
(field `rnc`) is a 9-digit RNC or 11-digit cédula whose check digit does not
match and that the DGII register does not list. `ncf_malformed` (field `ncf`) is
a present NCF or e-CF that is not B plus 10 digits or E plus 12. Both have
`confirm: true`. `itbis_high` (field `itbis`, `confirm: false`) is an ITBIS above
18% of the total minus the ITBIS, rounded to cents half to even, plus 0.55 in
the receipt's own currency (16% for a receipt dated before 2013), in decimal
math; a lower ITBIS is never flagged. The rate and the 0.55 are the ones the 606 holds an approved row for. The RNC and NCF stay exactly as
read. Every flag is one Listos gap: `rnc_check_digit` is `invalid_rnc`,
`ncf_malformed` is `invalid_ncf`, and any other flag is `review_flag`. So a flagged
record is accepted only by an approve request that names its gaps in
`accept_gaps` (see the Listos rule), and `confirm` no longer changes what the
approval refuses. The 606 export still refuses the
same check digit and NCF format. Month close lists a present but malformed NCF
in `ncf_malformed` as well as in `missing_ncf`; the reason codes are unchanged.
The web reads the Spanish for these flags from `business.dossier.review_flag`.

### Business activity feed

Actividad is always on. It has no server switch, and the workspace answer carries
no field for it. The web always shows its entry.

`GET /business/activity?limit=25|50|100&cursor=<opaque>` lists who changed what
and when in the working Business (the chosen `X-Business-Grant`'s Business, else
the caller's own), newest first. It is read-only and additive: no existing route
changes. The page is `{items: [...], next_cursor: string|null, actors: [...]|null}`;
`limit` defaults to 25 and accepts only 25, 50 and 100 (any other value is 422
`validation_error`). Each item is
`{id, occurred_at, actor, action, object, area, group, restricted, role, personal, include, decision}`.
`id` is an opaque, stable string per row. `occurred_at` is the row's server
timestamp.

`actor` is `{display_name, email, shown_as, kind, id, membership, avatar_theme, photo_url, photo_version}`, or `null` when the
source recorded no actor at all, or names an account with no profile and no
departure record (the client shows "Actor no registrado"; no row says who when
the record does not). Every row names its person live for the reader, as the
dossier does (#2219): a name added later shows on older rows, a member who
later left keeps their profile name, an unnamed member shows their email only
to a reader who manages the Business or is that member, and an account the
departure flow erased shows as a former member. Automated work (`extractor`)
has `display_name`, `email` and `shown_as` all `null`; the client words it. `kind` is `member`, `owner_via_agent` or `extractor`
(automated processing; the client names it Cuadrao). `id` is an opaque id per
person and Business, the same on every row of that person and in `actors`, never
an account id or an email; every `extractor` row of a Business shares one `id`.
`membership` is `current` while the person holds a live grant on the Business,
`former` once every grant of theirs is revoked or expired, and `null` when no
grant history exists (the extractor, an erased account).
`photo_url` is an expiring picture URL for a person visible under the same
live, seen-grant rule as the access list (the viewer also sees their own).
The actor's `avatar_theme` comes through the same rule. The photo URL is
`null` when the rule does not allow it, the person selected color, or no
photo can be served. `photo_version` names the photo as it does on `GET /me`
and is null exactly when `photo_url` is. Automated and erased actors have no
person appearance.

`action` is a closed enum of the ledger's own action names (`review_draft`,
`approve_expense`, `approve_income`, `approve_refund`, `capture_note`,
`prepare_attachment`, `rebind_attachment`, `settle_remainder`, `mark_personal`,
`decide_606`, `resolve_duplicate`, `edit_current_note`,
`append_supporting_file`, `unlink_supporting_file`, `restore_supporting_file`,
`receipt_upload`, `receipt_review`,
`receipt_confirm`, `set_business_rnc`, `set_business_legal_name`,
`business_propose_activity`, `business_attach_source`,
`business_propose_allocation`, `business_ask`, `owner_grant`, `grant_access`, `invite_access`, `accept_invite`,
`revoke_grant`, `revoke_invite`, `change_role`), two events read from other
tables (`ownership_transferred`: an accepted ownership transfer, the new owner
as actor at its acceptance; `receipt_reading_enabled`: the consenting member turning
Business receipt reading on, at its consent), plus `other`, which only a reader
whose live grant allows `manage` sees, for an action the feed does not know
yet; the server never echoes the stored command. Turning receipt reading off
does not list yet: the consent table records when, not who.

`area` places the action for the Area filter and is server-owned: `documents`
(`receipt_upload`, `prepare_attachment`, `rebind_attachment`,
`append_supporting_file`, `unlink_supporting_file`, `restore_supporting_file`,
`business_attach_source`, `resolve_duplicate`),
`records` (`review_draft`, the approvals, `capture_note`, `settle_remainder`,
`mark_personal`, `decide_606`, `edit_current_note`, `receipt_review`,
`receipt_confirm`, `business_propose_activity`, `business_propose_allocation`,
`business_ask`), `business` (`set_business_rnc`, `set_business_legal_name`,
the access changes,
`ownership_transferred`, `receipt_reading_enabled`); `invoicing` is reserved
and empty until invoice events carry an actor. `group` is the server catalog's
value for the `action_group` filter below. Both fields are `null` on `other`.
`restricted` is `true` for access changes, Business settings changes and
`other`. Only owners and admins receive these rows, and the client marks them
with a lock.

`object` is `{kind: draft|receipt|grant|invite, id, label, purged}` when the action names one
and the server knows its id, else `null`. It is the one thing the row is about,
and the client opens it from `kind` and `id` alone: a `draft` is a record
(`GET /business/drafts/{id}/dossier`), a `receipt` is an uploaded document
(`GET /business/receipts/{id}`); a `grant` and an `invite` open nothing.
`receipt_upload`, `receipt_review` and `receipt_confirm` name the one receipt
their first stored subject answers to: an upload that holds a document, or a
draft of the legacy receipt surface read from exactly one upload. A subject
that is no receipt of this Business names nothing (`object: null`).
`delete_document` and `restore_document` name the receipt the same way when
their draft was read from one upload, else the draft. `label` is a human name for the
object from a record the reader may read, else `null`: a draft's counterparty
when it is known, a receipt's file name, a grant's person by their current profile label. An invite
names only an email, so its label is always `null`. `purged` is `true` when a
document purge removed the draft or upload, read from the purge record; its
`label` is then always `null`. It is `false` otherwise. No amount, email or other
field of the command leaves the ledger.

Some actions carry one typed field of the stored command, `null` elsewhere:
`role` (`owner|admin|editor|viewer`) on `grant_access`, `invite_access` and
`change_role`; `personal` on `mark_personal` (`true`: marked personal; `false`:
returned to the Business); `include` on `decide_606` (`true`: included in the
606); `decision` on `resolve_duplicate` (`different_purchase`, or
`same_purchase`: the document was deleted as a duplicate). The client
localizes them.

Filters, all optional query parameters, narrow the page on the server:
`from` and `to` (`YYYY-MM-DD`, calendar days in the Business time zone,
inclusive; `to` before `from`, or `to` on the calendar's last day
`9999-12-31`, is 422 `invalid_date_range`), `actor` (repeatable
`id` from `actors`, at most 50), `area` (repeatable, at most 4) and
`action_group` (repeatable, at most 9: `uploads` for `receipt_upload`;
`reading` for `prepare_attachment`; `reviews` for `review_draft`,
`receipt_review`, `business_ask`, `resolve_duplicate`; `approvals` for the
approvals, `receipt_confirm`, `decide_606`; `edits` for `capture_note`,
`settle_remainder`, `mark_personal`, `edit_current_note`,
`business_propose_activity`, `business_propose_allocation`; `files` for
`rebind_attachment`, `append_supporting_file`, `unlink_supporting_file`,
`restore_supporting_file`, `business_attach_source`;
`invoices`, reserved and empty; `access` for the access changes and
`ownership_transferred`; `settings` for `set_business_rnc`,
`set_business_legal_name` and `receipt_reading_enabled`). Values of one filter are OR'ed and the filters are
AND'ed. An unknown value is 422 `validation_error`. An `area` or
`action_group` filter matches catalog actions only, so `other` never matches
a filter, for any reader.

`q` (optional, at most 512 characters; blank is no query) keeps the rows whose
actor `display_name` or object `label` holds the query, read as the Business
search reads a record: every word, accents and case aside. It reads only what
the row shows this reader, never an action name, an id or a stored command, and
it is AND'ed with the other filters. One answer scans a bounded stretch of the
history, so with `q` a page may hold fewer than `limit` items, or none, and
still carry a `next_cursor`; the client follows it until it is `null`. `q` does
not narrow `actors`.

`actors` lists, on the first page only (`null` on a cursor page), every actor
with at least one row the reader may see under the `from`, `to`, `area` and
`action_group` filters (the `actor` filter does not narrow it), as
`{id, display_name, email, shown_as, kind, membership}` sorted by name, else
email, each named live for the reader. An actor whose only rows are manager-only never appears in a
member's `actors`.

Only rows whose outcome is `applied` list; refused, failed, stale, replayed and
in-flight rows do not. Ledger marks of a read or a look-up (`access_seen`,
`business_read_context`, `business_find_related`, `business_explain_status`)
are not changes and never list, and neither does `email_ai_consent_declined`,
the owner's own answer to the one-time email AI notice, which changes no
Business record. `business_ask` lists, because an applied Ask opens a question
on the draft it names. A member whose live grant allows `read` sees only the
listed actions with a member audience; an action the feed does not list
never reaches a member, so a new ledger action stays hidden from members until
the feed names it. The access changes (`owner_grant`, `grant_access`,
`invite_access`, `accept_invite`, `revoke_grant`, `revoke_invite`,
`change_role`), `ownership_transferred`, the Business settings changes
(`set_business_rnc`, `set_business_legal_name`, `receipt_reading_enabled`) and
`other` list only for a reader whose live grant allows `manage`, the same rule
as `GET /business/access`, in rows, in `actors` and under every filter. The
page is scoped to one Business; a cursor from another Business positions
within this one and reveals nothing of the other.

`next_cursor` is an opaque cursor for the older rows, `null` on the last page.
The order is `occurred_at` descending with a stable tie-break, so a page does
not move when a newer row lands: a cursor taken before new activity continues
from the same row. A cursor is bound to the filter set that issued it: sent
with any other `from`, `to`, `actor`, `area`, `action_group` or `q`, or one the feed
did not issue, it is 422 `invalid_cursor`. The in-memory app keeps no ledger:
the read answers 200 with `items` empty, `next_cursor` null and `actors` empty
once the caller's Business exists. A missing, foreign, revoked or expired
`X-Business-Grant` answers 403 `business_grant_not_live`; a caller whose own
grant is no longer live answers 404 `business_record_not_found`; a ledger that
cannot be read answers 503 `business_activity_unavailable`. Every answer is
`Cache-Control: no-store`.

### Business customers and invoice editor

The default-off `CUADRAO_BUSINESS_INVOICING_ENABLED` gate requires the existing
Business surface, durable store and a wired fiscal provider; every route below
answers 404 `business_invoicing_unavailable` otherwise, and
`GET /business/workspace` reports the same gate as `invoicing_available`.
Every request rechecks the selected live
Business membership and closure. All responses use `Cache-Control: no-store`.
Read requires read permission; create, save and prepare require prepare permission.
Only an Owner can submit the existing fiscal operation.

| Method and path | Request | Result |
| --- | --- | --- |
| `GET /business/customers` | `page`, `page_size`, `search`, `archived` | Business-scoped customer page |
| `POST /business/customers` | `{data,archived}` plus `Idempotency-Key` | 201 customer; incomplete identity is 422 |
| `GET /business/customers/{customer_id}` | none | Customer with version and timestamps |
| `PUT /business/customers/{customer_id}` | `{data,archived,expected_version}` plus `Idempotency-Key` | Versioned customer, including archive/restore |
| `GET /business/invoices` | `page`, `page_size`, `search`, `currency`, `stage`, `date_from`, `date_to`, `sort` | Rows, matching total, period stage counts, per-currency billed sums, query version and `issuance_available` |
| `POST /business/invoices` | `{data}` plus `Idempotency-Key` | 201 saved incomplete draft and immutable revision |
| `GET /business/invoices/{invoice_id}` | none | Complete saved draft, revision, exact amounts, field errors and optional operation |
| `PUT /business/invoices/{invoice_id}` | `{data,expected_version}` plus `Idempotency-Key` | New immutable revision, or 409 with attempted input and current version |
| `POST /business/invoices/{invoice_id}/prepare` | `{expected_version}` | Same invoice with one immutable existing fiscal operation |

Stable invoice/customer/revision IDs are UUIDs. Item IDs remain stable strings.
Future payment/allocation IDs are Business-scoped UUIDs, with allocations referring
to `invoice_id`; this slice creates no payment or allocation record. Payment facts,
collected amount and outstanding balance remain unknown/null. Delivery preparation
stores To, up to five Cc addresses and a separate 500-character message; it is always
`not_sent`. No request here sends email, records a payment or creates a schedule.

`data` stores `customer_id` separately from partial `customer_input`, item strings
(description 160, quantity, price, tax, line discount), DOP/USD/EUR, issue/due dates,
terms/instructions/notes (500 each), delivery preparation and explicit fiscal
classification. Saving a draft never creates a customer. Contact changes never
refresh existing draft or issued snapshots implicitly; the client must explicitly
save the selected contact values into a new draft revision. Archive hides the
contact from default selection and blocks new preparation while preserving history.

Decimal arithmetic rounds each line subtotal and tax half-up to two places, with
line discount before tax. Numeric API values are decimal strings. Invalid partial
numbers retain their original strings and produce null totals plus field errors.
Idempotency binds Business plus key to the entire command independently from version
checks. Duplicate retries return the saved command result. A different command with
the same key returns 409. A stale save returns 409 `invoice_version_conflict` with
`context.attempted` and `context.current_version`; the current revision is unchanged.
Prepared invoices refuse further draft saves, including when submission is uncertain.

Preparation uses the configured sandbox manifest only for its authorized issuer,
account/company and reserved E31/E32 number. The saved revision supplies line items,
buyer, dates and amounts. Current Business country must be DO and saved issuer
identity must match the configured issuer. Full issuer/customer/revision/payload
snapshots bind atomically to the existing operation. Repeated preparation returns
the same operation, and a reserved number cannot bind to another invoice.
Linked artifact retrieval additionally checks XML total/buyer/currency and PDF text for the expected number, issuer, amount and DOP marker; a mismatch is unavailable and never authorizes another issue.
The legacy case-based endpoint remains compatible. Operation responses add nullable
`invoice_id` and `invoice_revision_id`; private snapshots never enter public responses.

The first issuing envelope requires DOP, explicit goods/services, taxable/exempt,
18/16/0 percent tax, tax excluded from line price, cash/credit and income type.
USD/EUR and tax-included drafts remain saved with explicit preparation errors.
Preparation enforces item description 80, customer name 150/address 100 and payment
term 15 characters. Notes and instructions join with two newlines into the official
PDF note, at most 250 combined; the original fields remain separate in the immutable
snapshot. That PDF note is not an XML fiscal field. No truncation or prose inference
occurs. Line discounts include their matching amount subdiscount. A discrepancy
between per-line rounding and fiscal tax-bucket rounding refuses preparation.

Invoice queries use issue-date bounds inclusively, with no date restriction by
default, and numbered pages of 25/50/100. Sort is creation time plus unique ID.
Search covers saved customer name, fiscal number, invoice ID and notes. Matching rows/counts/sums
share the same filters and database snapshot. Stage counts omit search/currency/stage
filters. Stages are draft, issued, processing, rejected and uncertain. Payment-based
stages are unavailable until shared allocations exist. Only the first confirmed
accepted/accepted-with-observations fiscal outcome enters billed sums. Query version
changes with saved revisions and fiscal observations; clients refresh explicitly.
`issuance_available` is true only when the fiscal operation service is wired in the
serving process, the same condition that lets `prepare` and submit answer instead of
404 `fiscal_sandbox_unavailable`. Clients disable preparation and issuance when it is
false. It names no provider, configuration or credential.

### Business fiscal sandbox operations

All paths below use `/api/v1`. The default-off fiscal surface also requires the
existing Business surface and durable store. Member routes use the live selected
Business grant (`X-Business-Grant`) and return `Cache-Control: no-store`.
An operation that belongs to an invoice (`invoice_id` set) is Facturación's:
its read, submit and artifact routes answer 404 `business_invoicing_unavailable`
while `invoicing_available` is false, from the same gate as `/business/invoices`.
The manifest lane (`POST /business/fiscal-operations` with `case_id`, and the
operations it creates) and the emission webhook stay on the fiscal gate alone.

| Method and path | Request | Result |
| --- | --- | --- |
| `POST /business/fiscal-operations` | `{case_id}` only | 201 stable operation from the protected synthetic manifest; live member prepare authority |
| `GET /business/fiscal-operations/{operation_id}` | none | 200 scoped operation; live read authority |
| `POST /business/fiscal-operations/{operation_id}/submit` | `{payload_digest}` | 202 current human owner plus approve; separate contact gate; repeated requests never contact again |
| `GET /business/fiscal-operations/{operation_id}/artifacts/{xml|pdf}` | none | 200 private file proxy; scoped read authority rechecked after network work |
| `POST /webhooks/fiscal-sandbox/emission` | documented emission JSON, at most 32768 bytes | 202 only after durable commit or recognized duplicate; authenticated exact probe 200 |

The operation response is `{id,business_id,case_id,kind,number,payload_digest,provider_id,state}`.
State has `submission` (`prepared`, `contacted`, `unknown`, `identified`),
`processing` (`unreported`, `REGISTERED`, `TO_SEND`, `WAITING_RESPONSE`, `TO_NOTIFY`, `FINISHED`),
`legal` (`unreported`, `ACCEPTED`, `ACCEPTED_WITH_OBSERVATIONS`, `REJECTED`), independent
`xml` and `pdf` (`unreported`, `available`, `unavailable`, `retrieval_failed`),
`delivery: not_requested`, `reconciliation` (`not_needed`, `pending`, `identity_missing`,
`exhausted`, `conflict`), bounded sanitized `diagnostics`, and `needs_review`.
Private payload, provenance and storage URLs never appear in the response. The first
terminal legal outcome remains sticky; conflicting terminals require review.
Accepted status survives XML/PDF failure. No fiscal endpoint records money or changes
receipt ingestion, financial approval, collection state or tax exports.

Preparation rejects caller numbers, payloads, buyers, URLs or digests (422). Same manifest
identity returns the same operation across actors and HTTP keys; changed identity conflicts
(409). Foreign operations are 404; lost authority is denied by existing Business rules.
Submit digest mismatch is 409 `fiscal_payload_changed`; disabled contact is 403
`fiscal_contact_disabled`. Artifact unavailability is 409 `fiscal_artifact_unavailable`.
No retry-issuance, renumber, clone, reset or email endpoint exists. Unknown without a
validated external ID requires reconciliation and never permits another create call.

Callbacks require `X-Cuadrao-Fiscal-Callback`, compared in constant time before parsing.
No browser session or callback Business ID selects the target. Exact issuer/number/type
on an already contacted selected manifest operation may bind the first external ID.
Unknown, mismatched, unsupported or post-purge events remain quarantined. Authentication
failure is 401; oversized body 413; invalid JSON 422; failed durable persistence 503.
Probe JSON is exactly `{message:"Test message"}` and creates no fiscal observation.

`GET /business/fiscal-profile` returns `{name, tax_id, legal_name, can_edit}` under the same live read
grant. Optional `draft_id` supplies the existing canonical Business anchor.
`name` is the Business name the switcher lists, null while the Business keeps a default name.
`tax_id` is null until a member with `manage` sets one.
A set tax id is `{type, value}` where `type` is `rnc` or `cedula` and `value` is digits only.
An RNC is 9 digits. A cédula is 11 digits. Leading zeros stay. `legal_name` is null until a
person who manages the Business confirms one, else `{value, confirmed_at}`: the razón social
and when it was confirmed. `can_edit` is true for a person with `manage` in that Business. The route does not take a space id, so another Business is not addressable here.

`PATCH /business/fiscal-profile` requires a person with `manage` and
`Idempotency-Key`. The body is `{name, previous_name, tax_id, previous_tax_id}`.
`name` is 1 to 80 characters after trimming. `previous_name` and `previous_tax_id` must
match the stored profile. `previous_name` is null for a Business that keeps a default name, and a default name sent there is read as null. A mismatch is 409 `stale_version`. Spaces and hyphens in
`value` are removed before storage. `tax_id: null` clears the filer id. The 606 and 607
header and file name use the stored digits. The switcher reads the stored name on the
next space list.

Only one open Business can hold a given RNC or cédula. A changed number held by
another open Business returns 409 `business_rnc_registered`. The attempted
profile change is discarded. When the caller has a live grant there, the problem
includes `context.existing_grant_id` so the app can switch to that Business.
The refusal omits the holder's space id, name and owner. A closed Business
releases its number for reuse.

A person can make five registration checks in ten minutes across their Businesses.
A check occurs when a valid save claims a changed, non-null number. Clearing the
number, editing only the name and replaying an accepted save consume no checks.
The sixth check returns 429 `too_many_requests` with `Retry-After` in seconds
before the server checks who holds the number. The window is per API process
and resets on restart.

Validation failures are 422 and the problem `code` says what to fix.

- `tax_id_type` means the type is not `rnc` or `cedula`.
- `tax_id_not_digits` means the value has a character other than a digit, a space, or a hyphen.
- `tax_id_length` means an RNC is not 9 digits or a cédula is not 11 digits.
- `tax_id_all_zero` means every digit is zero.
- `business_name_invalid` means the name is blank or longer than 80 characters.

A member without `manage` receives 403 `business_permission_denied`. Each accepted change
is an immutable action receipt with the actor and the time. Replaying the same key returns
the saved profile and does not write again. The first tax id a Business saves
(none stored before) types its open drafts once more by the read's rule: a `recibo`
the read chose whose issuer RNC is that tax id becomes a `venta` with
`document_type_detected` true, in one revision that names its client as a type
change in review does. A type a person named, an approved
record and a draft with another issuer stay as they are. The answer is the profile plus
`retyped_drafts`, the number of drafts that save moved to `venta`: zero for every save
but that first one, and the same number when the key is replayed. Each moved draft's
`history` entry carries `reason: "business_rnc_set"`; every other entry carries
`reason: null`. The server stores the reason on the revision and the count on the
save's action receipt, so the web shows the note and the count and never infers
them from the actor or the facts. A change from one tax id to another types no existing draft
again: only documents read after it are compared with it. A change of tax id, or clearing it,
clears the stored legal name; a change of name alone keeps it.

`POST /business/fiscal-profile/registry` checks a tax id against the DGII registry, through
the same registry reader that verifies counterparties. The body is `{tax_id: {type, value}}`,
validated and cleaned as in `PATCH`, with the same 422 codes. Any member whose live grant
allows `read` may ask, so the receipt review can check a supplier's RNC for every role.
It writes nothing. The answer is
`{tax_id, verification, record, checked_at}`. `verification` uses the counterparty words:
`verificado` (the registry lists it as active), `no_activo` (listed with any other status) or
`sin_verificar` (not listed; `record` is null). `record` is `{rnc, name, trade_name, status,
file_date}` from the registry row; `status` is the registry's own text. A registry failure is
the standard 500 problem with its reference.

`PUT /business/fiscal-profile/legal-name` stores the registry's name for the stored tax id
and requires the same `manage` permission and an `Idempotency-Key`. The body is
`{legal_name, previous_legal_name, tax_id, confirmed}`. `legal_name` is the name the person
saw, 1 to 250 characters after trimming, or null to clear the stored one. A non-null
`legal_name` needs `confirmed: true`, else 422 `legal_name_confirmation_required`, and the
registry must list the stored tax id, else 422 `legal_name_not_in_registry`. The server
stores the registry row's own name, never the client's: a `legal_name` that differs from it
(the registry was refreshed in between, or the name was never the registry's) is 409
`stale_version`, as is a `previous_legal_name` other than the stored legal name or a
`tax_id` other than the stored tax id. A blank or too long name is 422 `legal_name_invalid`. The server stores
who confirmed it and when, and writes one `set_business_legal_name` action receipt, listed in
the activity feed. Replaying the same key returns the saved profile and does not write again.
The response is the fiscal profile.

`GET /business/fiscal-profile/fields` supplies the form controls from the same
typed declaration and annex column definitions used by the exporter. Each field
adds `labels`, the label of each option that has one, by code, from the one
code table (`argus.domain.business.dgii_codes`): the 606 `category` (Tipo de
Bienes y Servicios Comprados, 01 to 11) and `payment_method` (Forma de Pago,
01 to 07). Every other field's `labels` is empty. Codes are unchanged.

The summary keeps positive credit-note magnitudes separate from signed
economic reductions. B02 purchases stay in recorded money and are excluded from
606. Small B02 sales go to a separate consumption summary; reportable B02 detail
also stays in that summary. Tax allocations, exact Decimal totals, exclusions,
validation issues, approval revisions and source links remain machine-readable.
Unknown facts are never replaced by zero or inferred tax rates. Cross-period or
older credit-note tax treatment, issued e-CF in 607, and unsupported document
types require review. The formatter does not decide final deductibility.

**Business attachment preparation.** The existing consented Business upload and preparation routes use the shared document extractor, then the canonical Business Actions finalizer. No new HTTP route, caller-supplied actor/grant, or approval endpoint is added. Server dispatch captures the original preparing member's exact grant and issuer, Business owner, source connection/hash, consent and explicit target. Current web upload dispatch uses `target: null` for a new draft. An internal existing-draft target requires its exact open version; it must not fall back to creating a different draft.

The finalizer reads and locks the saved extraction batch and original binding. It rejects a caller checkpoint digest that differs from the canonical saved-batch digest. A supported single receipt purchase becomes an unverified canonical draft linked to its original attachment. Absent extraction values preserve existing facts; unassigned or extracted unknowns can be filled. Human or matched uncertainty remains unchanged. Equal values preserve existing provenance; different attributed known values require review. Extracted currency may replace the existing unsourced DOP default. Fiscal values remain unverified and missing fiscal fields are not invented. This operation neither approves the draft nor changes Money balances or converts a legacy import.

Original access, issuer, current source/consent and document lease are checked before extraction and again in the completion transaction. A new grant cannot substitute for the captured grant. Exact replay requires current access and returns the original settled result without another revision. Source, draft revision/link and action receipt commit together; a failed completion check rolls them back.

Existing `ARGUS_INGESTION_ENABLED` and `ARGUS_DOCUMENT_EXTRACTION_ENABLED` gates remain the rollout controls and default off. This candidate adds no separate bridge switch: enabling those gates makes a consented Business upload use the bridge. The extraction setting blocks new model calls; a direct resume of an already-saved batch can still reach completion. Integration delivery keeps the existing gates off. Enabling, connected UI acceptance and model-quality acceptance remain separate decisions.

**Evidence limit.** An invoice amount due is not proof that payment occurred. This candidate's unverified extraction and draft creation do not establish payment, fiscal validity or accounting acceptance. The current receipt/invoice interpretation quality gate remains open; these contract paragraphs do not claim it is solved.


**Human note capture contract.** `POST /business/captures` takes
`{text, draft?: {draft_id, version}, document_type?: "recibo" | "venta"}` and
`Idempotency-Key`, returning the existing
`BusinessDossier`. A body without `draft` starts a draft, and is refused with 404
`business_typed_notes_unavailable` and `Cache-Control: no-store` while
`CUADRAO_BUSINESS_TYPED_NOTES_ENABLED` is off (the default; see
`typed_notes_available` on `GET /business/workspace`). The refusal comes before
the idempotency key is read, so nothing is stored. A body with `draft` is never
refused by this switch. This foundation supplies its command and receipt constraints;
route/service implementation is a separate owned slice. `text` is 1–500
characters, the same limit as a record's current note (`NOTE_MAX_LENGTH`),
rejects whitespace-only input and U+0000 (NUL), and is retained
verbatim without rewriting accepted text. The optional `draft.version` must be
an exact JSON integer of at least 1; booleans, numeric strings and floats are
rejected for this capture command. The body
contains no actor, client, grant, issuer or source IDs. Without `draft`, the
server resolves the authenticated owner's existing Business and live prepare
grant; it never creates a space or chooses an accountant's client implicitly.
With `draft`, it resolves that canonical record's client and live prepare grant
and requires its exact open version. Accepted-record append is unsupported.

The server persists an immutable original `MessageSource` with kind `message`
and channel `web`, linked to the canonical candidate and a revision. It does not
turn the text into inferred facts or an agent proposal. New drafts have unknown
facts except the existing unverified DOP currency default. A new note takes the
upload's type rules: a named `venta` starts as income, a named type is not
detected, and an unnamed note is a detected `recibo`, because typed text carries
no issuer RNC for the read's rule to match. `document_type` with `draft` is
`422`; an existing draft changes its type through review. Appending a note
advances the revision while preserving facts and question states. The source,
candidate/link, revision and human `capture_note` command receipt commit in one
transaction without a model call, money write, consent change or agent turn.
The receipt retains actual member/grant/issuer provenance and its original
draft/version result. Replay requires the same input and authority, creates no
new evidence, and returns the current dossier of that same draft; it does not
claim the current version equals the original capture version. Input drift,
stale targets, foreign targets and missing capabilities use the errors above.

**Typed purchase.** The same `POST /business/captures` saves a purchase with no
paper. The body adds `purchase: {amount, occurred_on}`; `text` is the supplier
or description, at most 200 characters. `amount` is positive, with at most two
decimals. `purchase` with `draft` or with `document_type` `venta` is `422`. The
draft starts with the facts the person typed: `kind` `expense`, `amount`,
`occurred_on`, `counterparty` (the text without its outer spaces) and
`receipt_state` `no_receipt`, each `member_set`, plus the DOP default. Nothing
else is filled: no account, funding, business share, category, fiscal number or
declaration. So the dossier reads `sin_comprobante` true and needs no account.
The draft stays open, is listed as a note in the Bandeja and is never Listos, so
`approve-listos` refuses it with `not_listo`. A person reviews it and the owner
accepts it alone, over its `not_read` and `sin_comprobante` gaps. Once approved it counts in the books at its whole total, and
the DGII packet leaves it out with disposition `excluded`, reason
`no_fiscal_number`, and no month-close `missing_*` line.

`GET /business/captures?q=&limit=&view=` returns `{items: [...]}` under the owner's
existing Business and live read grant; it does not infer an accountant's client.
The in-memory app keeps no notes: the read answers 200 `{items: [], has_more:
false}` once the caller's Business exists, while `POST` stays 404
`business_unavailable`.
`view` is `all` (default) or `inbox`. `inbox` keeps only the notes of drafts
awaiting review (`open` or `accepting`) that no receipt source carries, which is
what the Bandeja lists as notes; a note added to a receipt's record is part of
that receipt's row. Search keeps `all`, so every saved note stays findable.
`q` defaults to empty, is at most 200 characters, rejects U+0000 (NUL), and
matches a literal case-insensitive substring of original text (`%` and `_` are literal).
`limit` is 1–50, default 20. Items contain `draft_id`, current `version`, the
`revision` the note created (the number the draft's history lists; the web shows
it as the note's revision) and `review_state`, plus original `source_id`, `text`
and `received_at`. Each item carries `bandeja_group`, the group and `label` its
draft's state gives (see receipt activity). Selection
follows successful capture receipts through their exact immutable revision and
source, ordered by source receipt time descending, then source ID descending.
Each item represents a note; multiple notes may name the same draft. Reviewing
or recording a draft does not rewrite or remove its original notes from search.
Each item also carries `earlier_count`, how many notes of the same draft were
received before it (by receipt time, then source ID), counted over every note
of that draft, not only the page or the notes `q` keeps; the newest note of a
draft therefore says how many came before it. The page carries `has_more`,
true when notes exist past `limit`; the server reads one row past the limit
to say so, and the web no longer infers it from a full page.

Every mutation persists canonical normalized input hash and outcome under its
idempotency key. A same-input replay returns its recorded result. A changed
input conflicts. Grant and expected-version checks and the acceptance claim
share one SQL transaction. The current recording path commits that claim before
MoneyService writes; this is not one SQL transaction spanning money. Recovery
uses the stored canonical MoneyService request/key and converges to one effect.

Agent turns persist the typed action plan before any writes, together with
server-derived `plan_actor: ActorProvenance` metadata outside the model plan.
Its actor ID must match the turn actor and its grant snapshot cannot change.
Every action receipt, including a human web command without a turn, stores its
immutable actual `actor: ActorProvenance`; a planned action must match its
plan actor snapshot. Resume rechecks that same live grant and refuses revocation
rather than substituting a different current grant. Each action receipt
is keyed by `turn_key + action_index` within the trusted client/actor scope.
Per `(space, sender)` durable leases use monotonic fences and arrival ordering.
A worker with an expired/replaced fence cannot commit. Persisted model and reply
states distinguish pending, completed and unknown outcomes. An unknown model
call or outbound delivery must be reconciled before another attempt.

The first foundation defines direct explicit client-scoped grants to named
humans, with actual actor and issuer provenance. It issues no grants or owner
backfill. Firm-to-human delegation remains blocked on a real firm identity and
issuer policy; an opaque invented firm identifier is not authority. A grant for
client A never grants client B. Source, history and dossier projections are
server-only, resolved through live grants on every read. No portfolio route or
new top-level review UI is introduced.

#### Existing pilot behavior

The pilot-wide availability gate is retired. Ingestion and extraction keep their
own controls. With
`ARGUS_DOCUMENT_EXTRACTION_ENABLED` off, only receipt upload and preparation
answer 404. Saved receipts stay readable and downloadable, and review,
confirm, hand entry, expenses and the space routes keep working. Every response is
`Cache-Control: no-store`. The routes are registered-only and match
`web/lib/business-api.ts`.

**Business has its own space.** Each person has at most one Business space,
owned only by them. Each route takes its scope from
`resolve_business_scope(person)`, never from the client, and reads and writes
only that space's accounts, documents, imports and expenses. Personal routes
never return Business records, and a Business route never returns Personal
ones: an id from the other side, or from another person, is 404. Until the
person starts their space, every route below except POST `/space` answers 404
`business_space_missing`
([slice plan, PR #910](https://github.com/lagarcess/argus/pull/910)).

- POST `/api/v1/business/space` takes `{name?, language?, country?}` and
  answers 201 `{id, name, country, currency}` with a new space, or 200 with the
  existing one unchanged when the caller still has live read access. An
  unavailable or revoked default Business returns `404 business_record_not_found`;
  replay neither restores membership nor creates a second Business.
  Without `name` the space is named "Mi negocio", or "My business" when
  `language` is `en`. Either one is a default name. Every response that names a
  Business sends `null` in place of a default name: the space and its naming
  state, the space list and closed spaces, the Business profile, the fiscal profile, the record
  context `space_name`, recipient invitations, transfers, owned and closed
  lifecycle spaces and account deletion. Each client shows its own localized
  title for an unnamed Business. Concurrent calls create one space. A name is 1 to 80
  characters after trimming, else 422.
  `country` is `DO`, `US` or `CA`, default `DO`, else 422. It is set once: a
  later call with another country returns the existing space unchanged. The
  space's `currency` follows its country (`DOP`, `USD`, `CAD`).
- POST `/api/v1/business/spaces` explicitly creates an additional empty Business.
  Required JSON is `{name, country}`; country is `DO`, `US` or `CA` and name uses
  the existing trimmed 1–80 character rule. `Idempotency-Key` is required, 1–200
  nonblank characters. The actor must have an existing open legacy default slot,
  otherwise `409 business_default_required`. Slot existence does not expose its
  data or restore revoked access. The legacy POST above remains first bootstrap.
  Creation and creator Owner membership commit together. Response is the existing
  `{id, name, country, currency, logo_url}` shape, 201 on first commit and 200 on
  replay. `name` is null when the name sent is a default name. Reuse of a key with different normalized input is `409 idempotency_conflict`.
  Distinct keys may create more Businesses. Replay checks current access to the
  returned Business and never restores grants. To select the returned ID, refresh GET `/spaces`, match `space_id`, and send
  that row's `grant_id` as `X-Business-Grant`, including for Owner rows. An Owner
  role does not mean clear the grant header. Creation does not change the default. No accounts, receipts, aliases, image,
  fiscal setup or documents are copied or provisioned. Actor locking serializes
  this operation with legacy bootstrap. No read or sign-in creates a Business.
  Creation accepts no appearance field and starts with default appearance. An
  optional avatar is saved by profile PATCH after creation; an optional image
  requires asset upload followed by profile PATCH against the returned ID. Keep
  the original creation key stable, with separate upload/save keys. If appearance
  fails, report that the Business exists but its appearance is pending or failed;
  retry appearance on that same Business, never create another Business to retry.
  Only name, country and creator Owner creation are atomic in the create command.
- GET/PATCH `/api/v1/business/spaces/{space_id}/profile` use a stable Business ID.
  Every request checks current membership; reads need `read`, saves need `manage`
  (Owner/Admin). If `X-Business-Grant` is supplied, it must name the same Business.
  Missing/foreign targets return 404; revoked grants and insufficient permissions
  return 403 where the existing grant contract applies. All responses are no-store.
  GET returns `{space_id, name, country, currency, revision, details, appearance,
  image}`. PATCH requires `Idempotency-Key` and `{expected_revision, name?, details?,
  appearance?}`. Omitted fields remain unchanged. Name is the canonical display
  name in `spaces.name`; explicit null/empty names fail validation. Country and
  fiscal identity are not editable here. A stale revision returns
  `409 business_workspace_stale` without changing saved state. Legacy rename and
  fiscal display-name writers also advance this revision. A no-op does not advance
  it. Replay checks current permission and returns the current saved projection,
  without reapplying an older draft. Reusing a key with a changed command conflicts.
  Keys are scoped by actor and operation; save/upload commands include the Business
  ID in their compared payload, so a key cannot silently be reused for another Business.
- `details` contains optional Business-provided strings `address` (200), `province`
  (80), `municipality` (80), `email` (254), `phone` (40), `website` (2048), and
  `description` (280). Limits apply after trimming/normalization. PATCH merges only
  supplied detail keys, preserving independent contact/presence saves. A supplied
  null or empty string clears that detail; `details: null` clears all seven.
  Empty values read as `""`. Address does not require province/municipality.
  Optional email must have a basic email shape. Websites without a scheme gain
  `https://`; only HTTP(S), a dotted hostname, no whitespace and no userinfo are
  accepted. A phone is a Dominican Republic or United States number: ten
  national digits, or eleven with `+1` or `1` in front. The national number
  matches `[2-9]XX[2-9]XXXXXX` and its area code is a geographic, in-service code
  of either country (`src/argus/domain/business/phone_area_codes.py`). Any other
  character is dropped. A number has one form, `+1 809 555 0142`, owned by
  `display_phone` in `src/argus/domain/business/phone.py`: it is saved and
  returned in that form, and a valid number saved in another form (such as
  `809-555-0142`) is returned in it too. There is no rule for other countries.
  Saving does not verify these facts or activate invoicing.
- The no-store profile GET and PATCH response carries `location_directory`:
  `{version, provinces}` for a Dominican Business, or `null` for other countries.
  Each province has `{code, name, municipalities}`; each municipality has
  `{code, name}`. An unloaded directory returns `version: null, provinces: []`.
  For a Dominican Business, profile PATCH stores the ISO 3166-2:DO province
  code and the four-digit ONE province/municipality code as strings. The server
  rejects new or changed values outside the selected parent with
  `422 invalid_business_details` and `invalid_business_location` in
  `context.field_errors`. Changing the province clears an unchanged municipality
  outside it. Unchanged legacy text reads and saves as-is; other countries still
  accept free text. The stateless detail check does not validate location pairs.
- The server is the only owner of the email, website and phone rules; clients
  hold no copy. A PATCH whose only failures are detail fields returns
  `422 invalid_business_details` with `context.field_errors`, a map from each
  refused detail field to one code: `invalid_business_email`,
  `invalid_business_website`, `string_too_long`, or for a phone
  `invalid_business_phone_empty` (no digits), `invalid_business_phone_length`,
  `invalid_business_phone_format` or `invalid_business_phone_region` (another
  country or an unassigned area code).
  Nothing is saved. Any other body failure keeps the general `422 validation_error`.
  A detail saved before a rule existed that does not pass it is still returned
  by GET as saved, and it does not block a PATCH that leaves that field out.
- POST `/api/v1/business/profile-details/check` applies the length, email,
  website and phone rules to its body and saves nothing. It takes any subset of the seven
  detail keys and needs a signed-in Business person. It returns 200 with those
  keys in their saved form (a valid phone as `+1 809 555 0142`, a website with
  its scheme), or the same `422 invalid_business_details` answer. The web calls
  it when a field is left and shows the returned phone in the field; it holds
  no phone formatter. Responses are no-store.
- Appearance is `{kind: "default"}`, `{kind: "avatar", token, mark}`, or
  `{kind: "image", asset_id, crop}`. Avatar tokens are `ocean`, `ember`, `gold`,
  `slate`, `teal`, `indigo`, `plum`; mark is `initials` or `icon`. Crop is
  `{mode: "fit"|"fill", zoom: 1..4, x: -1..1, y: -1..1}` with finite numbers.
  The geometry matches the approved identity editor: fit uses the smaller scale,
  fill the larger; zoom multiplies it, and x/y shift by half the absolute remaining
  frame width/height. Appearance null or default resets the saved identity.
  Cancel sends no PATCH and preserves it. Personal photos and invoice logos are separate.
- The Business profile includes `picture_transport: {edge, media_types}`.
  Its `edge` is the recommended long edge, derived from the normalized source
  size. The hints are for transport only; without them the picker sends the
  original. They do not replace server-side validation.
- POST `/api/v1/business/spaces/{space_id}/appearance/assets` requires current
  `manage` and `Idempotency-Key`. Send the picture bytes (JPEG, PNG, WebP, HEIC
  or HEIF; at most 10 MiB and 25 million pixels) and both query parameters:
  `expected_revision` and `crop` (JSON as above). The request saves the image
  and its crop and answers with the current Business profile. A stale revision
  answers 409 `business_workspace_stale` without changing the saved appearance.
  The save shares its key with the profile PATCH: a PATCH with the same key,
  revision, asset and crop replays it, so a client that lost the reply can
  finish from the asset the profile shows.
  With both parameters omitted, the endpoint only stages the asset and answers
  `{asset_id, width, height, source_url, rendered_url: null, rendered_version: null}`. A profile PATCH may
  reference an existing asset to change its crop; a foreign asset answers
  404 `business_image_not_found`. The server validates file bytes (413 size, 415
  media type, 422 invalid image or crop), strips metadata, and preserves an
  uncropped source up to 1280 px per side for later edits.
  Saved image responses include `image: {asset_id, width, height, source_url,
  rendered_url, rendered_version}`. `rendered_version` names the picture that
  `rendered_url` downloads: it changes only when the source or its crop changes,
  never with the signature. It follows the rule of `photo_version`: the stored
  address names the version, and no other picture is ever stored there. `source_url` is nullable: it is signed only when the actor has
  current canonical `download` permission for this Business. Viewer receives null
  and no source signature is minted; the rendered avatar, dimensions and crop remain
  visible. Owner/Admin/Editor retain source access. These signed URLs last about an
  hour and are response-only; clients
  never send durable data URLs, paths or signed URLs. Source and 512px render objects
  use separate immutable keys derived from source bytes and the versioned crop
  recipe, each at most the existing bucket's 1 MiB limit. Stale or unauthorized
  saves do not write render objects. Storage failure is 503, never false save success.
  Reset/replacement hides the former image but does not promise immediate physical
  deletion: staged and historical assets remain scoped to the Business until its
  existing purge removes the exact identity prefix. Failed pre-commit uploads may
  also leave unreferenced objects there; purge covers those objects too.
- GET `/api/v1/business/space` returns `{id, name, country, currency, logo_url}`, or 404
  `business_space_missing` before the space is started. The web bootstrap reads
  this endpoint before creation. It sends POST only after that exact 404, and
  propagates other failures without creating a space. Existing concurrent-call
  idempotency and selected-client behavior remain unchanged.
- PATCH `/api/v1/business/space` takes `{name}` and returns the renamed space,
  or 404 `business_space_missing` before the space is started.
- Business naming is owner-only and uses the currently open Business.
  GET `/api/v1/business/space/name` returns `{id, name, country, currency,
  name_required}`. `name_required` means the persisted name is a default.
  PATCH `/api/v1/business/space/name` takes `{space_id, name}` and returns that
  naming state after an owner-scoped write. A different or closed Business
  returns 404. Names use the existing 1–80 limit.
  Owners must save a nondefault name before inviting an accountant or exporting.
  Both routes return 409 `business_name_required` while the name is default.
  Accountant exports retain their existing permission checks and never prompt.
  There is no first-visit name prompt: a new Business names itself through the
  setup guide's fiscal identity step (GET `/api/v1/business/setup`).
- GET `/api/v1/business/setup` returns `{steps: [{key, required, done}]}` for
  the selected Business, in display order. Only someone with `manage` on the
  Business reads it; anyone else gets 403. `key` is one of `created`,
  `fiscal_identity`, `receiving_address`, `receipt_reading`, `first_document`,
  `team` and `whatsapp`; the first four are required, `first_document`, `team`
  and `whatsapp` are optional.
  `created` is always done. `fiscal_identity` is done when the RNC or cédula is
  saved and the name is not a default. `receiving_address` is done when the
  receiving address can receive, as GET `/api/v1/business/email` says.
  `receipt_reading` is done when `GET /api/v1/business/workspace` returns
  `receipt_reading.enabled` as true. `first_document` is done once the
  Business received a document by any channel; opening upload, copying the
  address or linking a phone does not complete it. `team` is done once someone was
  invited or holds access besides the owner. `whatsapp` is done when a number is
  linked. A step whose feature is off on this server is absent: email receiving,
  receipt reading (no reading route), invitations, WhatsApp. Setup is complete
  when every required step sent is done; the web then shows no guide. The route
  needs the Postgres store and answers 503 without it, like the fiscal profile.
- GET `/api/v1/business/consent?version=<16 hex>` answers `{version,
  accepted_at}`: when the caller accepted that wording of the Business consent
  screen, or null. It needs no space, and a chosen grant does not change the
  answer. POST `/api/v1/business/consent` takes `{version}` and answers the same
  shape with the first acceptance time. It is idempotent per person and
  wording, and names the Business the caller works in: the chosen grant's, else
  their own, else the first Business they joined, else the Business of their
  live invitation that expires first, or 404 `business_space_missing` with
  none of these. A member's or an invitee's consent therefore saves without a
  Business of their own; the web starts one (`POST
  /business/space`) only after that 404. The web derives the
  version from the words the screen shows in both languages, so an edited
  wording asks everyone again. A version that is not 16 lowercase hex
  characters is 422.
- Access (Owner or Admin management). `business_client_grants.business_role`
  is the canonical authority. Starting a Business creates its Owner grant in
  the same transaction. A revoked or demoted Owner is never healed from
  `current_owner_id`, a header, an old token, or a read.
  - A person who holds a grant on another Business works inside it by naming
    that grant: `X-Business-Grant: <grant_id>` on any Business call. The
    server loads that grant row, requires it to be the caller's and live
    (not revoked, not expired, with `read`), and takes the Business from the
    row; the client never names a space. No header means the caller's own
    Business. A grant that is missing, someone else's, revoked or expired
    answers 403 `business_grant_not_live` on every route, so a revocation
    stops a session mid-way and the header reveals nothing about any Business.
    GET `/api/v1/business/spaces` lists every Business the caller may enter
    through a live grant, their own first: `{spaces: [{space_id, name,
    logo_url, grant_id, role: owner|accountant, capabilities, business_role,
    permissions, access_seen}], closed_spaces, invitations_available,
    can_start_business, notifications_available}`; names come from the spaces.
    `notifications_available` says whether the person's bell is on; the web
    shows the bell and asks for notices only when it is true. `can_start_business` is
    the server's answer to "may this account start a Business of its own" (the
    standing check `POST /business/space` and `POST /business/spaces` apply),
    and the web offers a new Business only when it is true.
    `invitations_available` is the server's pure readiness
    for owner invitation actions: Business invite email on, invitation admission
    on, and a configured app origin. It is false while any prerequisite is off. Listing, profile
    reads and sign-in never accept invitations. `access_seen` is the server's memory of the one-time
    "you now have access" line, per grant: POST
    `/api/v1/business/spaces/{grant_id}/seen` (204, idempotent, one
    `access_seen` ledger row by the person) records it; it is always true
    for the own Business, and a new grant shows the line again. The grant
    scopes reads and writes to that Business. A record of another Business is
    404. Upload and draft review require `prepare`. Confirming a receipt,
    approving a draft and settling its remainder require `approve`. The legacy
    POST `/expenses` stays Owner-only. Upload ignores `X-Extraction-Consent`
    and uses the Business receipt-reading setting.
    Every legacy write under a grant leaves a `business_action_receipts` row
    (`receipt_upload`, `receipt_review`, `receipt_confirm`) naming the grant
    and its issuer.
  - The chosen grant binds every Business route, including the draft, note,
    export, chat and legacy receipt routes: a record (receipt, draft, source,
    export anchor) of any other Business is 404 `business_record_not_found`
    under it, whatever other grants the caller holds, and with no header the
    own Business is the only one in scope. Notes (`/business/captures`) and
    exports (`/business/exports`) run in the chosen Business under the
    grantee's permissions. Business chat requires the current Owner role. A stored conversation belongs to its space's creator
    (`conversations_owner_space_fkey`). A caller with a non-Owner grant receives
    403 `business_permission_denied` for Business chat: `POST`
    and `GET /conversations` with `surface=business`, and on a Business
    conversation `PATCH` and `DELETE /conversations/{id}`, `GET
    /conversations/{id}/messages`. Retired chat, action and run endpoints
    are not restored by a grant. Personal conversation access refuses with
    404 regardless of the selected Business. The web client sends
    `X-Business-Grant` only on `/business` calls and on `/conversations`
    with `surface=business`, never on Personal chat. A
    non-Owner member's `GET /business/workspace` reports
    `chat_available: false`. With no header and no own Business nothing is
    in scope: the Business routes answer 404 `business_space_missing`, record
    ids included. `GET /business/spaces` reports effective capabilities:
    `approve` appears on Dueño and Admin grants. Creating or stopping a receiving
    email address and retrying a delivery require `manage`. WhatsApp link setup
    requires an eligible Business as defined under WhatsApp receipt intake. A person can always revoke their own link. GET `/business/workspace` under a grant reads the
    selected Business and never heals an owner grant. Accepted memberships
    survive loss of the issuer's access. Each legacy receipt write (upload, review,
    confirm) leaves one `business_action_receipts` row naming the grant,
    keyed by the record and the request's `Idempotency-Key` (a replay repeats
    its row, a second review gets its own); the upload row is written in the
    transaction that saves the receipt.
  - Personal receipts and the 606. A receipt is personal when its
    `business_share` is `none` and a person stated it (origin `owner_stated`
    for the owner, `member_set` for anyone else): POST
    `/api/v1/business/drafts/{id}/personal` (`Idempotency-Key`, body
    `{version, personal}`). A member holding `prepare` may set or clear the
    mark on an open draft. On an approved draft the mark is a correction and
    needs `approve`. Anyone else receives 403
    `business_permission_denied`. Each change writes a revision and a
    `mark_personal` ledger row naming the actor, the grant used and its issuer. A `none` of any other origin
    (a model's reading, a match, a default) marks nothing. A person with
    `approve` may accept a personal receipt. A partial share stays refused.
    "Has fiscal value" is an NCF or an e-CF the draft knows, of any origin
    (the e-CF check state comes later); the 606 itself is not built. A
    prepare-holder without `assign_owner` answers POST
    `/api/v1/business/drafts/{id}/fiscal-inclusion` (`Idempotency-Key`, body
    `{version, include}`) for a personal receipt with a fiscal number (the
    current Dueño receives 403 `business_permission_denied`; otherwise 409
    `business_606_not_applicable`); the answer is the fact
    `fiscal.include_606`, a revision and a `decide_606` ledger row. Receipt
    summaries and details, expenses and their detail, and the draft dossier
    carry `personal`,
    `fiscal_value` (`ncf`, `ecf` or null) and `include_606` (true, false or
    null when not applicable or unanswered), present only when set, and
    `personal_marked_by`, whoever last changed the mark when that was not the
    owner (absent otherwise), `include_606_by`, whoever last changed the 606
    answer while one applies, each `{display_name, email, shown_as}` named
    live for the reader as in the dossier,
    and `fiscal_known`: on a receipt summary or detail, present and true once
    a draft owns the receipt (absent before anything is read); on the dossier,
    always true; on an expense, its detail and a search expense, always
    present and true, since a saved expense's fiscal standing is settled (the
    same split the overview's totals make). So an absent `fiscal_value` with
    `fiscal_known` true means no fiscal number; all read by one
    server function so a list row and its record always agree. The dossier
    also carries `fiscal_question_applies` (boolean, default false), computed
    only by the canonical facts rule: Personal with an NCF or e-CF, never
    income. The web shows the entire 606 block only when this is true. Receipt
    summaries add
    `personal_editable` for anyone with prepare on a receipt that has a
    draft. They also carry `sin_comprobante`, true when a person stated the
    record has no comprobante fiscal (`receipt_state` `no_receipt` or
    `informal_receipt`) and the draft has no NCF or e-CF; receipt and expense
    reads, list and detail, leave it out when false, and the dossier and the
    month-close lines always carry it; month close counts such a record
    and leaves it out of the 606, the 607 and the close reasons (see the
    [month-close contract](contracts/business-month-close.md)). The
    overview's `totals` are "Gastos reales" (approved expenses the Personal
    mark admits: not personal, or a purchase the accountant answered
    `include_606` yes, the rule month close, the DGII packet, Registros and
    the export share), `fiscal_totals` are those with fiscal
    value and `without_fiscal_totals` the rest, all per currency from the same
    rows. The export's records gain `personal`, `fiscal_value` and
    `include_606` (`yes`, `no` or empty); a personal expense stays in the
    export with its mark.
  - GET `/api/v1/business/access` returns the existing `grants` and `invites`
    lists. Grants add `business_role` and `permissions`; invitations add
    `requested_role`. Legacy `owner`, `capabilities`, profile photo and timestamp
    fields remain. A grant's `display_name` is the profile name, or `null`
    when the person set none (the row then shows its `email`; #2219). Pending
    invitations expose the same shape for known and
    unknown recipient accounts. `invitations_available` matches
    `GET /business/spaces`. While it is false, `invites` is empty and the bell
    lists no invitation; saved invitations show again when it is true.
  - POST `/api/v1/business/access`, POST `/api/v1/business/access/invitations`,
    POST `/api/v1/business/access/invites/{id}/resend`, DELETE
    `/api/v1/business/access/invites/{id}` and POST
    `/api/v1/business/invitations/{invite_id}/accept` answer 409
    `business_invitations_unavailable` with `Cache-Control: no-store` while
    `invitations_available` is false, before any invitation, grant,
    idempotency, expiry, supersedes, or delivery read or mutation. Auth,
    tenant, and manager checks still run first. The first three routes then
    answer 409 `business_name_required`
    while the Business has no name of its own, before any invitation or email.
    One rule says whether an invitation is alive, and every reader uses it:
    not accepted, not revoked, not expired, its Business open, and its inviter
    still holding the permission to grant that role (`manage`, or
    `assign_owner` for Owner). An invitation that is not alive is not listed to
    its recipient, admits no sign-up, cannot be accepted or delivered, and does
    not block a new invitation to the same email; `GET /business/access` lists
    it with `state: "expired"`.
  - POST `/api/v1/business/access` takes `{email, role?}`; omitted `role` is
    `editor` for old clients. Every new invitation remains pending for seven
    days, including confirmed accounts. It confers no access until explicit
    acceptance. An optional `Idempotency-Key` binds the actor, Business,
    normalized email and requested role. Exact replay converges; changed input
    with the same key is refused. A live member keeps their grant and role for
    every requested role. An existing membership or replay returns 200, a new invitation 201.
  - POST `/api/v1/business/access/invitations` takes `recipients` (1–50 entries),
    each `{email, role, command_key}`. Results are per recipient and include
    `command_key`, `email`, `invite_id`, `state`, and `delivery`, or a refusal
    code. A new command for a live member returns `already_member` with null
    `invite_id` and `delivery`. Successful entries are not rolled back by another person's failure.
    A canceled/expired/accepted command replay cannot create another membership
    or invitation. Clients retry the same key for the same intent.
  - POST `/api/v1/business/invitations/landing` is a signed-out, read-only
    lookup. It accepts `{invite_id, code}` in the body, never the URL. New
    invitation emails put the private code in the fragment; it is bound to
    the invitation and its expiry. The response to a live proof is
    `{state: "pending", business_name, inviter_name, role, expires_at}`. It
    never includes the recipient email or grants. Invalid, expired, revoked,
    accepted, and otherwise unavailable invitations return only
    `{state: "unavailable"}`; every result is `Cache-Control: no-store`. The
    server permits 20 requests per client IP per minute and returns 429 with
    `Retry-After` when that limit is reached. Older ID-only links use the
    generic signed-out page and keep the existing signed-in flow. The code
    does not authorize acceptance. If a preview already shown expires on
    screen, the page can name the inviter it already received; a fresh expired
    link never receives that name.
  - GET `/api/v1/business/notifications` is the one list of the invitations
    waiting for the verified recipient, bound to the known account ID when one
    existed at invitation creation and to the current email. POST
    `/api/v1/business/invitations/{invite_id}/accept` takes `{space_id}` and
    activates that exact invitation for that recipient. The database checks
    expiry after acquiring the Business lock and checks the actual inviter's
    current authority. Owner invitations require a still-authorized Owner.
    Wrong recipient, Business, revoked or expired generation is refused.
    An accepted replay returns the existing live grant; removal cannot be undone
    by replay. Acceptance does not record document-reading or AI consent.
  - POST `/api/v1/business/access/invites/{id}/resend` sends an unaccepted,
    unrevoked invitation again. A live invitation keeps its ID and expiry;
    when the signing key is unchanged, the private code also stays the same.
    The email goes out again, also after a delivered or uncertain send.
    Resends are limited on the server, counted in
    `argus_private.business_invite_sends`: a cooldown after the last send of
    that invitation (`CUADRAO_BUSINESS_INVITE_RESEND_COOLDOWN_SECONDS`, 60), a
    total of sends per invitation (`CUADRAO_BUSINESS_INVITE_SENDS_PER_INVITE`,
    5, the first send included) and resends per Business in 24 hours
    (`CUADRAO_BUSINESS_INVITE_RESENDS_PER_DAY`, 20). A refused resend is 429
    with `business_invite_resend_cooldown`, `business_invite_send_cap_reached`
    or `business_invite_daily_cap_reached`, `context.retry_after_seconds` and a
    `Retry-After` header (0 when waiting does not help), and sends nothing.
    Each invitation in `GET /business/access` and in the answers of these
    routes carries `resend_refusal` (the current refusal code above, or null)
    and `resend_wait_seconds` (the cooldown left, or 0 for either cap or no
    refusal). The web counts down a cooldown and disables Reenviar for either
    listed cap without an attempted resend. Each send writes
    one `business_invite_email_send` log line with the invitation and Business
    ids, the send number and the outcome, and no address or link. An
    invitation that is not alive becomes terminal and a new
    seven-day generation gets a new ID for a non-member. An expired historical
    role-change invitation cannot issue a replacement. Repeating the old resend converges on
    that replacement; the old ID can never accept. Missing, canceled and
    accepted invitations return 404 `business_access_not_found`.
  - Email activation remains separate and off unless configured. Delivery is
    `not_configured`, `accepted`, `failed`, or `uncertain`. `accepted` means
    transport acceptance, not recipient receipt. The email links to
    `<app origin>/biz?invite=<invitation id>`, with `&auth=signup` when the
    address had no account at send time: signed out, that opens sign-up, any
    other link opens sign-in, and both return to `/biz?invite=<id>`. The link
    carries no token; the server still checks the recipient on acceptance.
    Known rejection can retry;
    timeout, crash or unknown send outcome cannot automatically retry. A durable
    send claim precedes transport. This avoids automatic duplicates after an
    uncertain result but may conservatively leave an unsent message uncertain;
    it is not an exactly-once delivery guarantee. Reads never send email.
  - PATCH `/api/v1/business/access/grants/{id}` takes `{role}`. For a live member,
    the command updates the grant's `business_role` immediately and returns the
    updated access list. It creates no invitation or bell notice. An Owner or
    Admin can change a non-Owner member to any role, including Owner. Only an
    Owner can change another Owner. Self-changes and self-removal are refused.
    The final live Owner cannot be removed or demoted. Becoming Owner preserves
    ownership admission checks and clears any expiry on the grant.
  - DELETE `/api/v1/business/access/grants/{id}` revokes immediately; 409
    `owner_grant_required` for the caller's own grant and 404
    `business_access_not_found` for a missing grant. DELETE
    `/api/v1/business/access/invites/{id}` cancels a pending invitation.
    Only an Owner can invite a new Owner or change or remove an existing Owner.
  - Access changes retain the existing action ledger and add `change_role` with
    the canonical role and membership version. Old action receipts stay intact.

#### Business canonical roles and compatibility

| Role | Read records and preview supported files | Prepare/upload | Approve financial records | Manage Business/members | Invite Owner | Download/export |
| --- | --- | --- | --- | --- | --- | --- |
| Owner | Yes | Yes | Yes | Yes | Yes | Yes |
| Admin | Yes | Yes | Yes | Yes | No | Yes |
| Editor | Yes | Yes | No | No | No | Yes |
| Viewer | Yes | No | No | No | No | No |

`permissions` is derived from the canonical role. Legacy `role` remains `owner`
for every Owner and `accountant` for the other roles. Legacy `capabilities` projects `read`, `prepare` and `approve` from that role.
Dueño and Admin share the same legacy capabilities. `permissions` distinguishes
their authority to transfer ownership or close the Business. Agents never approve. Viewer can read
receipt and record metadata and open supported originals in the Business viewer.
The attachment endpoint requires `download` and exports require `export`. The
Personal document route remains Personal-only.

A co-Owner can own a separate default Business and still manage, approve, close
and reopen the selected shared Business. Name reads/writes honor the selected
grant and require management permission for writes. `spaces.created_by` remains
record custody. `current_owner_id` remains the legacy default/transfer anchor;
it cannot restore membership. The one-open-created/default Business restriction
is retained. The existing transfer command requires `assign_owner` on a live grant in the selected Business,
including when a co-Owner initiates it. Transfer
cancels pending invitations whose actual issuer loses the necessary authority,
while invitations from other authorized Owners/Admins survive without changing
issuer. Accepted memberships survive inviter loss independently.

Existing paths and legacy fields remain, but invitation behavior intentionally
changes: old clients must wire explicit acceptance. The existing web Owner
selection assumption also needs client work before co-Owners with another
Business are usable there.

Each fact keeps its owner. A receipt is a document draft (`id` is its
connection id). Its review is the import event its purchase created, composed
by `receipt_review`. Its expense is the canonical activity that the import
accept path recorded.

- GET `/api/v1/business/notifications` returns `{items, unread_count}` for the
  authenticated person. The bell belongs to the person, not to a Business: the
  route takes no Business id and `X-Business-Grant` does not change the answer.
  One item per live invitation addressed to the person, from any Business,
  newest first: `{id, kind: invitation_received, business_id, business_name,
  requested_role, unread}`. `id` is the invitation's id, the same one the email
  link carries and `POST /api/v1/business/invitations/{invite_id}/accept` takes.
  Which invitations are alive is the access store's one rule (`LIVE_INVITE`);
  an accepted, withdrawn or dead invitation is not listed. A person with no
  Business of their own may read it.
  While WhatsApp receiving is available and the caller's own WhatsApp files wait
  in Archivos sin negocio, one more item lists them: `{id, kind:
  whatsapp_files_waiting, count, unread}`. `count` is the caller's
  `whatsapp_held_files` rows in state `held`; the web never counts. One function
  (`waiting_count`) gives both this `count` and `held_count` in GET
  `/api/v1/whatsapp/link`. The item
  lasts one waiting run, from a file held while none waited until none waits,
  and `id` is the newest waiting file, so it changes when a file arrives. A
  reading names the newest waiting file it read. The item is unread while its
  newest waiting file arrived after that file: a file that arrives makes it
  unread again, and a file that is assigned or expires does not. A run sorts
  by its first file's `held_at`, an invitation by the time it was sent.
- POST `/api/v1/business/notifications/read` takes `{ids: [<notice id>]}`
  and marks those of the caller's live notices read. It returns
  `{updated: <count newly read>}`. A replay keeps the first reading time. An id
  that is not one of the caller's live notices changes nothing. A reading of
  the WhatsApp item only moves forward: a late request that names an older
  file never replaces a reading of a newer one.
- `CUADRAO_BUSINESS_NOTIFICATIONS_ENABLED` defaults false. One availability function
  owns `notifications_available` in `GET /api/v1/business/spaces`, the route
  guards and the event writers. Disabled routes answer 404 before authentication
  and writers perform no writes. Responses use `Cache-Control: no-store`. The
  read state is a `business_notifications` row per person and invitation, and
  a `whatsapp_held_notice_reads` row per person naming the held file they read.
  Enabled writers mirror pending senders for every active owner into that
  table. Invitation rows are read marks only. No route lists sender rows.
  A writer failure logs a safe classification and never fails the source action.

- GET `/api/v1/business/workspace` returns `{country, currency, records_default_currency, accounts,
  currencies, assistant_available: false, chat_available, invoicing_available,
  settlement_available, typed_notes_available, receipt_limits: {max_bytes, media_types}, receipt_reading, logo_url}`. `settlement_available` is the
  server's one answer on Por cobrar and Por pagar, true only while `CUADRAO_BUSINESS_SETTLEMENT_ENABLED`
  is on (default off). While it is false the month close carries no settlement state, its net result
  is final, the open items read and the settlement PATCH are refused with 404
  `business_settlement_unavailable` before authentication (a malformed PATCH body can answer 422
  first, as it does while the switch is on), and the web shows no Por cobrar, Por pagar or mark, and shows
  ITBIS charged ("ITBIS en ventas") where ITBIS cobrado stood (see the
  [month-close contract](contracts/business-month-close.md)). `typed_notes_available` is the server's one
  answer on starting a draft from a typed note, true only while
  `CUADRAO_BUSINESS_TYPED_NOTES_ENABLED` is on (default off). While it is false,
  `POST /business/captures` without `draft` is refused with 404
  `business_typed_notes_unavailable`, and the web offers no "Escríbelo" in Agregar. Saved notes
  still list, open, accept, delete and restore, and a capture with `draft` still saves.
  `country` and `currency` are the Business's own,
  the same values `GET /business/space` returns. `receipt_reading` carries the reading permission
  for this Business, including `enabled`, `can_change`, and the disclosure used by the switch; it is null when the reading
  permission service is unavailable, never an invented off state. Optional query
  `language=en|es-419` (default `en`) selects that disclosure's language.
  `BusinessReceiptConsentStore`, backed by `business_receipt_reading_consents`,
  remains the setting's owner. The web reads it once with the workspace bootstrap.
  While the list loads, only an off setting reserves the notice's space. The existing receipt-reading POST
  remains the mutation endpoint. `records_default_currency` is the
  server-owned initial Registros selection, currently DOP, independent of the
  Business currency. Its supported values are DOP, USD and EUR. The web waits for
  the current grant's workspace before the first report request. A valid singleton
  URL or view takes precedence. Registros always sends exactly one code in
  `filters.currencies`; table, cards and export share that request. Clear keeps
  the selected currency; switching clears amount bounds without conversion.
  The generic report API retains its broader currency-array contract. `accounts` lists unarchived cash, checking, savings and credit
  card accounts. `currencies` lists their currencies. The limits come from the
  document settings. `chat_available` is true only while
  `ARGUS_BUSINESS_CHAT_ENABLED` is on; while it is false `/biz` shows no
  composer, no New chat and no Business Recents. `invoicing_available` is the
  server's one answer on Facturación: true only while
  `CUADRAO_BUSINESS_INVOICING_ENABLED` is on (default off) and the fiscal
  provider is wired in this process (`CUADRAO_FISCAL_SANDBOX_*` complete), so
  a missing credential offers nothing rather than a broken screen. The same
  function refuses every `/business/customers` and `/business/invoices` route,
  and the `/business/fiscal-operations/{operation_id}` read, submit and
  artifact routes of an operation that belongs to an invoice, with 404
  `business_invoicing_unavailable`. While it is false the web shows
  no Facturación entry point (sidebar, Inicio, search, Negocio, the top bar's
  heading) and a `?view=invoicing` link lands on Inicio. The web keeps no
  switch of its own.
- Logo. `logo_url` on `/space`, `/space/name`, `/spaces`
  and `/workspace` is a signed URL to the Business's 256 px logo, valid for
  about an hour, or null. PUT `/api/v1/business/logo` replaces it with the
  raw picture in the body (`image/jpeg`, `image/png` or `image/webp`, at most
  10 MiB, re-encoded to a 256 px WebP square with its metadata dropped;
  transparency is kept) and answers `{id, name, logo_url}` for the Business in
  scope, `name` null while it keeps a default name; DELETE `/api/v1/business/logo` removes it (204, also when absent).
  Both take the grant header like every Business route and are allowed to the
  owner and to a member whose live grant holds `prepare` (Editar); otherwise
  403 `business_permission_denied`. Picture errors are those of `PUT /me/photo`.
- POST `/api/v1/business/accounts` (`Idempotency-Key` required) takes
  `{nickname, type, currency}` and answers 201, or 200 with the same account on
  an exact replay.
- POST `/api/v1/business/receipts` takes raw bytes. It uses the same media
  types, size limit and rate limits as "Document capture, preparation and review". It also
  requires `Idempotency-Key`, and `X-Document-Filename` is URL-encoded. A
  receipt's identity is its bytes, so a retry returns the same receipt. It
  ignores `X-Extraction-Consent`. It answers a `ReceiptSummary` that is
  `queued` while the Business receipt-reading setting is on and `saved`
  while it is off. Optional `X-Document-Type` is `recibo` or `venta`. `recibo`
  is a purchase. `venta` is an invoice the business has already issued: the
  same capture, prepared as income, so month close and the 607 selection can
  read it. A named type is stored on the first save of those bytes and wins
  over the read. Naming the other type later is `409` `document_type_conflict`.
  A retry that names no type, or names one over an upload that named none,
  returns the stored receipt; review changes the type. Any other value is
  `422` `document_type_invalid`. Absent, the read sets the type: `venta` when
  the issuer RNC (the DGII QR's `RncEmisor` when the document carries one, else
  the RNC the read found) equals the Business's own tax id from the fiscal
  profile after both are reduced to digits, else `recibo`. The buyer RNC (the
  DGII QR's `RncComprador` when it carries one, else the buyer RNC the read
  found) equal to the Business's own tax id is a `recibo` the read chose, with
  or without an issuer RNC. The record's counterparty is the side that is not
  the Business: on a `recibo` the issuer's printed name and RNC, on a `venta`
  the buyer's printed name and RNC. A `venta` never takes the Business's own
  name or RNC as its client: with no buyer printed, or a buyer that carries
  the Business's own tax id, `counterparty` and `fiscal.rnc` are unknown, and
  a buyer RNC with no printed name leaves `counterparty` unknown. The draft records
  that the read set it when it compared the two numbers, and when there was
  no Business tax id to compare with: then nothing tells a sale from a
  purchase, so the draft is a `recibo` marked as the read's choice and the
  person may switch it. With no issuer RNC on the document and a Business tax
  id, `recibo` is a default, not the read's choice. The tax id is the one on
  the profile when the draft is read; the first tax id saved later types
  open drafts once more, as `PATCH /business/fiscal-profile` states. A typed
  note follows the same rule and prints no issuer, so an
  unnamed note is a default `recibo` with a Business tax id and the read's
  choice without one; a typed `purchase` names a `recibo`.
  `ReceiptSummary.document_type` reports the current
  type (`recibo` until a read or a person sets it),
  `document_type_detected` is true while the read's choice stands, and
  `document_type_editable` is true for a caller with `prepare` on an open draft
  or `approve` on an accepted record. Both flags are left out of the wire when false. The
  field meanings are in the
  [month-close contract](contracts/business-month-close.md).
- Receiving channel availability is owned by the server. GET
  `/api/v1/business/workspace` includes required
  `receiving_channels: {email: {available: boolean}, whatsapp: {available: boolean}}`.
  Each channel has one predicate shared by this response and its API dependency.
  Email requires current capture and receiving readiness, a runtime with its
  receiving adapter, and a configured domain. It does not require an existing
  address. WhatsApp requires current intake readiness and an eligible selected
  Business (live `prepare`, tax ID and automatic reading). Link status, link codes and consent always use
  the authenticated person's identity, including after a Business transfer.
  A missing address or linked number is setup state, not channel availability.
  The Business web context treats unknown or false as unavailable for channel
  offers, preferences, sender management, email reads and new intake requests.
  It asks for no email route before the workspace answer arrives or while
  email is unavailable; the Bandeja then lists no email row, and a link to an
  email opens the Bandeja. Switching Business clears capability and address
  state. Stored receipts keep their channel labels, source filters, messages
  and search results. While email is unavailable, every route under
  `/api/v1/business/email` answers 404 `email_intake_unavailable`, search lists
  no email, and the inbox counts leave out email rows. The two WhatsApp
  revocation routes above remain callable while off; intake setup and
  mutations still answer 404 while unavailable.
- Business email receiving (default off; `CUADRAO_BUSINESS_EMAIL_CAPTURE_ENABLED`,
  `CUADRAO_BUSINESS_EMAIL_INTAKE_ENABLED`, `CUADRAO_BUSINESS_EMAIL_DOMAIN`,
  `RESEND_BUSINESS_API_KEY`, `CUADRAO_RESEND_WEBHOOK_SECRET`; the older
  `ARGUS_` names still work as a fallback). The Business is
  chosen only by the receiving address; message headers choose nothing.
  - POST `/api/v1/webhooks/resend` takes Resend's `email.received` event with
    Svix headers over the unchanged bytes (401 otherwise, 404 while receiving is
    off, 413 above 64 KB, 204 for other event types). 202 means a durable
    delivery row; the worker fetches the message later. An address with no
    active route, two routes or a revoked grant is recorded as rejected and
    never fetched.
  - Daily receiving allowances are server-owned per receipt address and
    America/Santo_Domingo day. `CUADRAO_BUSINESS_EMAIL_DAILY_MESSAGE_LIMIT`
    defaults to 100; `CUADRAO_BUSINESS_EMAIL_DAILY_BYTE_LIMIT` defaults to
    104857600 bytes. The worker admits each new unauthorized message once;
    exact webhook replays consume nothing. Mail from a sender the admin already
    authorized does not count and is not held. A download retry consumes another
    message allowance. Metadata and raw content share one message allowance per
    worker attempt, but each HTTP fetch reserves the canonical 10 MiB source
    maximum before any request. Completed fetches settle actual response-body
    bytes. Interrupted or failed fetches retain their full reservation when the
    transferred count is uncertain. Headers are not counted. A saved-source
    retry needs no provider allowance. An exhausted allowance keeps the durable
    delivery `received`, with `email_daily_message_budget` or
    `email_daily_byte_budget`, until the next Santo Domingo midnight. It does
    not reject or drop mail, fetch it, spin, or consume the worker retry-attempt
    limit. Work spanning that midnight must obtain the new day's allowance
    before its next fetch.
  - GET `/api/v1/business/email` returns
    `{enabled, receiving_address, alias, review_required}`: current
    address readiness for the caller's Business, not channel availability or
    provider health. Every route under `/api/v1/business/email` and the
    receiving webhook answer 404 `email_intake_unavailable` while the shared
    availability check is false, before the session is checked. That includes
    GET `/inbox`, `/deliveries` and `/deliveries/{delivery_id}`; stored
    deliveries stay saved and show again when receiving is back on.
    With availability true and no address, this read succeeds with
    `enabled: false` and `receiving_address: null`, allowing setup. `alias` is null
    and `review_required` is false when no usable route exists.
  - POST `/api/v1/business/email` (prepare capability) takes `{alias}` and
    creates one address per Business, `<alias>@<domain>`. The alias is the
    owner's chosen name. Stored addresses keep the recipient they already
    have. The route names the Business owner as the captured documents' owner
    and the caller's own live grant as the authority checked before each
    capture. A replay, or a concurrent create, returns the one live address
    with 200. 422 `email_alias_required` when the name is missing, 422
    `email_alias_invalid` when it is not 3–32 letters, digits, or hyphens,
    and 422 `email_alias_unavailable` with "Ese nombre no está disponible.
    Prueba otro." when the name is taken or refused. 409
    `email_route_revoked` when that address's grant is no longer live and
    409 `email_route_unavailable` when the stored route cannot capture: stop
    receiving, then create a new address. 503 `email_receiving_unconfigured` without persistent
    address storage, before the alias is checked. A missing domain makes the
    channel unavailable and therefore answers 404 instead.
  - GET `/api/v1/business/email/availability?alias=` returns
    `{available, review_required, suggestions, message}`. Taken and refused
    names share one message and never name the holder. Suggestions are two or
    three free names checked the same way.
  - GET `/api/v1/business/email/suggestion?name=` suggests an alias from the
    business name, or from the stored space name when `name` is absent.
  - POST `/api/v1/business/email/address` (owner) replaces the live alias.
    The previous recipient is reserved and mail to it is recorded as rejected
    with `email_alias_retired`. Deliveries stay on the route id.
  - GET `/api/v1/business/email/senders` lists sender rules for a member
    holding `manage`. Anyone else receives 403 `business_permission_denied`.
    POST (owner) authorizes or blocks one address or one domain. A public
    mail domain cannot be authorized as a whole. A repeated rule returns 200
    with the same id. DELETE `/api/v1/business/email/senders/{sender_id}`
    (owner) removes that sender. A grantee is refused with 403
    `business_permission_denied`. An id that is not on this Business's list
    is 404 `email_sender_not_found`. Stopping or changing the receipt address,
    and authorizing, removing, or blocking a sender, each append one audit row
    with the actor, the time, the old address, and the new address.
    Each GET item is `{id, kind, value, status, tag, default_approved,
    last_auth_result, last_seen_at}` and POST returns the same item. `status` is `pending`,
    `authorized` or `blocked`; POST accepts only `authorized` (Autorizar) or
    `blocked` (Bloquear), and `pending` is 422. `tag` is `verified` when
    `last_auth_result` is `aligned`, `unverified` for any other verdict, and
    null when no mail was seen. `default_approved` (boolean) is true when the
    address belongs to an owner or team member with a live grant, whatever
    the row's status and the `DEFAULT_APPROVAL_REQUIRES_ALIGNED` switch, and
    false for domain rows, non-members and removed members; it is read at
    request time and not stored. `last_auth_result` is the last message's
    verdict (below) or null; `last_seen_at` is its UTC arrival time or null.
    Items are ordered pending, authorized, blocked; within each, newest
    `last_seen_at` first, never seen last, then creation order. No paging.
  - Pending senders (`CUADRAO_BUSINESS_EMAIL_PENDING_SENDERS_ENABLED`, default
    off).
    Off, everything in this section holds as written. On, after the message
    is fetched and judged, a sender with no `authorized` row gets a `pending`
    row (address, verdict, time; an existing row keeps its status) and the
    delivery ends `rejected` with `email_sender_pending`. Nothing of the
    message is stored, it is in no inbox group and no Bandeja count. A
    retried delivery whose original is already stored is not affected. An
    authorized sender's mail is routed exactly as below, whatever the verdict.
    With the flag on, the Business's own people (live grantees, by account
    address) are approved by default: their first message writes an
    `authorized` row (audit `sender_authorized`, no actor) when no row for
    that address exists, never over a blocked or pending one, whatever the
    verdict: owner and team mail is approved even if its sender check
    fails. The one switch (`DEFAULT_APPROVAL_REQUIRES_ALIGNED`, off) would
    make only an `aligned` message approve them. A person
    removed from the Business keeps an authorized row until someone blocks
    or removes it.
  - Each inbound message gets one verdict from the provider's
    `authentication.{spf,dkim,dmarc}` and the From headers:
    - `ambiguous`: two From headers or addresses, a malformed `From :`
      header, or a provider From that is missing or differs from the raw
      From. Checked first.
    - `no_result`: no authentication result at all (the block is null or
      absent, or every field is missing, null or `processing_failed`).
      Logged at warning as `email_auth_no_result` on every intake.
    - `aligned`: DMARC pass, or DMARC neither pass nor fail and DKIM pass.
    - `failed`: DMARC fail, or DMARC neither pass nor fail and DKIM fail.
    - `none`: a result came back but neither DMARC nor DKIM passed or failed
      (`gray`, `unknown`, `processing_failed` or missing), typically a sender
      domain with no DMARC policy.
    Until a follow-up migration widens the `auth_result` column check, the
    stored `auth_result` is `unknown` for `ambiguous` and `no_result`, and
    `failed` for `none`. Routing uses the verdict at intake; the reading and
    approval check reads the stored value.
  - Reading an email attachment requires the sender's exact address to
    remain authorized in that Business, and a stored `auth_result` other
    than `unknown`. An authorized sender's `failed` or `none` mail is read
    and approvable; a person still presses Aprobar. This is checked when
    preparation starts, before extraction, and before the extracted draft is
    saved, including manual preparation, retries and queued jobs. Raw mail and
    attachments remain captured when reading is refused. The existing
    `email_sender_unauthorized` refusal and response shapes are unchanged.
    A separate authenticated direct upload retains its own authority, including
    when its bytes match a captured email attachment. Receipt reading must also
    remain enabled. Final Business approval requires a person with `approve`.
  - GET `/api/v1/business/email/inbox` groups the deliveries the caller may
    read (see `/deliveries`) as `remitentes_nuevos`, then `bandeja`. A first scan from an authorized
    sender sets `notice` to "Prueba recibida". Every item carries
    `sender_standing`: `authorized`, `blocked` or `new`, the sender's current
    standing on the list (the same field is on `/deliveries` and `/{id}`).
    - Authorized sender, `aligned`: `bandeja`, `review_note` null.
    - Authorized sender, `failed` or `none`: `bandeja` (Pendiente) with
      `review_note` "No pudimos verificar este remitente.", readable and
      approvable by a person.
    - Authorized sender, `ambiguous` or `no_result`: `remitentes_nuevos`
      with the same `review_note`, not readable or approvable. Its
      `sender_standing` is `authorized`, so Autorizar remitente does nothing.
    - Sender not on the list: `remitentes_nuevos`, `review_note` null. A
      blocked sender's mail is rejected and lands in no group.
    `approved` is always false. Nothing from email is approved without a
    person. The draft dossier (`/business/drafts/{id}/dossier` and every
    drafts response) carries the same `review_note` at the top level when a
    delivery the draft came from has one, null otherwise.
  - DELETE `/api/v1/business/email` switches the address off. A route can be
    switched off, never pointed at another Business or person.
  - GET `/api/v1/business/email/deliveries` and `/{id}` list the deliveries
    the caller may read. A member holding `manage` reads every delivery of the
    Business. Anyone else reads only the mail sent from their own account
    address, and `/{id}` answers 404 `email_delivery_not_found` for any other.
    `/inbox` and the search below apply the same rule. Each delivery carries state, error code, subject, sender, `retryable` and one
    `parts[]` row per attachment (`pending|captured|rejected`, `document_id`,
    `repeat_of_delivery_id`: the earliest delivery of this Business that brought
    the same bytes, when this part replayed that document and added no receipt;
    null otherwise; `repeat_of_upload`: true when the document was saved another
    way, a web upload, before this email arrived). Each Business sees only its
    own deliveries; the same bytes in two Businesses never mark each other.
    `standing` is `reading` while the delivery is still being read with no
    receipt saved yet, `no_receipt` once it settled without one, and `null`
    when the delivery is no Bandeja row of its own because a receipt it saved
    is (the rule is in receipt activity). `reading` counts in `reading_count`
    and `no_receipt` in `bandeja_attention_count`; both count in
    `pending_review_count`. Each delivery also carries `bandeja_group`, the
    group and `label` its `standing` gives (see receipt activity). Beside `standing`, from the same rule, each
    delivery carries `saved_receipt_count`, the number of its parts saved as a
    receipt (`captured` with a `document_id`, repeats included), and
    `no_receipt_reason`, a code saying why it brought no receipt: the
    delivery's own `error_code` when it names a cause other than
    `email_parts_rejected`, else the first `rejected` part's `error_code`,
    else `email_no_attachment` when the email carried no file, else
    `email_parts_rejected`. It is null unless `standing` is `no_receipt`. The
    web maps the code to copy; it does not derive the reason itself. The
    in-memory app keeps no deliveries: the list answers 200 `{items: []}` once
    the caller's Business exists; every other email route there stays 503
    `email_capture_unavailable`.
    `waiting` is an additive nullable object. While a `received` delivery is
    deferred by either daily allowance and its durable `available_at` is still
    in the future, it is `{reason: "daily_budget", retry_at: <UTC timestamp>}`
    and `retryable` is false. Otherwise it is null. Budget reasons are not
    exposed as failed-save errors, including while due mail awaits a worker.
    The API owns this decision. The web uses it for the waiting label and automatic resume explanation,
    without short reading polls, a missing-body warning or an immediate retry.
    `retry_at` comes from the queue, not the browser clock. Refresh after the
    allowance resets returns normal received/processing state.
    POST `/{id}/retry` (prepare capability) re-queues a `partial` delivery.
  - Every captured part is an ordinary saved document with `consent=false`; AI
    preparation still requires Business receipt-reading consent. The grant is checked again
    before each fetch, and the provider's recipients must equal the signed
    event's recipients. Retries back off and stop after eight attempts until an
    explicit retry.
- Each `ReceiptSummary` carries `email_delivery_ids` and `email_original`.
  A grouped email original (the message itself, once an attachment is a
  saved receipt) is never `preparable` or `enterable`; prepare, review and
  confirm answer 409 `email_original_not_a_receipt`. Its attachment is the
  receipt.
- **Sent by.** Each `ReceiptSummary`, each note of `GET /business/captures`
  and each delivery of `GET /business/email/deliveries`, `/{id}` and `/inbox`
  carries `sent_by`, who brought the row in, as
  `{id, kind, person, address, phone_last4}`. One server module, `sent_by`,
  builds it. Each kind carries one value.

  - `member` carries `person` with `{display_name, email, shown_as}`. Web
    uploads read the actor of the first applied `receipt_upload`. Notes read
    their author. WhatsApp receipts read the person on the link recorded at
    capture, using the earliest capture of a duplicate file. All members see
    profile names. The people rule limits email visibility to the person and
    members with `manage`.
  - `email` carries the bare lowercase `address` of the earliest delivery.
  - `whatsapp` carries only `phone_last4` when the linked person has no
    visible profile name. The receipt channel remains `whatsapp` in either case.

  The web filters by `id`. A person has one `member:<user id>` across uploads,
  notes, and WhatsApp captures. An erased WhatsApp sender uses
  `whatsapp:<link id>` and an email sender uses `email:<address>`.
  `sent_by` is null when nothing stored says
  who sent the row, and for receipts where no ledger is kept (the in-memory
  app).
- Duplicates never record money twice. Uploading the same bytes again, from
  any entry point, answers with the receipt already saved and `replayed:
  true`; nothing new is stored. A second document whose read merchant, date,
  amount and currency equal another draft or expense of the Business is set
  aside with `status: needs_attention`, `attention: "duplicate"` and
  `duplicate_of` (the receipt it may repeat); what was read stays visible,
  `enterable` and `preparable` are false, and review or confirm answer 409
  `possible_duplicate`. The mark is the import event's own
  `possible_duplicate` attention; the hosted bridge sets it when it prepares
  the attachment, the local app's import pass sets it the same way.
- XML is an accepted receipt source (`application/xml`, `text/xml`), alone or
  as an email attachment, read inertly like a spreadsheet: no entities, no
  DOCTYPE, no external fetch; every element becomes one `path: value` line of
  evidence. A DGII e-CF (root `ECF` with `MontoTotal`) is summarised first:
  invoice currency DOP, the DOP total paid, any other-currency total marked
  informational, the e-NCF, issuer RNC, issue date, ITBIS and propina legal.
  The read's e-NCF, RNC and ITBIS land on the draft's fiscal facts as before.
  The fiscal `rnc` fact is typed `Rnc`: a value with no nonzero digit
  (`000000000`, `000-00000-0`) is no RNC. A read, a QR or a saved draft that
  carries one holds an unknown RNC with its sources kept (the raw value stays
  in the saved batch, and the server logs `business_rnc_without_number`); a
  person's all-zero RNC is refused by the type. No route takes a person's RNC
  today. The web reads an unknown RNC as "RNC desconocido".
  When the source names its own currency and the read chose another, the
  projection records `receipt_currency_conflict` (field `currency`) beside
  `receipt_purchase_ambiguous`, keeps the rows as evidence and holds the read
  for a person; a source that names no currency never fires it. The batch
  metadata records `document_currency`.
- A read that was saved but never became a record (the hosted hand-off refused
  or failed after the extractor answered) is `needs_attention` and shows what
  the hand-off does with that saved read now, with the real cause in
  `error_code`. One rule decides both. When the hand-off makes a draft from
  it, the attention is `interrupted` and `preparable: true`. When the
  hand-off refuses it, the attention names that refusal and `preparable` is
  false, because another read replays the same saved read: `unreadable` for an
  unreadable read (`readable` false), `not_a_receipt` for a read with no
  receipt object and no purchase amount, or a complete receipt whose only rows
  are notices or statement periods, and `check_details` for an incomplete
  receipt with no amount (`receipt_requires_review`). A readable read with an
  amount a person can review is never refused: a fiscal bill (an NCF and a
  plain total on `batch.receipt`), a positive priced amount, or a positive
  receipt total or purchase row that names no currency. It becomes a review
  draft: a fiscal receipt that names no currency takes DOP by default, any
  other keeps the currency unknown. A read amount is parsed where it enters
  the draft: a leading zero is dropped, and zero, a negative, or text the
  facts cannot hold leaves the amount unknown for a person (the server logs
  `business_post_read_rule ... rule=read_amount_unknown`).
  "Try again with AI" replays the saved read without a new provider call and
  runs the hand-off again. A saved read is never replaced, so a replay never
  asks the provider for a new read. On a replay a fiscal bill becomes one expense
  from the receipt total, even when every observation is a due notice or a
  statement period. An NCF due notice is that one expense, marked
  `Factura por pagar` on the dossier as `bill_mark` (null while settlement is
  off; the draft keeps the mark). When the same record
  is prepared again as paid, the mark becomes `Factura pagada`. The draft
  id does not change and a second expense is not opened. A paid purchase
  that is not a due notice carries `bill_mark: null`. Other interrupted
  hand-offs retry the same way. A terminal
  refusal is never reported as `no_purchase_found`, which stays for a receipt
  that was read and found no purchase row. The stored `error_code` is not
  rewritten.
- A read that shows several purchases, or one it cannot settle, still becomes
  one open draft on the hosted bridge: the facts every read purchase shares are
  known, the amount stays unknown for a person to set, and each read purchase
  is kept on the draft as `read_purchases` (index, amount, currency, date,
  merchant), returned on the dossier with `read_total` (the receipt total the
  read showed) and `unrecorded_purchases` (the read purchases the draft's
  amount does not cover). The receipt shows `needs_attention` with attention
  `several_purchases` until a person completes and approves it; a read with a
  total and no purchase shows `no_purchase_found`. One approval records exactly
  one purchase. After approval the receipt keeps attention `several_purchases`
  (error code `purchases_unrecorded`) while `unrecorded_purchases` is above 0.
  `POST /api/v1/business/drafts/{draft_id}/remainder/settle` with `{version}`
  and an `Idempotency-Key` lets a person with `approve` permission settle the
  rest (ledger action `settle_remainder`); the dossier then reports 0. 403
  `business_permission_denied` without approve permission; 409
  `stale_version`; 422 `business_draft_not_recorded` before approval and
  `business_remainder_none` when nothing is left. An
  unreadable read is still refused to the document layer, which keeps the
  receipt enterable by hand.
- A draft prepared from a DGII e-CF XML (alone or attached to an email)
  carries `ecf_checks` on the dossier: `encf`, `tipo_ecf` (shown neutrally,
  never a blocker), `checked_at` and `checks`, each `{name, state, code,
  detail}` with state `verified|failed|not_checked`. The checks are local and
  read the file only: `signature_integrity` (the content has not changed since
  it was signed with the key the file carries; it does not name who signed),
  `totals_arithmetic`, `read_matches_xml` (the model's read against the XML,
  field by field), `certificate_validity` (two facts, at the declared
  `FechaHoraFirma`, read as Dominican time, and today; verified carries code
  `revocation_not_checked`, failed `certificate_expired` or
  `certificate_not_yet_valid`),
  `certificate_issuer` (always `not_checked`, `issuer_not_on_trust_list`: no
  authority is trusted by name), `dgii_accepted` (always `not_checked`,
  `network_not_in_tier_a`: nothing proves DGII accepted the invoice),
  `security_code` (the expected code, the first six characters of the
  signature value, kept in `detail` for a person; `no_printed_code` since the
  read carries none) and `subject_rnc`. Caps on certificate, signature and
  SignedInfo size, one signature and one enveloped reference are read before
  any canonicalization; RSA with SHA-256 only, so SHA-1 and any other key or
  algorithm are `not_checked`, never trusted. Nesting past 32 levels, a
  non-finite or oversized number, an over-long field or any failure while
  reading means no checks or an unreadable check, never a blocked capture. A
  later document beside the e-CF keeps its verification. A failed
  check never blocks capture, review or approval. Later revisions keep the
  verification; a PDF render or any other source has `ecf_checks: null`.
- A receipt whose page images carry a DGII QR (an uploaded image, a rendered
  PDF page, an image or PDF inside an email) carries `dgii_qr` on the dossier:
  `url`, `host` (exactly `fc.dgii.gov.do` or `ecf.dgii.gov.do`, `https`, any
  other link is dropped and the capture goes on), `rnc_emisor`, `encf`,
  `monto_total`, `codigo_seguridad`, and `fecha_emision`, `fecha_firma`,
  `rnc_comprador` when the link names them. The QR is decoded by a plain
  decoder from the page images after preparation, never by the model and
  never as a gate before it; Cuadrao never fetches the link, the person opens
  it. The link is refused when it has userinfo (`user:password@`), a port, a
  backslash, or any scheme other than `https`; the host must be exactly
  `fc.dgii.gov.do` or `ecf.dgii.gov.do` (a trailing dot, a punycode host or a
  look-alike suffix is another host); text that does not split as a URL is not
  a link and never fails the capture. The same rule applies again when a stored
  value is read back, and the web renders the link only after checking the
  same rule itself. The decoder scans at most 8 page images per capture
  (`MAX_PAGES_SCANNED`), and the page images it sees were prepared under a cap of
  20,000,000 pixels per image (`MAX_PIXELS` in `documents/preparation.py`); an
  image over the cap is an invalid document, not a QR miss. A page whose plain
  decode finds no DGII link is decoded again with its contrast stretched, then
  enlarged 2 times (only up to 20,000,000 pixels, `MAX_RETRY_PIXELS`),
  stopping at the first DGII link and holding one retry image at a time. The decoded text is
  capped at 2048 characters and each query value at 64. Two rows join
  `ecf_checks.checks`: `qr_present` (verified when a DGII QR
  was decoded, else `not_checked` `no_qr`) and `qr_matches_read` (issuer RNC,
  or on a Venta the buyer RNC,
  e-NCF, total and issue date from the QR against what the record holds after
  the merge below, field by field and only where both exist; a fact the QR
  itself gave is not compared; for a read with several purchases the total is
  `read_total`; `read_vs_qr` carries each compared field, `rnc`, `ecf`, `total`
  or `occurred_on`, as
  `{read, qr}`, typed, so no reader parses a string; `failed` `qr_differs`
  carries only the differing fields there; `not_checked` `no_read` when nothing
  is comparable). A receipt
  with a QR and no XML gets a verification of its own with those rows and
  `dgii_accepted` `network_not_in_tier_a`. In the typed merge step after decode
  and read the QR wins over the reader: its e-NCF, its issue date, its issuer
  RNC (on a Venta its buyer RNC, the client's) and its total (only for a
  read with at most one purchase) replace a value the reader found or left
  unknown, with origin `qr_decoded` and the attachment as source. A reader's
  value that agrees stays `extracted`. A value with any other origin is never
  replaced, and neither is one whose QR value the fact cannot hold. An amount
  from the QR stays a draft value a person approves. A
  later document or a person's revision keeps `dgii_qr` and the origins.
- `ecf_checks_panel_available` on the dossier says whether review shows the
  e-CF checks card. It is the server switch `CUADRAO_ECF_CHECKS_PANEL_ENABLED`,
  off by default. Off, the card is hidden and nothing else changes:
  `ecf_checks` and `dgii_qr` still come, the QR still wins in the merge, and a
  field that `read_matches_xml` disputes is still marked for review.
- POST `/api/v1/business/receipts/{id}/rebind` (owner only) binds a receipt
  whose preparation grant was revoked to the owner's current grant, writes one
  `business_action_receipts` row (`rebind_attachment`, previous binding and
  grant kept in the command) and returns the receipt; the owner then prepares
  it again. `prepare` makes the same move on its own for any member with
  `prepare`, so this route is no longer needed first. Refused while the old grant is still live
  (`business_preparation_binding_live`), without a binding
  (`business_preparation_binding_missing`), or for anyone but the owner
  (`business_owner_required`).
- GET `/api/v1/business/overview?from&to` also returns `outside_period_count`
  (saved expenses whose date falls outside `[from, to]`) and
  `outside_period_latest_on` (the latest such date, or null), so a saved
  expense never looks vanished behind a period filter; the web offers this
  month, last month, last 30 days, all (from 2000-01-01) and a typed range.
  The server is the one clock: the overview returns `today` (the Business day
  in America/Santo_Domingo), and `/overview` and `/expenses` accept an omitted
  `to`, which means that day; the web sends no `to` for this month, last 30
  days and all. A `from` after `to` answers 422 `period_reversed`.
- Web receipt upload failures stay in the selected file's row. A failed
  save keeps that file, its idempotency key and its AI choice for a manual
  retry. Unsupported files offer another file instead of retrying. The format
  line and rejection copy derive from `workspace.receipt_limits.media_types`,
  with duplicate display labels removed. API error details never render here.
  Upload domain failures log only HTTP status, domain code and exception type;
  source bytes, filenames, identifiers and exception messages are excluded.
- GET `/api/v1/business/receipts?view=inbox|all` returns `{items:
  ReceiptSummary[], activity, due_at}`, newest first. `inbox` leaves out `confirmed` and
  `dismissed`. Neither view lists a `dismissed` receipt with no deleted mark.
  `channel` is `whatsapp` for a document that WhatsApp intake
  captured for the scope's destination, `email` for a document whose earliest
  email delivery arrived before the document was saved (decided at the API
  boundary from the email queue; the stored draft knows only web or whatsapp),
  else `web`: a file uploaded on the web first keeps `web` even when an email
  brings the same bytes later. `email_delivery_ids` lists the deliveries
  earliest first. The same rule marks a dossier's attachment sources:
  `channel: "email"` and their `email_delivery_ids`.
  Every 200 answer carries an `ETag`: the version of the Business's lists
  (Bandeja and Registros) for this person. A request that sends it back in
  `If-None-Match` gets `304` with no body while nothing changed, and the page
  with a new `ETag` once something did. The version is opaque. One owner
  derives it (`argus.domain.business.list_version`) in one statement over the
  records' own change marks (count, newest change time and version sum per
  table), so no writer keeps a counter. `LIST_VERSION_TABLES` in that module
  names every table it reads, all for the one Business, and the caller's own
  `business_receipt_read_states`. Each grant is hashed with its person's
  profile name and account email, since rows name people live from both. The
  mark also names the leases live now, so a read whose lease ends moves it. The version also names the person and
  their capabilities, and `due_at`: the next moment the lists change with the
  clock alone. That is the earliest of a grant that expires (names and reading
  consent follow live grants), the end of a deleted document's restore window
  (7 days), and the start of the next Business day (America/Santo_Domingo).
  The version changes only by a write, a lease that ends or once `due_at`
  passes. A lease end is no `due_at`: every renewal would be a new version, and
  the web checks every 5 s while a read runs. The in-memory
  app keeps no change marks, derives the version from the answer itself and
  sends `due_at: null`. The version is read before the page is built: a write
  that lands in between shows as a change on the next check. The web checks
  every 15 s (5 s while a receipt is being read or files upload), at once after
  a save that changed the lists, and at `due_at` when that comes first, never from a hidden tab, and backs off after failures. Bandeja,
  Registros and an open record that is still reading follow that one check.
  The web counts a change whenever it takes a version other than the one it
  held, also from its own list read. A screen's rows stand for the count when
  their read began, or for the version their answer names, and the screen
  reads again while they may miss a counted change. A record opened from
  its link runs the check too, without loading the lists. `ETag` is in the
  CORS exposed headers.
- GET `/api/v1/business/receipts/{id}` returns a `ReceiptDetail`. The summary, detail and
  search hit include the same nullable `title`, including before a draft exists. `version` is
  the import event's version, and `0` while there is no purchase to review.
  `evidence` is what the receipt says, and corrections never change it.
  `missing_fields` lists the review fields still needed. A receipt nobody has
  read lists `account_id`, `amount`, `currency` and `occurred_on`. A prepared
  receipt with no single purchase is `needs_attention`, with the blocker as
  `error_code`.
- The backend supplies the owner's next step in every `ReceiptSummary` and
  `ReceiptDetail`. `read_pending` is true while a worker holds a live lease,
  the receipt is preparing, or its queued read has current consent. With
  reading switched off and the lease released or expired, a queued receipt
  shows as `saved` and waits for a person. The web shows "Leyendo tu recibo"
  only on `read_pending`. `preparable` is true when nothing was read or
  entered, the source is stored, nothing is reading it, and another read could
  succeed; the client then offers the consented `/prepare`. `enterable` is true
  when there is no single purchase to review and nothing is reading it. The
  web offers no entry by hand: it shows the original and the reason, because
  on the hosted bridge that entry answers 422
  `business_preparation_source_changed` or
  `business_preparation_binding_missing`. `attention` is null
  unless the status is `needs_attention`, and then names why:
  `unreadable` (the file cannot be read), `ai_unavailable`, `interrupted`,
  `outcome_unknown` (an attempt may have reached the provider; only the
  owner's consented retry starts another), `no_purchase_found`,
  `not_a_receipt` (a statement, a payment notice, or a file with no receipt
  object and no purchase amount), `several_purchases` (several or ambiguous purchases), `source_unavailable`,
  `check_details` (a purchase is ready but the read was incomplete, or an
  incomplete receipt has no amount),
  `read_budget_day` or `read_budget_month` (the Business's read budget for
  the day or the month was spent before this read could start; `error_code`
  is `business_read_budget_day` or `business_read_budget_month`, the receipt
  is saved unread with `preparable: true`, and a consented `/prepare` reads it
  once the budget allows; with no one asking, the document worker queues the
  same read again once the budget's day or month has turned, while the Business
  reading setting is on), `read_deadline_passed` (the read waited 6 hours
  from the upload, or from the owner's own ask, with the reading service
  unavailable; `error_code` is `document_read_deadline_passed`, the receipt
  did not fail, `preparable` is true, and this reason never counts against
  the owner's own retries), `answer_cut_off` (the reader's answer reached its
  output limit, the finish reason `length`, and no other finish reason;
  `error_code` is `document_answer_cut_off`, `preparable` is false because the
  same file is cut off again, and nothing reads it again: `/prepare` is
  refused with 422 `document_answer_cut_off`, queues nothing and leaves the
  receipt as it is; when
  the file carries a DGII QR the read is not a failure: it becomes a draft
  with what the QR states and `check_details` as its reason) or `other`. An
  answer the provider broke off (finish reason `error`) is read again like a
  timeout, and any other finish reason is `ai_unavailable` with the
  `error_code` `extraction_provider_failed`. `error_code` stays the precise cause.
  Nothing is retried automatically because of it, except the read budget's
  resume above.
- The Business read budget counts every provider read a Business starts,
  whichever channel the receipt came from (web, email, WhatsApp, `/prepare`,
  a worker retry): `CUADRAO_BUSINESS_READS_PER_DAY` (300) a Santo Domingo day
  and `CUADRAO_BUSINESS_READS_PER_MONTH` (2000) a month, kept in Postgres. A
  capture is never refused for budget; the receipt is saved and the read waits
  for the budget's next day or month, or for a person who asks sooner.
- GET `/api/v1/business/receipts/{id}/preview` requires `read` in the selected
  Business. It serves a PDF or the rebuilt JPEG for a JPEG or PNG receipt with
  inline disposition, private/no-store caching, and MIME sniffing disabled.
  The route verifies the same receipt and live grant before releasing bytes.
  Other file types, including original emails (`.eml`), return 422
  `document_media_type_unsupported` and remain download-only. The web viewer
  reads `preview_media_type` on receipt summaries, details, search hits, dossier
  attachments, supporting files, and compared documents. It is the MIME type
  returned by the preview route, or null for a download-only format. Read and
  download grants are checked independently. The viewer uses this route for
  receipts and supporting files, including assigned WhatsApp
  receipts. Pending WhatsApp files use the sender's private held-file preview.
- GET `/api/v1/business/receipts/{id}/source` requires `download` and returns verified original bytes
  for PDF, text, CSV, XLSX, XML and EML, and rebuilt JPEGs for PNG/JPEG images.
  A missing image copy is built on its first download and then reused; no bulk
  rebuild occurs and originals remain retained. These rules also apply to export
  attachments. Responses use attachment, `no-store` and `nosniff` headers after
  existing authorization checks. Missing or unreadable image copies return 422
  `document_source_unavailable`; original images are never a fallback. Export
  releases snapshot locks before image conversion, then rechecks permission and
  source identity before serving the archive. Internal extraction and email retry
  original reads remain unchanged. No public audit endpoint is introduced.
- POST `/api/v1/business/receipts/{id}/prepare` requires
  `X-Extraction-Consent: true`, else 422
  `document_extraction_consent_required`. While the Business receipt-reading
  setting is off it is 422 `business_receipt_reading_off` and nothing is
  queued. A receipt entered by hand is 409
  `document_entered_by_owner`. A receipt
  whose last read was cut off is 422 `document_answer_cut_off`: nothing is queued and its `error_code` stays. It queues preparation as an
  attempt on the receipt's row, which a puller takes. Any member whose role
  has `prepare` may call it on any receipt of the Business, whoever first sent
  it to be read. While the grant the read was first bound to still works, the
  read stays bound to it and runs under it. When that grant was revoked or has
  expired, the read is bound to the caller's live grant and one
  `business_action_receipts` row (`rebind_attachment`, previous binding and
  grant kept in the command) names the caller. A member without `prepare` is
  403 `business_permission_denied`.
- POST `/api/v1/business/receipts/{id}/confirm` (`Idempotency-Key` required)
  takes `{version}` and records the receipt as one expense through the import
  accept path. Confirm changes nothing before it claims the import. A
  `version` other than the open import's is 409 `stale_version`, checked
  before any other refusal. It also refuses with 422 `missing_fields`,
  `currency_mismatch` or a money code such as `amount_precision`. A replay, a
  second key or a concurrent confirm returns the same confirmed receipt with
  the same `expense_id`. An acceptance that another key claimed but did not
  finish is finished first, and one expense is recorded.
- GET `/api/v1/business/expenses?from&to&kind` returns `{items: BusinessExpense[]}`.
  These are expense activities whose local date falls in `[from, to]`, newest
  first. `receipt_id` names the receipt when the expense came from exactly one;
  `draft_id` names the bridge draft that recorded it, so an expense whose
  draft is linked to several receipts or to none still opens its record.
  Optional `kind` is `expense` (default) or `income`: `income` lists the
  period's ventas in the same shape, `merchant` being the client, each item in
  its own currency. For a draft-backed record, the list, detail and search use the full
  reviewed title, including when the counterparty exceeds 200 characters. Any other
  value of `kind` is 422.
- GET `/api/v1/business/expenses/{expense_id}` returns that expense with
  `recorded_at` and `revision` from the money read; 404 `expense_not_found`
  for any other id, including another Business's. An expense entered by hand
  has `receipt_id` and `draft_id` null: it has no dossier, so the web shows no
  record for it and returns to Registros. It
  carries `dgii_606`, the same value as its Registros row (below), read for
  this one record without reading every activity; null when Registros does not
  list it yet. Its `missing` codes match the Registros row in order, and
  `reasons` gives each code’s field and locale key, including for a manual
  expense with no receipt or draft.
- POST `/api/v1/business/expenses` (`Idempotency-Key` required) takes
  `{account_id, amount, occurred_on, merchant, category_id}` and records one
  expense through `MoneyService`, in the account's currency. A retry with the
  same key and body returns the same expense. The same key with a different
  body, or a key whose recorded activity is not an expense, is 409
  `idempotency_conflict`.
- GET `/api/v1/business/overview?from&to` returns per-currency `totals`
  `{currency, amount, count}`, with no conversion. Beside the totals it returns
  the Business `country` and `currency`; the Business currency does not filter
  or convert the totals. It also returns `ready_to_review_count`,
  `last_received_at` and `last_confirmed_at`. The former is the latest receipt arrival
  shown in Bandeja.
  `ready_to_review_count` is the Bandeja's `ready_to_review_count` (see
  receipt activity). `bandeja_listo_count` and `bandeja_attention_count` are
  the same pair receipt activity returns. `por_igualar_count` is the same number
  receipt activity returns, null while bank matching is off; Inicio and the
  sidebar render it.
- GET `/api/v1/business/updates` returns `{items}` derived from receipt states
  (`receipt_ready`, `receipt_needs_attention`, `expense_confirmed`), newest
  first, each with the receipt's `error_code` and `attention`. Nothing is
  stored for them.
- POST `/api/v1/business/reports/query` returns the current Registros answer from
  one authorized repeatable-read snapshot. The existing default-off Business
  pilot and durable-store guards apply. Actor, Business and exact selected grant
  come from trusted request context, never the body. Every read and export checks
  the current grant, role and Business closure. A fingerprint grants no authority.
  Registros lists approved records only: a draft that is still open, or whose
  approval is still settling (`accepting`), waits in the Bandeja and is no row
  and no count here. A settled accepted draft and its current Money activity
  become one row, anchored as `draft:<id>` with `linked_activity_ids`; a
  standalone activity uses `activity:<id>`. These IDs do not define a future
  invoice/payment allocation. Disconnected originals never remove the financial
  row. A deleted record leaves until it is restored. Each row carries its display
  `title` from the dossier's title rule. A filename can name a record whose
  `counterparty` and fiscal export supplier are empty.
  Recorded amounts and document facts use current Money and the actual approved
  fact revision; current workflow blockers may still require review. Sources,
  account legs, approval receipts and payment annotations are not extra rows.

  The strict body is `{schema_version:1, filters, sort:"date_desc",
  page:1, page_size:25}`. A `columns` list from the first table, in an old
  link or saved view, is accepted and dropped; nothing reads it. Pages are positive integers; sizes are 25, 50 or 100.
  `matching_count`, `page_count` and totals cover all matches before slicing.
  A page above the last is empty with unchanged counts. Sorting is report date
  descending, then stable row ID ascending, with unknown dates last. No query
  parameters or extra body/filter fields are accepted (422).

  `filters` supports literal normalized case-insensitive `q` (at most 200
  characters) across the appropriate approved/current counterparty label,
  canonical note, explicit counterparty tax identity and NCF/e-CF only. Original
  text, private messages and OCR are not searched. Structured groups combine with
  AND; each multiselect combines with OR. `record_families` accepts `sale` and
  `purchase`. Omitted or empty selections leave the type unrestricted, so server
  callers receive both types. The Registros screen selects one type explicitly,
  defaulting to `["purchase"]`, and normalizes old empty or both-type selections
  to that screen default. Its selected type scopes the table, all six cards,
  expanded Total and export. Malformed or unknown values are rejected.
  The nullable `ready` filter accepts false (missing data) or null (all).
  Old requests, stored tabs and saved views with `ready: true` read as null.
  It reads each row's `ready` verdict from `readiness` in
  `reporting_projection.py`; `overview.not_ready` counts false verdicts over
  the same filtered rows before pagination. Each row supplies the same ordered
  `missing` codes and `reasons` map as its dossier. The web renders the locale key
  in each reason. Search, period, family, currency
  and every other filter apply to that count too.
  The nullable `fiscal_data` filter accepts `complete`, `missing` or null (all).
  Each row's `fiscal_data` comes from its current 606/607 verdict, independently
  of downloads. `complete` means the current report carries a complete fiscal line;
  `missing` means that verdict lists missing fiscal data. Rows outside the report,
  unresolved rows and technical failures have null and match only all. Existing
  admission rules remain unchanged. The fiscal card and this filter use the same
  missing predicate, including when a downloaded line has since been edited.
  The filter menu offers attachment, amount, counterparty and, on purchases,
  tipo de gasto. The Faltan datos card controls readiness. The request multiselects are
  `review_stages` (`needs_review`, `needs_fiscal_data`, `ready_for_export`,
  `exported`),
  `currencies`, `counterparties`, `categories` and `expense_types`.
  The server drops `funding_sources`, `document_kinds` and `fiscal_classifications`
  on read and logs each retired field name. `expense_types` takes 606 tipo de
  gasto codes (`01` to `11`) and `missing`, a purchase that still needs one. `has_document` requires a live linked attachment with stored content. Each row carries `personal`, the
  owner's Personal mark, and `include_606`, the accountant's 606 answer (`null`
  while no answer applies), both read from the draft as it stands now, after
  approval too, the same source month close and the export handoff read.
  A personal row stays listed and searchable and counts in a total of any
  basis only when it is a purchase the accountant answered `include_606` yes;
  a personal sale never counts. Month close, the DGII packet and the export
  handoff admit by the same rule.
  Each row carries `dgii_606`, the two 606 answers the export would carry, from
  the same declaration and admission rules the DGII packet reads: `expense_type`
  and `payment_form`, each `{code, label}` with the DGII list's own name, or null
  while the answer is missing (a suggested tipo de gasto nobody confirmed is
  missing, as in the export). `dgii_606` itself is null for a record the 606
  never lists: a sale, a Personal record the accountant did not admit, or a
  purchase the owner said has no comprobante. An answer written in Bandeja or on
  the recorded record shows in the next read. The answer's `expense_types` lists
  every DGII tipo de gasto as `{code, label}` in code order, even on an empty
  Business. `missing` is always a valid filter value and is never listed. The screen offers tipo de gasto
  only on Compras and clears it when changing to Ventas or opening a saved sales
  recipe; forma de pago is an optional purchase column, not a filter.
  Categories use activity IDs plus
  `uncategorized`. Each row retains its funding key (`account:<id>` or
  `owner_funds`), source account type and name. Counterparty keys are exact normalized
  tax identities within this Business. Aliases share a key; equal names never
  merge identities. Counterparty options follow the selected family across all dates.
  Each option retains the `labels` array with exactly one name, chosen from the
  latest report date with a nonempty name, then stable row ID ascending; undated
  records sort last. A tax identity is the fallback only when no name exists.
  Selecting all options clears the counterparty filter. The chip shows only its
  count. A Venta uses its explicit client identity; the Business's
  own issuer RNC is not a customer. Unidentified records remain searchable by
  label and remain in unfiltered totals. Generic income and refunds do not imply
  Venta; a linked credit retains its original family. A trusted standalone manual
  Business expense is Gasto. Source kind is independent of the older `recibo` and
  `venta` labels: generic invoice/receipt subtype is currently unknown unless an
  owner source establishes it; validated credit-number class establishes credit
  kind only, not its original link or cash effect. Fiscal class is the normalized
  number prefix or explicit `no_comprobante`/`unknown`, not legal acceptance.

  `period.kind` is `all`, `custom`, `this_month`, `last_month`, `this_year` or
  `latest_month`. Custom uses inclusive `from_date` and `to_date`. Relative presets
  resolve each run in `America/Santo_Domingo`; `resolved_period` states the bounds
  and calendar. `latest_month` is the whole month of the Business's newest dated
  record dated on or before today, whatever the other filters match, and the current
  month when no record qualifies. A later-dated record shows only when its period is
  chosen.
  Documents use the approved/current document issue date, standalone activity its
  effective date. A draft/default label alone is not a document: attachment history,
  explicit receipt facts or a fiscal number establish document provenance. Losing
  attachment availability does not switch date basis. Missing dates remain null, never capture/approval/payment dates.
  They match `all`; bounded periods exclude them. `excluded_unknown_dates` counts
  those matching the other active filters before applying the date condition.
  `excluded_personal` counts the matching rows the Personal mark keeps out of
  every total, as `income` (sales) and `expense` (purchases), so a card can say
  how many personal records its total leaves out.
  `all` has no time cap. A snapshot over 10,000 source rows refuses explicitly
  with `business_report_too_large`; it never clips. `amount_min`/`amount_max`
  require exactly one selected currency and exact nonnegative decimal strings,
  inclusive in that currency's precision. They compare original gross magnitude,
  including a credit note's positive gross, not a smaller Business allocation.

  Workflow stages use the existing dossier fact/account blockers, unresolved
  questions (`open`, `owner_does_not_know`, `waiting_for_window`), draft state and
  unresolved duplicate evidence. `business_draft_not_open` is ignored only when
  a settled approval identifies this same current activity. `needs_review` means
  those human blockers remain on a recorded row. `ready_for_export` requires
  recorded work, no remaining blockers, known exact amount/currency/report date
  and supported known monetary/document effects. A credit's document adjustment
  must pass the existing fiscal source validation. It does not mean paid,
  fiscally valid or government accepted. `needs_fiscal_data` is a recorded row
  whose month's 606 or 607 holds it: `export_missing` names the first value
  that is missing or that DGII's tools reject, in the month close's
  `missing_fiscal_data` words, and `export_missing_several` is true when there
  is more than one.
  Independently of these legacy fields, every row carries `ready` and `missing`,
  the full ordered list of reason keys. `readiness` is their one owner. Every
  row also needs the answers its form asks of a person, by one rule,
  `dgii_line.unanswered`: a purchase its Tipo de gasto (`expense_type_missing`),
  Forma de pago (`payment_method_missing`) and an amount in Servicios or Bienes
  (`billed_amount_zero`, when both are null), a sale its Tipo de ingreso
  (`income_type_missing`) and Forma de pago (`payment_method_missing`, any 607
  payment bucket; a credit note needs none). Sales otherwise require only Fecha
  and NCF, plus Cliente RNC for B01 or E31, and for B02 or E32 from the DGII
  limit (`fiscal_identity.client_required`), in registry order.
  Approval and accepted edits already require Total. Sales ignore other 607
  assessment issues, workflow blockers and technical state for this verdict.
  Purchases retain the fiscal and blocker rules below. Every
  key is a code of the one registry, `missing_reasons.py`, which holds each
  reason's code, the field a person fixes and the locale path of its words. A
  reason the Bandeja's Listo rule also names has the same code there
  (`missing_rnc`, `invalid_rnc`, `missing_ncf`, `invalid_ncf`, `missing_date`,
  `duplicate`). Fiscal reasons come from `missing_items` in `dgii_line.py`,
  reading the original issues preserved by `dgii_export.py`, in the registry's
  order. Every record also carries `missing_fields`, the distinct table columns
  for those reason fields, in registry order and limited to the record's family.
  It includes hidden columns. A clean record has an empty list. A reason without
  a matching column stays in `missing`. Distinct blocker reasons
  follow in the projection's blocker-table order; repeated reasons appear once.
  The `possible_duplicate` blocker (a repeated read) yields its own word,
  `duplicate`; `duplicate_document` stays the fiscal number already
  recorded.
  Unmapped blockers yield `detail_missing` and log a warning. Technical failures
  also yield `detail_missing`. Blocker rows and old exported rows receive the
  current verdict; export history cannot make missing data ready. Rows excluded
  by a fiscal rule are ready unless they have a blocker or technical failure.
  `fiscal_conversion_required` alone leaves a complete foreign-currency row
  ready. Other fiscal issues still make it not ready, with their usual reasons.
  This does not change `fiscal_data`, `export_line`, the export dialog, or the
  606/607 files: a foreign-currency row still waits for a rate. All legacy fields
  remain available and the web continues to read them in this additive slice.
  After the export verdict a `ready_for_export` purchase is a 606
  row that passes every rule of the 606 rule table
  (`src/argus/domain/business/dgii_606_rules.py`): the ITBIS ceiling (18% of
  Total Monto Facturado plus Impuesto Selectivo al Consumo, rounded to cents
  half to even, plus 0.55; 16% for an invoice dated before 2013) and
  ITBIS not above the total; ITBIS Retenido and ITBIS sujeto a
  Proporcionalidad not above the ITBIS; Propina Legal not above 10% of the
  total, unrounded; no invoice or payment date after today, the Dominican
  calendar day; an invoice date the
  comprobante's series existed on (B from 2018-05, E from 2019-01, B17 and E47
  from 2019-04); a payment date not before the invoice date; an NCF and NCF
  modificado whose sequence is not 0; a cédula on a B11; and no ITBIS on a B13
  or E43. The verdict is computed on each read, so a rule applies to every
  row from the moment it deploys.
  `exported` is a recorded row with a line in `business_dgii_export_lines`; it
  carries `export_line` true. No download writes that table now, so the stage
  is history: rows marked before the DGII TXT was retired keep it, and no new
  row reaches it.
  Processing, unsettled approval or unavailable evidence uses a separate
  `technical_state` and null stage; failed evidence never becomes empty readiness.
  Missing tax identity or generic document subtype alone creates no human task.

  All-match totals partition by nullable currency, semantic `basis` and economic
  `kind`. `recorded_activity_amount` follows Money's canonical positive magnitudes
  and role, including refunds and owner-funded expenses. `proposed_activity_amount`
  is unrecorded work, never cash. `document_gross_amount` is original document
  gross excluding credit notes and standalone activities;
  `document_credit_adjustment` is a server-signed negative reduction only for a
  validated linked credit. `document_family_amount` is their server-computed
  document-family total: sale 100 plus a linked credit 20 yields 80, while Money
  remains separate. A credit with unknown family makes affected currency/family
  final totals incomplete. The credit's positive gross remains on its row for
  filtering. No cash/fiscal combined net or legal cancellation is invented. Unknown effects
  make that component incomplete: `amount`/`amount_minor` are null, with partial
  `known_amount`/`known_amount_minor` and unknown/unsupported counts. Unknown currency
  is null, never a fake ISO code. Decimal strings are the exact display/export
  amounts. `coverage_notes` explicitly includes absent legal-cancellation coverage,
  unknown source subtype and evidence separation.

  Montos adds `document_net_amount`, `document_net_credit_adjustment` and
  `document_net_family_amount` totals with the same admission, credit sign,
  currency grouping and completeness rules. The overview's purchase and sale
  cards use `document_net_family_amount`. Each row adds `net_amount`,
  `net_amount_source`, `amounts_difference` and `inheritance`. The default
  table and its “Lo que ves” export place net amount, ITBIS and gross Total
  together. Gross fields and recorded money retain their previous meaning.

  `fiscal_totals` is separate from those existing gross/activity totals. It is
  reduced on the server over the same full filtered records, before pagination,
  with the same Personal admission rule. Entries partition by nullable `currency`,
  family `kind` (`income` for sales, `expense` for purchases), and `basis`:
  `itbis`, `goods`, or `services`. No currency conversion or cross-currency sum
  occurs, and gross is never reconciled to the three fiscal amounts.

  Registros ITBIS reads the main `facts.fiscal.itbis`. The fiscal declaration
  inherits this value unless a person overrides it; 606 and 607 exports read
  that declaration value when present. Goods and services read the populated `goods_amount` and
  `services_amount` of the existing confirmed purchase declaration, including
  hand-entered values. No new split or fiscal mapping is computed. Each row
  carries nullable decimal `itbis_amount`, `goods_amount`, and `services_amount`.

  For each metric, `applicable_count` counts records where it can have a value;
  `populated_count` counts those whose source field is present, including an
  explicit zero. Missing values are never treated as populated zeroes. ITBIS
  applies to every admitted matching record. Goods/services apply only where
  the existing `dgii_606` projection is non-null: an admitted purchase not
  explicitly sin comprobante, even if its declaration or amount is missing.
  Sales have no goods/services fields and contribute to neither denominator.
  A metric with no applicable records has no entry; an empty result has no
  fiscal totals. Currency eligibility for a DGII line does not remove foreign
  purchases from their own currency's coverage.

  `known_amount_minor` is the exact signed sum of known effects, with decimal
  `known_amount` for display. Missing values, unknown currency/family, or unknown
  effects increment `unknown_count`; unsupported effects increment
  `unsupported_count`. Fiscal amounts with only redundant fractional zeroes
  are normalized exactly to the currency's precision and counted. A populated
  fiscal amount that the exact minor-unit parser cannot represent, including
  real extra precision such as DOP `1.234`, contributes no money and increments
  `unsupported_count` without failing the query or changing other records.
  It is never rounded. `complete` requires both counts to be zero, otherwise
  final `amount_minor` and `amount` are null. A zero known subtotal with no
  populated values is not a complete zero amount. Coverage counts field presence
  even when an effect cannot be included safely. A validated linked credit is
  negative, using the existing document adjustment effect; an unresolved credit
  leaves the sum incomplete. Unknown currency is null and has no display amount.
  The web accepts these server fields without computing totals or coverage.

- POST `/api/v1/business/reports/export/preview` takes `{report}`, the request
  Registros sends for its table, and returns what the export modal shows before
  any file is built. Both routes need the live `export` capability and the
  report's one selected type (`business_export_family_required` otherwise).
  `table.current` counts the records the table's request matches, with their
  currencies; `table.all` counts the same request in every currency, and is
  null while an amount range ties the request to one currency. Each carries
  `columns`, the file's columns for that choice in file order: the columns the
  table offers (the registry in `reporting_columns.py` owns them), in the
  table's order, then `currency` after `gross_amount` in `table.all`. Each column
  is `{key, label_key, required, shown}`: `label_key` is the locale path of its
  name, `required` says every file holds it (the name and Moneda), and `shown`
  says the modal offers it checked. The registry gives each column a file rule.
  `as_shown` follows the table's visibility. `always` is the name
  (`counterparty`): the file writes the row’s `title` even while the table hides the column. `default` is
  Forma de pago on Compras: it is offered checked while the table hides it, and
  then it is the last column. The modal renders this list.
  `dgii` is null on Ventas, which offers only Lo que ves. On Compras it
  counts by the tab and period only, whatever the other filters say:
  `form` is `606`, `currency` the form's one
  currency (`DOP`), `record_count` the records whose
  current `fiscal_data` is `complete` (a line on its month's form),
  `pending_count` every record the form holds back, the two counts below,
  `pending_fiscal_count` the pesos records whose `fiscal_data` is `missing`, and
  `pending_rate_count` with `pending_rate_currencies` the foreign-currency
  records the form holds until they have a rate. No count is computed on the web.
  The fiscal-data notice reads `dgii.pending_fiscal_count`; the summary reads
  `dgii.pending_count` (fiscal plus rate). Rate-held records have their own notice.
  Revisar keeps only the tab and period, selects the form’s currency and
  `fiscal_data: missing`, and clears every other filter and search. That fiscal
  selection appears as a clearable chip, not a filter-picker option. Other filter
  changes retain it until its chip or Limpiar clears it. Lo que ves retains the
  table request.
  These form inclusion and rate counts remain separate from report readiness.
  `rnc_warning_count` counts exported purchase rows with an inactive
  or unverified RNC, and `rnc_supplier_count` counts their unique normalized
  supplier identities. `rnc_suppliers` groups those rows by normalized `rnc`,
  with `name` (registry name, else projected counterparty), `estado` (raw registry
  status, else `sin verificar`), `status` (`rnc_inactive` or `rnc_unverified` for
  localized fallback), and `record_count`. These notices use the same registry
  snapshot and line review as fiscal selection. Pending and excluded rows do
  not count. The notice does not
  block download.
  `bandeja_count` counts the documents the Bandeja still holds in the export's
  resolved period, purchases and sales together, whatever the tab and the other
  filters say. A period with no bounds counts every one. It is the month close's
  own count (`unreviewed_days`, dated by receipt date and otherwise by arrival),
  so one month's value equals the sum of that month's `documents_in_bandeja`.
  The dialog shows it as one notice in either mode and never blocks download.
  `table.current`, `table.all` and non-null `dgii` each carry `filenames`, `{xlsx, csv}`:
  the name the export below gives that choice's file in each format, from the
  same `records_filename` with the same Business name, period, dates and
  `Accept-Language`. The web offers it in the Save As window before the file is
  built and never composes a name. The name's time is the preview's read; an
  export read in a later minute names its own file with its own time.

- POST `/api/v1/business/reports/export` takes `{report, mode, columns, currencies,
  format}` and returns one no-store file. `Content-Disposition`, exposed to
  the web origin, carries an ASCII `filename` and a UTF-8 `filename*` with
  accents. The server uses the selected Business name, the tab, the period,
  the export mode, and the time in `America/Santo_Domingo`. An example is
  `Café Unión - Compras 2026-11 - Registros - 2026-12-01 0915.xlsx`.
  An unnamed Business uses the localized default. The period uses `YYYY-MM`
  for a full month, `YYYY-MM a YYYY-MM` for several full months, and
  `YYYY-MM-DD a YYYY-MM-DD` for a partial range. With no date filter the file
  uses the earliest and latest exported dates and omits the period when
  there are none. `Accept-Language` selects English (`en`) or Spanish
  (`es-419`, the default) for the filename and table text.
  `format` is `xlsx` (default, one sheet, frozen header row) or `csv`
  (UTF-8 with a BOM). There is no ZIP, manifest, totals row or original.
  `mode: "table"` writes what the table shows: the report's every filter, the
  chosen `columns` in the preview's order with its `required` columns always in,
  and `currencies` `current` (the screen's currency) or `all` (the same request in
  every currency, with a Moneda column after Monto; refused with
  `business_export_currency_required` while an amount range is set). A saved
  table export drops the retired `missing` and `funding` selections before
  validating the list. At least one current selection must remain. A column
  the preview for that choice does not list is refused with
  `business_export_column_unavailable`. A sale with `mode: "dgii"` is refused
  with 422 `business_export_dgii_sales_unavailable`.
  Table headers and values use the web locales through
  `records_file_words.generated.json`, generated by
  `scripts/generate_records_file_words.py`. Expense type and payment method
  use `NN - NAME` with the uppercase name from the selected locale. The table
  also shows stage, `Falta` or `No aplica`, and attachment. Amounts
  are exact numbers shown with two decimals, or the currency's own precision
  when it has more. An amount past Excel's 15 significant digits stays exact
  text. Dates are real dates (`dd/mm/yyyy` in CSV).
  `mode: "dgii"` takes no `columns` and `currencies` `all`. It follows the tab
  and period, uses the annex columns in `dgii_columns.py`, and sorts lines by
  `Fecha Comprobante` ascending. Amounts are numbers. Identities and
  dates stay text. The 606 spreadsheet has 25 columns. Each of Fecha Comprobante
  and Fecha Pago becomes an `(AAAAMM)` column followed by a `(DD)` column,
  with both payment cells blank when unpaid. Expense type and payment method
  use the exact choices from the official workbook. Empty or zero ITBIS and
  income withholding amounts are numeric zero. The codes and amount fields
  come from `dgii_export.line_values`.
  A cell that starts with `=`, `+`, `-` or `@` is text in both formats
  (a quote prefix in Excel, a leading `'` in CSV). The grant is checked again
  after the file is built and before it is released.

- GET/POST `/api/v1/business/report-views` and PATCH/DELETE
  `/api/v1/business/report-views/{view_id}` manage private Business+actor recipes.
  Reads and retries reauthorize the current selected grant; a Viewer may keep
  their own preferences but cannot export. Create takes `{name, recipe}`; update
  takes the complete replacement plus `expected_version`; delete takes
  `{expected_version}`. Mutations require `Idempotency-Key`. Same key/command
  replays; changed command is 409 `idempotency_conflict`. A stale version is 409
  `business_report_view_changed`; another actor/Business's ID is 404. The recipe
  stores schema version, filters, columns/order and supported sort only. It stores
  no page, result, count, fingerprint or authority. Open by submitting the returned
  recipe to the query endpoint: current results at page 1. Relative periods remain
  relative; custom dates remain fixed. Deleting an actor removes preferences and
  retry metadata only, without changing financial data or custody.

- Registros version 2 is additive. Omitted `schema_version` still selects strict
  version 1. Version 2 accepts `date_asc`, `date_desc`, `name_asc`, `name_desc`,
  `amount_asc` and `amount_desc`. Ties use stable row identity; nulls stay last.
  Amount ordering requires one known currency across every matching row. Otherwise
  `effective_sort` is `date_desc` and `sort_unavailable_reason` is
  `amount_sort_requires_single_known_currency`. No conversion is performed.
  Version-2 input bounds allow at most 15 significant whole digits and currency
  precision; historical version-1 bounds and exact response strings remain valid.

  Version-2 recipes also save `page_size` (25/50/100) and optional
  `presentation`. The column registry in
  `src/argus/domain/business/reporting_columns.py` owns every column fact and the
  default table layout. Every answer's `presentation` is the explicitly requested
  layout after the upgrade below, or the backend default when omitted. Version 1
  still rejects `presentation` in its request. Both versions return the effective
  typed `presentation` in every answer, and the web keeps that one in place of
  its request's. Every answer also carries `columns`: each column the request's
  type offers in the Business's country, in the layout's order, as
  `{key, label_key, shown, families}`. `label_key` is the locale path of
  the column's name, so the web says it in the reader's language,
  `shown` follows `presentation.hidden`, and `families` names the record
  families (`sale`, `purchase`) whose table offers the column. No column is locked by name: the person
  can hide or move any of them. A country can omit columns
  (`BusinessCountry.omitted_columns`). The web leaves omitted request
  presentation absent and renders the answer; it defines no table defaults.
  Before the answer, it shows pending UI without invented columns or options.
  Restore omits presentation and queries again. Saving a view records the effective
  layout, including when the original request omitted it. Explicit saved layouts
  keep their order, hidden columns and density. A column a saved or linked
  layout does not name joins it at the end, hidden. The
  net amount joins just before the total, shown. The upgrade preserves the
  position of `stage` among the remaining columns. If retiring a visible column
  would leave a family's table empty, the upgrade shows `stage` in place.

  `presentation.order` contains each supported table key once, in any order.
  The default visible order is `counterparty_id` (RNC o Cédula), date, expense
  type, net amount, ITBIS, total and stage. `stage` shows Listo/Faltan datos
  from `ready`. The table export uses the same localized status. The name,
  fiscal number, note, attachment and payment form are hidden by default.
  Expense type and payment form are offered and rendered only on Compras.
  Stored and posted layouts drop `family`, `currency`, `missing` and `funding`
  from the order and hidden keys. `hidden` can name any column, but every table keeps
  one column shown: a layout is a 422 when it leaves a family's table, in any
  country, with no shown column. Hiding every column does that, and so does
  showing only expense type or payment form, which Ventas does not offer. The
  web reads each column's `families` to keep the person from asking for such a
  layout. The first shown
  column is the one the web freezes on the left. `counterparty_id` is the
  row's `counterparty_key`: the web draws it with the DGII's hyphens and the
  file writes plain digits. A saved
  presentation
  from before the 606 columns is read as current: `category` becomes `expense_type`
  in place, and `payment_form` joins the order after it, hidden. `category` is no
  longer a table column. `fiscal_number` is the NCF or e-CF. ITBIS uses the row currency;
  missing amounts or currency remain unknown, and zero remains numeric.
  Density is 40/48/56, default 48. Reordering supports drag and up/down buttons.
  Amount uses heavier text; ITBIS uses regular text. Recipes no longer carry the
  first table's `columns`; a stored one is dropped on read. No summary or widget
  preference is accepted. Page, page size and presentation do
  not alter the result fingerprint. The preview reads the recorded empty answer
  `web/test-fixtures/records-default-report-answer.json`; it is not a live fallback.
  `test_query_returns_backend_default_presentation`,
  `test_recorded_preview_answer_matches_backend`, `records-default-authority.test.ts`
  and `business-reports-connected.dom.test.tsx` enforce these boundaries.

  Every report answer adds `overview` with `not_ready`, `needs_review`, `needs_fiscal_data`,
  `ready_for_export`, `exported` and `export_lines` counts from the authorized
  projection. `needs_fiscal_data` counts rows whose current `fiscal_data` is
  `missing`, matching every table filter, including search, fiscal choice and
  legacy review stages, before pagination. A row can count here while its
  historical stage is `exported`. The Faltan datos card renders `not_ready`
  and applies `ready: false` when selected.
  `not_ready` uses the row readiness predicate and every table filter before
  pagination, including the `ready` filter. The other overview counts remain scoped to
  Business and period only. The Bandeja line reads `pending_review_count` from
  receipt activity, never this answer.
  Literal search ignores case and accents, and covers counterparty, current note,
  tax identity, fiscal/document identifiers and authorized attachment filenames.
  It does not search file contents, private text, amounts or dates.

  Draft-backed rows expose `can_edit_note`, `can_append_supporting`, and
  `annotation_unavailable_reason`; standalone activities cannot be annotated.
  `revision` is the exact draft version for these commands. `attachment_sources`
  carries source/receipt IDs, filename, media type, nullable source availability
  and `download_available` for the current viewer. `attachment_count` counts linked
  files with retained content. Evidence stays linked when its stored content is missing.

- PUT `/api/v1/business/drafts/{draft_id}/current-note` accepts
  `{expected_version, note}` and `Idempotency-Key` (1..80 characters). A current
  human prepare grant and an open or accepted draft are required. `note` accepts
  up to 500 Unicode code points, including empty text to clear; null characters
  are refused. A report row's `note` is only this saved note. A draft's and an
  Activity's own `note` hold the merchant, so a row with no draft reads it as
  `counterparty` and never as `note`. The command increments the draft version and
  appends one Activity revision with actor/time and before/after note, leaving
  financial facts,
  approval, original evidence, Money and settlement unchanged. Same-key replay
  returns the saved `{result: {draft_id, version, note}, dossier}`; the result's
  version is the original command version and the dossier is a fresh read.
  Changed payload is 409 `business_action_conflict`; stale version is 409
  `stale_version`. Clients retain the losing editor draft. Reads, search and
  selected note exports use the durable current note.

- POST `/api/v1/business/drafts/{draft_id}/supporting-files` appends one raw file
  per request to an existing eligible draft. Multiple device files are separate
  commands with per-file outcomes; each next command uses the returned current
  dossier version. Required headers are `X-Draft-Version`, `Idempotency-Key`,
  and the file `Content-Type`; `X-Document-Filename` is percent-encoded UTF-8 as
  on receipt intake. Existing file types and runtime byte limits apply.
  The response is `{result: {draft_id, version, outcome, source_id, receipt_id,
  sha256}, dossier}`, with outcome `appended` or `duplicate`. Original bytes and
  links are never replaced. Duplicate bytes already linked here add no history
  or version. A link to another record is refused as
  `supporting_file_already_linked`; no automatic move is supported.
  A record holds at most 3 supporting files at once. The next file is refused
  as 422 `supporting_file_limit_reached` before any byte is stored; an unlinked
  file does not count.
  The limit refuses only a request that would add a file: at the limit, bytes
  the record already holds still answer `duplicate`, and bytes another record
  holds still answer `supporting_file_already_linked`.

  The command records its exact intent before object capture. The existing byte
  store retains unavailable custody references across failed writes; retries use
  the same byte identity. The capture transaction commits source link, unchanged
  financial-fact history, draft version and saved result together. A lost reply
  replays that result, without duplicate links/history. Every replay checks live
  Business/grant/human authority and source standing. Append never dispatches
  extraction, toggles consent, creates activity or changes payment state.
  Existing original downloads keep their separate live download permission.
  Received-document selection remains unavailable.

- DELETE `/api/v1/business/drafts/{draft_id}/supporting-files/{source_id}` takes
  one supporting file off the record, and POST
  `/api/v1/business/drafts/{draft_id}/supporting-files/{source_id}/restore` puts
  it back. Both are human-only and need a current prepare grant, an open or
  accepted draft, `X-Draft-Version` and `Idempotency-Key`. Neither takes a body.
  The response is `{result: {draft_id, version, outcome, source_id, purge_at},
  dossier}` with outcome `unlinked` or `restored`. `purge_at` is set on
  `unlinked`: the unlink time plus 7 days. Each command increments the draft
  version and adds one history revision with `supporting_change` (`unlinked` or
  `restored`), the file's `supporting_filename`, the actor and the time.
  Financial facts, approval and settlement do not change. A same-key replay
  returns the saved result with no second revision; a changed payload under the
  same key is 409 `business_action_conflict`; a stale version is 409
  `stale_version`.

  A supporting file is never a receipt, on a record or taken off one. The
  receipt lists (`/business/receipts`, both views), `receipts` in search, the
  Bandeja and overview counts and the updates feed leave its upload out, and
  it does not complete the `first_document` setup step. The record's dossier
  lists it. The one exception is an upload that something else also holds
  (another source row or a read): that one is a receipt as before.

  Every receipt route treats a supporting file's `receipt_id` as an id nobody
  uploaded. GET `/api/v1/business/receipts/{receipt_id}` and its `read`,
  `prepare` and `rebind` routes answer 404: `receipt_not_found`, or
  `business_record_not_found` from `rebind`. The document commands
  `delete_document`, `restore_document` and `purge_document` refuse the id
  as `business_record_not_found`; the record's own id still reaches its
  supporting files. Nothing reads a supporting file and nothing turns it into
  a receipt. GET `/api/v1/business/receipts/{receipt_id}/source` is the one
  route that answers: it downloads the file by the `receipt_id` the dossier
  gives, until the erase.

  A supporting file's upload is its own upload. The same bytes uploaded as a
  receipt, before or after, are a second upload with its own `receipt_id`.
  That one is a receipt in every list, and the erase of the supporting file
  leaves it and its bytes in place.

  An unlinked file leaves the dossier `sources`, report rows and search.
  Supporting files never enter Eliminados. Restore works until `purge_at`.
  After that the documents worker erases the upload and its bytes, unless
  another record or source still holds the same upload. The history revision
  keeps who, when and the file name. Refusals: 404 `supporting_file_not_found` (the id is not a supporting
  file of this record), 422 `supporting_file_not_linked` (unlink of a file
  already off the record), 422 `supporting_file_already_linked` (restore of a
  file on this or another record), 422 `supporting_file_restore_expired`
  (restore after the window or after the erase) and 422
  `supporting_file_limit_reached` (restore onto a record that holds 3 files).

  The dossier carries `supporting_files`: each file on the record (`state`
  `linked`) and each unlinked file still inside its window (`state`
  `unlinked`, with `purge_at`), oldest first, as `{source_id, receipt_id,
  filename, media_type, size_bytes, state, purge_at, unlink_available,
  restore_available}`. `supporting_file_limit` is 3, and
  `supporting_limit_reached` says the record holds that many. At the limit
  `supporting_append_available`, a report row's `can_append_supporting` and
  every `restore_available` are false. `restore_available` is also false
  once another record holds the file's bytes. Each of these is true only
  when its command would go through now. A history revision made by an append,
  an unlink or a restore carries `supporting_change` and `supporting_filename`.

  In Detalles, Archivos de respaldo keeps an unlinked row while the server
  offers restore. Its footer counts the calendar days until `purge_at`. The
  broken-link button sends the restore command for that source. Unlinking it
  again gives the row a new deadline. Historial records “Archivo quitado”.

- GET `/api/v1/business/search?q&limit&kind&cursor` returns
  `{expenses: ExpenseHit[], ventas: ExpenseHit[], receipts: ReceiptHit[],
  accounts: BusinessAccount[], email_deliveries: EmailDeliveryHit[],
  email_senders: EmailSenderHit[], next_cursors}`. `ExpenseHit` is a
  `BusinessExpense` and `ReceiptHit` a `ReceiptSummary`, each with `dgii_606`:
  the value the Registros row of its approved record carries (above), read
  for the page's records only. A receipt names that record by `expense_id`;
  a receipt not yet approved has `expense_id` and `dgii_606` null, and the web
  shows no Tipo de gasto for it. `q` is
  1 to 512 characters and `limit` is 1 to 20 (default 5), applied to each
  list. There is no index of its own: every request reads the records from
  their owners. Expenses and ventas match the reviewed record title, kind, category
  and source ID. Standalone activities use their activity note for the name. Accounts
  match nickname, type and currency. Both use the financial search text matcher.
  A Business space has no plans, so no plan hits. Ventas are
  saved income (an approved Venta); `merchant` is the client, as on a Venta's
  receipt. Receipts match by the same rule on the reviewed merchant, the
  filename and the reviewed amount as written.
  An expense, a venta or a receipt also matches by value. Its amount matches
  when the canonical amount reader reads `q` as exactly one amount (`3450`,
  `3,450`, `3,450.00`, `1,234,567`, `$ 3450`, `RD$ 3,450`, `RD$3,450.00`)
  equal to it, in its currency when `q` names one. In a search query a comma
  before exactly three digits groups thousands; a signed amount, a number
  grouped any other way (`1234,567`, `3.450`) or one inside words (`taller
  3450`) is no amount. The RNC, NCF and e-CF its bridge draft knows
  match when their digits equal all of `q`'s digits (`B0100000001`,
  `b01-0000-0001`, `199-99002-1`); part of a number never matches. A receipt
  takes the numbers of the draft it is linked to, and the latest draft of a
  saved record speaks for it.
  Email deliveries match on sender and subject, among the newest 200 the
  caller may read; sender rules match on their address, for a member holding
  `manage` only. Both lists are empty while email receiving is off. `EmailDeliveryHit` is `{id, sender, subject, received_at,
  state, inbox_group}`; GET `/business/email/deliveries/{id}` opens it.
  `EmailSenderHit` is `{id, kind, value, status}`, as
  `/business/email/senders` lists it.
  Expenses and ventas are newest first, receipts as the Bandeja lists them,
  deliveries newest first and senders in the order they were added. A receipt
  whose expense or venta is a hit on any page is left out, because the
  record's `receipt_id` opens it and its source. An email original
  (`email_original`) is left out before the page is cut: it is the email
  itself, and its delivery is the hit under `email_deliveries`.
  `next_cursors` names every list; each value is the cursor to that list's
  next page, or null. Load more sends the same `q` and `limit` with `kind`
  (`expenses`, `ventas`, `receipts`, `accounts`, `email_deliveries` or
  `email_senders`) and that list's `cursor`; the answer fills only that list.
  `kind` without a cursor returns the first page of that list alone. A cursor
  is bound to its Business, its member, `q` and its list: any other use, or
  one with no `kind`, answers 422 `business_search_invalid_cursor`. When the
  list's records changed since the cursor was issued it answers 409
  `business_search_stale_cursor`; search again from the first page.
  Each list ranks the records this member opened before first (most opened,
  then most recently opened); the rest keep the order above. Opens are per
  member and per Business: the owner and a grantee in the same Business rank
  by their own. An open recorded after a first page reorders that list, so
  its cursor answers 409.
- Search memory belongs to the signed-in member in the Business their live
  grant names; any live grant may keep its own, a read-only one included.
  No member ever reads or changes another member's.
  - GET `/api/v1/business/search/recents` returns `{items: [{id, q,
    searched_at}]}`, the member's 10 newest distinct searches, newest first.
  - POST `/api/v1/business/search/recents` with `{q}` (1 to 512 characters
    after trimming; one that folds to nothing, as a lone accent mark, is
    422) saves one and answers 201 `{id, q, searched_at}`. The
    same query again, folded as search folds it (`Ferretería`,
    ` ferreteria `), keeps its id, takes the new text and moves to the top.
    The eleventh drops the oldest.
  - DELETE `/api/v1/business/search/recents/{id}` removes one (204); an id
    that is not this member's in this Business is 404
    `business_search_recent_not_found`. DELETE
    `/api/v1/business/search/recents` removes all of the member's recents in
    this Business (204).
  - POST `/api/v1/business/search/opens` with `{kind, id}` records that the
    member opened that record from a result (204). `kind` is one of the
    search lists and `id` the record's id as the list gives it. The member's
    200 most recently opened records are kept.

Another person's receipt id answers 404 `receipt_not_found` on every receipt
route. 

### Business closure lifecycle domain contract, draft October 18, 2026

The scoped closure work adds a domain service and an unmounted HTTP router.
The router also refuses every request through `require_lifecycle_ready` until
retention and purge are complete. A standalone confirmation dialog is unmounted.
No email send, account-deletion enablement or scheduled purge is added by this slice.
The full lane now has founder-approved copy, transfer and retention rules.
Its remaining implementation is recorded in the lifecycle checkpoint handoff.

The registered owner may close an owned Business by submitting its exact current
name and a scoped idempotency key. A transaction locks the owner and Business,
then sets the existing `spaces.closed_at` once. Live Business authorization and
listings already exclude closed spaces, so members immediately lose access.
The service keeps existing grants and invitations unchanged.

The owner may list their closed Businesses within 30 days, then reopen one
strictly before `closed_at + 30 days`. Reopening clears `closed_at`; only grants
that are still live regain access. Revoked and expired grants stay unavailable.
No new invitation is required or generated. An owner with other open Businesses
can reopen this one. If another open Business has claimed its RNC or cédula,
the reopen returns
`409 business_rnc_registered`. The refusal identifies neither the holder nor
its owner and includes no grant. The original Business stays closed. If the
number becomes available within the reopening period, the owner can retry
with the same command key.

Close and reopen commands retain their original result per Business/key. An
identical delayed replay returns that result without reversing a later command.
Reusing the key for another action or confirmation conflicts. Unknown and foreign
Businesses return the same missing-record outcome. The deadline uses the database
clock after locks are acquired. This contract does not promise receipt retention
after the owner deletes their account; the existing cascade remains unchanged
pending the required current-owner and data-custodian implementation.

#### Unavailable lifecycle HTTP contract, WIP October 18, 2026

`src/argus/api/routers/business_lifecycle.py` defines the following future routes.
The application does not include this router, and its unconditional readiness
dependency returns `404 business_unavailable` even if it is mounted accidentally.
Only isolated tests override the dependency. Enabling requires the complete
custody, account-deletion retention and full-purge work plus root acceptance.

- `POST /business/spaces/{space_id}/close` requires `Idempotency-Key` and
  `{confirmation: string}`. The body rejects extra fields and preserves exact
  whitespace and case for the domain's current-name comparison. A Business that
  keeps a default name also accepts either default name, since its name is null
  on the wire. A transfer request confirms the name by the same rule.
- `POST /business/spaces/{space_id}/reopen` requires `Idempotency-Key`.
- Each result contains `space_id`, `name`, `closed_at` and `reopen_until`. The
  server owns the dates. Responses and domain refusals use `Cache-Control: no-store`.
- Foreign, member and missing-actor commands return the same
  `404 business_record_not_found`. Name mismatch and an invalid command key
  return 422. Expired reopening and conflicting command
  replay return 409. Normal authentication and Business availability remain
  required when the gate is eventually opened.

The standalone browser transport keeps the caller's original command key for
retries and validates server results. The close dialog takes translated copy,
controlled command state, an error message and the existing export control from
its caller. Its bundled Spanish copy is the exact approved checkpoint copy.
Mounting, English approval, the command journal, export-control binding, member
notification and a reopen UI remain unfinished. No receipt or export behavior
is changed by this checkpoint.

#### Business current ownership and transfer, draft October 18, 2026

This legacy domain slice separates the default/transfer anchor from record custody.
`spaces.current_owner_id` owns that anchor; canonical active Owner membership
now owns ordinary Business authority. Existing financial `user_id` and
`spaces.created_by` keep custody. A transfer requests an existing live Administrador
member and exact current name. It changes no authority until that same member
accepts. Acceptance serializes with close, rechecks the initiator's
`assign_owner` permission and the recipient's live membership, promotes the
recipient and assigns the outgoing Owner the Editor role. The initiating Owner may cancel a pending request. Transfer mail is described below.
A member with `approve` must enable receipt reading again after transfer.
Historical consent never becomes the recipient's consent.
Full account-deletion custody retention, purge, mounted routes and UI remain
unavailable until their separate acceptance evidence is complete.

#### Business custody copy preparation, draft October 18, 2026

The private custody copy preparer reserves a dedicated banned placeholder and
records all destination paths before copying receipt originals and rebuilt
objects. It verifies the source and destination content hash and size. A retry
checks existing bytes and never overwrites them. An unavailable or mismatched
source blocks preparation and leaves original paths and records unchanged.
This helper alone grants no authority to rekey records, erase old prefixes,
delete accounts or purge a Business. Those steps require the still-pending
whole-graph retention writer and its acceptance evidence.

Recipient decline is now a terminal `declined` command. It requires the exact
recipient's live member authority and ends pending state without transferring
ownership. Owner withdrawal is terminal `cancelled`. Acceptance, decline and
withdrawal serialize and cannot undo another terminal result. UI Cancelar closes
the screen only. Retirar solicitud performs withdrawal.

Automatic AI-consent invalidation stores the accepted transfer ID as its cause.
It preserves the original consenting person and leaves `revoked_by` NULL. This
transition is distinct from a person pressing a consent-revocation control.
An open current Business owner is refused by account-deletion admission before
any deletion run or external lock is created. The working exit UI and full closed
Business retention remain unmounted and incomplete.

#### Unavailable ownership-transfer HTTP contract, WIP October 18, 2026

The new unmounted transfer router shares the lifecycle readiness denial.
It defines `POST /business/spaces/{space_id}/ownership-transfers` with an
`Idempotency-Key`, `target_grant_id` and exact-name `confirmation`.
`POST /business/ownership-transfers/{transfer_id}/accept`, `/decline` and
`/withdraw` derive the acting person from authentication. The first two are
recipient actions. Withdrawal is an owner action. Their transfer ID supplies
terminal replay identity. All response fields are server facts, with private
no-store responses and the same known domain refusals. Defining this transport
adds no application route until the full retention gate is complete.

The October 18 transfer email successor adds authenticated
`GET /business/ownership-transfers`. It returns only transfers where the actor
is an original participant and still has a live grant to the open Business.
Each item includes `id`, `space_id`, server-computed `status`, `expires_at`,
`business_name`, `owner_name`, `owner_email`, `owner_shown_as`, `target_name`, `target_email`, `target_shown_as` (each person named live for the reader as in the dossier), the actor's live `grant_id` and `owner` or `target`
role. GET does not accept, decline, withdraw, expire or send mail.

A request expires exactly 168 hours after creation. At or after the deadline,
acceptance returns `business_transfer_expired` with HTTP 409. The next valid
request resolves the expired pending row before creating a new request. An
accepted transfer has no undo operation. A reverse transfer uses a new request
and the same normal recipient acceptance.

The configured transfer command path queues notifications in the same database
transaction and calls the existing Resend SMTP transport after commit. Request
and withdrawal go to the target; decline goes to the original owner; acceptance
has separate messages for both people. Expiry sends no mail. Saved content,
per-recipient event IDs and provider idempotency keys protect retries. Automatic
retries stop after 23 hours from the first attempted send, before Resend's
24-hour key retention ends; unresolved delivery then requires reconciliation.
Missing provider or presentation configuration leaves the event unsent.

Email actions navigate to `/biz?transfer=<id>`, which preserves the transfer ID
through sign-in and loads the authorized transfer screen. Only explicit POST
controls change ownership. The screen wiring is conditional on the existing
Business pilot and transfer readiness. The transfer router remains unmounted
and its readiness dependency still denies access in this WIP branch. No email
or hosted activation is established by synthetic provider/browser proof.

#### Business retention during account deletion, backend WIP October 18, 2026

The existing claimed account-deletion run prepares verified custody copies and
moves every retained Business graph before personal source rows or prefixes are
erased. A departing member loses access and personal notification transport;
saved Business actions keep a scoped anonymous actor. The service checks retained
dependencies before Storage and Auth deletion. Auth absence must be verified,
then in-flight Business identity maps are cleared before global settlement.
The original close time remains the day-30 deadline. Ownerless Businesses cannot
reopen. The existing deletion sweep also purges expired closed Business graphs,
original objects and orphan custody copies with durable retry plans. Shared
object bytes referenced by another surviving scope remain in that scope.
This backend build keeps global account deletion off and lifecycle readiness
unavailable. No hosted execution is authorized by this contract.

#### Business lifecycle UI completion, held October 18, 2026

This continuation supersedes the earlier unmounted-router status only. The
lifecycle and transfer routers are mounted, and their shared
`require_lifecycle_ready` dependency still unconditionally refuses every route.
Global account deletion remains disabled. No hosted activation follows from this
UI wiring.

`GET /business/owned-spaces` returns `{spaces: [{space_id, name, grant_id,
members: [{grant_id, name}]}]}`. The authenticated current owner and their live
read grant supply authority. Each eligible member is checked through the same
transfer target authority used by the request command. No owner query parameter
or remembered selected Business changes the actor. Closed listing retains the
existing current-owner, live-user and 30-day contract.

The actual account-deletion dialog reads the existing authorized Business space
list. Every owner Business gets its exact locked warning and distinct transfer
and close links. Discovery failure blocks deletion. `/biz?lifecycle=close|transfer
&business=<id>` opens the named command screen after authorization. These routes
preserve their Business through sign-in. The existing explicit-date export
component and API are reused unchanged, with the target's validated grant.
Lifecycle routes render before workspace creation. After closing, the closed
list is shown. Normal entry also checks for closed-only ownership before starting
the workspace, so it cannot silently create a replacement Business. A readiness
404 preserves the existing live workspace behavior.

Close atomically queues one approved member notification for each live,
confirmed, registered member and close instant. The canonical generated shared
layout owns HTML and plain text. A command replay reuses the queue. Delivery
uses the existing Cuadrao Resend sender, a frozen payload and a stable provider
key. Automatic retry stops after 23 hours of provider uncertainty. Reopening
suppresses unsent notices for that close instant. Person departure removes their
personal notification transport. Business custody detachment removes the scoped
close transport, and Business purge cascades the queue. No real email was sent
for this delivery.

#### Business lifecycle backend checkpoint, October 21, 2026

This checkpoint supersedes the readiness status above. `require_lifecycle_ready`
is removed. The nine lifecycle and transfer operations use the Business surface dependency.
Global account deletion keeps its own switch and is unchanged.

`GET /business/owned-spaces` is the close preview. Each Business now also carries
`member_count` (the live members who lose access on close), `reopen_until` (the
deadline a close now would set, from the database clock) and `export_windows`.
`has_other_owner` is true when another live Owner holds the Business; it then
needs no transfer and the owner card offers none. The transfer request reads the
same check: `POST /business/spaces/{space_id}/ownership-transfers` for such a
Business answers `409 business_transfer_other_owner`, whoever the target is, and
creates no transfer. A replay of a request made earlier still returns that
request. Accepting reads the check too: if another Owner joined while a request
waited, `POST /business/ownership-transfers/{transfer_id}/accept` answers the
same `409 business_transfer_other_owner` and changes nothing. That request can
still be declined or withdrawn.
`members` lists every live member as `{grant_id, name, email, shown_as, eligible, reason}`;
`name` is the profile name or `null`, and `email` stands in only without one
(only the owner reads this list, so `shown_as` is `name`, `email`, or `member`
for an account with no email).
`reason` is null for an eligible member, otherwise `account_unavailable`,
`not_admin` or `email_unconfirmed`. Owning another open Business is no reason:
a person can own several. Only an Administrador
is eligible: an Editor or a Lector answers `not_admin`, and an Owner is not listed.
Preview, request and acceptance use the same eligibility query. A confirmed, active
Administrador admitted only by Business invitation can accept and become Dueño.
A request naming an ineligible member answers `409 business_transfer_target_invalid`
and creates no transfer.

`export_windows` is a list of `{start, end}` dates. Downloaded in order through
the unchanged `GET /business/exports` (at most 366 days each), the windows cover
every day the export can select, from the earliest recorded or drafted day
through today. A Business with no record has none. This handover is the
export's one caller in the app. Each record keeps its own currency and exact
amount, and a closed
Business still cannot be exported.

Each window also carries `record_count` (issue 2144), so the close dialog
says how many records a download holds without inventing a number. It is the
records dated in the window, the length of that download's `manifest.json`
`records`, and it comes from the export's own selection (`select_window`), so
the preview and the ZIP cannot disagree. The windows carry no count of
original files.

`GET /business/spaces` adds `closed_spaces: [{space_id, name, grant_id, role,
closed_at, reopen_until}]`. It lists each closed Business where the caller's
grant is otherwise live. A revoked or expired grant lists nothing there, so a
closed Business reads differently from removed access. A Business action on a
closed Business answers `403 business_closed` instead of the missing-record
refusal, and so does any Business route called with `X-Business-Grant` naming a
grant whose only problem is the close. A revoked or expired grant still answers
`403 business_grant_not_live`.

Close also queues the owner's own confirmation, and reopening queues one notice
per live member for the close instant it undid. The existing deletion sweep
queues the current owner's reminder once a close reaches day 23, inside the
30-day window. Each such event carries `reopenPath`
(`/biz?lifecycle=manage&business=<space_id>`). These three kinds have no approved
copy yet, so they wait unsent, with no payload, and nothing invents their text.
Approved member notices send as before. Transactional notices end with
`Cuadrao LLC`, as the canonical layout prints mail without an unsubscribe link,
so they no longer need `MARKETING_POSTAL_ADDRESS`.

The day-30 purge erases the Business logo object before it deletes the space
row, while that row still names it. A failed erase leaves the run `started` and
the graph whole for the next sweep. A logo row without configured picture
storage holds the purge. Other Businesses' logos are untouched.
