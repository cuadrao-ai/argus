# API_CONTRACT.md

## Argus API Contract Source of Truth (Alpha MVP)

**Status:** Active | **Alpha Contract v1 Locked**
**Audience:** Backend engineers, frontend engineers, AI agents
**Purpose:** Define the existing client/server interfaces and intended contracts. New ecosystem interfaces must be specified explicitly before implementation; the [MVEE](specs/argus-minimum-viable-ecosystem-experience.md) does not imply routes, payloads, or permission models. Preserve these contracts unless intentionally revised in the assigned scope.

> [!IMPORTANT]
> **Locked Status**: No breaking changes (structural JSON shape changes) are allowed without explicit approval or critical implementation blockers. Additive changes and clarifications are permitted.

## Retired conversation endpoints (#2701)

Business opens the workspace directly, including links to `/biz?conversation=<id>`.
The following paths return 404. Existing stored conversations and messages are retained.

| Method | Path |
| --- | --- |
| GET, POST, DELETE | `/api/v1/conversations` |
| PATCH, DELETE | `/api/v1/conversations/{conversation_id}` |
| GET, PATCH | `/api/v1/conversations/{conversation_id}/activity` |
| GET | `/api/v1/conversations/{conversation_id}/messages` |
| GET | `/api/v1/history` |

The production migration gate checks the exact candidate. First promote and deploy
the route-free API in a candidate that excludes the function drop. Verify that
all instances of the old API have drained. Then promote a later candidate with
the reviewed drop and apply it in ledger order using the production migration
gate. Rolling back to the old API after the drop requires restoring
`public.read_conversation_activity_sources(uuid, uuid[])` and its original
grants before deploying the old API. See [the production migration gate](PRIVATE_LAUNCH_RUNBOOK.md#before-tester-sessions).

## Retired operations (#1996)

Every operation below was removed from `docs/api/openapi.yaml` when the legacy
conversation routers were unmounted. None is served, including when its former
feature flag is enabled. Their payload descriptions are removed from this
contract.
Retired conversation and evidence-artifact paths return the same 404 as an unknown path. They do not check storage or load a conversation.

The web chat stream and starter-prompt operations were also retired in #2001.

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

## Ask Only What Improves the Next Useful Response

Do not block users with friction. Language is chosen at signup and improves comprehension. Everything else should be delayed until contextually useful.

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
  A request may send its own: 1 to 64 letters, digits, `_` or `-`. Any other value
  is replaced by a new id.
- `Server-Timing`: On every response except `GET /health` and POST requests to `/auth/signup`,
  `/auth/signup/confirm`, `/auth/login`, `/auth/logout` and `/auth/access-requests`. Durations in milliseconds, nothing else:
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
mismatched refresh credentials fail closed. Renewal and logout share the
same bounded, process-local memory of refused refresh credentials for ten
minutes. Only the provider's definitive refresh refusals are remembered;
temporary failure and rate limiting do not change later attempts.
Bearer requests keep their existing behavior and never use browser refresh
cookies. The API retains no per-user Supabase session between requests.

# 3. General Conventions

## Pagination

All list endpoints must use cursor-based pagination.

**Cursor format:**
`opaque base64(timestamp + id)`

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
A try the browser check refuses does not use up a sign-in try for that email.

Supported rate-limit headers where applicable:
- `X-RateLimit-Limit`
- `X-RateLimit-Remaining`
- `X-RateLimit-Reset`
- `Retry-After`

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
that OpenAPI cannot express, such as idempotent transition ownership.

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

A `422` `validation_error` lists each refused field in `context.errors[]`, with
`loc`, `type`, `msg` and, when a rule has details, `ctx`. It leaves out `input`,
the submitted value.

An email address holds at most 254 characters on every request. A longer one
returns `422` `validation_error`.

A request body holds at most 1 MiB, unless its endpoint names its own size. A
larger one returns `413` `http_error`. An endpoint with its own size returns the
code its section names. An endpoint that takes no body refuses a larger declared
length before it acts, and ignores a body sent without one. Send a JSON body with
`Content-Type: application/json`; without a content type it returns `422`
`validation_error`.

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

The API stores and returns language/locale preferences. Static UI translation is handled by the frontend i18n layer.

For the enabled private-alpha surface, every literal static translation key used
by frontend source must exist in both `en` and `es-419`. Catalog equality alone
is not sufficient: CI also checks source-extracted literal keys plus an explicit
typed inventory for dynamic keys. Runtime fallback can protect rendering but
cannot satisfy CI or release acceptance. Translated labels are presentation
only; application state and comparisons use language-neutral fields or enums.

**Reserved for later monetization:**
- **402 Payment Required**: Quota exhausted or paid entitlement required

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
  (decision 8).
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
shortens a longer name to 60 characters. A blank name returns 422. It returns the existing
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
- `POST /auth/signup/confirm` accepts email, code and password, checks the same
  admission gate and browser origin, and has its own eight-attempt limit per
  email and address in ten minutes. An empty password or more than 72 UTF-8
  bytes returns 422 without consuming the code. A successful signup code
  confirmation saves the submitted password and returns a fresh session with
  the login cookies. Refused codes and admission return 400 `otp_expired`;
  rate limits return 429 `too_many_requests`; temporarily unavailable
  confirmation returns 503 `otp_transient`. The signup, resend and link flows
  otherwise stay unchanged.
- `POST /auth/login` must also apply it before creating a browser session, so denied emails cannot enter the app.
- Authenticated API requests must also reject users the gate denies, so an existing session cannot keep using access the gate would no longer grant.
- `POST /api/v1/auth/access-requests` is public and sessionless. It accepts
  `{"email":"person@example.com","language":"en"}` where `language` is exactly
  `en` or `es-419`. Every syntactically valid new, duplicate, approved,
  disabled, or concurrent request returns HTTP `202` with
  `{"accepted":true}`; it must not reveal allowlist state.
  Optional `invitation_code` is an opaque code; only a new request can credit
  it, whichever address the person asks with. Unknown codes are silently
  ignored. The answer is identical, and approval remains independent of an invitation.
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
- With `CUADRAO_PERSONAL_INVITATIONS_ENABLED=true`, a waiting request
  gets a private opaque id. The public 202 body is unchanged.
  After the response, a support notice may be reserved until one is accepted,
  up to `ACCESS_REQUEST_NOTICES_PER_DAY` attempts per UTC day. A waiting
  address can ask again after a refusal or exhaustion of the daily limit. No
  notice when off.
- `GET /api/v1/auth/access-requests/{request_id}` is read-only, no-store,
  signed-in admin/developer only, and returns `{email,state}`. State is
  `waiting`, `already_approved`, or `mail_failed`. Missing/disabled rows
  and switched-off routes answer 404; a signed-out caller receives 401,
  a non-admin 403. The id is opaque, not authorization.
- `POST /api/v1/auth/access-requests/{request_id}/approve` requires the
  same session and the existing browser-origin check. One conditional
  update promotes only an active `requested` row to `user`; other roles
  and disabled rows are untouched. Mail reservation commits before mail
  leaves. The response adds `approved` when the approval message was
  accepted, or `mail_failed` when it was not confirmed. A repeat never
  sends again after acceptance; a safe retry sends only the mail.
  An unconfirmed attempt reuses its send identity within the bounded
  idempotency window. No address appears in the link, and no invitation
  grants Business access or admits a person automatically.
- `GET /api/v1/me` also returns `personal_invitations_enabled`, the one effective
  flag for the heart and account-menu entry. The flag is false when the personal
  invitations switch is off or public signup is open.
- `GET /api/v1/personal-invitations/available` is public and returns
  `{"enabled":true}` when on; otherwise 404. It reads no invitation code.
- `GET /api/v1/personal-invitations` is signed-in only, no-store, and returns
  `{link,sent,joined,history,next_cursor}`. The stable opaque link is made
  on first open. The history contains accepted mail only, 20 newest first,
  with `id,email,created_at,status` (pending or joined); use the returned opaque
  cursor for the next page. Copying does not count as a send.
- `POST /api/v1/personal-invitations` takes `email,language,idempotency_key`
  (UUID) and returns the first page after accepted mail. The reservation commits
  before transport. A replay of an accepted command returns the same live
  result without delivery. A definite refusal permits a new command; an
  ambiguous result cannot send again. An accepted address is a duplicate
  regardless of account existence. Invalid address: 422 `personal_invite_email_invalid`;
  duplicate: 409 `personal_invite_email_duplicate`; sender limit: 429
  `personal_invite_sender_limit`; other limits or mail refusal/ambiguity use
  `personal_invite_send_failed` (429, 502 or 503). Both new routes answer 404
  when off, before identity or data access.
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

Guest bootstrap, signup and handoff routes were removed in #2170. They return the same 404 as an unknown path.

`GET /api/v1/me` returns the registered profile, `account_kind: "registered"`,
`capabilities`, the `public_account_access_enabled` presentation permission
and the person's dismissed Business guide cards. Its boolean `whatsapp_settings`
says whether Ajustes lists WhatsApp for this person. It is true when WhatsApp
receiving is on and the person has `prepare` in a Business, a linked number or a
held file waiting. `GET /api/v1/whatsapp/link` answers 404 exactly when it is
false. It also returns nullable `apple_identity: {"subject": "..."}`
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
Production sets the invitation switch to true, and explicitly disabled rows stay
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
  "language": "es-419"
}
```

**CAPTCHA:**
- `captcha_token` is required and must contain 1–4,096 characters.
- The browser acquires a fresh token for each signup submission through the
  existing Turnstile boundary. Argus passes it to Supabase Auth and never logs
  or persists it.

**Language persistence:**
- The supplied display name is trimmed and shortened to 60 characters for new
  profiles; blank names are empty. A longer saved name remains unchanged.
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
  "user": null,
  "session": null
}
```

`user` is always null for signup. `session` is an auth-session object when signup immediately establishes a
session. It is `null` when email confirmation is required; the client must show
the existing localized check-your-email state and must not redirect into the app.

**Private-alpha blocked response:** signup intentionally returns the same
generic `400 auth_signup_failed` shape used for provider signup failures, while
still checking the allowlist before calling Supabase Auth signup. A caller must
not be able to tell a denied email from a listed email that failed provider
signup. Denial means an explicitly disabled row while the public gate is open,
and an unlisted email as well when it is closed.

A legacy signup request's username is ignored. The profile's saved username is
unchanged. When signup needs email confirmation, the response is always
`{"user": null, "session": null}`, including an email cooldown. An existing
account's empty identity list never creates a profile. After that response is
sent, the server emails the existing address at most once per clock hour, in
the request language, with a link to sign in. A failed send is logged without
the address.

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

A `password` that is not valid text returns `422 validation_error`. An empty one,
or one over 4,096 characters, gets the uniform login failure below.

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
- `display_name` is bounded at 60 characters after trimming. Longer values return
  422; blank values clear the name. Longer names already saved still load, and
  unrelated patches do not change them.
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
  name, returns 422. `null` or an empty value clears it.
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
#793, a saved mailbox token, PostHog personless event deletion) runs before the
auth delete. A saved bank token has no revoke call any more, so `plaid` stays
pending until an operator settles it. A repeat request resumes the run, and so does the operator-run
sweep (Render `resume-account-deletions`; nothing runs it on a schedule, see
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

Replace the person's profile photo. The body is the picture bytes: JPEG, PNG or
WebP (case-insensitive), at most 10 MiB and 25 million pixels.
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
more than 2 s for a conversion slot also answers 503 `profile_image_storage_unavailable`.
Each person may have one logo, Business picture or profile photo upload in
flight at a time in the process; a concurrent upload answers 429
`too_many_requests` with `Retry-After: 2`.

## `DELETE /me/photo`

Remove the person's profile photo and select their saved color. 204, also when there is no photo.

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

What remains is inert compatibility state only:

- `profiles.onboarding` stays as legacy JSON on existing rows (the applied
  migration's column default still materializes the historical shape on new
  rows). No product behavior reads it, and no API path can write it.
- `GET /me` keeps returning the deprecated `onboarding` object so deployed
  clients retain a stable shape during rollouts.

## Product & Architecture Notes
- **Frictionless**: Collect only the approved 18+ checkbox attestation; never a birthday, numeric age, phone number, or complex risk tolerance profile in Alpha.

---

# 11. Conversations

The conversation API was retired in #2701. See the [retired endpoints](#retired-conversation-endpoints-2701).

---

# 16. History / Recents

The mixed conversation feed and its activity reader were retired in #2701. `GET /api/v1/history` returns 404. Business record search, notification activity and WhatsApp document intake use their own endpoints.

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
event, and the research settlement event. Their call sites left with the
chat, research and share-link code (#2815).

Retired storage:
- Migration `20261213061937_drop_retired_chat_tables.sql` (#2815) drops the
  `cost_ledger_entries` table with its rows. No code read or wrote it. There
  is no cost ledger API.

Deferred surfaces:
- Durable eval run/case result persistence.
- Product dashboards or feature decisions based on analytics.

---

# 17.3 Archived Personal finance routes

The Personal accounts, activities, home, plan, search and import review routes
are no longer mounted. Business keeps its own accounts, reporting, search and
receipt review routes. The shared ledger, historical rows, saved-source removal
and account erasure remain.

---

# 18. Feedback

## `POST /feedback`

**Request:**
```json
{
  "type": "general",
  "message": "La bandeja tarda en abrir.",
  "context": {
    "surface": "sidebar",
    "tags": []
  }
}
```

**Types:**
- `bug`, `feature`, `general`: the feedback dialog.
- `search`: the feedback dialog opened from the search window.
- `account_deletion_request`: the account-deletion fallback below.

`message` is required, 1 to 5,000 characters.

**Accepted context.** The API is the one owner of what `context` may carry. Each
type accepts only the keys below. An unknown key, a value of the wrong shape, or
a context over 8,192 bytes returns `422` `validation_error`, and
`context.errors[].loc` names the refused key. The API never drops a key quietly.
`source`, `surface`, `scope`, `kind` and each tag are ids: lowercase letters,
digits and `_`, at most 32 characters.

- `bug`, `feature`, `general`: `source`, `surface`, `rating` (`positive`,
  `neutral` or `negative`) and `tags` (at most 12). All are optional.
- `account_deletion_request`: `source` and `profile_language`. Both are
  optional. The API stores the profile's language, not the sent one.
- `search`: the context is required.

```json
{
  "type": "search",
  "message": "No sale la factura de enero.",
  "context": {
    "business_id": "5b0c9a1e-3f2d-4e6a-8c7b-1d2e3f4a5b6c",
    "query": "factura enero",
    "scope": "transactions",
    "topic": "missing",
    "records": [
      { "kind": "expenses", "id": "4f1c2b8e-7d0a-4c3e-9b1f-2a6d5e8c7b90" }
    ]
  }
}
```

- `business_id` is required. The caller must hold a live grant on that
  Business. Any other id returns `403` `business_grant_not_live`, and nothing is
  saved or counted.
- `query` is the search text, at most 512 characters, the same cap as
  `GET /business/search`. It defaults to `""`.
- `scope` names the list the search was scoped to. It is absent for a search of
  the whole Business.
- `topic` is required: `helpful`, `missing`, `confusing`, `wrong_order`,
  `slow`, `missing_feature`, `not_working` or `other`.
- `records` lists the rows the window showed, at most 30, each as a `kind` and
  a UUID `id`. A record carries no title, amount, RNC or name.

The topic ids and the record cap live in
`shared/cuadrao_shared/search_feedback.json`.

**Limits.** With the Supabase store, each person (user id) may send 5 feedback
submissions per hour and 20 per day, across `bug`, `feature`, `general` and
`search`. The `account_deletion_request` fallback has its own counter: 20 per
hour and 50 per day, so feedback never blocks it. One minute carries at most the
hour's number, checked before any stored counter is read. Exceeding a limit
returns `429` with `code: "too_many_requests"` and `Retry-After: 60`.

Every accepted submission is emailed to
the support address (`shared/cuadrao_shared/support_contact.json`) after
the response is sent, through the Resend SMTP
credential
(`CUADRAO_APPROVAL_EMAIL_SMTP_PASSWORD`). The email carries the type, account kind,
profile language, message, and the saved context. A search email lists each
record as its kind and id. The email adds no contact details the submission did
not already carry. A missing credential or a failed delivery is logged and never
changes the response or the saved feedback.

`account_deletion_request` is the support-ticket fallback while the in-app
command (`POST /account/delete`) is off: the web sends it when that route
answers `404`. The API adds `source` (default `profile_modal`), the account
email, profile language, user id and request time to its context.
`POST /account/deletion/request` writes the same type for a Business owner the
command refuses, once per account (see that route).

---

# 20. Non-Negotiable Rules

## Frontend
Never assume undocumented fields.

## Backend
Never silently change shapes.

## Product
If contract changes, docs update first or immediately after.

---

# 21. Deferred From Alpha

Not in current contract:
- billing
- native mobile APIs
- websockets
- team accounts
- advanced quota systems

---

> [!NOTE]
> Keep `summary` out entirely and use `metrics` everywhere. “Summary” can later become an AI-written explanation, while `metrics` stays machine-readable.

## Document ingestion

### Document capture, preparation and review

**PR #776 founder clarification, October 2: CAPTURE → SAVE → PREPARE → REVIEW → APPROVE.**
A successful upload saves the supported source and an owner-scoped durable draft
before extraction. It creates no expense, balance change, amount owed or sharing
grant. The Business receipt dossier reopens the saved draft.

No Personal document capture, preparation, list, detail or download API
remains. A read is dispatched only for a Business or for a held WhatsApp file. Each is charged before the provider call: the
Business read budget, or the held daily cap. A dispatch for any other Personal
draft is refused with `document_reading_not_allowed` and the draft stays saved.

An upload (`POST /api/v1/business/receipts`) accepts bounded PDF, JPEG, PNG, TXT,
CSV, XLSX, XML or EML bytes and an optional `X-Document-Filename`, percent-encoded
UTF-8 (`encodeURIComponent`); raw UTF-8 is also accepted and undecodable bytes
become replacement characters. Capture does not require a model, provider key,
OCR tools, successful extraction or candidate sink. Existing
registered-owner/accounts/ingestion/document feature gates remain. The model
stays `ARGUS_VISION_MODEL`; no fallback or retry is implied by capture or recovery.
When the Business already holds the same bytes in an assigned WhatsApp file
that still waits for its landing, the upload lands that file first and
answers with it as a duplicate. If the landing cannot finish, the upload
answers 409 `document_busy` and changes nothing.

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
a queued draft waits, unchanged, until extraction is back. No preparation job
starts and no model can be called. Without financial accounts the upload
routes answer 404 `financial_connections_unavailable`.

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

Held WhatsApp files wait privately in the sender's Personal scope. A held read
creates no import event or record. Its daily refusal code is
`whatsapp_held_read_budget_day`: the draft
stays saved and unread, and the existing resume pass can queue it on the next
Santo Domingo day while intake is ready. `CUADRAO_WHATSAPP_HELD_READS_PER_DAY`
defaults to 100. W8 adds no held-file endpoint or webhook caller.

The reader saves the printed buyer's RNC and name. Business uses them to type
the draft and name a sale's client, or the seller on a B11 or E41. The printed issue date is retained as
evidence. The dossier offers printed Forma de pago, Tipo de gasto
and the reader's purchase kind through `declaration_suggestions`, as described
in the Business receipt contract.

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
only reader. It gives a free slot to the person with the fewest active reads,
then the person waiting longest for a turn; within that person it takes the
oldest eligible receipt. Two workers never take one attempt. At most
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

The retired Personal import review queue is no longer mounted. Reconciliation
still retains source evidence for shared ingestion and cleanup. Submissions
after disconnect are ignored so an in-flight read cannot recreate drafts. Removing
one source from an event that another source still backs advances its version
and rechecks duplicates.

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
Santo Domingo day. The linked reply names the account by its profile name, else
its sign-in email. Other unlinked text is silent.

- GET `/api/v1/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=…&hub.challenge=…`
  answers 200 `text/plain` with the challenge when the verify token matches,
  else 403 `whatsapp_webhook_verification_failed`.
- POST `/api/v1/webhooks/whatsapp` takes no session. `X-Hub-Signature-256`
  must be `sha256=` HMAC-SHA256 of the raw body under the app secret, checked
  in constant time before parsing: else 401 `whatsapp_webhook_rejected`. A body
  over 512 KiB is 413 `whatsapp_webhook_too_large`; a signed body that is not
  a WhatsApp `messages` change is 400 `whatsapp_webhook_invalid`. With
  intake off or without a valid intake sealing key, the route answers 404
  `whatsapp_unavailable` before a claim. The request checks sender links in message order, saves sealed download
  work and reply-group membership for accepted files, and wakes the documents
  worker in the same commit. It answers 200 `{received: true}` after the commit.
  Saved and settled replays return 200 without repeating work, including
  while the worker holds a claim. If the delivery cannot commit, the request
  answers 503 `whatsapp_webhook_retry`; redelivery can retake an unsaved lapsed
  claim. Unlinked media and ordinary text still settle silently. Code-shaped
  text may receive one link-flow reply per Santo Domingo day in the request.
  The worker rechecks the link, downloads and saves accepted files, and queues
  eligible reads. It marks the newest file settled per linked sender in each
  download pass as read. Rejected media can be marked without a download.
  File reactions and grouped replies use the held-file state and duplicate
  mark. Temporary download failures are retried by the worker, not by
  webhook redelivery.
  The webhook query string is redacted from access logs.
- GET `/api/v1/whatsapp/held-files` returns only the signed-in sender's held files,
  newest first. Each row includes `id`, `reason`, `held_at`, `expires_at`,
  `media_type` and a relative `preview_url`. A pending read is not listed.
  The expiration is 30 days after the file became held. `receiving_businesses` contains the current eligible destinations with
  their `space_id` and `name`. A sender can recover files after unlinking.
- GET `/api/v1/whatsapp/held-files/{held_id}/preview` serves a PDF or a
  metadata-free JPEG to the sender while the file is held. An unknown, pending, assigned,
  expired or other sender's file returns 404 `held_file_unavailable`. Listing
  and preview use `Cache-Control: private, no-store`. Preview starts no read
  and spends no read budget. An image is rebuilt on its first preview by the
  rules of `GET /business/receipts/{id}/source`; one that cannot be rebuilt
  answers 422 with the read's own code, such as `invalid_document`, and stays
  held with the reason `read_failed`.
- POST `/api/v1/whatsapp/held-files/{held_id}/assign` takes `{business_id}`.
  Adoption rechecks the sender's grant and returns 204 once the file is
  assigned: it has left the held list and the selected Business shows it as
  being read (`read_pending`). The 204 does not wait for the Business record.
  The document worker lands the file after the answer. A completed read
  travels with the file. A held read
  that ended on a code no other read follows (a cut-off answer, or a file that
  cannot be read) travels too: the file lands `needs_attention` with that code
  and is not read again. Its original
  charge moves to the Business in the landing's transaction when capacity permits.
  At the Business limit the sender retains the charge. A lost grant returns
  403 `business_permission_denied` and a read in progress returns 409
  `document_busy`. The same 409 answers an assignment whose Business holds
  the same bytes in a file that still waits for its landing; the retry
  succeeds once that file has landed. Retrying a completed assignment to the same eligible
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

Receipt fact patches, settlement updates, invoice writes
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
Eliminados lists and counts a deleted receipt or note only before its `purge_at`.
At that instant the dossier, receipt detail, source and preview return 404
`business_document_purged` while the stored document awaits the daily erasure pass.
Before then, restore is offered only when `restore_available` is true.

An exact-byte repeat upload before the purge time returns the existing deleted document
with its deletion metadata and restore availability. A repeat after that deadline and
before physical erasure returns 404 `business_document_purged`. It neither creates another item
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

### Business receipt documents

`POST /business/drafts/{draft_id}/create-documents` takes
`{version, document_indexes}` and `Idempotency-Key`. The indexes are one-based
and unique. The parent must be an open draft with multiple receipts, and the caller
must have `prepare` (Dueño, Admin or Editor). The response
`{draft_ids}` names the newly created drafts in selection order.
The same key and input replay the outcome. The existing version check and
unique parent/index link prevent a second creation, including in a race.
A live or restorable child already occupies its index. No tax approval takes
place here. Each draft takes its printed facts from its own receipt entry.
Unambiguous printed amount separators are normalized before projecting its
amounts and item lines; ambiguous values stay blank. The stored read is unchanged.
Only a uniquely matched transaction row supplies direction and kind hints.
The type the person named on the original upload with `X-Document-Type` wins
for each draft, as it does for a single upload. If no type was named, the
usual detection decides. The type stays editable in review. The route is
404 when the server switch is off.

Under the switch, `GET /business/drafts/{draft_id}/dossier` can return
`document_list` for a parent. It names the same original and the available
creation action. Each row carries its index, page, read merchant, date, amount,
currency and an optional created draft target. Its child status comes from
the same rule as its Bandeja row. Only the existing roles with `approve`
can delete the parent before any creation. Lector can read the same list and
documents and cannot create or delete them. Before its first creation,
the parent uses the existing document deletion and recovery rules. It
does not offer record edits or approval. With the switch on, a pre-feature
purchase list with no stored receipt count stays in Por resolver as
`check_details`. It cannot join a Listos batch, and its legacy evidence
and remainder still work, with no creation action or automatic reread.
A new one-receipt read whose lines disagree with its total has the same
review reason and purchase list. It never offers creation.

On a child, the dossier's `document_origin` names the parent draft, the
index and receipt count, and the page and optional normalized area. Its
`siblings` lists only the other live documents created from that original,
in receipt order, under the same Business access check. Each entry has
`draft_id`, `name` (the child's current counterparty name or null), `page`
and `area` (normalized bounds or null). No sibling list is sent with receipt
documents off. A shared original's Registros result names the child draft,
without a receipt ID.
The parent is not a receipt list row after the first creation. Search and
Actividad still open its parent list. Siblings at the same arrival appear
in receipt order in Bandeja, the parent list and within each Search group.
Unrelated Search hits keep their places. A direct receipt-detail answer (or
a replayed upload summary) for this converted original keeps its identity
but returns null `status`, `attention`, `error_code` and `bandeja_group`.
The switch off never emits null `status`. Deleting, restoring or purging
a child uses the existing endpoints with its own draft ID. Deleting the
last live child hides the parent until one of its children is restored
within the grace period. A converted parent cannot be restored directly.
The conversion action in Actividad has a typed count and links to the parent.
Only created-document rows in Bandeja, including Todos and Eliminados, carry
`source_receipt_id`. Use it for `GET /business/receipts/{id}/preview` of the
original. The row's `id` is the child draft ID, still the target for delete
and restore. Pass that ID to the existing receipt read-acknowledgement route
with the child's cursor; it advances only that child's read state, not a
sibling's or the original's.

### Business receipt automatic reading and attention

A member with `approve` can enable or disable scope version 3 `business_receipt_reading` for email, WhatsApp and upload together. The server stores the consenting member's identity, Business, consent generation and acceptance time. Existing WhatsApp consent does not satisfy it. Turning reading off revokes that generation and prevents new dispatch and result use. Receipt intake still saves the source unread. Reading never approves financial records.

`GET /business/workspace?language=en|es-419` returns the setting and disclosure in `receipt_reading`. Its `can_change` field reflects the caller's `approve` permission. The disclosure is the one sentence the Recepción card shows under its title, and the web shows it as the server sends it. The web also shows it once, under the reading row of the upload panel, the Bandeja and the dossier, before the first enable, while `consented_at` is null. For a Business with an earlier consent the row enables reading without showing it again: it sends the current `disclosure_token`, and the server stores the current words as the new generation's record. `DISCLOSURES` in `src/argus/domain/business/receipt_consent.py` owns its words. A new scope version is required when the processing changes; scope 3 names invoices, receipts and PDFs. The consent stores the scope version, configured route and exact words shown as its acceptance record. `enabled` requires an active consent generation from a member with live approval authority. A change of model, gateway, scope version or disclosure keeps reading on with the same consent ID and never asks for consent again. An accepted ownership transfer or loss of the consenting person's approval authority ends that generation. A member with `approve` can enable reading again. `POST /business/receipt-reading` takes `{enabled,scope_version,disclosure_token,language}` and `Idempotency-Key` from a member with `approve`. `scope_version` is the version in `receipt_reading` (3); any other version is refused with 422 `business_receipt_consent_changed`. The displayed disclosure and current processor/model route bind acceptance. Every enable, no-op enable and disable command is replay-safe; a delayed command cannot reverse a later choice. Enable queues saved unread receipts with no prior failure or extraction under the newly accepted generation. Failed and provider-unknown outcomes require explicit recovery. The existing document job and preparation binding remain the only reader. Email originals with attached receipt files provide context and are not read or counted twice.

The stored setting is the only consent for a Business read, on every path: web upload, the legacy `/prepare`, email, WhatsApp, and the reader (`python -m workflows.document_worker`). A receipt is queued under the setting's current generation and read only while that generation is still on. Each read asks again before it reads the source and again just before the provider call; a setting turned off in between leaves the receipt `saved`, unread, with no provider call. A reader built without the setting never reads a Business receipt. `X-Extraction-Consent` on `POST /business/receipts` is ignored for every caller, owner or grantee: the receipt is `queued` while the setting is on and `saved` while it is off.

Receipt summary/detail add `activity:{state,unread,completion_cursor}` after canonical Business draft overlay. State is `saved_unread|reading|ready|read_failed|blocked|inactive`; blocked is reserved for a security denial. `GET /business/receipt-activity` returns server `reading_count`, `unread_count`, `presentation:working|unread|none`, `pending_review_count`, `ready_to_review_count`, `bandeja_listo_count`, `bandeja_attention_count`, `bandeja_eliminados_count` and `por_igualar_count`. A saved receipt counts as unread until this person opens it. A completed read has a new cursor and counts as unread until opened. Security-blocked receipts and context originals do not count. Existing completions before the migration baseline start read. A new completion on an older receipt is unread.

The Bandeja's counts each have one meaning and one name. `unread_count` is new activity this person has not opened; the web shows it as the badge's activity dot, never as the Bandeja number. `pending_review_count` is every row the Bandeja lists, opened or not: each receipt that is neither `confirmed` nor `dismissed` and is not an email original, plus each draft awaiting review (`open` or `accepting`) with a saved note and no receipt source (the drafts `GET /business/captures?view=inbox` lists), plus each email the caller may read whose `standing` is not null, while email receiving is available (see email deliveries). `reading_count` also counts each email whose `standing` is `reading`, and `presentation` is `working` while any receipt or email is being read. An email's `standing` is `null` when it is no row of its own: it saved a new file (one no earlier email and no earlier upload brought), so that receipt is the row; it saved its own text as the original and no attachment, so that original is the row; or it settled with every saved file a repeat and nothing refused. Otherwise it is `reading` while the delivery is `received` or `processing` or any part is `pending`, and `no_receipt` once it settled and it is `rejected`, has no parts, or has a refused part. Mail from a blocked sender is `no_receipt`. Once a retry saves a new file, the email stops counting and that receipt counts instead, so nothing counts twice. `ready_to_review_count` is the "por revisar" number, the web's `porRevisar` rule: each receipt that is not `confirmed`, not `dismissed`, not an email original, not still being read (`queued`, `preparing`, `read_pending`, or `activity.state` `reading`) and whose `attention` is not `unreadable`, plus each draft awaiting review (`open` or `accepting`) with a saved note and no receipt source, one per draft. An email never counts here, whatever its `standing`. `por_igualar_count` is the Transacciones "Por igualar" number: every bank movement whose state is `sugerencia` or `falta_comprobante` plus every `sin_movimiento` document, from any period, by the movements read rule (`docs/contracts/business-bank-matching.md`). It is null while bank matching is off. `GET /business/email/deliveries`, `/{id}` and `/inbox` return `standing` on each delivery. `GET /business/receipts` returns the same object as `activity` for either view, and `GET /business/overview` returns the same `ready_to_review_count` from the same server projection. The sidebar badge and the Resumen's "En tu bandeja" render `pending_review_count`. An unknown count renders no number, never 0. The in-memory app keeps no notes and counts none. Each receipt item of `GET /business/receipts` (either view) and of `GET /business/receipts/{id}` carries `bandeja: {por_revisar, con_problema, leyendo}`, its membership in three buckets: `por_revisar` is the `ready_to_review_count` rule for that receipt, `con_problema` is true while the receipt is `needs_attention` and no count sums it, `leyendo` is the `reading_count` rule (its `activity.state` is `reading`). A `confirmed` or `dismissed` receipt and an email original have all three false. So `ready_to_review_count` equals the receipts flagged `por_revisar` plus the notes, and `reading_count` the receipts flagged `leyendo` plus the `reading` emails. The web renders the flags; it does not recompute them. `ReceiptActivityCounts` also carries `confirmed_count` and `dismissed_count`, the receipts that left the Bandeja each way (never the email original), counted over every receipt of the Business whichever `view` is read, so `view=inbox` says what it does not list and the web needs no second fetch of `view=all`.

One server module, `bandeja_group`, puts each Bandeja row in one group and gives it one label. Each receipt item of `GET /business/receipts` (either view) and of `GET /business/receipts/{id}`, each note of `GET /business/captures` and each delivery of `GET /business/email/deliveries`, `/{id}` and `/inbox` carries `bandeja_group: {group, reason, label, draft_id, version}`. `group` is `listo`, `attention`, `reading` or `eliminados`; it is null for a `confirmed` receipt, an unmarked `dismissed` receipt and an email original. Before its purge time, a dismissed receipt with `resolution.deleted` belongs to `eliminados` and does not enter the open groups or counts. A `dismissed` receipt with no deleted mark is a legacy import's: it has no label and `GET /business/receipts` does not list it in either view, while `dismissed_count` still counts it. A receipt row is in `reading` while its own read is pending, while another original receipt on its open draft is being read, or while the Business read limit holds its read (`attention` `read_budget_day` or `read_budget_month`), and its `reason` is `reading`; a failed read is `attention`. A receipt whose one draft is being approved (`accepting`) is `listo` with null `draft_id` and `version`, so it shows as ready and a list approval cannot name it; naming it anyway is refused with `business_draft_not_open`. `reason` is null for `listo` and otherwise one word, and the first gap below names it. `draft_id` and `version` are what an approval of this row names; they are null while the row has no open draft.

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
| This Business is on its side of the document (`document_type.side_problem`): the buyer of a `recibo`, the issuer of a `venta`, and the issuer of a `recibo` on a code the buyer issues (B11, B13, B17, E41, E43, E47) | At most one of five. `made_out_to_other`: a `recibo` that names another buyer. `issued_by_other`: a `venta`, or a `recibo` on one of those codes, that names another issuer. `looks_like_sale`: a `recibo` this Business issued. `looks_like_purchase`: a `venta` that names this Business as the buyer. `purchase_only_number`: a `venta` on one of those codes. The QR or the printed text is enough to place this Business on a side. No reason when that side is missing, when its number fails its check digit or is a misread of the Business's own printed number (`fiscal_identity.misread_of`; never a number from the QR), when the Business has no number, or when the draft kept no printed parties; `purchase_only_number` needs none of them |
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

`BusinessDossier` carries the same standing for its one record. `bandeja_group: {group, reason, label}` holds the three values the rule above gives the row of a receipt linked to this draft alone; the dossier's own `draft_id` and `version` name the record. An `accepted` record has a null `group` and `reason` and the `label` `accepted`. A record being approved is `listo` with `ready`, a deleted record is `eliminados` with a null `label`, and a record whose receipt is being read is `reading`. `listo_gaps` lists each distinct reason once, in the rule's order, when `group` is `attention`, and is empty for every other record. A record in attention that no row of the rule finds, such as one whose read failed, has its `reason` as its one gap. `confirmable` lists the subset the person may accept over, in that same order, as defined by `bandeja_group.RULE`. A gap whose blocker is present is never in it: `duplicate` is confirmable for a comprobante only open records repeat, and never once a record with that comprobante is recorded (accepting, accepted, or deleted and still restorable) or while a possible repeat no person settled stands. For a record in attention, `reason` is always one of its gaps: it is the first gap, except that a possible repeat no person settled shows `duplicate` before an earlier gap, as the list does. `approval_available` is true exactly when the rule admits an accept now: the record is open and `listo` or in `attention`, the caller holds `approve`, no read runs or waits on a joined file, and every gap is confirmable. A write-time check that always refuses the record is a gap the rule holds, so none of them refuses an accept the dossier offers: a comprobante already recorded is `duplicate`, and an account approval cannot record on is `blocked`. A refund that names no original purchase, and what the money write checks as it records, such as an account's balance, can still refuse an offered accept. `bandeja_group.group_of`, `listo_gaps` and `confirmable_gaps` own the standing and gaps, the dossier's `approval_available` applies `bandeja_group.refusing` to them, the approve route reads those same fields, and the web renders them without a rule of its own. Each of the dossier's `blockers` stands behind a Listos gap.

The dossier's `missing` lists the accepted record's Registros reason codes in the order returned by `readiness()`. A draft or a complete record has an empty list. For each code in `missing` or `listo_gaps`, `reasons[code]` gives the registry's `field` (null when there is no single field to fix) and `words` (the locale key). `made_out_to_other` and `issued_by_other` also carry `party: {name, tax_id}`, who the document names in this Business's place. The name and the number are one party's: `name` is null when the read printed none, or printed it beside another number. On a code its buyer issues, a name printed with no number is null too.

`BusinessDossier.rnc_registry_status` is what the DGII register says of the supplier RNC or cédula the record holds. The dossier uses one answer from `DgiiRncRegistry.read` for both the status and the check-digit flag. A listed number clears the flag. SQL verification gives an active number the status `verificado`. For other listed numbers, `RncRecord.mapped` returns `suspendido`, `dado_de_baja`, `cese_temporal`, `anulado`, `rechazado`, or `desconocido` when the publisher text has no matching status. `not_found` is a number the loaded register does not list; it is never `desconocido`. The field is null when the record holds no RNC or no register is loaded, so the web then shows no register status. The three fields are excluded from the model-facing dossier.

A Venta, a receipt marked Personal and one in a foreign currency are `listo` when nothing above fails, and a list approval records a Venta with its own approval (`record_income`). Every other open receipt is `attention`, except one in `reading`, which is in neither tab until its read settles. A group decides nothing by itself: no read, worker, model or schedule approves.

A single accept (`POST /business/drafts/{draft_id}/approve`, every action) follows the same rule, read again in the transaction that claims the draft. A `listo` record is accepted as it is. A record in `attention` is accepted only when a person may accept over every gap in `listo_gaps` and the request names each one in `accept_gaps`. Every other accept a person can resolve is refused with 422 `not_listo`, and `context` carries `gaps` (every gap, in the rule's order; `["reading"]` while a read runs) and `confirmable` (the ones a person may accept over). A blocker that landed after the dossier opened, such as a possible repeat, is refused this way too, with its gap. Aceptar opens the dossier header’s problem list. It offers acceptance only when every gap is confirmable and the dossier supplies an available approval action. Otherwise it explains which problems need attention. Opening the list from the header shows the same rows without an approval action. The approval names those gaps in `accept_gaps`. After a `not_listo` refusal the list shows the gaps and confirmable subset from the response. A new approval uses a new idempotency key. A name whose gap is gone is ignored. The stored approve command keeps `accept_gaps`, so the decision is in the action receipt. A comprobante already recorded is refused with `duplicate_comprobante` and `context.existing_record_id`, the record it repeats (`fiscal_duplicate_document` for a sale), in a single accept and in `approve-listos`. 403 `email_sender_unauthorized` keeps its code, because the route checks it first. A record that is no longer open is refused with `business_draft_not_open` and no gaps. `approve-listos` takes no `accept_gaps`, so a list never takes a record with a gap.

`bandeja_group.RULE` owns which gaps a person may accept over (`bandeja_group.confirmable_gaps`, per record), and `bandeja_group.refusing` owns the decision:

| `reason` | A person may accept over it | Why |
| --- | --- | --- |
| `not_read` | yes | The record has no document: a person wrote its facts, and no edit adds a read |
| `check_details` | yes | The server could not confirm the read or the year, and the person's own look settles it |
| `several_purchases` | yes | The person chose the purchase this record is, and settles the rest after it is recorded |
| `no_purchase_found` | no | The record has no amount |
| `duplicate` | yes, while only open records repeat its comprobante and no possible repeat no person settled stands | Another open record holds the same comprobante, and the first accept records it. Once a record with that comprobante is recorded (accepting, accepted, or deleted and still restorable), the gap is held, and an accept is refused with `duplicate_comprobante` and the record's id. A possible repeat no person settled holds the gap: it is never confirmable until a person settles it in Comparar |
| `made_out_to_other`, `issued_by_other`, `looks_like_sale`, `looks_like_purchase`, `purchase_only_number` | yes | The person knows the document. The record goes to Registros, and the export's own checks decide the rest |
| `credit_note` | yes | A credit note is never Listos by its kind, and a person records it alone |
| `missing_date`, `missing_amount`, `missing_currency` | no | The money record cannot be written without them |
| `sin_comprobante` | yes | A person stated there is no comprobante, and the DGII packet leaves the record out |
| `missing_merchant`, `missing_client`, `missing_rnc`, `missing_ncf`, `missing_itbis` | yes | Data the document may not carry; the record is written without it |
| `invalid_rnc`, `invalid_ncf` | yes | A number to look at again, stored exactly as read; the 606 export still refuses it |
| `ecf_check_failed` | yes | A failed check on the e-CF that no edit of the record clears |
| `review_flag` | yes | A warning, such as `itbis_high` or `amounts_mismatch` |
| `blocked` | no | Something else holds the approval, such as an open question or an account approval cannot record on; the refusal is `not_listo` with this gap |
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
E34), and `business_share` for nothing; a `partial` share is the
`business_allocation_unsupported` blocker, so an accept answers 422 `not_listo`
with its `blocked` gap. Any other expense or income whose
`funding` is `unknown` or `owner_does_not_know` records one row with a null
`account_id` and a null `funding`. It moves no account and states nothing about
who paid. It is `pendiente` until a person marks it through
`PATCH /business/month-close/documents/{activity_id}`, which needs a method and
no account. A record with no account is never a refund candidate, and a refund
that names one answers 422
`recorded_correction_unsupported`. An open funding question still holds the
record: its `business_questions_unresolved` blocker is the `blocked` gap, so an
accept answers 422 `not_listo` with `gaps: ["blocked"]`, as every open
question does.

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
discriminates on), and null while `approval_available` is false. The Listos
rule says when `approval_available` is true.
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
Sales use `income_type` (the latest choice in the Business) and `sale_payment`
(the receipt's printed form, then this buyer's last choice). These suggestion
keys are omitted when not offered and do not appear on purchases. A chosen form owns
one bucket for the whole sale total. Tipo Id follows the buyer identity's digit
length except when a passport is explicitly picked.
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
`accepted` draft the 606 question applies to (a personal receipt with a fiscal
number, and not a purchase on a consumer comprobante,
`marks.question_606_applies`). It is false for the current Dueño. `refund_candidates` is the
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
`history` lists revisions from oldest to newest by saved event time, with
version breaking a same-instant tie.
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

`inherited_declaration_fields` lists the 606 sides that moved automatically
with the subtotal or the other side. Historial shows each change with its
source. The list is empty when no side followed a change or the saved
command cannot establish it. The revision keeps its original `reason`.

`reviewed_fact_fields` names, from the same saved command, the changed facts the
person submitted: patched facts, typed subtotal or legal tip, and the fiscal
facts of a fiscal review. It is null when the revision has no command
evidence. A document type switch displays one type change, plus only the fact
and declaration fields these lists name; the activity kind the type sets is not
a second change. Without a fact list, the switch also displays every other
changed fact. The switch replaces the other form's declaration, so a null
declaration list adds no declaration change. These display fields are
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

**Receipt parts.** Joining two files as one receipt ships behind
`CUADRAO_BUSINESS_RECEIPT_PARTS_ENABLED`, which is off by default. While it is
off, the three writes below answer 404 `business_receipt_parts_unavailable`,
the workspace reports `receipt_parts_available: false`, and no row or dossier
offers a part action. A record that was joined before stays one record.

All three writes require a live member with `prepare` and an
`Idempotency-Key`. An accepted, accepting or deleted draft refuses the write.
A foreign draft is not found. A viewer can read the result but cannot change it.

One server guard decides which records can be joined, and the list, the dossier
and both commands use it. A record can be joined when it is open, it has exactly
one original file of its own, in one of the workspace's
`receipt_limits.part_media_types`, with its content still stored, and that file
has a record whatever its read left, a cut-off reading included. Three records
have no join: a credit note, a record whose reading was kept from its QR, and a
record from an unverified sender. A file with no record cannot be joined. The
Business's reading must be on. A record the guard refuses answers 422
`business_parts_unavailable`.

- `POST /business/drafts/join` takes `{draft_ids: [a,b]}`: two distinct records
  that the guard allows. The record a person edited is kept. If neither or both
  were edited, the earlier arrival is kept. The other record leaves Bandeja.
- `POST /business/drafts/{draft_id}/parts` takes one multipart `file` for a
  record the guard allows. It returns `draft_id`, `version` and `receipt_id`.
  It accepts only `receipt_limits.part_media_types` (PDF, JPEG and PNG). Other
  types answer 415 `document_media_type_unsupported` without saving the file. A
  file the Business already holds answers 422
  `business_parts_file_already_linked`, and nothing changes.
- `POST /business/drafts/{draft_id}/separate` makes two records again. The kept
  record returns exactly as it was before the join: its values, its type, its
  missing fields and its duplicate marks. Changes a person made after the join
  are not copied. The other record returns as it was. A file that was added as
  a part becomes its own document and is read at once, like a new upload.
  Separating does not need the Business's reading to be on.

Both join and add spend one read. The server reads both files together in one
request, in arrival order, and that one reading is the record's reading. Until
it lands, the record keeps the reading it had. When it lands, every value an
earlier reading gave is replaced. A value a person set stays. No value of one
reading is ever combined with a value of another, so a field the reader cannot
settle is a missing field with its ordinary reason. Each file keeps its own
first reading. The read counts once against the Business's read limit, and a
read the limit holds waits like any other read. A read that ends after the
files were separated, or after the record was accepted or deleted, changes no
record.

Both join and add enforce the existing document page limit over the two
files together, before joining, saving or starting a read. A total above the
limit answers 422 `document_page_limit`. A record has two files at most.

Deleting a joined record deletes one record: Eliminados shows one row, a
restore brings back the joined record, and the purge removes both files.

Bandeja reports a `part_count` of one or two per record. `join_available` is
the guard's answer for that row. Notes and email delivery rows offer no join
action. `part_origins` lists the channel and viewer-visible
sender of each file of a joined receipt, in arrival order. Each part has
`display_fields`: the channel and sender it contributes to joined rows. A
repeated value contributes only at its first part. Dossier parts use the
same rule for filename and size as well; the original values stay per part.

The dossier exposes `add_part_available` from the same guard and
`separate_available` from the separate command's own role, open-state and
file-count guards. When separation is available, `hand_edits` says whether it
would discard edits by a person. The dossier's `parts` carry the receipt ID,
filename, media type, size in bytes, channel, viewer-visible sender, arrival
and `read_state`, in arrival order. `read_state` says how the one read of both
files stands, on the file that carries it: `reading`, `read` (the reading is
the record's), `cant_read`, `held_day` and `held_month` (the read limit), and
`not_read` (saved without a read). `retry_available` is true when this person
may ask for that read again, with `POST /business/receipts/{receipt_id}/prepare`
on that part's `receipt_id`. A reading the reader refused offers no retry.
While any part's `read_state` is not `read`, every accept of the record (single,
`approve-listos`, any `accept_gaps`) is refused with 422 `not_listo`, whose
`gaps` is `["reading"]` for `reading`, `held_day` and `held_month` and
`["blocked"]` otherwise. Neither gap is confirmable. Until that read lands the
Bandeja does not list the record as `listo`.
Supporting files are not parts. Revisions carry `part_change` with the action
(`added`, `joined` or `separated`), the other receipt and whether separation
discarded manual edits. `part_other_filename` reads that file's existing name
in this Business, or is null when no name remains. Activity names each human
command once.

The 422 reasons are `business_parts_unavailable`,
`business_parts_two_distinct_required`, `business_parts_two_files_required`,
`business_parts_record_not_open` and `business_parts_file_already_linked`.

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
`purchase_activity_id`). Absent answers keep their values or follow their
sources. Saving `services_amount` or `goods_amount` in `purchase` gives that
side the typed value, even when it equals the value shown. The other side
follows the remainder of the subtotal after discount. In `dgii.declaration`,
an unchanged amount keeps its link unless named in `montos.override_inherited`.
A typed side above the net after discount returns 422 `fiscal_split_over_net`
without saving a revision. A fiscal split never changes the subtotal.
`purchase` on a record that takes no 606 (a `venta`, with a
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
`billed_amount_zero`, `fiscal_split_over_net`, `fiscal_split_under_net`,
`amounts_mismatch`, `missing_itbis`,
`itbis_cost_over_itbis`, `payment_after_month`,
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
not-ready rows. The month reads only the Registros projection of the Business
(its accepted documents), so a Business too large to project is refused whole
with `business_report_too_large`, as Registros refuses it. Legacy fiscal
lists remain unchanged. `filing_ready` is removed. Each currency block
carries `documents_counted`, `documents_total` and `documents_in_bandeja`
(ints): of the month's documents in that currency, from the same list as the
figures, how many the figures count, how many
there are in all (approved ones
the close admits, so not those marked personal and left out, plus the drafts
the Bandeja still holds in the month), and how many the Bandeja still holds. A
Bandeja draft counts in the currency its read or review named; one that names
none yet (a note nobody reviewed, a read in flight) counts in the Business's own. A currency only the Bandeja holds gets its
own block, with zero figures. `unreviewed_movements_count` is the sum of the
blocks' `documents_in_bandeja`. `more_than_one_currency` (bool) says the
Business holds documents in more than one currency in some month (approved ones
it admits in any month, or this month's Bandeja drafts), so Inicio keeps the
currency choice in view in a month of one currency. The block's figures are
the Registros card totals for the same month and currency
(`reporting_query.period_money`): every accepted, admitted document whose
comprobante date falls in the month, an e-CF sale, a purchase with a
malformed number and a record typed with no file included, and a linked
credit note subtracting. A record that counts adds its amount before ITBIS,
its ITBIS and its total together. Each currency block carries `itbis_charged`
(ITBIS on the month's approved sales)
and `itbis_paid` (the creditable ITBIS on its approved purchases) as two plain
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

A non-DOP invoice draft stays saved and valid. The issue-time refusal
of a non-DOP invoice returns `field_errors.currency =
"foreign_currency_pending_rate"`, formerly `fx_basis_required`.

The same existing
`POST /business/drafts/{draft_id}/approve` takes the action-discriminated union
`ApproveExpense | ApproveIncome`: `{version, action: "record_expense"}` or
`{version, action: "record_income"}`, with the existing required
`Idempotency-Key`. Both actions also take `suggestions`, the dossier's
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

`GET /business/exports?start=YYYY-MM-DD&end=YYYY-MM-DD&draft_id=<optional UUID>` returns a no-store `application/zip` containing `records.csv`, `records.xlsx`, `unresolved.csv`, original non-image attachments and rebuilt image JPEGs under the existing `originals/` archive folder and `manifest.json`. Dates are required and inclusive, covering 1–366 days. The optional canonical draft anchor selects its Business through existing `context_for_draft` and the actual caller's live named export permission; absent anchor selects only the authenticated owner's existing Business. There is no space bootstrap, guessed accountant destination or caller authority. Missing/foreign/inaccessible anchors return 404 `business_record_not_found`; no own Business returns 404 `business_space_missing`; existing capability/availability refusals are preserved. Invalid ranges return 422 and bounded collection/archive overflow returns 413 with the specific export code. A single authorized canonical snapshot supplies current recorded money, exact funding/source links and separately labeled unresolved/undated drafts. Image copies are built lazily and originals are downloaded before the locked snapshot. The snapshot rechecks the grant, source identity, recorded revisions and the live Personal and 606 answers before using the prepared bytes; one refresh of the snapshot reuses originals whose pointers still match. A second change answers 409 `stale_version`. A source collection over the limit is refused before downloads. The ZIP is built after the transaction, and a final grant check precedes release. Authorization failure aborts the response. One package per person and two per process may build concurrently; otherwise 429 `too_many_requests` carries `Retry-After: 5`. A known size over the remaining source budget skips that original while later smaller sources may still fit. Missing downloadable copies and source links are explicit in the manifest and never counted as complete evidence. Unresolved or undated drafts never contribute to recorded-money totals. Amount/kind/date/account/category/receipt facts are not invented or converted, and the export writes no ledger, draft or permission. `records.csv` and the first `records.xlsx` sheet hold one row per recorded activity with the columns `Fecha`, `Proveedor`, `RNC`, `NCF`, `Tipo de gasto`, `Forma de pago`, `Subtotal`, `ITBIS`, `Total`, `Moneda`, `Estado`, `Pago`, in that order. The supplier and fiscal facts come from the latest accepted correction or the original approved revision, the expense type and payment form from its 606 declaration (a suggested type stays empty), `Subtotal` is the total less a known ITBIS, and `Estado` is the activity's DGII reconciliation disposition. `Pago` is the stored settlement status of a recorded income or expense (`pendiente`, `pagado` or `cobrado`, the same words month close and bank matching write): `pendiente` until a settlement or a confirmed bank match stores one, and empty for a transfer. The second sheet keeps the internal ids and canonical fields without the note, the third the unresolved drafts; `manifest.json` `records` keeps the canonical rows. A record that carries the owner's Personal mark (`business_share` none, stated by a person) is not a business row: it leaves `records.csv` and the first sheet and is listed in `personal.csv` and the fourth sheet `Personal` with the columns `Registro`, `Fecha`, `Total`, `Moneda`, `Originales` (the `originals/` paths of its included sources). Its originals stay under `originals/`, its canonical row stays in the second sheet and in `manifest.json` `records` with `personal` `yes`, and `manifest.json` `files` hashes `personal.csv`. In the DGII summary such a record has disposition `excluded` with reason `personal` unless it is a purchase the accountant answered `include_606` yes, the same rule month close applies; that answer also puts the purchase back among the business rows of `records.csv` and the first sheet, while a personal sale stays out whatever the answer. The mark and the 606 answer are read from the draft as it stands when the package is built, not from the approved revision: both change after approval, and month close, Registros and this package read them from the same place, so one mark moves the record on every surface at once. `Content-Disposition`, exposed to the web origin, carries an ASCII `filename` and a UTF-8 `filename*`. The name comes from the same builder as the Registros export file name, with no purpose word. It holds the Business name, its RNC or cédula digits when it has one, the period in that export's format, and the snapshot time in `America/Santo_Domingo`, as in `Café Unión - 132764196 - 2025-01 a 2025-12 - 2026-12-15 1030.zip`. An unnamed Business uses the localized default. `Accept-Language` selects English (`en`) or Spanish (`es-419`, the default) for that default and the period word. The period keeps the windows of one close apart when they download in the same minute. The web saves the file under this name and never composes one.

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
the record's next save. Every read takes a purchase's `id_type` from the RNC
as it is now, open or approved: the dossier, Registros, the 606 and the file
never read a saved one, so a line saved while the record held another number
reads the current number's and no stored row changes. A save writes the one
the RNC states. A sale's `id_type` follows no source, and a person gives it.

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
source. Saving one side of a 606 replaces the previous side's override, even
on an older record with both overrides. Restoring either restores both.
The last side in `override_inherited` takes precedence over an echoed amount.
If a request changes both sides without a marker, the server uses the
populated side when the other is null or zero. With both populated, the last
field in 606 order (`goods_amount`) wins.
While one side is held apart with an amount, the other follows
`net_amount_remainder`. `purchase_review.remaining_amount` subtracts the typed
amount from the net after discount. An exact match leaves `0.00` on the linked
side. The remainder is null only if an input is missing or the result is
negative. A side held apart with no amount
moves nothing to the other. A later Montos edit can lower the net below a
saved side. The edit succeeds, the typed amount stays, and the other side is
null. The 606 holds the record with `fiscal_split_over_net` on `billed_amount`
even for a one-cent overrun. The sum of saved sides still has a one-cent
tolerance. On older records with both sides typed, a positive sum more than
one cent below the net gives `fiscal_split_under_net` on `billed_amount`.
Saving either side fills the remainder and clears that reason. Registros
names either split reason in `missing` and identifies the `net_amount` column
in `missing_fields`. If a purchase’s Total differs from its parts by more
than a cent, the dossier still warns, but that alone does not hold the 606
line. The 606 has no Total column and keeps the saved amounts. A sale’s
amounts must still equal its Total exactly for the 607.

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
linked to the net amount. A blank 607 amount in a review keeps following its
source unless the field is already overridden or the review names it in
`montos.override_inherited`. An explicit clear still holds it apart.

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

`paid_on` and `modified_ncf` follow their source only while the draft is
open. An approval saves what the review showed. After that the dossier and
Registros carry an `inheritance` entry for the amounts alone, and the 606 and
607 export the saved declaration as saved: no export or snapshot recomputes a
linked value but a purchase's `id_type`, which every read takes from the RNC. A declaration saved before `fiscal_overrides` was
recorded (null) keeps the fill its export has always had: a blank `itbis` or
`legal_tip`, or a 607 `billed_amount`, from the approved facts, never a 606 side, and a blank `paid_on` from `occurred_on` when the
stored bill mark is `Factura pagada`.

An accepted expense can have no saved declaration. The
dossier and the 606 read the declaration its facts state, the one an open
review builds: `id_type` from the RNC, the payment form of the stated Business
account (archived or not), each linked field at the value it follows, and every answer a person
never gave blank. The dossier carries the `inheritance` entries of an open
draft for it. It is built on each read and never stored; the first 606 write
on the record starts from it and saves it.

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
a debit note, from `fiscal_identity.NCF_TYPES`, the type table the 606 and 607
checks read through `dgii_validation.is_credit` and `is_debit`. A record with
no note number is `credit` when its kind is `refund`, or when its declaration
holds `actual_refund` or a `modified_ncf`. Any other record is null. A review
shows NCF modificado on a note and the refund question on a purchase's credit
note.

The dossier carries `comprobante_type`: the type code the record's own number
names, such as `B02` or `E31`, the e-CF first, else the NCF.
`fact_blockers.comprobante_type` owns it and reads `fiscal_identity.ncf_code`
and `ncf_kind`. It is null with no number, a malformed one, or a well-formed
code that `fiscal_identity.NCF_TYPES` does not list. It is derived on every
read and never stored, so it follows an edited number. The web shows the code
with its label from the locale and never reads the number.

The dossier carries `kept_off_606`: true for a purchase on a consumer
comprobante (B02 or E32), the one `fiscal_identity.kept_off_606` names, through
`purchase_review.kept_off_606_purchase`. Such a purchase has no 606 answers:
the review shows no Reporte 606 card, and its Registros row's `dgii_606` is
null. Its `fiscal_question_applies` and `fiscal_inclusion_available` are false
and its `declaration_suggestions` are all null. A review write that changes
one of its 606 answers (`category`, `category_suggested`, `payment_method` or
`paid_on`) from the declaration the review showed, on `purchase` or in
`dgii.declaration`, is 409 `business_606_not_applicable` and writes nothing;
`purchase_review.gives_606_answer` decides. A `dgii.declaration` that sends
those answers back as shown, as a save of the amounts does, is no 606 answer
and is written. Answers saved before the record became a consumer purchase
stay stored, and nothing reads them. False for a sale and for any other
purchase.

The draft dossier carries `review_flags`, a list of `{code, field, confirm}`
objects, with the comparison fields above on `amounts_mismatch`,
computed on every read from the stored facts; nothing is written. `rnc_check_digit`
(field `rnc`) is a 9-digit RNC or 11-digit cédula whose check digit does not
match and that the DGII register does not list. `ncf_malformed` (field `ncf`) is
a present NCF or e-CF that is not B plus 10 digits or E plus 12. Both have
`confirm: true`. `itbis_high` (field `itbis`, `confirm: false`) is an ITBIS above
18% of the total minus the ITBIS, rounded to cents half to even, plus 0.55 in
the receipt's own currency (16% for a receipt dated before 2013), in decimal
math; a lower ITBIS is never flagged. The rate and the 0.55 are the ones the 606 holds an approved row for.
`ncf_type_differs` (field `ncf`) is a number whose comprobante type (`B01`,
`E31`) differs from its document's: the e-NCF of the receipt's DGII QR
(`dgii_qr.encf`), or with no QR the number the reader last wrote itself in the
draft's history. Other digits of the same type raise nothing, and a record
typed by hand with no document is never flagged. It has `confirm: true`
against the QR and `confirm: false` against the read. A new edit to the number
is judged on the next read. The RNC and NCF stay exactly as
read. Every flag is one Listos gap: `rnc_check_digit` is `invalid_rnc`,
`ncf_malformed` is `invalid_ncf`, and any other flag is `review_flag`. So a flagged
record is accepted only by an approve request that names its gaps in
`accept_gaps` (see the Listos rule), and `confirm` no longer changes what the
approval refuses. The 606 export still refuses the
same check digit and NCF format, and a number of another type than its QR
(`fiscal_ncf_type_differs`, Registros reason `invalid_ncf`). That hold comes
before anything the number's own type decides: a consumer number (`B02`,
`E32`) its QR contradicts is held, not kept off the 606, and while it stands
`invalid_ncf` is the record's one reason. Month close lists a present but malformed NCF
in `ncf_malformed` as well as in `missing_ncf`; the reason codes are unchanged.
The web reads the Spanish for these flags from `business.dossier.review_flag`.
`ncf_type_differs` says the `ncf_malformed` title alone, in the problem list
and in the number row's status slot.

### Business activity feed

Actividad is always on. It has no server switch, and the workspace answer carries
no field for it. The web always shows its entry.

`GET /business/activity?limit=25|50|100&cursor=<opaque>` lists who changed what
and when in the working Business (the chosen `X-Business-Grant`'s Business, else
the caller's own), newest first. It is read-only and additive: no existing route
changes. The page is `{items: [...], next_cursor: string|null, actors: [...]|null, areas: [...], action_groups: [...]}`;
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
`revoke_grant`, `revoke_invite`, `change_role`, `invoice_setup_saved`,
`invoice_certificate_saved`, `invoice_range_added`, `invoice_sent`,
`invoice_accepted`), three events read from other
tables (`ownership_transferred`: an accepted ownership transfer, the new owner
as actor at its acceptance; `receipt_reading_enabled`: the consenting member turning
Business receipt reading on, at its consent; `receipt_reading_disabled`: the
member who turned it off, at that moment), plus `other`, which only a reader
whose live grant allows `manage` sees, for an action the feed does not know
yet; the server never echoes the stored command. Reading that ends without a
person's turn-off (a transfer, a role change, a departure) lists no
`receipt_reading_disabled`, and neither does a turn-off stored before the
command carried the consent's `revoked_at`, because the person is not provable.

`area` places the action for the Area filter and is server-owned: `documents`
(`receipt_upload`, `prepare_attachment`, `rebind_attachment`,
`append_supporting_file`, `unlink_supporting_file`, `restore_supporting_file`,
`business_attach_source`, `resolve_duplicate`),
`records` (`review_draft`, the approvals, `capture_note`, `settle_remainder`,
`mark_personal`, `decide_606`, `edit_current_note`, `receipt_review`,
`receipt_confirm`, `business_propose_activity`, `business_propose_allocation`,
`business_ask`), `business` (`set_business_rnc`, `set_business_legal_name`,
the access changes,
`ownership_transferred`, `receipt_reading_enabled`, `receipt_reading_disabled`); `invoicing`
(`invoice_setup_saved`, `invoice_certificate_saved`, `invoice_range_added`,
`invoice_sent`, `invoice_accepted`), written only by the invoice sending routes. `invoice_sent` is
written when the fiscal service returned a document. An answer that already accepts the
invoice writes only `invoice_accepted`. `group` is the server catalog's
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
`same_purchase`: the document was deleted as a duplicate); `channel` on
`receipt_upload` (`whatsapp`: the receipt came in from the actor's linked
WhatsApp number; `null`: a web upload). The client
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
`invoices` for `invoice_sent` and `invoice_accepted`; `access` for the access changes and
`ownership_transferred`; `settings` for `set_business_rnc`,
`set_business_legal_name`, `receipt_reading_enabled`, `receipt_reading_disabled`,
`invoice_setup_saved`, `invoice_certificate_saved` and `invoice_range_added`). Values of one filter are OR'ed and the filters are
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
member's `actors`. `areas` and `action_groups` are the catalog values
available to the reader on every page, independent of the selected filters
and cursor. They omit manager-only values for readers who cannot manage,
and omit invoicing values whenever Facturación is unavailable. A catalog value
with no actions available to the reader is not listed.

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
(`set_business_rnc`, `set_business_legal_name`, `receipt_reading_enabled`,
`receipt_reading_disabled`), the invoicing settings changes (`invoice_setup_saved`,
`invoice_certificate_saved`, `invoice_range_added`) and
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
| `GET /business/customers` | `page`, `page_size`, `search`, `archived` | Business-scoped customer page; each item adds `last_invoice` |
| `POST /business/customers` | `{data,archived}` plus `Idempotency-Key` | 201 customer; incomplete identity is 422 |
| `GET /business/customers/{customer_id}` | none | Customer with version and timestamps |
| `PUT /business/customers/{customer_id}` | `{data,archived,expected_version}` plus `Idempotency-Key` | Versioned customer, including archive/restore |
| `GET /business/invoices` | `page`, `page_size`, `search`, `currency`, `stage`, `date_from`, `date_to`, `sort` | Rows, matching total, period stage counts and per-currency billed sums |
| `POST /business/invoices` | `{data}` plus `Idempotency-Key` | 201 saved incomplete draft and immutable revision |
| `POST /business/invoices/amounts` | `{items,tax_inclusion}` of a draft | `{amounts,line_amounts,taxable,exempt,tax_buckets}` of a draft that is not saved. Prepare permission; it writes nothing |
| `GET /business/invoices/{invoice_id}` | none | Complete saved draft, revision, `stage`, exact totals, the amounts of `POST /business/invoices/amounts`, field errors and optional operation |
| `PUT /business/invoices/{invoice_id}` | `{data,expected_version}` plus `Idempotency-Key` | New immutable revision, or 409 with attempted input and current version |
| `POST /business/invoices/{invoice_id}/prepare` | `{expected_version}` | Same invoice with one immutable existing fiscal operation |
| `GET /business/invoices/setup` | none | Issuer profile, certificate expiry, number ranges, what is ready and what this person may do |
| `PUT /business/invoices/setup` | `{branch}`, at most 20 characters | Updated setup; Owner or Admin |
| `PUT /business/invoices/certificate` | multipart `file` (at most 1 MiB) and `password` | Expiry date only; Owner or Admin; the file and password are never stored |
| `POST /business/invoices/ranges` | `{kind,authorization_number,first_number,last_number,expires_on}` | 201 range with its next number and how many remain; Owner or Admin |
| `POST /business/invoices/{invoice_id}/review` | `{expected_version}` | What would be sent and its digest, or what the invoice still needs. It takes no number and sends nothing |
| `POST /business/invoices/{invoice_id}/issue` | `{expected_version,digest}` | 202 invoice after one send. A repeated confirmation reads the saved result and sends nothing |
| `POST /business/invoices/{invoice_id}/reconcile` | none | Invoice after a read of what became of the last send. It never sends |
| `GET /business/invoices/{invoice_id}/artifacts/{pdf\|xml}` | none | Saved original of an accepted invoice; download permission |
| `POST /business/invoices/{invoice_id}/deliver` | `{email}` | 204 after both originals reach a mail catcher on the same machine; `.test` and `.example` recipients only |
| `POST /webhooks/fiscal/emission` | shared secret header, at most 32 KiB | 202 after the document it names was read from the fiscal service, 200 for a test message, 422 for a body that is not a notice and 503 when the document could not be read. The body is never the verdict |

`last_invoice` is the customer's issued invoice with the latest issue date, as
`{number, issued_on}`, or null when none is issued. It uses the invoice list's
`issued` stage. Only the list carries it.

The customer `search` finds text in the name, without case or accents, as Business
search compares it. With at least 3 digits and no letters it also finds those digits in
the phone, so `809 555`, `8095550142` and `+1 809` find `+1 809 555 0142`.

A customer save checks each value against its owner: `phone` against the Business
phone rule, `email` against the shared email rule, and `tax_id` as a 9-digit RNC or
an 11-digit cédula, with or without dashes. A `name` or an `address` longer than an
invoice can send is `provider_max_<n>`, with the limit in the code. The response holds
the saved form: `+1 809 555 0142` and digits only. A refusal is 422 `customer_invalid`,
with `context.field_errors` naming `required`, `email`, `tax_id`, `provider_max_<n>`,
`phone_empty`, `phone_length`, `phone_format` or `phone_region` per field. A value equal
to the stored one is never refused, so a customer saved before a rule keeps saving. An
invoice draft also accepts a `tax_id` with dashes, and preparation sends its digits.

Stable invoice/customer/revision IDs are UUIDs. Item IDs remain stable strings.
Future payment/allocation IDs are Business-scoped UUIDs, with allocations referring
to `invoice_id`; this slice creates no payment or allocation record. Payment facts,
collected amount and outstanding balance remain unknown/null. Delivery preparation
stores To, up to five Cc addresses and a separate message; it is always `not_sent`. No
request here sends email, records a payment or creates a schedule.

`data` stores `customer_id` separately from partial `customer_input`, item strings
(description, quantity, price, tax, line discount), DOP/USD/EUR, issue/due dates,
terms/instructions/notes, delivery preparation and explicit fiscal
classification. Saving a draft never creates a customer. Contact changes never
refresh existing draft or issued snapshots implicitly; the client must explicitly
save the selected contact values into a new draft revision. Archive hides the
contact from default selection and blocks new preparation while preserving history.

An item can have a `unit` of measure, one of the codes in
`shared/cuadrao_shared/invoice_lines.json`. A write may send null or leave the key out,
and then the key is absent from every answer. That file also has the unit of a product
without one, the ITBIS rates that a person can choose, how many digits a quantity, price,
tax or discount can have, and the largest quantity.
A line needs a price above zero: `field_errors` has `items.<id>.price` as `required`
for no price and `zero` for a price of 0. The server and the app run one table of
drafts with what stops each from being sent, `shared/cuadrao_shared/invoice_ready_cases.json`,
and one of the stages where an invoice can be edited,
`shared/cuadrao_shared/invoice_edit_cases.json`.
`shared/cuadrao_shared/invoice_text_limits.json` has the longest that each text of a
customer, an item and an invoice can be, and the most items. The app and the server read
both files. A code never leaves them and a limit never gets smaller, because saved drafts
are read with them. Beside a limit, a name that ends in `_sent` is the longest that a
send takes. A draft and a customer save up to the first. `field_errors` names a text over
the second: `provider_max_<n>` for a description, a customer name and a customer address,
and `provider_combined_max_<n>` for each text of the printed note. The address has the
limit of a Business address, in `shared/cuadrao_shared/business_details_limits.json`.
Only a credit invoice has a due date: `due_on` is checked and sent when `payment_type` is
`credit`, and any other draft may leave it empty.

Decimal arithmetic rounds each line subtotal half-up to two places and the tax once
per rate, on the sum of its lines after their discounts. A draft and the invoice that
is sent share this calculation. `line_amounts` is `{id, net, tax, total}` for each line:
its amount after the discount and before the tax, its tax, and the two together. The
line taxes add up to the invoice tax, and the line totals to the invoice total. A line
with no amount yet is not in the list, and then `amounts` is null. `taxable` and `exempt`
are the sums before the tax, and `tax_buckets` is `{indicator, rate, base, tax}` for each
tax group, the same that print. They are null, null and an empty list while `amounts` is
null or a line has a treatment or a rate that cannot be sent. `line_amounts`, `taxable`,
`exempt` and `tax_buckets` are computed on each read. While a send can count, they are
empty: what was sent is in `issuance.representation`, and only there.
A list item has none of the four. Numeric API values are decimal strings. Invalid partial
numbers retain their original strings and produce null totals plus field errors.
Idempotency binds Business plus key to the entire command independently from version
checks. Duplicate retries return the saved command result. A saved invoice result of
an older shape is not returned: the retry answers the invoice as it is now.
A different command with
the same key returns 409. A stale save returns 409 `invoice_version_conflict` with
`context.attempted` and `context.current_version`; the current revision is unchanged.
Prepared invoices refuse further draft saves, including when submission is uncertain.
So does an invoice with a live send: both answer 409 `invoice_already_prepared`.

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
Preparation enforces item description 80, customer name 150 and payment term 15
characters. Sender and customer addresses use the same limit as Business profile
details. Notes and instructions join with two newlines into the official
PDF note, at most 250 combined; the original fields remain separate in the immutable
snapshot. That PDF note is not an XML fiscal field. No truncation or prose inference
occurs. Line discounts include their matching amount subdiscount. A discrepancy
between per-line rounding and fiscal tax-bucket rounding refuses preparation.

Each invoice answer has `row`, the facts that its row in the list shows:
`{number, customer_name, issued_on, due_on, total, currency}`. After the DGII rejects a
send they are the facts of the copy that went out, until another send. In every other
case they are the facts of the saved draft, which nobody can edit while a send still
counts. `data` and `amounts` are always the saved draft. `number` is null with no send
that went out, `due_on` is null unless payment is on credit, and `total` is null while
the draft has no totals. Clients draw the row from `row` and choose nothing. Search,
the date bounds and the currency filter read the same facts.

Invoice queries use issue-date bounds inclusively, with no date restriction by
default, and numbered pages of 25/50/100. Sort is creation time plus unique ID.
Search finds text in the customer name and the notes as the customer `search` finds it
in a name: without case or accents, and with `%` and `_` as text. Letters and digits
also find the fiscal number that has them, so `e32 0000 008001` finds `E320000008001`.
A send that did not go out leaves no number to find, and the invoice ID is not searched.
Matching rows/counts/sums share the same filters and database snapshot. Stage counts omit search/currency/stage
filters. Stages are draft, issued, processing, rejected and uncertain. The filter also
takes `to_resolve`, which is rejected and uncertain together, and `stage_counts` has it
too. A stage with no invoice has no count. Payment-based stages are unavailable until
shared allocations exist. Only the first confirmed
accepted/accepted-with-observations fiscal outcome enters billed sums.
Without the fiscal operation service wired in the serving process, `prepare` and submit
answer 404 `fiscal_sandbox_unavailable`.

#### Sending an invoice

The setup, range, review, issue, reconcile, original, delivery and callback routes
need only `CUADRAO_BUSINESS_INVOICING_ENABLED`. While it is off each one answers 404
`business_invoicing_unavailable`, reads no table and makes no outside call. The fiscal
service is wired when `CUADRAO_FISCAL_PROVIDER_ORIGIN`,
`CUADRAO_FISCAL_PROVIDER_ARTIFACT_HOST`, `CUADRAO_FISCAL_PROVIDER_TOKEN` and
`CUADRAO_FISCAL_CALLBACK_SECRET` are all set. Production accepts only the live service and
every other environment only the test one: a setting of the wrong one stops the start. It
is never wired beside the manifest adapter. With none wired, the certificate, issue,
reconcile, delivery and callback routes answer the same 404, and
`GET /business/invoices/setup` says `provider_ready: false`.

`profile` names the Business as its invoices do. `rnc` is its tax ID, an RNC of 9
digits or a cédula of 11. `trade_name` is the one that the DGII list has now for that
tax ID, and is empty when the list has none or one longer than 150 characters; it is
never the name that the Business has in the app. Owners, admins and editors review and
issue. Owners and admins save the setup, load ranges and upload the certificate.
Viewers only read.

`review` answers the exact document and a digest of it. When the invoice cannot go out,
it answers the first of these that applies. A new `issue` makes the same checks:

1. 409 `invoice_version_conflict`, or 409 `invoice_already_prepared` while an earlier
   send can still count.
2. 422 `invoice_issuer_incomplete`. `context.field_errors` names each Business fact that
   is missing or wrong: `legal_name`, `rnc`, `address` or `email`.
3. 422 `invoice_not_ready`. `context.field_errors` names every field to correct, or only
   `customer_id: archived`, which comes before the Business facts.
4. 409 `invoice_totals_version_changed`, when the saved totals differ from the
   calculation. Saving the draft again corrects them.
5. 422 `invoice_certificate_required`, then 422 `invoice_range_unavailable`. They name no
   field, and the second one has no `context`.

A consumer invoice of RD$250,000 or more without the buyer's tax ID has the field error
`customer_input.tax_id: required_from_250000`. Terms of at most 15 characters go out as
the payment term. Longer terms are printed in the note, between the note and the payment
instructions, at most 250 characters together. A wrong delivery address stops nothing.

`issue` needs the same digest, so an invoice that changed since the review answers 409
`invoice_review_changed`. An invoice has at most one live send. While there is one,
`issue` contacts nobody: it answers the invoice as it is, or the same 409 for another
digest. Each send ends as `accepted`, `accepted_conditional`, `rejected` or `not_sent`,
or waits as `sending`, `waiting` or `unknown`. An acceptance is final at once. A
rejection is final only when the service has finished with the document: until then the
send waits. A send that was ever `unknown` never becomes `rejected`. It becomes
`not_sent` only when a read had found no document yet, and the answer to the send then
says that none was made and that the number is free. In every other case its number is
never given out again. A `rejected` send keeps its number too, whatever
the service says about it, and the corrected invoice takes the next one. Only a
`not_sent` number that was surely not used returns, and only to the same invoice. The
one refusal that the service calls temporary is followed by one more send of the same
bytes, never with a new number.

A document that fails at the service before the authority decides leaves the send
`unknown`. When the service gives no code for it, `diagnostic` is `certificate_invalid`
if the reason is the certificate, else `processing_failed`.

The invoice response adds `issuance`, the latest send, or null when there is none:
`{state, number, diagnostic, representation, texts, artifacts_ready, authority_reason}`.
`representation` is the printed copy that was reviewed. Its `lines[].unit` is the unit
that goes out: the one of the line, or the default one for a product without a unit. It
is null for a service and in a copy from before the units. Its `sequence_expires_on` is
the last day of the number. It comes only with an accepted tax credit invoice (E31) and
is null with every other send, so a screen shows it whenever it comes. `texts` is what
the revision that was sent says and the copy leaves out:
`{customer_email, notes, terms, instructions}`. After a rejection the invoice can change,
and `texts` still says what went out. `artifacts_ready` is true once
both originals are saved. While an accepted invoice lacks one, the next `reconcile` or
callback fetches it. `authority_reason` is `{code, message}`, the first reason that the
tax authority gave for a rejection or for an acceptance with observations, else null.
`message` is its own sentence, at most 200 characters, and can be empty. A list
item carries only `state`, `number` and `diagnostic`. The last send decides the `stage`
that every invoice and list item carries, one of the values of the list filter:
`accepted` and `accepted_conditional` are issued, `sending` and `waiting` are processing,
`unknown` is uncertain and `rejected` is rejected until the corrected invoice is sent. A
`not_sent` invoice is a draft again. Search, billed sums and `last_invoice` read the same
number and stage.

A Business has one certificate upload at a time. While another one can still be
running, at most three minutes, the answer is 409 `invoice_certificate_pending`. The
first upload for a tax ID reads the service's list of companies before it sends
anything. A new company is made only when the complete list has none with that tax ID.
When the list cannot be read, nothing is sent and the answer is the same 409, which the
client may try again at once.

The server checks the person and the Business first, then opens the file, and only then
contacts the service. A file that cannot sign answers 422 with `certificate_password`,
`certificate_format`, `certificate_invalid` or `certificate_expired`. Nothing is sent or
saved, and the next upload can start at once. When two files are already open, or one of
the same person, or the server cannot read the file now, the answer is the same 409,
which the client may try again at once. The end date that is saved is the one in the
file. A certificate can end at any hour of that day, so it no longer counts on it: a send
answers `invoice_certificate_required` and an upload answers `certificate_expired`.

A company that is already in the list gets the certificate only when this Business's own
earlier create for the same tax ID had no clear answer, exactly one company has the tax
ID and no Business is linked to it. In every other case nothing is sent or replaced and
the answer is 422 `invoice_company_link_required`: trying again does not help, because a
person must link the company. A Business that changes its tax ID starts again with a first
upload for the new one. Until that upload is saved it cannot send, and the invoices that
it sent before keep their company and number.

The callback carries the shared secret in `X-Cuadrao-Fiscal-Callback`, which is
checked before the body is read. No buyer or Business email is sent to the fiscal
service. Each invoice carries its own payment type and income type; there is no saved
default for either.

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
A tax id in a request is `{value}`, and `type` is optional. The server names the type
from the length of the number: 9 digits is an RNC and 11 is a cédula. A sent `type`
must be the one the length names. The answer carries the type the server named.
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

- `tax_id_type` means a sent type is not `rnc` or `cedula`.
- `tax_id_not_digits` means the value has a character other than a digit, a space, or a hyphen.
- `tax_id_length` means the number is not 9 or 11 digits, or a sent type names the other length.
- `tax_id_all_zero` means every digit is zero.
- `business_name_invalid` means the name is blank or longer than 80 characters.

A member without `manage` receives 403 `business_permission_denied`. Each accepted change
is an immutable action receipt with the actor and the time. Replaying the same key returns
the saved profile and does not write again. The first tax id a Business saves
(none stored before) types its open drafts once more by the read's rule: a `recibo`
the read chose whose issuer RNC is that tax id becomes a `venta` with
`document_type_detected` true, in one revision that names its client as a type
change in review does. A comprobante its buyer issues (B11, B13, B17, E41, E43 or E47)
stays a `recibo`, and a B11 or E41 whose read put that tax id as its supplier names its
seller in one revision. A type or a value a person gave, an approved
record and a draft with another issuer stay as they are, and a draft whose parties would
not change gets no revision. The issuer is the one the draft's read printed, whatever RNC
a person wrote since. The answer is the profile plus
`retyped_drafts`, the number of drafts that save moved to `venta`: zero for every save
but that first one, and the same number when the key is replayed. A B11 or E41 that names
its seller is not counted. The `history` entry of each revision that save wrote carries
`reason: "business_rnc_set"`; every other entry carries
`reason: null`. The server stores the reason on the revision and the count on the
save's action receipt, so the web shows the note and the count and never infers
them from the actor or the facts. A change from one tax id to another types no existing draft
again: only documents read after it are compared with it. A change of tax id, or clearing it,
clears the stored legal name; a change of name alone keeps it.

`POST /business/fiscal-profile/registry` checks a tax id against the DGII registry, through
the same registry reader that verifies counterparties. The body is `{tax_id: {value}}`,
typed by its length, validated and cleaned as in `PATCH`, with the same 422 codes. Any member whose live grant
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
A sale's dossier provides its own `fiscal_fields` with the same field shape
and the permitted Tipo Id options: the buyer ID's derived type, when known,
and passport. Purchases continue to use the unchanged 606 catalog.

The summary keeps positive credit-note magnitudes separate from signed
economic reductions. Consumer-final purchases (B02 and E32,
`fiscal_identity.kept_off_606`) stay in recorded money and are excluded from
606, in any currency, so they never wait for a rate. Small B02 sales go to a
separate consumption summary; reportable B02 detail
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
`{text, draft?: {draft_id, version}}` and `Idempotency-Key`, returning the existing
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
upload's type rule for a document with no issuer: it is a `recibo`, the read's
choice only when the Business has no RNC, because typed text carries no issuer
RNC for the read's rule to match. A note names no type and no facts: a body
with `document_type` or `purchase` is `422`, because a purchase or a sale is not
typed by hand. A draft changes its type through review. Appending a note
advances the revision while preserving facts and question states. The source,
candidate/link, revision and human `capture_note` command receipt commit in one
transaction without a model call, money write, consent change or agent turn.
The receipt retains actual member/grant/issuer provenance and its original
draft/version result. Replay requires the same input and authority, creates no
new evidence, and returns the current dossier of that same draft; it does not
claim the current version equals the original capture version. Input drift,
stale targets, foreign targets and missing capabilities use the errors above.

**Typed purchase and sale, retired.** A note that named `venta` before typing
a sale was retired (#2878) stays a `venta` record like any other. A purchase
saved before typing one was retired keeps its record: a note's draft with `kind` `expense`, `amount`,
`occurred_on`, `counterparty` and `receipt_state` `no_receipt` and nothing
else, so the dossier reads `sin_comprobante` true. It still lists as a note in
the Bandeja, is never Listos, is approved by the owner alone, counts in the
books at its whole total, and the DGII packet leaves it out with disposition
`excluded` and reason `no_fiscal_number`. Its stored `capture_note` command
keeps its `purchase`; no read parses it.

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
  `country` is one of the countries the server offers (`countries` on GET
  `/business/spaces`), default `DO`, else 422: `DO` alone while
  `CUADRAO_BUSINESS_EXTRA_COUNTRIES_ENABLED` is off (the default), and `DO`,
  `US` or `CA` while it is on. It is set once: a later call with another
  offered country returns the existing space unchanged. The
  space's `currency` follows its country (`DOP`, `USD`, `CAD`).
- POST `/api/v1/business/spaces` explicitly creates an additional empty Business.
  Required JSON is `{name, country}`; country is one the server offers, by the rule above, and name uses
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
- `details` contains optional Business-provided strings `address` (100), `province`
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
  `manage` and `Idempotency-Key`. Send the picture bytes (JPEG, PNG or WebP;
  at most 10 MiB and 25 million pixels) and both query parameters:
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
  wording asks everyone again. `shared/cuadrao_shared/business_consent_versions.json`
  lists every version the screen has had. Any other value is 422, on both routes.
  A new wording adds its version at the end, and none is ever removed: people
  accepted it, and an older open tab still sends it. Deploy the API before the web
  when the list grows.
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
    permissions, access_seen, tax_id}], closed_spaces, invitations_available,
    can_start_business, notifications_available, countries}`; names come from the spaces.
    `tax_id` is the Business's saved RNC or cédula, `{type: rnc|cedula, value}`
    with digits only, read from `spaces.business_rnc` and
    `spaces.business_tax_id_type` in the same statement as the grants; null
    until one is saved. The «+ Agregar» menu copies it.
    `countries` lists the countries a new Business can be started in:
    `["DO"]` while `CUADRAO_BUSINESS_EXTRA_COUNTRIES_ENABLED` is
    off (the default), `["DO", "US", "CA"]` while it is on. The web builds its
    country choice from this list and keeps none of its own. `POST
    /business/space` and `POST /business/spaces` refuse a `country` outside
    the list with 422 `validation_error`, before any lookup. A Business
    already saved in another country keeps it on every read and save.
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
    export and legacy receipt routes: a record (receipt, draft, source,
    export anchor) of any other Business is 404 `business_record_not_found`
    under it, whatever other grants the caller holds, and with no header the
    own Business is the only one in scope. Notes (`/business/captures`) and
    exports (`/business/exports`) run in the chosen Business under the
    grantee's permissions. Stored conversations retain their original ownership
    (`conversations_owner_space_fkey`). The retired conversation routes return
    404 for every grant. With no header and no own Business nothing is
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
    `{version, include}`) for a personal receipt with a fiscal number that is
    not a purchase on a consumer comprobante (B02, E32) (the current Dueño
    receives 403 `business_permission_denied`; otherwise 409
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
    only by `marks.question_606_applies`: the canonical facts rule (Personal
    with an NCF or e-CF, never income) on a record that is not a purchase on a
    consumer comprobante (B02, E32). The web shows the entire 606 block only
    when this is true. Receipt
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
    Invitation emails are limited on the server, counted in
    `argus_private.business_invite_sends`. Two limits hold for resends only: a
    cooldown after the last send of that invitation
    (`CUADRAO_BUSINESS_INVITE_RESEND_COOLDOWN_SECONDS`, 60) and resends per
    Business in 24 hours (`CUADRAO_BUSINESS_INVITE_RESENDS_PER_DAY`, 20). Three
    count every send, the first one included: a total per invitation
    (`CUADRAO_BUSINESS_INVITE_SENDS_PER_INVITE`, 5), 5 in 24 hours from one
    Business to one address across its invitations, and 100 in 24 hours per
    Business. The per-invitation and per-address limits answer
    `business_invite_send_cap_reached`; the two Business limits answer
    `business_invite_daily_cap_reached`, and win over the per-address limit. A
    limited first send never refuses the invitation: it is created, listed and
    can be accepted, its delivery is `failed` and no send is recorded, so
    Reenviar opens when the day has passed. A refused resend is 429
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
    An invited address is one plain mailbox; a display name, comment, quoting or
    list is refused with `invalid_email`. A name that holds a link, an `@` or a control or
    direction character is not printed in any Business email: the person is named
    by their email and the Business as "Mi negocio".
    Known rejection can retry;
    timeout, crash or unknown send outcome cannot automatically retry. A durable
    send claim precedes transport. A concurrent replay of a sending invite
    returns uncertain without another send. Transport does not hold a database
    connection; revocation can finish before transport does, and the revoked
    invitation cannot be accepted. Only the latest send of a nonterminal invite
    updates delivery state.
    This avoids automatic duplicates after an uncertain result but may
    conservatively leave an unsent message uncertain; it is not an exactly-once
    delivery guarantee. Reads never send email.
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
  `whatsapp_held_files` rows in state `held`. The same state owns
  `held_count` in GET `/api/v1/whatsapp/link` and the rows in GET
  `/api/v1/whatsapp/held-files`. A file queued for reading, including a
  next-day retry, is pending and does not count. The item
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
- `CUADRAO_BUSINESS_NOTIFICATIONS_ENABLED` defaults true. One availability function
  owns `notifications_available` in `GET /api/v1/business/spaces`, the route
  guards and the event writers. Disabled routes answer 404 before authentication
  and writers perform no writes. Responses use `Cache-Control: no-store`. The
  read state is a `business_notifications` row per person and invitation, and
  a `whatsapp_held_notice_reads` row per person naming the held file they read.
  Enabled writers mirror pending senders for every active owner into that
  table. Invitation rows are read marks only. No route lists sender rows.
  A writer failure logs a safe classification and never fails the source action.

- GET `/api/v1/business/workspace` returns `{country, currency, records_default_currency, accounts,
  currencies, invoicing_available,
  settlement_available, typed_notes_available, receipt_parts_available, receipt_limits: {max_bytes, media_types, part_media_types}, receipt_reading, logo_url}`. `settlement_available` is the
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
  document settings. `invoicing_available` is the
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
  owner and to a member whose live grant holds `manage`; otherwise
  403 `business_permission_denied`. Picture errors are those of `PUT /me/photo`,
  including the shared per-person upload slot. The logo conversion runs before
  the write transaction, which checks the live management permission again.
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
  profile after both are reduced to digits, else `recibo`. A fiscal number of
  a type its buyer issues (B11, B13, B17, E41, E43 or E47) is a `recibo` the
  read chose, whichever side the Business is on. That number is the QR's e-NCF,
  else the one a person set on the record, else the one the read found. The buyer RNC (the
  DGII QR's `RncComprador` when it carries one, else the buyer RNC the read
  found) equal to the Business's own tax id is a `recibo` the read chose, with
  or without an issuer RNC. The record's counterparty is the side that is not
  the Business: on a `recibo` the issuer's printed name and RNC, on a `venta`
  the buyer's printed name and RNC. The Business issues a B11 or an E41, so
  there it is the seller, on whichever side the read found it: the RNC the QR
  states for the seller, with the name printed beside that RNC, else the name
  on the one printed side that is not the Business, else no name. With no such
  RNC in a QR, both come from that printed side, or from the issuer when the
  print shows the Business on neither side. A `venta` never takes the Business's own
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
  `receiving_channels: {email: {available: boolean}, whatsapp: {available: boolean, linked: boolean, last4: string | null}}`.
  Each channel has one predicate shared by this response and its API dependency.
  Email requires current capture and receiving readiness, a runtime with its
  receiving adapter, and a configured domain. It does not require an existing
  address. WhatsApp requires current intake readiness and an eligible selected
  Business (live `prepare`, tax ID and automatic reading). Link status, link codes and consent always use
  the authenticated person's identity, including after a Business transfer.
  A missing address or linked number is setup state, not channel availability.
  `whatsapp.linked` and `whatsapp.last4` state the authenticated person's own
  linked number, from the same read as GET `/api/v1/whatsapp/link`. The number
  belongs to the person, not to a Business. While `whatsapp.available` is false
  they are `false` and `null`.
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
  receipt object and no purchase amount, or a receipt that is complete or
  names its supplier and whose only rows are notices or statement periods,
  and `check_details` for an incomplete receipt with no amount that names no
  supplier RNC, NCF or e-NCF on `batch.receipt` (`receipt_requires_review`).
  A readable read with an
  amount a person can review is never refused: a fiscal bill (an NCF and a
  plain total on `batch.receipt`), a positive priced amount, or a positive
  receipt total or purchase row that names no currency. It becomes a review
  draft: a fiscal receipt that names no currency takes DOP by default, any
  other keeps the currency unknown. An incomplete receipt with no amount that
  names the supplier RNC, the NCF or the e-NCF, such as the top half of a long
  receipt, is never refused either: it becomes an open record with the amount
  unknown, which no accept takes until a person enters it. A read amount is parsed where it enters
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
  read carries none) and `subject_rnc` (the RNC the certificate names against
  the issuer's: another RNC is `failed` with `subject_rnc_differs`; people sign
  for their company, so a certificate that names a person, by cédula or another
  document, is `not_checked` with `subject_names_no_rnc`). Caps on certificate,
  signature and SignedInfo size, one signature and one enveloped reference are
  read before any canonicalization; RSA with SHA-256 only, so SHA-1 and any
  other key or algorithm are `not_checked`, never trusted. So are an exclusive
  canonicalization with a prefix list and a second canonicalization of the same
  reference (`unsupported_transform`). Nesting past 32 levels, a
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
  or the buyer RNC on a Venta and on a B11 or E41 the Business issued,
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
  RNC (on a Venta its buyer RNC, the client's, and on a B11 or E41 the Business
  issued its buyer RNC, the seller's) and its total (only for a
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
  search hit include the same nullable `title`, including before a draft exists.
  `title_is_file_name` is true only when that title comes from the original file
  name rather than a counterparty; dossiers use the same rule.
  `version` is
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
  incomplete receipt has no amount and names no supplier RNC, NCF or e-NCF),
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
  rebuild occurs and originals remain retained. Requests for the same image
  share one rebuild. One process rebuilds at most two images at once, and opens
  at most six stored files at once for one person across this route, `/preview`
  and the held-file preview; the next one waits its turn without an error. An
  unread image that cannot be rebuilt keeps that answer as a failed read does
  (`needs_attention` and its `error_code`) and is not tried again. An image that
  uses all the CPU time a rebuild gets is such an image (`invalid_document`). A
  server fault or a rebuild that ran out of elapsed time is not kept.
  These rules also apply to previews and export attachments.
  Responses use attachment, `no-store` and `nosniff` headers after existing
  authorization checks. Missing or unreadable image copies return 422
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
  whose last read ended on a code no other read follows (`NEVER_READ_AGAIN` in
  `failures.py`: a file that cannot be read, a cut-off answer, or a stored copy
  that is gone) is 422 with that code: nothing is queued and its `error_code` stays. It queues preparation as an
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
  `dgii_file_form` always answers `"606"` for Compras, `"607"` for Ventas,
  or null otherwise, without waiting for preview counts. The deprecated
  `dgii_export_form` remains `"606"` for Compras and null otherwise, only for
  tabs opened before deploy.
  `matching_count`, `page_count` and totals cover all matches before slicing.
  A page above the last is empty with unchanged counts. Sorting is report date
  descending, then stable row ID ascending, with unknown dates last. No query
  parameters or extra body/filter fields are accepted (422).

  Registros resolves `filters.q` (at most 512 characters) to expense and venta
  activity IDs using the same Business search index matcher as grouped
  `GET /api/v1/business/search`. A blank query does not restrict those IDs.
  The report and the «Lo que ves» preview and file apply the same text query;
  Formato DGII ignores it. Original text, private messages and OCR are not
  searched. Structured groups combine with
  AND; each multiselect combines with OR. `record_families` accepts `sale` and
  `purchase`. Omitted or empty selections leave the type unrestricted, so server
  callers receive both types. The Registros screen selects one type explicitly,
  defaulting to `["purchase"]`, and normalizes old empty or both-type selections
  to that screen default. Its selected type scopes the table, all six cards,
  expanded Total and export. Malformed or unknown values are rejected.
  `record_families`, `review_stages` and `expense_types` pick from closed sets.
  A repeated value counts once, in the order it came, in requests and in stored
  views, so each list holds no more values than its set has.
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
  `review_stages` (`needs_review`, `needs_fiscal_data`, `ready_for_export`),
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
  never lists: a sale, a Personal record the accountant did not admit, a
  purchase the owner said has no comprobante, or a purchase on a consumer
  comprobante (B02 or E32, `purchase_review.kept_off_606_purchase`). The
  «Lo que ves» file writes `No aplica` for both answers of such a row. An answer written in Bandeja or on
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
  number prefix, `no_comprobante` for a record marked sin comprobante
  (`facts.is_sin_comprobante`), or `unknown`, not legal acceptance.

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
  inclusive in that currency's precision. Spaces around an amount and zeros
  before it are removed, and the rest holds up to 40 characters. They compare original gross magnitude,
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
  the full ordered list of reason keys. `readiness` delegates to
  `dgii_export.LineAssessment`, the owner of data completeness, export
  eligibility and the separate credit adjustment verdict. Every
  row also needs the answers its form asks of a person, by one rule,
  `dgii_line.unanswered`: a purchase its Tipo de gasto (`expense_type_missing`),
  Forma de pago (`payment_method_missing`) and an amount in Servicios or Bienes
  (`billed_amount_zero`, when both are null), a sale its Tipo de ingreso
  (`income_type_missing`) and Forma de pago (`payment_method_missing`, any 607
  payment bucket; a credit note needs none). Both sides read their assessment
  issues and workflow blockers. Currency conversion does not make a row
  incomplete, and a sale excluded from 607 detail owes no 607 answer. When a
  607 line needs a client, the Business's own RNC or cédula does not count as
  the buyer; that line is held with `missing_rnc`. A 607 amount or payment
  total conflict names `amounts_mismatch`. Every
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
  follow in the assessment's blocker-table order; repeated reasons appear once.
  The `possible_duplicate` blocker (a repeated read) yields its own word,
  `duplicate`; `duplicate_document` stays the fiscal number already
  recorded.
  Unmapped blockers yield `detail_missing` and log a warning. Technical failures
  also yield `detail_missing`, except when a readable purchase credit with
  an unknown adjustment already has a named fiscal reason. This exception
  does not change `technical_state`. A credit adjustment can be known even
  if the 606 ITBIS ceiling holds its line. Blocker rows and rows downloaded in the retired
  DGII TXT receive the current verdict; export history cannot make missing data ready. Rows excluded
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
  A line in `business_dgii_export_lines`, written by a download of the retired
  DGII TXT, changes nothing in this answer: the row shows the stage, fiscal
  data and `export_line` of its current verdict. There is no `exported` stage.
  The server drops `awaiting_approval` and `exported` from `review_stages` on
  read, so a saved view that names one keeps its other stages; any other
  unknown stage is refused.
  Processing, unsettled approval or unavailable evidence uses a separate
  `technical_state` and null stage; failed evidence never becomes empty readiness.
  Missing tax identity or generic document subtype alone creates no human task.

  All-match totals partition by nullable currency, semantic `basis` and economic
  `kind`. `recorded_activity_amount` follows Money's canonical positive magnitudes
  and role, including refunds and owner-funded expenses. `proposed_activity_amount`
  is unrecorded work, never cash. `document_gross_amount` is original document
  gross excluding credit notes;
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
  applies to every admitted matching record. A sale's ITBIS is the ITBIS it
  charges. A purchase's is the ITBIS it lets the Business credit
  (`document_money.creditable_itbis`): a known zero for a purchase marked sin
  comprobante or on a consumer comprobante (B02, E32), whose ITBIS the 606
  cannot credit. The same purchase adds its whole total to
  `document_net_amount` (`document_money.purchase_cost`), so Registros and
  the month close count one purchase the same. Each row's own `itbis_amount`
  and `net_amount` still show what the document prints. Goods/services apply only where
  the existing `dgii_606` projection is non-null: an admitted purchase not
  explicitly sin comprobante and not on a consumer comprobante, even if its
  declaration or amount is missing.
  Sales have no goods/services fields and contribute to neither denominator.
  A metric with no applicable records has no entry; an empty result has no
  fiscal totals. Currency eligibility for a DGII line does not remove foreign
  purchases from their own currency's coverage.

  A purchase adds up when it has Servicios or Bienes and the two, a blank one
  as zero, are within 0.01 (inclusive) of its net after discount. The 606
  export uses the same comparison (`billed_is_net` in `dgii_validation.py`),
  separately from the strict cap on a typed side. In a purchase that adds up, a
  blank side is a known zero: it adds no money and no `unknown_count`, and
  stays out of `populated_count`. In a purchase that does not add up, each
  side increments `unknown_count`, so neither total is complete. A typed side
  still adds its amount to `known_amount_minor`; a blank one adds nothing.
  ITBIS does not take this rule.

  `known_amount_minor` is the exact signed sum of known effects, with decimal
  `known_amount` for display. Missing ITBIS, the sides of a purchase that does
  not add up, unknown currency/family, or unknown effects increment
  `unknown_count`; unsupported effects increment `unsupported_count`. Bienes
  and Servicios amounts that need more precision in a two-decimal currency
  round half up to cents before the exact minor-unit parser. At other currency
  scales, only redundant zeros may be removed; an unrepresentable value
  increments `unsupported_count` without failing the query. Document totals,
  including Compras sin ITBIS and Inicio Gastos, use the currency's minor units,
  rounded half up. The 606 file writes monetary cells half up to cents from
  the saved facts and declaration. These conversions do not rewrite read
  values or relax the two-decimal limit on hand-entered fiscal amounts.
  `complete` requires both counts to be zero, otherwise
  final `amount_minor` and `amount` are null. A goods or services total
  is a complete zero only when every purchase it covers adds up. Coverage counts field presence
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
  `dgii` counts by the tab and period only, whatever the other filters say.
  `form` is `606` for Compras or `607` for Ventas, `currency` the form's one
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
  Ventas retains E-series and below-threshold B02 sales in the table but
  neither adds a 607 detail line nor counts toward pending or Revisar.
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
  An unnamed Business uses the localized default. A Business with an RNC or
  cédula has its digits after the name, as in
  `Café Unión - 132764196 - Compras 2026-11 - Registros - 2026-12-01 0915.xlsx`.
  The digits are the ones the export checks the 606 lines against. The period uses `YYYY-MM`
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
  `business_export_column_unavailable`.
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
  come from `dgii_export.line_values`. The 607 has 23 columns in annex
  order. Fecha Comprobante and Fecha de Retención each use one AAAAMMDD
  text cell. Codes and fiscal identities are text; money cells are numeric.
  A cell that starts with `=`, `+`, `-` or `@` is text in both formats
  (a quote prefix in Excel, a leading `'` in CSV). In a CSV the same `'` goes
  after a `;`, a tab or a `|` that one of the four follows, and after a line
  break that `=` or `@` follows. A plain signed number or phone, and a line that
  starts with `-` or `+`, stay as typed. `src/argus/domain/business/export.py`
  owns both rules, for this file and for the handover package:
  `spreadsheet_text` for the start of a cell and `spreadsheet_cell` for a CSV.
  The grant is checked again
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
  no period, page, result, count, fingerprint or authority. Create and update drop
  a sent `filters.period`, a read ignores one still stored, and no answer has one
  (#2918). Open by submitting the returned recipe with the period on screen to the
  query endpoint: current results at page 1. Deleting an actor removes preferences
  and retry metadata only, without changing financial data or custody.
  One person keeps up to 50 views in one Business (`MAX_VIEWS` in
  `reporting_views.py`). One more is 422 `business_report_too_large` and stores
  nothing. Views stored before the limit still list, open, change and delete.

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
  its request's. Every answer also names the backend default layout as
  `default_presentation`, whatever the request asked, so the web can tell the
  default table from a saved view without inventing defaults (#2918). Every
  answer also carries `columns`: each column the request's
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
  type, net amount, ITBIS, total and stage. `stage` is empty on a clean row
  (`ready` true) and flags a row with gaps. The table export writes Faltan
  datos on a row with gaps and leaves a clean row's cell empty. The name,
  fiscal number, note, attachment and payment form are hidden by default.
  Expense type and payment form are offered and rendered only on Compras.
  Stored and posted layouts drop `family`, `currency`, `missing` and `funding`
  from the order and hidden keys. `hidden` can name any column, but every table keeps
  one column shown: a layout is a 422 when it leaves a family's table, in any
  country, with no shown column. Hiding every column does that, and so does
  showing only expense type or payment form, which Ventas does not offer. The
  web reads each column's `families` to keep the person from asking for such a
  layout. The first shown
  column is the one the web freezes on the left. The `counterparty_id`
  column shows the row's `counterparty_id`: the RNC or cédula as saved, its
  digits, a wrong one included. The web draws a 9- or 11-digit one with the
  DGII's hyphens and the file writes the digits. `counterparty_key` is the
  normalized identity, null for a number of neither length, that groups and
  filters by supplier. A saved
  presentation
  from before the 606 columns is read as current: `category` becomes `expense_type`
  in place, and `payment_form` joins the order after it, hidden. `category` is no
  longer a table column. `fiscal_number` is the NCF or e-CF as saved, a
  malformed one included: the status column names what is wrong with either
  number. ITBIS uses the row currency;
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
  `ready_for_export` and `export_lines` counts from the authorized
  projection. `needs_fiscal_data` counts rows whose current `fiscal_data` is
  `missing`, matching every table filter, including search, fiscal choice and
  legacy review stages, before pagination. The Faltan datos card renders `not_ready`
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
  and `download_available` for the current viewer. `attachment_count` counts only
  linked supporting files with retained content, not the original document or its parts.
  Evidence stays linked when its stored content is missing.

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
  The upload counts in the person's receipt upload limits (429
  `document_rate_limited` with `Retry-After`) and waits for the same capture
  slots. Limits and `prepare` permission are checked before the body is read.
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
  receipt lists (`/business/receipts`, both views), search, the Bandeja and
  overview counts and the updates feed leave its upload out, and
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

- GET `/api/v1/business/search?q` returns `{groups: SearchGroup[]}` from the
  Business search index (`public.business_search_index`, `docs/DATA_MODEL.md`).
  `q` is 1 to 512 characters. `business_search.parse` decides what `q` means
  (its words, its digits and its amount), and the SQL fold
  `argus_private.business_search_fold` decides what matches. A word under three
  letters matches nothing. Search covers only the Business in the request, by
  the same access check as every Business read.
  - A group is `{kind, total, rows}`, one for each kind with a match, in this
    order: `expenses`, `ventas`, `documents`, `accounts`, `email_deliveries`,
    `email_senders`. `total` counts every match of the kind. `rows` holds the
    first 5, newest first by date, then by arrival. A document whose record
    (expense or venta) is also a match in the returned kinds is left out,
    because the record opens it. Optional `scope=bandeja` restricts grouped search
    to documents, email deliveries and sender rules; it keeps matching accepted
    documents because their records are outside that scope.
    The web names each group and badge (`documents` is «Documentos»). A group
    offers a list filter only if that list's match read returns IDs of its kind.
    Sender rules stay in scoped Bandeja search without a group filter.
  - Email deliveries are found only while email receiving is on, and only those
    the member may read (a member who manages reads all of them; anyone else
    reads only the mail sent from their own account address). Sender rules are
    found only by a member who holds `manage`.
  - A row is `{id, kind, title, label, amount, currency, date, received_at,
    dgii_606, media_type, note_snippet, receipt_id, draft_id, expense_id}`. The index gives
    `amount` (a decimal string, a record's always positive), `currency`, `date`
    (the day it happened), `received_at` (documents and email deliveries) and
    the ids that open it. The rest is read at answer time for the rows shown
    only, from each fact's owner: `title` through `record_title` for an expense,
    a venta or a document (an expense no draft recorded takes the note it was
    entered with), the stored name for an account, an email (its subject) and a
    sender rule; `label` is the Bandeja label of a document, as the Bandeja
    shows it now, so a label that moves with the clock (a read in progress)
    moves here too; `dgii_606` is the value the Registros row of the approved
    record carries (an expense, a venta, or a document's `expense_id`), null for
    anything else. `media_type` is the stored type of the available original
    for a document or linked receipt, otherwise null. It is read in the same
    batch for the rows shown, not indexed or inferred from the filename. The
    number of reads never grows with the number of matches.
  - `note_snippet` is null unless the words matched the record's current note
    (`resolution.current_note`). Then it is `{text, highlights: [{start,
    end}]}`: `text` is the whole note as written (500 characters at most) and
    each highlight gives character offsets into it (Unicode code points, `end`
    exclusive), so an accent, a ñ or a decomposed letter never moves an offset.
    The words a person typed to start a document are never searched.
  - There are no per-kind lists, cursors or paging. A Business without the
    Postgres record store has no index and answers `{groups: []}`.
- GET `/api/v1/business/search/matches?q&list` returns all matching IDs for
  one list, using the grouped search matcher and its Business and email read
  permissions, with no five-row cap, cursor or paging. The query is 1 to 512
  characters. `list=bandeja` returns `{documents, email_deliveries}`;
  `list=registros` returns `{expenses, ventas}`. Each field is an array of
  IDs, empty when the kind is unavailable or has no matches. A document remains
  a match even when its expense or sale also matches; only the palette hides
  the duplicate. The lists keep
  their normal tab and structured filters. Standalone typed notes stay visible
  in Bandeja without a query but do not match search. An attachment that is only
  a supporting file does not contribute its filename or content to the index.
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
suppresses unsent notices for that close instant. Close, reopen and transfer
commands are never refused over mail. In 24 hours, one Business sends one person
each kind of notice once, and an ownership request up to 5 times, because the
link in that email is the only way to answer the request. Only a sent notice
counts, so a failed one never holds back the next. Person departure removes their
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
every recorded day, from the earliest recorded or drafted day through today. An
open draft whose date is outside the range the app accepts does not move them.
A Business with no record has none. This handover is the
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
