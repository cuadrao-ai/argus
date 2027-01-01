# ARCHITECTURE.md

## Existing Runtime Architecture and Technical Contracts

**Status:** Active | **Alpha Architecture v1 Locked**
**Audience:** Engineers, AI agents, founders
**Purpose:** Define the existing runtime's technical boundaries and intended contracts. The [MVEE](specs/argus-minimum-viable-ecosystem-experience.md) owns product experience. New financial-record, ingestion and native-client architecture remains to be designed through explicit scoped work.

> [!IMPORTANT]
> **Locked Status**: No structural architecture shifts (service ownership changes or protocol swaps) are allowed without explicit approval. Additive refinements and implementation detail documentation are permitted.

> [!NOTE]
> This document contains both existing system descriptions and intended runtime contracts. Check code and release evidence for availability. Resolve a concrete discrepancy in the assigned scope; this document does not select the architecture of the new ecosystem or authorize an unrelated migration.

---

# 1. Architecture Philosophy

The investing chat and backtest engine are retired. Current services follow these principles:

- Simplicity and speed are favored over premature complexity.
- Systems should be modular enough to evolve without rewrites.
- Launch speed matters more than theoretical perfection.

---

# 2. Core Technical Principles

## Single Source of Truth

Persistent user and product state must live in one canonical system.

## Stateless Compute

APIs, AI orchestration, and execution workers should remain stateless whenever possible.

## Clear Boundaries

Each service must have a narrow responsibility.

## Contract Driven Development

Frontend and backend should integrate through explicit API contracts.

## Async Where Valuable

Use streaming or jobs only where they materially improve UX.

## Replace Complexity with Iteration

Prefer simpler architecture that can ship now.

## Document draft and preparation ownership

The default-off document lane follows the [capture contract](API_CONTRACT.md#document-capture-preparation-and-review).
`DocumentsService` saves supported source bytes and a draft in the existing
`financial_document_extractions` store before model work. The statement connection
ID is the shared identity for later Chat and Plan entry points. Source retention,
preparation state, observations and candidate delivery share that owner.

FastAPI background tasks dispatch persisted preparation intent. Connection leases
and draft versions fence work; interrupted in-flight attempts require explicit
recovery instead of automatic model retries. Prepared candidates enter existing
reconciliation. Retained observations and receipt itemization remain review data,
and only reconciliation confirmation through MoneyService writes financial activity.
Plan proposals grant no sharing or authority to change plan currency. No separate
ledger, draft store, OCR vendor or conversational runtime is introduced.

## Business toast ownership

`foundation/toasts.ts` owns the deck, deduplication, clocks and scope. The one
`ToastViewport` at the Business root owns rendering, placement, motion, gestures
and announcements. The workspace and dossier supply mounted paint hosts, not
toast placement. The viewport moves one stable portal between them so local
menus paint above it without clearing a result or restarting its clock.
`foundation/toast-outcomes.ts` owns gone results, undo failures and the revision scope shared by marks and unlinks. Gone uses the server answer for the open id, never a list. The dossier clears the scope when the revision leaves.
The upload island still owns work in progress and its failures. Export completion belongs to the Registros toast; close-dialog downloads speak in their rows. A failed action
with its place still visible speaks there; only an action with no place left
uses an error toast.

## Cuadrao action and integration principles

These principles constrain future assigned Cuadrao contracts. They do not declare
new APIs, business services or a replacement chat runtime implemented.

Screens, chat, jobs and external tools use the same canonical record and action
owners. A model can propose or explain an action. Validated domain services own
financial calculations, authorization and durable writes.

An approval applies to the reviewed revision, destination and action. Execution
rechecks current permissions and rejects a changed basis. Duplicate delivery
must not repeat a financial effect. An uncertain external result requires
reconciliation before resubmission, not a blind retry. Endpoint payloads and
idempotency behavior remain with the assigned [API contract](API_CONTRACT.md).

Fiscal integration follows the [partner-first decision](specs/argus-decision-log.md#fiscal-route).
Cuadrao-owned fiscal tooling remains a parallel direction. Canonical records and
business rules stay independent of provider adapters, so replacing a provider
does not replace the customer's records. This neither chooses the provider nor
authorizes live fiscal issuance. Regulatory eligibility and signing authority
need separate evidence for the selected route.

The blueprint's entities, queues, MCP tools and runtime mechanisms remain
proposals until their scoped technical contracts are approved. Its diagrams do
not authorize another active chat brain or decide Cuadrao's future agent runtime.

## Cuadrao reuse decisions

Founder-aligned October 4, 2026. Reuse the existing foundations below. This is
implementation direction, not proof of connected availability or permission to
enable a provider. [#826](https://github.com/lagarcess/argus/issues/826) owns the
bounded runtime contract and its migration plan.

| Foundation | Direction | What remains to deliver |
| --- | --- | --- |
| Render Workflows | Proposed import and export tasks are separate from the retired backtest engine. Receipt reads run in a plain background worker instead, as recorded below. | Separate task families, persisted product state, duplicate-safe effects, bounded retries and recovery after interruption. This extension is not already delivered. |
| LangGraph | Start from the existing orchestration and checkpointing foundation. | Define Cuadrao's state and action contract. Preserve the active Argus runtime until its authorized transition; do not start a second chat brain per client. |
| On-demand context injection | Retrieve the permitted records and memories needed for the current request. | Resolve retrieved IDs through current authorization and canonical records before model dispatch. Define bounded context selection and stale/deleted/revoked-result handling; similarity is not authority or financial truth. |
| Supabase and financial services | Keep identity, storage and canonical financial operations under existing owners. | Complete the approved space contract and share the same actions across manual and conversational entry points. |
| OpenRouter, Perplexity and Grok voice | Retain the [selected provider direction](specs/argus-decision-log.md#ai-providers). | Connect only assigned capabilities with shared consent and server-side credentials. Voice selection does not settle first-release inclusion. |
| Resend and Apple push | Keep Resend for approved email uses; use direct APNs for iOS push. | Deliver the assigned inbox/push journey with private payloads. Email templates do not expand consumer Updates or retired invitation channels. |

React Email and react-pdf are candidates for their assigned template and business
PDF work, not new consumer launch dependencies. Specialist OCR needs evidence of
lower total correction effort and cost against the existing vision path.

Founder-locked clarification, October 4: LangGraph, scoped
on-demand context injection and Render Workflows are the starting stack for
Cuadrao's continuous agentic chat. Temporal, Inngest, Trigger.dev and Novu are
not additional launch dependencies. Evaluate a replacement or addition only
against a demonstrated unmet requirement in the assigned slice, including
recovery, approval waits or scheduling. Braintrust is optional evaluation and
tracing tooling; quality evaluation remains required without selecting it.
Reconcile any external trace content and retention before transmitting user data.
This lock does not authorize provider activation or a new runtime. No library license or copied application-code rights are established
by this reuse map.

Founder decision, November 1, 2026: receipt reads leave the API for a plain
background worker, `python -m workflows.document_worker`, which pulls from
Postgres. The unmet requirement is a concurrency cap: a Render Workflow starts
every run it is given and has no cap setting, so a burst of reads would need a
gate in the API. The worker holds one setting for reads at once. It is the only
reader: the API never runs one. The measurements and the order of
work live in [the receipt intake architecture](specs/cuadrao-receipt-intake-architecture.md).

Retirement inventories describe old tasks and configuration, not blanket deletion
of these foundations. Before removal, name current callers, the replacement
owner, retained state and migration evidence. A retired backtest task does not
retire Render Workflows; a retired chat route does not authorize deletion of
checkpoints needed by its successor. Preserve current
behavior until its authorized transition and verify secret consumers before
revocation or renaming.

## Agent Quality

The engineering rules that keep AI work grounded in this architecture live once,
in `AGENTS.md` under "Codebase rules" and "Checks". Do not restate them here (a
second copy drifts). This doc only adds architecture-specific emphasis: durable
facts come from product records, engine outputs, and provider-backed validation.
LLMs interpret and voice; they do not own truth.

---

# 3. Existing Client Surfaces

### Settings

Preferences (language saved to the account, theme kept in the browser),
feedback, account actions.

---

# 4. High-Level System Topology

```text
Client (Next.js Web/PWA)
        |
        v
Frontend App Shell (argus-app / Render web service today)
        |
        v
API Control Plane (argus-api / FastAPI / Render)
        |
        +--> Supabase (Auth + Postgres + Storage)
        |
        +--> OpenRouter (LLM)
```

**Later Optional:**
- **Static/CDN Frontend Delivery**: only after a route/auth audit proves the app
  experience and authorization model remain intact.
---
# 5. Frontend Architecture

## Existing Alpha web surface

The public website is built from `marketing/` and the signed-in Business web
app from `web/`. The personal mobile apps are archived. Personal finance, source setup,
sync and shared plan routes and beta invites are retired. The API retains
cleanup of stored rows for account erasure, which also revokes a stored mailbox
grant.

**Chosen because:**

- Fastest route to market
- Easiest iteration loop
- Shared codebase
- Mobile-accessible enough for alpha

## Approved Platform Direction

**Founder-locked September 26, 2026.** This section owns the interface stack
decision; other product and agent documents link here.

| Platform | Selected interface stack |
| --- | --- |
| iOS | Swift + SwiftUI, with UIKit where a component requires it |
| Android | Kotlin + Jetpack Compose, with Android Views where a component requires it |
| Web/PWA | Retain and evolve the existing Next.js + React + TypeScript app |

Mobile interfaces are platform-native implementations, not PWA/WebView shells.
React Native is not the selected mobile framework. Preserve the Argus visual
identity and product behavior while respecting each platform's navigation,
gestures, keyboard behavior, accessibility, and device capabilities.

All clients use the same Argus backend and canonical financial records,
permissions, calculations, and conversational runtime. Extend the existing
backend through shared contracts; do not create an independent financial or
chat truth for each interface. Existing web UI code does not automatically
become native UI; carry forward its design and behavior through explicit
native implementation and verification.

The founder accepts separate interface implementation and maintenance to gain
direct platform integration and control over interaction quality. Coordinated
agents may implement against shared specifications and acceptance criteria;
agent capacity does not replace device testing or integration review. Judge
quality on representative devices, including affordable and midrange Android
phones, rather than assuming the chosen framework guarantees performance.

This locks the platform stacks, not a new service topology or implementation
assignment. Client/API contracts, native authentication and guest continuity,
local storage/offline synchronization, device integrations, supported OS/device
ranges, financial-record design, ownership/task breakdown, and
rollout order still require scoped technical definition. No runtime, feature
gate, or production deployment changes are made by this decision.

### Voice and chart direction

**Founder-locked September 28, 2026.** This section owns provider and chart
library direction; [MVEE voice](specs/argus-minimum-viable-ecosystem-experience.md#43-speak-to-argus)
owns the experience. These are implementation choices to validate, not shipped
integrations or an authorization for paid calls or deployment.

- **Voice:** xAI is the selected provider direction for dictation, transcription
  and full spoken conversation. The proposed integration path is xAI streaming
  speech-to-text → existing Argus runtime → xAI streaming text-to-speech.
  LangGraph remains the single conversational owner; financial drafts,
  confirmation, permissions and durable records keep their existing owners.
  Direct speech-to-speech orchestration requires a bounded architecture review
  before adoption. The hosted Voice Agent Builder's separate reasoning,
  knowledge store and recording defaults are not adopted by this decision.
- **Charts:** Swift Charts for iOS, Vico as the Android Compose candidate to
  validate, and retained TradingView Lightweight Charts for web. Do not add a
  React Native stack for charting. Validate one representative financial chart
  before committing library versions or spreading the implementation.
- **Shared chart contract:** consume the same canonical series, units, dates,
  projection/actual distinction and missing-data semantics. Clients render and
  select points; they must not reconstruct financial calculations independently.
  Use a stable date/value readout, responsive scrubbing and restrained styling.
  Preserve actual jumps, gaps and flat periods rather than smoothing away facts.
- **Acceptance still required:** spoken Dominican Spanish and English, language
  switching, amounts and corrections, interruption/cancellation, disconnection,
  transcript/card consistency, privacy modes, retention and cost. Charts need
  scrolling/gesture coexistence, accessibility, theme and representative-device
  performance checks. Exact API contracts, credentials, versions, OS ranges and
  rollout remain scoped implementation work.

Sources checked September 28, 2026: [xAI voice APIs](https://docs.x.ai/developers/rest-api-reference/inference/voice),
[Voice Agent Builder](https://x.ai/news/grok-voice-agent-builder),
[Swift Charts interaction](https://developer.apple.com/videos/play/wwdc2023/10037/),
[Vico](https://github.com/patrykandpatrick/vico), and
[Lightweight Charts](https://github.com/tradingview/lightweight-charts).

## Frontend Responsibilities

- Optimistic interactions
- Auth flows
- Surface navigation
- Settings/preferences
- Local UI state

## Web data cache

The Business web app keeps one read cache per signed-in person and browser
session. `web/lib/read-cache.ts` owns it. The workspace provider in
`web/components/business-app/BusinessWorkspace.tsx` makes it and hands it to
the screens. No screen keeps its own copy of server data between visits.

- **Key.** Each key starts with its scope: the chosen Business's grant, or the
  person for what follows no Business (the WhatsApp link and its held files).
  The data source the screen reads through comes next, so sample data never
  answers for live data. The rest is the request's own parts: period, filters,
  page, and the language where the answer depends on it.
- **Clearing.** The cache keeps nothing once the browser session changes (sign
  out, another account). It empties when the workspace loses access to a
  Business or shows a closed one. A write ends in the workspace's `changed`,
  which names what it changed (`lists`, `totals`, `record`, `notes` or `setup`,
  `web/components/business-app/workspace-changes.ts`), so only the reads that
  show those facts ask again (#2633). A change to the Business itself and a
  retry after a failure end in `reload`, which reads the whole workspace again.
  Both drop what every Business kept before the write, since a write can
  finish after a switch. A write keeps its own answer after that drop. A saved
  upload announces nothing; the upload queue announces `lists` and `setup` once
  it drains.
- **Freshness.** A screen shown again draws what it kept at once and asks the
  server again quietly; the answer replaces what it drew. The Bandeja follows
  the receipts change check instead: once a check has answered since its rows
  were read, and the list version it holds is still theirs, it is not read
  again. A write that names `lists` runs that check at once and drops a check
  that began before it; the check runs every 5 s while files upload, as while
  a read runs (`useReceiptInboxRefresh.ts`). Publishing a new DGII registry
  moves that same version using the live table's storage identity, without
  scanning registry rows. That invalidates kept 606 supplier warnings at the
  next change check. A write made on kept data wins over a read that was
  already out. Kept money and statuses are never final: the server answer
  replaces them, or the screen shows its usual failure.
- **Off features.** A switched-off feature reads nothing and draws nothing it
  kept.
- **The dossier works from the rows it holds (#2676).** A prepared Bandeja row
  already names its draft, version and seen cursor (`bandeja_group`,
  `activity`), so opening it reads the dossier and the preview together and no
  record detail. A row being read, or with no draft, still opens through
  `GET /business/receipts/{id}`. Once a record is on screen, the next and the
  previous record's dossier go into this cache and their previews into
  `web/lib/receipt-preview-cache.ts`, which keeps previews in memory for the
  browser session, since a stored file never changes under its id. The jump
  card lists the run from the rows the workspace holds. Aceptar y siguiente
  opens the next waiting row at once and lets the approval finish in
  `dossier/background-accepts.ts`; the rows keep the server's label until the
  change check brings its answer, and an approval the server did not record is
  named on the open record with a way back to it.

# 6. Backend API Architecture

## Primary Role

Thin orchestration layer.

The backend should coordinate systems, not become monolithic business chaos.

## Responsibilities

- Validate auth/session
- Route requests
- Persist data
- Call LLM provider
- Enforce quotas (Usage Counters)
- Enforce rate limits
- Expose clean APIs

## Non-Goals

- Rendering UI logic
- Storing long-term state in memory
- Becoming deeply stateful

## How a request is identified

Every signed-in route depends on `current_user` in
`src/argus/api/dependencies.py`. `POST /api/v1/account/delete` depends on
`deletion_requester` in `src/argus/api/account_deletion_auth.py`. Both run the
same steps and differ only in the door they pass.

1. **Token.** `AccessTokenVerifier` in `src/argus/api/access_tokens.py` checks
   the token locally against the project's published key set, the JWKS
   document under the issuer. It keeps the key set for 10 minutes. The published key decides the algorithm, and only ES256 and RS256
   keys are used, so an HS256 or unsigned token is refused before any key
   lookup. The token must carry `exp` (30 seconds of leeway), `sub` and
   `session_id`, the issuer (`SUPABASE_URL` followed by `/auth/v1`) and the
   audience `authenticated`. An unknown key ID fetches the key set once more, then
   waits 30 seconds before the next fetch. When the key set cannot be fetched
   and none is cached, the token is refused with `401`. `SupabaseGateway.from_env`
   builds the verifier from `SUPABASE_URL` and logs the expected issuer at startup.
2. **Account facts.** `read_account_facts` in `src/argus/api/request_identity.py`
   reads every account fact in one statement on the warm identity pool: the
   `auth.users` row (email, metadata, anonymous, `deleted_at`, `banned_until`),
   a live `auth.sessions` row for the token's session and user (`not_after` not
   passed), an account placeholder, a deletion run in flight, the
   `private_alpha_allowlist` row for the account's email (role and
   `disabled_at`), the `profiles` row, and, only while a Business invitation can
   admit someone, whether a Business admits the email. That Business rule is
   `admits_email_sql` in `src/argus/domain/business/memberships.py`, which the
   sign-in route reads too. When that read fails, the request answers
   `503 auth_session_verification_unavailable`.
   `src/argus/domain/account_facts.py` owns the facts that close an account. A
   WhatsApp sender link has no session, so it reads the same facts through
   `account_open_sql` there.
3. **Admission.** `judge` decides from the facts alone. A missing user, an ended
   session, a placeholder, or a soft-deleted or banned account is `401` with
   "Invalid or expired access token.". An anonymous account or one with no
   email is `401` with "A registered account is required.". A deletion run in
   flight is refused at every door except the deletion door, which admits the
   person so a retry resumes their own run. Then `admits` in
   `src/argus/api/account_access.py` applies the gate: open sign-up
   (`CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED`) refuses only a disabled row; closed,
   an active `admin`, `developer` or `user` row admits, and with
   `CUADRAO_BUSINESS_INVITE_ADMISSION_ENABLED` on a Business invitation or grant
   admits an email no disabled row refuses. Anyone else is `403
   private_alpha_access_required`. `standing`, from the same row, says whether
   the person may start a Business; `standing_account` reads it from the
   request's account context. Sign-up, sign-in and the ops probe have no
   account row yet, so `permanent_account_access_allowed` reads the allowlist
   and the Business itself and applies the same `admits`.
4. **Profile.** The profile comes from the same row. Only a first sign-in, with
   no row yet, runs the create path in `get_or_create_profile_for_auth_user`,
   whose insert ignores a duplicate so two first requests create one row.
   `profile_repair` writes only when the saved profile has no email, or when an
   admin or developer row finds a profile without `is_admin`.

A steady signed-in request is one database round trip. It never calls the
sign-in service's `/user` endpoint or PostgREST, and
`tests/test_request_identity_postgres.py` counts the statement and fails on any
other call. This design replaced the `/user` call, the separate
`auth.sessions` check (the old `auth_sessions` module), the allowlist and
profile reads through PostgREST, the deletion door's own HS256 and key-set
branches, and the API's `SUPABASE_JWT_SECRET`. The local stack signs with an
ES256 key that `scripts/qa/local_signing_key.py` writes once. `Server-Timing`
names the steps `auth-renew`, `auth-verify` and `auth-db`. It also names
`db-wait`, `db-connect` and `db-query` for the database pools, set by
`src/argus/domain/db_timing.py`.

## Cuadrao Business and intake surfaces

The same FastAPI service hosts Cuadrao Business. Its routes live in
`src/argus/api/routers/business_*.py` and its domain in
`src/argus/domain/business/`, including the DGII fiscal profile, 606/607 export
and month close. Request and response shapes for month close are in
[the month-close contract](contracts/business-month-close.md).

Receipts reach a Business space by upload, by email (`/business/email` and the
`/webhooks/resend` webhook in `routers/email_intake.py`) and by WhatsApp
(`/webhooks/whatsapp` and `/whatsapp` in `routers/whatsapp.py`, default off).
Each arrives as a saved document draft. A read waits on its draft's row until
the document worker takes it. The worker,
`python -m workflows.document_worker` (`src/argus/domain/ingestion/documents/worker.py`),
is the only reader, and it runs the sweep. The API records the read and never
starts, imports or wakes a reader, so a burst of reads cannot hold up its
health check. A read is recorded only for a Business, or for a held WhatsApp
file (`read_refusal` in `src/argus/domain/ingestion/documents/read_scope.py`,
asked by every dispatch and by the sweep before a first attempt). Each is
charged before the provider call: the Business read budget, or the held daily
cap. The archived Personal document routes are not mounted. Business receipt
reads, held-file access and saved-source erasure stay on their existing paths.
The pull gives a free slot to the person with the fewest active reads, then
the person waiting longest for a turn. Within that person the oldest receipt
comes first. A person uploading for several Businesses shares one turn order;
one person alone can fill the existing cap. Uploads retain the submitting
person even if reading is off; a new explicit read counts for its requester,
and a retry keeps that read's person. A document without a known requester
counts under its storage account. Time spent waiting for a retry is not a
turn. The pull owns dispatch and the last granted turn in one transaction;
the existing lease, preparation attempt and paid-call checks remain unchanged.

**Year check.** The reader often writes the wrong year. An issue date is a year
to check when the reader wrote it (origin `extracted`) and its day came round
again, in a later year, before the day, in America/Santo_Domingo, when the
record's first file or message arrived. December uploaded in January is not
checked. A year after the upload year is. A date from the QR or from a person is never checked.
Such a record stays out of Listos, in Por resolver with the reason
`check_details`. A single approval must name `check_details` and every other
gap in `accept_gaps`, and every gap must be confirmable. `year_suggestion` in
`src/argus/domain/business/bandeja_group.py` owns the rule. The dossier carries
its answer (`upload_year`, `year_to_check`, `year_suggestion`), and the review
calendar offers that date. The web compares no years.

### Bandeja

What the person sees lives in
[the Business web app design](../.agent/designs/cuadrao-business-app/DESIGN.md#bandeja).
The server decides the group and the label of every Bandeja row. The web
renders them and decides neither.

A passing failure of a workspace, directory, setup, notes or email reread does not
withdraw the last answer for the chosen Business. The workspace's held answer
names its grant and revision; a failed read with no answer still shows its
existing failure screen. Failed background reads ask again with the next
answered receipt-list check. A refusal withdraws the affected data at once.
The open invitation form follows the last directory permission; its menu
entry still waits for a ready directory.

`record_origins` in `src/argus/domain/business/record_origin.py` supplies the channel, sender, arrival, file name and size on receipt and dossier responses, including after a note save. A stored capture identifies a WhatsApp file even when the file was saved earlier.
The first file or message sets the arrival shown in Bandeja, the dossier and Inicio.
`record_title` in `src/argus/domain/business/receipts.py` names receipts, dossiers and saved records. Search uses the full reviewed name.

- **One label owner.** `bandeja_label()` in
  `src/argus/domain/business/bandeja_group.py` gives every row one label:
  `reading`, `cant_read`, `needs_attention`, `ready` or `accepted`. Every row
  carries the same `bandeja_group` shape: `group`, `reason`, `label`,
  `draft_id` and `version`. Three builders in the same file make it.
  `group_of` makes it for receipts, called from
  `src/argus/api/business_receipt_activity.py`. `note_group` makes it for typed
  notes, called from `src/argus/domain/business/actions/captures.py`.
  `email_group` makes it for emails, called from
  `src/argus/api/routers/email_intake.py`. The web reads the label only in
  `rowLabel` (`web/components/business-app/recepcion/reception-model.ts`).
- **The group picks the tab. The label picks the word.** The group is
  `attention`, `listo`, `reading`, `eliminados` or null. Por resolver lists
  `attention`, Listos lists `listo` and Eliminados lists `eliminados`. Todos
  lists every row except a deleted one. `inbox_counts` in
  `src/argus/domain/business/receipt_activity.py` counts by the same groups.
  `RULE` in `bandeja_group.py` decides between `listo` and `attention`. The
  label follows the group. `attention` gives `cant_read` or `needs_attention`
  by the reason, `reading` gives `reading` and `listo` gives `ready`. A row
  with no group gives `accepted` when it was accepted, and a deleted row has
  no label. A receipt that is being accepted is `listo` with no `draft_id` and
  no `version`, so a second approval cannot name it.
- **Read failure and read held.** `READ_FAILURES` in `bandeja_group.py` holds
  `unreadable`, `ai_unavailable`, `interrupted`, `outcome_unknown`,
  `source_unavailable`, `read_deadline_passed`, `answer_cut_off` and
  `not_a_receipt`. Each gives
  `cant_read` in the `attention` group. `READ_HELD` holds `read_budget_day`
  and `read_budget_month`. Each gives the group and the label `reading`, like a
  read that still runs, so a held row shows only on Todos.
  [The API contract](API_CONTRACT.md) says how each count treats a held row.
- **Read-limit resume.** `ReadResume` in `workflows/read_resume.py` reads a
  held receipt again with no person. It runs in the document worker's upkeep,
  beside the Eliminados purge (`workflows/document_worker.py`). The sweep calls
  it every 30 seconds by default, and it works at most once every 10 minutes
  (`RESUME_EVERY`). A pass takes the receipts refused before `window_start` in
  `src/argus/domain/business/read_budget.py`, which is the start of the
  current Santo Domingo day or month. It queues each one through the path that
  "Leer de nuevo" uses. That path is `DocumentsService.queue` under the owner's
  reading setting, then `dispatch_preparation`. The pass sends
  `expected_version`, so it leaves alone a receipt that moved after the pass
  chose it, and two workers queue one receipt once. While extraction is off,
  the pass does nothing. The idle cost is one query every 10 minutes per worker
  against an empty partial index, plus the log line
  `Refused reads resumed due={} requeued={}`. The limits and the index live in
  [the data model](DATA_MODEL.md#business-read-budget).
- **Enviado por.** `SentBy` in `src/argus/domain/business/sent_by.py` is the
  one sender shape for every channel: `id`, `kind` (`member`, `email` or
  `whatsapp`), `person`, `address` and `phone_last4`. A sender carries only the
  field its kind names. Ids are `member:<user>`, `email:<address>` and
  `whatsapp:<link id>`, so one sender has one id on every row.
  `receipt_senders` gives each receipt its sender. A web upload gets the
  member on the first applied `receipt_upload` row. An email gets the sender
  of the earliest delivery that brought it. WhatsApp gets the member linked to
  the sending number, or its last four digits when the member has no name. A typed note
  sends its author (`member_sender`), and an email delivery sends its sender
  (`email_sender`). The web words a sender only in `sentByName`
  (`web/lib/sent-by.ts`), and the filter keys on `sent_by.id`.
- **Typed notes switch.** `business_typed_notes_enabled()` in
  `src/argus/domain/business/config.py` reads
  `CUADRAO_BUSINESS_TYPED_NOTES_ENABLED`, which is off by default. While it is
  off, `capture_note` in `src/argus/api/routers/business_manual.py` refuses a
  note that starts a draft with 404 `business_typed_notes_unavailable`, before
  it stores anything. A note on an existing draft is not refused.
  `GET /business/workspace` reports the switch as `typed_notes_available`.
  `ReceiptIntakeDialog.tsx` reads it through `businessTypedNotesAvailable` in
  `web/lib/business-api.ts`. Notes saved before still list.
- **Several purchases in one file.** The receipt count on the stored read
  identifies parents, only under the default-off
  `CUADRAO_BUSINESS_RECEIPT_DOCUMENTS_ENABLED` switch. Legacy reads have no
  count and do not become parents. While off, listing, counts and receipt
  preparation keep their existing behavior. The receipt projection lists the
  parent before the first creation, and only its children afterward. Each
  child's row and seen state key on the draft and use the original arrival.
  `group_of` and `inbox_counts` still own standing and counts.
- **Shared source lifetime.** Only links from one parent and its children
  authorize shared-source behavior. An unrelated shared link still refuses.
  A child is deleted or restored at its own draft. The parent has no
  stand-alone deleted row or restore. It follows the last child through
  soft deletion, restore and purge. The existing purge pass removes the
  original only after nothing live or restorable needs it.

- **Two files as one receipt.** `business_receipt_parts_enabled()` in
  `src/argus/domain/business/config.py` reads
  `CUADRAO_BUSINESS_RECEIPT_PARTS_ENABLED`, which is off by default. While it is
  off, the router `src/argus/api/routers/business_parts.py` answers every part
  write with 404 `business_receipt_parts_unavailable`, and
  `GET /business/workspace` reports `receipt_parts_available: false`.
  - **Which records join.** `joinable` in
    `src/argus/domain/business/actions/parts.py` is the one guard. The list
    (`join_available`), the dossier (`add_part_available`) and both commands
    call it. `separable` and `may_read_again` in the same file own the other
    two answers. The web never decides: `ReceptionPreview.tsx` draws the Por
    resolver column while `businessReceiptPartsAvailable` in
    `web/lib/business-api.ts` is true, and a box only on a row whose
    `join_available` is true.
  - **One read of both files.** A join leaves each file's own read as it is.
    The second file's row holds the one read of the pair in `pair_read`
    (`store_postgres.py` and `store.py` under
    `src/argus/domain/ingestion/documents/`). `DocumentsService._prepared`
    builds one document from both files with `join_documents` in
    `preparation.py`, in arrival order and under the one page limit, and makes
    one reader request. `reading_sql` in `store_postgres.py` is the one place
    that says which saved reading a file's current read is.
  - **The reading becomes the record's.** `land` in
    `src/argus/domain/business/actions/part_upload.py` projects the pair's
    reading the way a newly read file is projected, then `keep_person_set` in
    `src/argus/domain/business/receipt_parts.py` keeps only the values a
    person set. Nothing else of an earlier reading stays. The landing is
    recorded once under `pair_read.id`.
  - **Separating.** `link` saves the kept record's state on the part link as
    `part_restore`. `separate` writes it back, returns the other record, and
    asks for the read of a file that was added as a part.
  - **What the dossier shows.** `dossier_parts` in
    `src/argus/domain/business/record_origin.py` gives each part its
    `read_state` and `retry_available`. `ReceiptPartNotice.tsx` words the
    state, and `ReceiptDossierReview.tsx` shows the read-again button in place
    of the accept buttons while the reading is not the record's.
  - **No accept before the reading lands.** `part_read_gap` in
    `record_origin.py` reads those states, and the dossier's
    `approval_available` is false while it is not `None`. `_reviewed_facts`
    in `src/argus/domain/business/actions/approval.py`, the rule every single
    and Listos accept passes, refuses the record with `not_listo` until then. `_read_state` in `actions/listos.py` keeps the record out of
    Listos until `pair_read` is `landed`.

### How a receipt becomes a record

A receipt goes through six steps. A later step trusts an earlier one in this
order. Each step has one owning file.

1. **The photo is stored as sent.** `objects.py` in
   `src/argus/domain/ingestion/documents/` keeps the original file. No step
   changes it.
2. **The DGII QR is decoded locally.** `dgii_qr.py` in the same folder reads
   the QR with a plain library, not a model. It tries the page as it is, then
   with more contrast, then at twice the size. When it reads a DGII link, the
   issue date, the supplier RNC, the e-NCF and the total in that link are
   exact.
3. **The reader model fills the rest.** The rules are the prompt in
   `extractor.py` and the field descriptions in `models.py`, both in the same
   folder. One photo of a receipt cut into pieces is one receipt. The issue
   date is the date labeled Fecha, Emitido or Fecha Emisión, never the date
   labeled Caduca or Válido hasta. The ITBIS amount is the amount printed next
   to ITBIS or Impuesto. The supplier RNC and the buyer RNC are separate
   fields. A read is complete when each fiscal field is found or is not
   printed.
   The model is the one `CUADRAO_VISION_MODEL` names. The `document_extraction`
   profile in `src/argus/llm/openrouter_tasks.py` owns the reasoning effort,
   which is `low`. The request builder in `src/argus/llm/openrouter.py` sends
   the effort that the profile declares, for every model. The output cap counts
   reasoning tokens, so a read that reasons at length runs out of room for its
   answer (#2660). When the provider reports the count, the `token_usage` of
   the read's `OpenRouter route receipt` log line carries `reasoning_tokens`.
   When the provider refuses a request that has a reasoning object with HTTP
   400, `src/argus/llm/openrouter_transport.py` sends it once more without that
   object and logs `openrouter_resent_without_reasoning` with the task and the
   model. The scorecard of `scripts/documents/scoped_measurement.py` records
   the effort that the profile declares.
4. **The values are merged.** `fill_from_qr` in `dgii_qr.py` does the merge,
   and `src/argus/domain/business/actions/mutations.py` calls it. A QR value
   replaces a reader value. A value that a person gave replaces both and is
   never overwritten.
5. **Checks flag what is unlikely.** `src/argus/domain/business/review_flags.py`
   sets the flags. `src/argus/domain/business/bandeja_group.py` keeps a flagged
   or incomplete record out of Listos, so a person reviews only those records.
6. **The person approves.** `src/argus/domain/business/actions/approval.py`
   records the approval. Nothing is approved without a person.

### When a receipt read fails

Designed 2026-11-15 with the founder and built in #2192. The design is sized
for pilot scale. What the person sees lives in
[the Business web app design](../.agent/designs/cuadrao-business-app/DESIGN.md#when-a-read-fails).
Each fact below has one owner in `src/argus/domain/ingestion/documents/`.

- **Transient or permanent.** `classify` in `failures.py` gives every failure
  its kind. The worker retries a timeout, an interrupted read, an answer the
  provider broke off, a 5xx answer and a 429 answer. After a 429 it waits at
  least the `Retry-After` time. It fails
  fast on an unreadable or unsupported file, a missing source file, a file that
  is not a receipt and an answer that came back wrong. It also fails fast on an
  auth or configuration error (401, 403, a missing model or key). That error
  writes an error log with the tag `document_read_config_alert` and the
  document id, because the fault is ours, not the receipt's.
- **One finish reason, one meaning.** The reader's answer is whole only when
  its finish reason is `stop`. Any other reason raises `IncompleteAnswer` with
  the reason, and `failures.py` owns what each reason means. `length` is a
  cut-off answer, below. `error` is the provider failing while it answered. It
  is transient like a timeout: the take makes its call once more at once
  (`read_once_more`), and a second failure waits in the queue like every
  failure for now. Any other reason, `content_filter` included, is an answer
  that came back wrong: the read ends with `extraction_provider_failed`, the
  queue does not take it again, and the owner can still ask for the read.
  Every failed provider call logs its finish reason.
- **A read no other read follows.** `NEVER_READ_AGAIN` in `failures.py` owns
  which codes end a document for good: every code in `UNREADABLE_FILE` (the
  same bytes fail the same way), `document_answer_cut_off`, and
  `document_source_unavailable`. `repeats` answers from it, so the queue does
  not take such a draft again, `preparable` is false, and `refuse_repeat`
  refuses `/prepare` with the draft's own code. The receipt attention map
  reads `UNREADABLE_FILE` too; nothing else lists these codes.
- **A cut-off answer.** A finish reason of `length` is an answer that reached
  the output cap of 16,000 tokens. Only that reason ends the read with the
  code `document_answer_cut_off` (attention `answer_cut_off`). The failure is
  permanent: the same file gets the same answer, and each cut-off answer costs
  a full cap of output. `repeats` in `failures.py` owns that fact. The queue
  does not take the read again, and the receipt offers no "Leer de nuevo"
  (`preparable` is false). `DocumentsService.queue` and `resume` refuse the
  draft with its own code (`refuse_repeat` in `service.py`), so every ask for
  another read ends there and the code stays on the draft. A held WhatsApp
  file whose read was cut off lands cut off in the Business it is assigned
  to, with no second read. When that Business already holds the same file
  unread and with no read under way, that copy ends cut off too. When the
  page carries a DGII QR that states a total, the read keeps it: `qr_read` in
  `extractor.py` saves an incomplete read with that total, and the merge in
  step 4 fills the e-NCF, the RNC and the issue date from the QR. Every one
  of these facts, the amount included (`kept_from_qr`), has the origin
  `qr_decoded`, so `qr_matches_read` stays `not_checked` with `no_read`: no
  answer of the reader was compared with the QR. The receipt becomes a draft in Por resolver
  with the reason `check_details`. A failure that the owner can read again
  keeps no such draft, because the next read decodes the QR again.
- **One timeout owner.** The `document_extraction` profile in
  `src/argus/llm/openrouter_tasks.py` owns the output cap and the timeout of
  one provider call. The timeout is the cap written at 100 tokens a second,
  the slowest speed measured, plus 20 seconds: 180 seconds. `config.py` derives
  every wait from it. `call_seconds` is one call at its timeout plus 30
  seconds of local work, 210 seconds. The lease that each provider call
  renews (`call_lease`), the drain of a stopping worker and the breaker's
  failure window each last at least that long. `read_seconds` is the longest
  take, both calls at their timeout: 390 seconds. The host stops a worker
  after 300 seconds at most, so the drain covers the call a read is on and
  not the retry after a timeout. A read whose call times out during the drain
  is cancelled, and the next sweep runs it again.
- **Bounded, jittered backoff.** The numbers live in `config.py`, beside
  `PROVIDER_CALLS_PER_READ`. One read gets at most 4 provider calls in total
  (`MAX_PROVIDER_CALLS`). One take of a read still makes at most 2: the first,
  and one more at once when it times out or the provider breaks its answer
  off. Every other retry waits in the queue.
  The wait starts at 15 seconds and grows 4 times for each call already made
  (15, 60, 240 seconds). Half of each wait is random. The waits of one read
  never add up to more than 10 minutes. A `Retry-After` that does not fit
  inside that total ends the read.
- **The wait is in the queue.** A take that failed for now puts the receipt
  back to `queued` with a `not_before` time on its `preparation_job`, in one
  write. No worker sleeps on it and it holds no read slot. `store.pull` skips
  it until that time. The count of calls (`provider_calls`) is written before
  each call, so a worker that dies does not reset it. The owner's "Leer de
  nuevo" starts a new read with a new count.
- **Dead letter.** When the calls run out, the receipt goes to Por resolver
  with its reason, the same failed state as before. That tab is the dead
  letter, and people already work it. The worker logs the final error as
  `document_read_failed` with the document id. There is no separate
  dead-letter queue.
- **One log line for each take.** `log_read` in `read_log.py` writes one line
  when a take ends after a provider call: `document_read_succeeded` when the
  answer came back whole, `document_read_failed` when the failure ended the
  read, and `document_take_failed` when the take failed and the queue takes
  the read again. All three carry the document id, the finish reason of the
  last provider call, the prompt, completion and reasoning tokens, the cost in US dollars
  and the duration. The numbers come from the route receipts of the take,
  which also record each call's `finish_reason`. The two failures also carry
  `retry_in_s`: the seconds until the next take, or none when the read ended.
  A read with several takes logs one line for each, so the lines of one
  document add up to its cost. A call that timed out or got no answer reports
  no tokens and no cost, so those fields are empty.
- **Upload to ready, per document (#2633).** The upload route logs one
  `document_saved` line after its request line, with the same time split and
  the document id: `duplicate=True` when the bytes were already saved (no new
  read starts), and `queued=True` when its read is on its way once the
  dispatch settled (a read that could not start goes back to saved and logs
  `queued=False`). The worker logs one
  `document_ready` line when a read can no longer continue on its own:
  `outcome=read`, or `outcome=failed` with its `code`, the sweep's ends
  included. A take the queue or the sweep takes again, and a read the budget
  refused (`ReadResume` starts it again), log none yet. It carries the
  `attempt` and four gaps in ms that add up to `saved_to_ready`:
  `saved_to_pulled` (the queue, retry waits included),
  `pulled_to_provider_start` (download and file preparation), `provider_ms`
  (the read line's `duration_ms`) and `provider_end_to_ready` (the save).
  "Saved" is the job's `asked_at` (the upload, for the read an upload starts)
  and "pulled" its `dispatched_at`. A gap next to a step the read never
  reached is empty. `scripts/ops/tap_to_ready_report.py` reads
  `render logs -o json` on stdin and prints p50, p95 and max of each gap, the
  upload and failure counts, and the batch time.
- **Circuit breaker.** `breaker.py` owns the rules and
  `public.document_read_breaker` owns the state, one row. 5 failed provider
  calls inside `call_seconds` (3.5 minutes) stop all sends for 5 minutes. The
  window is as long as a call because a provider that hangs fails every read
  at once, one timeout apart: a shorter window never counts two rounds
  together. Then one read probes
  the provider: its answer closes the breaker, and its failure starts the 5
  minutes again. Only the probe moves an open breaker. Its admission carries
  the probe's id (`probe_id` on the row), and the call reports its end with
  that id. A call sent before the breaker opened, or a probe that was given
  up, carries no id or an old one, so its late answer does not close the
  breaker and its late failure does not start the 5 minutes again.
  Every admitted call ends at the breaker once, at one place
  (`AdmittedCall` in `breaker.py`, ended where `extract` returns in
  `service.py`). It has three ends. It failed for now: a failure.
  The provider answered: every other end of a sent call, including an answer
  that came back wrong, a refusal and a refused key (401, 403). It was never
  sent (the read budget or a lost lease stopped it after the admission): the
  probe gives its turn back, the breaker stays open and the next read probes.
  `provider_answered` in `failures.py` owns the line between a failure and an
  answer. A refused key is an answer: the provider is up, so the probe that
  gets one closes the breaker, and it never counts toward opening it. The key
  is ours to fix, and `document_read_config_alert` is its signal. A read the
  breaker held back was not admitted and reports nothing.
  Every worker and every new deploy read the same row. A read
  the breaker holds back goes back to the queue and is charged no call, no
  wait and no read budget. The breaker has no timer of its own. It changes
  only when a read asks to be sent or reports how its call ended. If the
  breaker row cannot be read, reads continue.
- **Read deadline.** A read still waiting in the queue 6 hours after it was
  asked for goes to Por resolver with the code
  `document_read_deadline_passed` (attention `read_deadline_passed`): the read
  waited too long with the service unavailable, and the receipt did not fail.
  `READ_DEADLINE_SECONDS` in `config.py` owns the 6 hours. `asked_at` on the
  `preparation_job` owns the start: the upload for the read an upload starts,
  and the owner's ask for a later "Leer de nuevo". The first try, a retry and
  a rerun after a dead worker do not move it. The worker's existing sweep
  (`read_expired` in `jobs.py`) checks it on the rows it already loads, so a
  read that a retry's wait, the open breaker or a stopped worker holds still
  expires. No new loop or timer runs. The sweep leaves a read alone once a
  worker took it. That read ends by its own answer, and a take that fails for
  now goes back to the queue, where the next sweep ends it. This code must not
  count against the owner's manual "Leer de nuevo" limit, which ships in
  #1681.
- **Idempotent writes.** Each extraction write is keyed by the document:
  `financial_document_extractions` has one row for each document, and the
  canonical Business bridge is keyed by the document's binding and checks the
  read hash that #2067 made stable. A retry writes into the same row and never
  adds a second one. Tests prove it in memory and on Postgres.
- **A take's ending can be run again from any point.** A take ends in steps
  that are each safe to repeat (`finish_read` and `finish_failure` in
  `service.py`). A finished read saves the answer, hands a Business read over,
  writes its outcome, stamps the record's readiness and gives the lease up. A
  failed read writes its outcome. The outcome is one commit
  (`DocumentStore.together`): the file's status with the success or the
  failure on its connection, and for a held WhatsApp file its route or the
  reason it waits for. When the ending follows a provider's answer and the
  database gives no connection, loses one or stops a statement
  (`database_down` in `failures.py`), `answer_kept` runs the ending again
  every second (`ANSWER_RETRY_SECONDS`), with no connection held between
  tries. A try finds its own outcome on the connection row
  (`SourceConnection.ended_at`) and does only what follows it, so a commit
  whose answer was lost is not a conflict. A file that another writer changed
  is one: the take writes nothing over it and logs
  `document_read_not_settled`. A take says each line, alert and report of its
  ending once. The tries stop `call_lease` after the answer. The lease counts
  from the call's admission, so it can end first. Every write names its lease
  holder, so a try writes nothing once another take holds the lease. An ending
  that follows no provider answer, such as a replay or a refused budget, runs
  once. The sweep finishes what a take leaves, after the lease ends. A saved
  answer replays with no call and no charge. An answer that was never saved is
  read again once, paid, and a second loss ends as
  `document_preparation_outcome_unknown`. After three takes that did not end,
  the read ends as `document_preparation_interrupted`: a Business receipt goes
  to Por resolver and a held file waits as `read_failed`. A take that the
  database stopped settles nothing itself: its failure has the kind
  `database`, and the breaker does not count it. If the database stays down
  from the commit of the outcome to the end of the tries, the record has no
  readiness stamp, which the approval analytics send as absent, and the lease
  runs out by itself.
- **Escalation, not blind retries.** A read that returns a wrong answer is not
  retried. The review checks catch it. When the automatic calls run out, the
  next step belongs to the person, as the web design says. A second model is out
  of scope until it has its own receipt scorecard.
- **Concurrency and budget unchanged.** The worker keeps 3 reads at a time
  (`max_reads=3`). Uploads have their own limits, in
  `src/argus/domain/ingestion/documents/config.py`. A worker that pulls a read
  while the breaker is open puts it straight back in the queue, so the breaker
  sits in front of those shared read slots. An idle worker does not read the
  breaker.
  Every provider call, a retry included, is charged to the Business read budget.

### The record dossier

The dossier is the one view of a record, opened from the Bandeja or from
Registros. What the person sees lives in
[the Business web app design](../.agent/designs/cuadrao-business-app/DESIGN.md#receipt-detail).
Request and response shapes are in `docs/API_CONTRACT.md`.

The open record has one mounted body, even when its frame changes between
the tray and the full page. Unsaved values remain in their own editors;
resize does not create a new record. A reading receipt and its prepared
dossier share the record controller, original viewer, jump list and
deletion confirmation. A multiple-document result keeps the PDF page and
zoom the person was using while reading. Leaving the record still respects its unsaved-edit
guard.

**Floating layers.** `web/components/ui/useFloatingLayer.ts` positions the
dossier's anchored surfaces in the native top layer without changing their
DOM ancestry, so the existing keyboard and focus owners still work. It flips
on collision, clamps to the viewport, and observes geometry only while open.
`web/app/globals.css` owns the layer order below the native top layer,
including the toast deck. Existing surfaces outside the dossier keep their
placement until [#3004](https://github.com/cuadrao-ai/argus/issues/3004).

**The server owns every value, every editable field and every link.**
`dossier` in `src/argus/domain/business/actions/dossier.py` builds the whole
payload, `BusinessDossier` in `src/argus/domain/business/contracts/dossier.py`,
and `GET /business/drafts/{draft_id}/dossier` returns it. The web keeps no copy
of a rule. After each save the server answers with the new dossier, and the web
replaces the one it held.

The payload fields that the dossier screen reads:

| Field | What it says | Owner |
| --- | --- | --- |
| `retained_source_ids`, `original_connection_id` | Evidence with stored file content and the retained original. Registros checks those same files when building its attachment count and filter. | `retained_source_ids` in `record_attachments.py` |
| `origin` | The channel, sender, arrival, file name and size shown in Origen and Archivo, however the record opens. | `record_origins` in `src/argus/domain/business/record_origin.py` |
| `title` | The document name shared by the dossier, receipt list, Registros and search. | `record_title` in `src/argus/domain/business/receipts.py` |
| `facts`, `net_amount` | The record's values. `net_amount.source` is `read`, `calculated` or `edited`. `net_amount.calculated` is the Subtotal the server calculates, whatever the source. | `facts_of`; `net_amount` in `purchase_review.py` |
| `dgii` | The 606 or 607 declaration. On an open expense with none saved, it is the declaration that an approval would write. | `written_from` in `amount_inheritance.py` |
| `inheritance` | The linked state of each fiscal field: `{field, value, inherited, paired_with}`. `field` names the source fact, `value` is the source value to restore, and `inherited` is false after a person overrides the field. | `inheritance_state` and the `INHERITANCE` map in `amount_inheritance.py` |
| `dgii_calculated` | `{billed_amount, itbis_advance}`: the two amounts the 606 calculates and no person enters. Null for a sale and for a record with no 606 declaration. | `purchase_calculated` in `dgii_validation.py`, which the 606 line also reads |
| `facts_editable` | Whether the caller may write to this record now: `prepare` on an open draft, `prepare` and `approve` on an accepted record. | `dossier` |
| `editable_fields` | The fields the caller may change through review in the current state. Empty for a caller that is not a person. | `_editable_fields` in `actions/dossier.py` |
| `declaration_editable`, `document_type_editable`, `payment_split_editable` | Whether the caller may write the 606 answers, the Compra or Venta type, and the 607 payment split. | `takes_purchase_declaration` and `takes_payment_split` in `purchase_review.py` |
| `declaration_suggestions` | One suggestion, with its source, for each 606 answer the person has not given, and `amount_side`, the side Servicios and Bienes follow. | `review_sources` in `actions/dossier.py` |
| `bandeja_group`, `listo_gaps`, `confirmable`, `missing`, `reasons` | The Bandeja label, ordered draft gaps and gaps a person may accept over. A gap whose blocker is present, such as a possible repeat nobody settled, is never confirmable. For accepted records, the dossier and Registros return the same ordered `missing` codes. Each code has a field and locale key in `reasons`, and a code that says the document names somebody else also has that `party`. The row status slots read the gaps of an open record and the `missing` codes of an accepted one, so a hold marks its row in both states and a gap accepted over marks none. | `bandeja_group.RULE`, `listo_gaps` and `confirmable_gaps`, `document_type.side_problem` for whose document it is, `reporting_projection.readiness` through the reporting store, and `missing_reasons.REASONS` |
| `review_flags`, `rnc_registry_status` | The checks on the amounts and numbers, and what the DGII register says of the RNC. | `review_flags.py`; `supplier_registry_read` in `actions/dossier.py` |
| `review_flags` `ncf_type_differs` | The number names another comprobante type than its document: the receipt QR's e-NCF, or with no QR the number the reader last wrote itself in the draft's history. Judged on every read, never stored, so an edit is judged at once. `confirm` against the QR; a typed record has no document and is never flagged. | `ncf_type_flag` and `read_number` in `review_flags.py`, on `ncf_code` in `fiscal_identity.py`. The dossier, the Bandeja standings (`draft_standings` in `actions/listos.py`) and the 606 hold (`qr_hold` in `dgii_line.py`, Registros reason `invalid_ncf`) read the same function. The hold is judged before anything the number's own type decides: while it stands the record owes no 606 answer and is no consumer purchase kept off the 606, so `invalid_ncf` is its one reason |
| `amounts_check` | Whether Montos adds up: `adds_up`, `difference` with the amount left over, or `unchecked`. | `amounts_check` in `review_flags.py`, which the `amounts_mismatch` flag also reads |
| `note_kind` | The note the record is: `credit`, `debit` or null. | `record_note` in `fact_blockers.py`, on `NCF_TYPES`, the type table in `fiscal_identity.py` that the 606 and 607 checks read |
| `comprobante_type` | The type code the record's own number names, such as `E32`, shown as code and label in the Comprobante card; null with no number, a malformed one or a code `NCF_TYPES` does not list. Derived on every read, never stored. | `comprobante_type` in `fact_blockers.py`, on `ncf_code` and `ncf_kind` in `fiscal_identity.py` |
| `kept_off_606` | A purchase on a consumer comprobante (B02, E32): it has no 606 answers, so no Reporte 606 card shows on General or Datos fiscales, it gets no 606 question or suggested answers, a review that changes a 606 answer is refused, and its Registros `dgii_606` is null. | `kept_off_606_purchase` in `purchase_review.py`, on `kept_off_606` in `fiscal_identity.py`; `purchase_606` in `reporting_projection.py`, `question_606_applies` in `actions/marks.py`, `review_sources` in `actions/dossier.py` and `gives_606_answer` in `purchase_review.py` read the same function |
| `source_owned_fields` | The declaration fields that always follow their source, so their row is read-only: a purchase's Tipo de ID, and Propina legal. | `source_owned` in `amount_inheritance.py` |
| `history` | Every saved revision with its before and after. | `business_draft_revisions` |
| `approval_available`, `approval_action` | Whether the Listos rule admits an accept now, as the record is or naming every gap, and the approve action it takes. False while a read runs or a joined file's read has not landed. A write-time check that always refuses the record is a gap the rule holds: a comprobante already recorded is `duplicate`, and an account approval cannot record on is `blocked`. | `dossier` in `actions/dossier.py`, from `bandeja_group.refusing` over the dossier's own `listo_gaps` and `confirmable`; the approve route reads this field |
| `delete_available`, `restore_available` | The actions the caller may take now. | `dossier` |

**Several purchases in one file (off by default).** The reader stores the
count and each document's page, normalized area and own evidence on
the existing extraction batch. The parent list reads those values and the
parent-to-child links. It does not invent fiscal values from the file's
header. The creation command checks the same availability as the dossier,
runs under the existing owner lock, checks the draft version and saves an
idempotency receipt. The link alone owns which indexes have a draft.
Each child's evidence goes through normal receipt projection and duplicate
checking. The reading hints preserve the matching row's direction and kind,
not its amounts, dates, currency or merchant. The same side detection as a
single upload decides the type. Ordinary drafts own their facts and tax reporting; the
parent cannot be accepted. This adds no reader, worker, poll or schedule.

A child opens from its own draft in every surface. The parent stays in Search,
and Historial and Actividad open the same parent list. Child attachments
keep the same authorized source. «Agregar otra parte» requires both Varias
compras and Unificar to be on and a reliable area. The server does not offer
or accept the action without the area. The page fallback is for viewing only.
Unificar reads just that area's image and the new part. No file or read is copied per child.

**One owner per fact.** The list row and the dossier read the same owner for a
shared fact. The pill is `bandeja_group.label`, from the same `group_of` rule
that labels the Bandeja row. The reasons are `listo_gaps`. Whether the record
can be accepted now has one owner, the dossier's `approval_available`, built
from `bandeja_group.refusing` over its `listo_gaps` and `confirmable`
(`bandeja_group.confirmable_gaps`). The approve route reads those dossier
fields again inside its transaction and obeys them. A refusal a person can
resolve, a blocker included, is `not_listo` with the gaps and the confirmable
subset, so the screen opens the same problem list. A comprobante already
recorded is refused with `duplicate_comprobante` and the record it repeats. A linked value comes
from `inheritance_state`, and the 606 and 607 export the saved declaration
without recomputing a link. `dgii_calculated` and the 606 line both call
`purchase_calculated`, so the two amounts match the line.

Servicios and Bienes come from what was bought, never from the Tipo de gasto.
Each fact has one owner:

| Fact | Owner |
| --- | --- |
| The reader's kind of the receipt (`goods`, `services`, `mixed`, `unknown`) | `ReceiptDetails.receipt_kind` in the stored read |
| The side a person last typed for a supplier | `last_choices` in `actions/fiscal.py`, from `fiscal_overrides` and the saved amounts |
| The suggested side and its source order (`last_choice`, then `reading`) | `best_suggestion` and `_SUGGESTION_SOURCES` in `actions/dossier.py`, shown as `declaration_suggestions.amount_side` |
| The side a record follows | `_followed_side` in `amount_inheritance.py`: the suggestion on an open review, the saved amounts from the approval on |
| Servicios and Bienes for a side | `purchase_review.side_amounts` |
| That a side is missing | `REQUIRED_ANSWERS` in `dgii_line.py` (`billed_amount_zero`) |

Nothing suggested is saved on an open draft, so its stored declaration holds
only typed sides and, beside one typed side, the rest of the net on the other.
The approval saves the amounts its review showed, and a
record follows the side of its saved amounts after that. `side_amounts` puts
the whole net after discount on a `goods` or `services` side. For `mixed` it
splits by the receipt's lines: `purchase_review.line_split` when they add up
to the net, else `purchase_review.share_split` when they add up to the
receipt's total, else nothing, which leaves both sides blank for a person.
`line_split` reads `facts.lines`, which the handoff
(`receipt_amounts.read_lines`, through `purchase_review.mixed_lines`) keeps
only for a read where every line has a kind and an amount and both kinds are
present. It accepts the lines only when their amounts before ITBIS add up to
the net to the cent, as printed or, when every line states its rate, with the
ITBIS taken out. The rate has no other use and the 606 gains no field. A read
that fills an existing draft merges every fact `BusinessFacts` names, so a
new read fact reaches that draft too. When a person holds one side apart with an
amount, `inheritance_state` gives the other side
`purchase_review.remaining_amount`: the net less the typed side, including
zero. It is blank if an input is missing or the result would be negative.
`saved_declaration_links` in `actions/declaration_links.py` is the save
boundary: the latest saved side replaces the other override, and a typed
side over the net refuses the fiscal save. A later Montos edit can leave the
side over the net without refusing that edit; the fiscal assessment names
the overage. `history_review._linked_sides` marks the side that changed by
inheritance for Historial. Fiscal edits never flow back into Montos.

**The server enforces what it offers.** `editable_fields` and the `*_editable`
flags describe what a write will accept. They are not the guard. Every write
goes through `PATCH /business/drafts/{draft_id}/review`, or the approve route,
with the draft `version`. The server checks the permission, the version and the
review rules again, and refuses a stale version with `stale_version`. An
override or a restore of a linked field travels as `montos.override_inherited`
or `montos.restore_inherited` in that same review request.

**The web renders only.** `ReceiptDossierReview.tsx` loads the dossier and
passes it down. A row has a pencil when `editable_fields` names it. A row shows
the link icon when its `inheritance` entry has `inherited` true, and it shows
the restore button when that entry has `inherited` false. While the fiscal form
holds an unsaved change, the web asks
`POST /business/drafts/{id}/amounts-preview` what each linked field would show.
The same answer carries `dgii_calculated` for that unsaved draft.
It does not work the value out. The web adds no amounts, compares no years and
decides no status.

A fiscal row has no pencil when `source_owned_fields` names it. NCF modificado
shows when `note_kind` is set, and the refund question when it is `credit` on
a purchase. The Total shows its check on `amounts_check.state` `adds_up`, and
the difference on `difference`. The Subtotal shows ƒ while `net_amount.source`
is `calculated`, and the way back to it once the source is `edited`. Descuento
shows between Subtotal and ITBIS only while `facts.discount` has a value, as a
negative amount, and is edited like Propina legal. The server owns its math:
`net_amount` adds it back to a calculated Subtotal, `amounts_check` subtracts it,
and Monto facturado follows `net_after_discount`. A
purchase's Datos fiscales shows Total facturado and ITBIS por adelantar from
`dgii_calculated`, each with ƒ and no pencil. A sale, whose `dgii_calculated`
is null, shows neither.

**A sale is the same dossier.** `document_type` `venta` makes the record a
sale, and the record then declares on the 607. General shows Cliente and the
Reporte 607 card: Tipo de ingreso, which is `dgii.income_type`, and Forma de
pago, which is `sale_payment.form` picked from `sale_payment.options`. The
server writes the pick as the sale's whole payment split, so the web shows one
form and never an amount for each. The Venta switch in Más shows when
`document_type_editable` is true, and it sends `document_type` through the
same review request as every other write. Datos fiscales has no form
picker: the form is `dgii.form`, or the form of the record's type when no
declaration is saved.

The web does hold layout. `dossier/fiscal-rows.ts` decides which card a fiscal
field sits in, the row order, the card each calculated amount closes, and the
fields the Datos fiscales tab leaves out. A field that the server lists and
that file does not name still shows. `dossier/fiscal-field-label.ts` gives a
fiscal field its one name, which Datos fiscales and Historial both read.

**The sample states values.** The web's sample data
(`dossier-fixtures.ts`, `fixture-data.ts`) writes each record's `net_amount`,
`amounts_check`, `dgii`, `inheritance`, `dgii_calculated`, `bandeja_group`,
`listo_gaps` and `confirmable` as literal values. It does not copy the server's
rules for them. A sample write keeps what was sent and moves no linked,
calculated or standing value. A test that needs one sets the field.

### Registros

The row anchor returns focus in its own list. Changing the list from Registros clears the old anchor silently. Browser history and links restore the destination list and its own anchor together. Only a server answer for the record itself can say the record is gone.

Registros lists the accepted records of a Business. What the person sees lives
in
[the Business web app design](../.agent/designs/cuadrao-business-app/DESIGN.md#registros).
Request and response shapes are in `docs/API_CONTRACT.md`.

**The server owns every fact. The web renders.** The web sends the whole table
request to `POST /business/reports/query`: tab, period, currency, filters,
search, sort, columns, row height and page. The answer holds the page's rows,
the totals and cards, the filter options, the columns and the sort it used.
The web keeps no rule, list or default of its own.

- `read_report` in `src/argus/domain/business/reporting_store.py` reads the
  Business's accepted records. `projected_records` in the same file projects
  each one with `project` in
  `src/argus/domain/business/reporting_projection.py`, adds the note, file and
  permission fields, and judges each row against its DGII line
  (`line_assessments` in `src/argus/domain/business/dgii_export.py`).
- `run_query` in `src/argus/domain/business/reporting_query.py` filters the
  rows, sorts the whole filtered list, cuts the page, and counts the totals,
  the cards and the filter options. It resolves the `latest_month` period to
  the latest month with a dated record. It answers in date order when an
  amount sort meets more than one currency.

**One owner for a document's money.** Registros' cards and Inicio's month
figures read one list, the Registros rows of the Business
(`reporting_store.projected_records`), and count it with one function. They
differ only in the period: Inicio passes the month's rows, by comprobante
date, and Registros the rows of its current filter. Read decimals are kept in the
source. The 606 line and fiscal totals use `contracts/dgii.to_cents()` via
`money_text`; it rounds half up by default and also supplies the
currency-specific minor-unit conversion for document totals in
`month_close.to_minor`. The 606 ITBIS ceiling explicitly keeps half-even
rounding. The fiscal money input still accepts at most two decimal places.

| Fact | Owner |
| --- | --- |
| A document no 606 or 607 line carries that still counts | `off_the_files` in `src/argus/domain/business/document_money.py`, on `kept_off_606` in `fiscal_identity.py` |
| What a purchase costs before creditable ITBIS | `purchase_cost` in `src/argus/domain/business/document_money.py`: the whole total off the 606, else the net |
| The ITBIS a purchase lets the Business credit | `creditable_itbis` in `src/argus/domain/business/document_money.py`: none off the 606 |
| The before-ITBIS and ITBIS totals of a set of documents | `money_totals` in `src/argus/domain/business/document_money.py` |
| Which rows a period's totals count, and their totals | `period_money` in `src/argus/domain/business/reporting_query.py`, read by `_net_totals` and `_fiscal_totals` there and by `month_close.month_money` |

**One assessment, distinct answers.** `LineAssessment` in `dgii_export.py`
owns export eligibility, data completeness, and whether a credit adjustment
is known. `project()` reads its workflow and technical standing from the same
owner; `with_export_verdicts` maps the assessment to the wire fields. The
finance totals read the adjustment effect, not a filing decision.

- The status: `ready`, `missing` and `missing_fields`. `readiness()` delegates to the assessment.
  Both sides need the answers their form asks (`dgii_line.unanswered`),
  the fiscal fixes `missing_items` lists and no workflow blocker. Sales
  excluded from the 607 detail do not owe its fiscal answers. The Estado
  cell, the Faltan datos card (`overview.not_ready`), Inicio and the
  `ready: false` filter read that standing.
- The 606/607 hold: `stage`, `fiscal_data`, `export_line` and `export_missing`.
  The file's lines, the export counts and the `fiscal_data` filter that
  Revisar opens read it. A Total mismatch alone is a purchase review warning,
  not a 606 hold. For a sale, the amount check uses the same `adds_up` cent
  rule as the 606 and the dossier. When an otherwise valid one-payment sale
  differs by a cent, `line_values` writes the payment from the line's own
  billed amount, taxes and tip without changing the saved Total or payment.
  Currency still gates the file, even when the row is complete.
- The credit adjustment: `adjustment_effect` follows the original and its
  validation, not filing-period checks. A credit above the 606 ITBIS ceiling can
  have a known adjustment and still be held by the file. For a readable purchase credit
  with an unknown adjustment, a named fiscal reason replaces the extra generic
  technical reason; it does not clear the technical state.

The [field dictionary](specs/field-dictionary.md#score-cards) says what each
one means and how they differ.

**One missing vocabulary.** `REASONS` in
`src/argus/domain/business/missing_reasons.py` holds each reason's code, the
field a person fixes and the locale path of its words. `readiness()` and the
Bandeja's `listo_gaps` name their gaps with these codes, and `registered()`
refuses a table that names a code outside it. Each row's `reasons` carries the
field and the words of its codes, and the web's `useMissingWords` turns them
into words. `missing_columns` in `reporting_columns.py` turns the row's
reasons into `missing_fields`, the columns whose field they name; the web does
not draw it yet. The dossier reads the same projected row through
`read_record_detail`, so its missing list and the Registros row agree.

**Columns.** `COLUMNS` in `src/argus/domain/business/reporting_columns.py` is
the one registry of table columns, as the
[field dictionary](specs/field-dictionary.md#registros-columns) says.
`Presentation` in `src/argus/domain/business/reporting_preferences.py` holds a
layout's order, hidden columns and row height. It upgrades old layouts and
refuses one that leaves a table with no column. The web keeps only how a
column draws.

**Files.** The Adjunto cell reads `attachment_count`, the supporting files
only. The Adjunto filter and the file's Adjunto column read `has_document`,
any kept file, the original included. Both come from `projected_records`.

**The address and saved views.** The request lives in the page address,
scoped to the person and the Business (`writeReportLocation` and
`restoreReportLocation` in `web/lib/business-reporting-wire.ts`). Saved views
are private recipes of one person in one Business, in
`src/argus/domain/business/reporting_views.py`, through `GET`, `POST`, `PATCH`
and `DELETE` on `/business/report-views`. A write carries an
`Idempotency-Key`, and a change or delete carries the view's
`expected_version`. A view's recipe has no period: `ViewFilters` drops a sent
or stored one, and the answer never has one (#2918). A view belongs to the tab
in its recipe's `record_families`. The browser keeps only the views of the tab
on screen for the menu, the active view and the save offer, and the server
holds no tab rule. The browser stores no active view. `ConnectedBusinessReports`
derives it on each render: the first view of the tab whose table equals the
table on screen, skipping any view that equals the default table. One function, `tableOf`, makes every side of that comparison:
the request in one currency and the current schema (`currentReportRequest` in
`web/lib/business-reports-api.ts`), with `default_presentation` where it names
no layout, without the period (`viewRecipeSchema`), with every filter list and
the hidden columns sorted as sets (`canonicalViewRecipe`), compared with
`sameRecipe`. Column order and sort keep their order, because the table shows
it. A first-version view therefore matches the table it applies, and so does a
table that names the same filters or hidden columns in another order. The
default table is the empty request on the screen's tab and in its period, with
the answer's `default_presentation`, the server's layout. A click on a view sends
`viewRequest`, the view's recipe in the screen's period, in the current schema,
as one list read. A click on the active view sends the
default table, also one list read, and never changes the tab. Save is offered
only when the table is neither the default table nor a view of the tab.

**The export file.** `src/argus/domain/business/reporting_file.py` builds both
files. `preview_export` answers `POST /business/reports/export/preview`: the
table's columns, counts and file names for each currency choice, the 606 or 607
counts, and `bandeja_count`, the documents of the period still in the Bandeja
(`bandeja_days` in `src/argus/api/business_receipt_activity.py`). `build_file`
answers `POST /business/reports/export`. Its `table` mode writes the rows and
columns the screen shows. Its `dgii` mode writes the tab's 606 or 607 lines
(`line_values` in `dgii_export.py`), with the form from `Direction` in
`document_type.py`. Registros reportability leaves excluded sales visible in
the table without counting them as fiscal file holds. The file's words come from
`shared/cuadrao_shared/records_file_words.generated.json`, which
`scripts/generate_records_file_words.py` builds.

**The web.** `BusinessReportsPanel.tsx` in
`web/components/business-app/transacciones/` holds the request, sends it and
draws the answer. `web/lib/business-reports-api.ts` holds the schemas.
`RecordStatusCell.tsx` draws the status from `ready` and `missing`.
`RecordDetailsLinks.tsx` draws Notas and Adjunto from the row and its
permissions. `RecordsExportPanel.tsx` draws the dialog from the preview, and
`records-export-job.ts` owns the running export that the upload island shows.
With `businessBankMatchingEnabled` on, `TransaccionesPanel.tsx` draws the bank
ledger instead.

### Negocio

Negocio is the settings page of the selected Business. What the person sees
lives in
[the Business web app design](../.agent/designs/cuadrao-business-app/DESIGN.md#negocio).
Request and response shapes are in `docs/API_CONTRACT.md`.

**The server owns every fact, rule and limit.** The web holds no format rule,
no role table and no setup status. `BusinessSettingsPanel.tsx` in
`web/components/business-app/` draws the tabs from the person's `permissions`
for the Business: Acceso needs `manage` and Propiedad needs `assign_owner`.

**Each tab reads only its own facts, when it opens.** A tab that is not shown
sends no request. Reads that do not need each other go out together.

| Tab | Read | Owner on the server |
| --- | --- | --- |
| Perfil | `GET /business/spaces/{space_id}/profile`: details, country, image and the province directory | `src/argus/api/business_workspace.py`, `BusinessDetails` in `src/argus/domain/business/workspace.py` |
| Perfil | `GET /business/fiscal-profile`: name, tax id with its kind, Razón social, `can_edit` | `src/argus/api/routers/business_fiscal.py`, `src/argus/domain/business/fiscal_profile.py` |
| Recepción | None. `receipt_reading` and `receiving_channels` arrive with the workspace. Email reads its address and senders only while `receiving_channels.email.available`. | `src/argus/api/routers/business.py` |
| Acceso | `GET /business/access`: people and pending invitations | `src/argus/api/routers/business.py`, `src/argus/domain/business/roles.py` |
| Propiedad | `GET /business/owned-spaces` | `src/argus/api/routers/business_lifecycle.py` |

The RNC's own step asks two more things while the person types.
`POST /business/fiscal-profile/registry` runs only for a whole number, 9 or 11
digits, and answers with the kind and the registry's name.
`POST /business/profile-details/check` asks the save rules about one typed
detail when its field is left.

**Two writes hold Perfil.** Each answers with the saved state, and the web
keeps that answer.

- `PATCH /business/fiscal-profile` saves the name and the tax id. The server
  names the kind from the number's length (`filer_tax_id` in
  `src/argus/domain/business/fiscal_identity.py`). `PUT /business/fiscal-profile/legal-name`
  then confirms the Razón social for that number. The profile's revision
  counts the name, and this answer does not carry it. So this save is followed
  by one read of `GET /business/spaces/{space_id}/profile`, and the next
  details save names the fresh revision. A fiscal write also drops the fiscal
  read that was on its way (`fiscalWrite`), so an answer asked before the
  write never replaces what it saved.
- `PATCH /business/spaces/{space_id}/profile` saves the details. A row sends
  the one field it changed with `expected_revision`. No read follows it. A 409
  reads the profile again and the row says so.

Every write from Perfil takes a turn in one queue (`alone` in
`BusinessProfilePreview.tsx`): a detail, the name, the RNC, the Razón social
and the image. A write reads the revision when its turn comes, so no two name
one revision. A row or the RNC step asked for meanwhile waits and opens when
the last write lands. A failed write drops the wait. A pick stays off until
then. A row closes only itself (`OpenRow.close`), so an answer never closes
another row.

**Shared numbers have one file each.** `shared/cuadrao_shared/filer_tax_id.json`
holds how many digits an RNC and a cédula have, and the number that is none of them: all zeros.
`shared/cuadrao_shared/business_details_limits.json` holds the longest each
detail may be. `shared/cuadrao_shared/email_address.json` holds the longest an
email address may be, on every form and request, and the pattern that the
Business profile and invoicing check. The server validates with them
and the web sizes its fields with them.

**The cache.** Perfil and Acceso keep their answers in the
[web data cache](#web-data-cache) (`useBusinessCache`). A tab opened before
draws what it kept in the same turn and asks again behind it. Every save puts
the server's answer into the cache. A name, tax id or image save also ends in
the workspace's `reload`, so the switcher and the setup guide read the
Business again. A details save does not: no workspace read shows a detail.

**Unsaved text.** `BusinessSettingsPanel.tsx` registers one guard with the
workspace (`guardPanel`) while Negocio is open. A row or the RNC step reports
unsaved text through `onDirtyChange`, and the guard reads that report at the
moment someone leaves: another tab, another screen or another Business. A step
that reports itself clean and leaves in the same turn is not held.

**Jumps from other screens.** The panel state is
`{ kind: "business", tab?, focus? }` in `BusinessWorkspace.tsx`. `focus` is
`rnc`, `reading` or `invite`. It names the control another screen sends the
person to, and it is never part of the address. `HomeSetup.tsx` maps each setup
step to its tab and focus. The settings panel passes a counter to that row
(`flash` on `DossierRow`), which washes the row and focuses its first control.
A focus on a tab the person does not have lands on Perfil with nothing washed.

**Rows.** Perfil and Recepción draw `DossierRow` and `DossierPickRow` with
`look="settings"` from `dossier/DossierParts.tsx`, the same row the record
dossier uses. `foundation/SettingsLayout.tsx` holds the frame every tab shares
and the read-only line.

### WhatsApp intake

WhatsApp is a way in for documents, not a conversation. A person links one
number to their account. Each photo or PDF that number sends goes to one
Business they can upload to, or it waits for them in their WhatsApp settings.
No agent answers text. What the sender sees and is told lives in
[the WhatsApp intake spec](specs/lanes/cuadrao-whatsapp-intake.md). How to run it
lives in [the WhatsApp pilot runbook](runbooks/cuadrao-whatsapp-pilot.md).
Endpoint shapes are in `docs/API_CONTRACT.md`. Tables are in `docs/DATA_MODEL.md`.

**The API saves the delivery; the documents worker fetches the files.**
`receive_whatsapp_webhook` checks the signature and parses the delivery.
`WhatsAppIntake.accept` processes the messages in delivery order, commits
sealed download work and reply-group membership, and notifies the worker in
the same transaction. It answers 200 after the commit. A saved or settled
replay does no work, even while a worker holds a claim. A delivery that cannot
commit answers 503 `whatsapp_webhook_retry`. Link-code replies still run in the
request; no file download or read does.

The worker's existing landing and periodic re-check passes check for due
downloads. The bounded download pass runs on the worker event loop, not on the
thread that runs landing, purge and reply sends. It claims a row, rechecks the
active link and fetches the bytes without holding a database connection. It
then runs the existing capture and settle path and promptly wakes the read
pull. Each pass marks a linked sender's settled file before its first reaction
and marks the newest settled file at the end only if needed. Unsupported
media already rejected at admission uses the same pass without a fetch. The final reply counts that file as not received. A passing fetch
failure releases the claim and schedules a retry; the poll remains the
backstop.

The held-file state drives both the delivery summary and the single file-reaction
mapping. A state transition tells the same landing pass to look for a due
reaction, with the minute pass as a backstop. A reaction send holds a fenced
lease, not a database connection; releasing it rechecks the state. Detected
repeats use the same saved-read lookup and inbound duplicate mark for both
signals, and clear a reaction they might have sent. No new worker, timer,
listener or idle poll is needed.

**The sender link decides who sent a file.** The webhook keys every lookup on
an HMAC of the signed sender number under `CUADRAO_WHATSAPP_SENDER_KEY`
(`WhatsAppKeys` in `src/argus/domain/ingestion/whatsapp/identity.py`). Message
text, file names and captions never choose a person or a Business. A number
with no active link gets no download and no read. Only a code-shaped token in
its text is looked up, to finish linking.

**Eligible Businesses decide where a file can go.** `SenderBusinesses` in
`src/argus/domain/ingestion/whatsapp/senders.py` keeps the person's grants that
have the `prepare` permission, whose Business has an RNC or cédula, and whose
Business has automatic reading on. `takes_files` in the same module is the one
rule that combines those three answers. `assignable` asks it of the one
Business a manual assignment names. Automatic routing asks once per sender,
with authority and receipt consent batched. `DocumentsDestination` stages new
files privately; `route_read` compares the issuer and buyer against the
eligible Businesses after the read. A unique match stages the same durable
landing as manual assignment and settles the budget in that transaction.
The document store looks for matching saved bytes in eligible Businesses
before charging for a read. See the [WhatsApp lane](specs/lanes/cuadrao-whatsapp-intake.md)
for budget, re-check and duplicate rules.

**A manual assignment answers before the file lands.** `DocumentsService.adopt`
runs in the request and makes 5 database round trips for any file. It proves
the sender's grant, the Business RNC and the reading permission for the chosen
Business only (`assignable` in `whatsapp/senders.py`, by the rule
`takes_files`). It then writes the held
rows to `assigned`, creates the Business file with status `queued` and no bytes
yet, writes the upload ledger row, and calls `pg_notify` on
`cuadrao_document_jobs`. It makes no storage call. The Business shows the file
as Leyendo… from that commit.

The request sends 15 statements in those 5 round trips, the start and the
commit among them. `assigning` in
`whatsapp/held.py` runs them on a psycopg pipeline: a statement whose answer
nobody reads (the transaction start, a lock, an insert) waits and travels with
the next statement whose answer is read. Each owner keeps its own statement.
The five trips are: the start, the sender's locks, the held file, the RNC and
the grant; the reading permission; the Business owner's locks and the Business
file's connection; the Business file, the ledger row, the held rows and the
wake; the commit. Only `adopt`'s own statements run on the pipeline. A file
that is already assigned, or whose bytes the Business already holds, writes
nothing there and goes to the older one-step path (`_adopt_in_one_step`) in a
transaction of its own.

**The staged Business file is the only mark that a landing is owed.** An
assigned row owes its landing while the Business file it names is live and
still as the assignment staged it: `queued`, no bytes, no read asked (`OWED`
in `whatsapp/held.py`). No column repeats this. The landing's commit ends the
staged state, so a landing that committed is never owed again and one that
rolled back still is.

The landing is `land` in `src/argus/domain/ingestion/whatsapp/landing.py`.
It asks storage first and saves second, so no save of the Business waits for
storage (#3095). `PostgresHeldFiles.owed` reads the landing with no lock.
`_copy` then
copies the bytes inside the bucket (`SourceObjects.copy`, or `exists` when the
sender owns the Business) with no lock and no connection held. Last,
`PostgresHeldFiles.landing` takes the same locks as the assignment and reads
the rows again, and one transaction hands over a manual assignment's held charge, binds the read,
and places the saved reading through `_finish_read` (the one place a read
becomes a Business record). That transaction asks storage nothing. It trusts
the copy only while the rows name the objects that `owed` read
(`OwedLanding.same_objects`). Rows that name other objects leave the landing
owed. A Business file that is not staged any more, because it was deleted or
settled while its bytes were copied, gets nothing saved. Then
`PostgresDocumentStore.drop_unnamed` erases each copied object that no row
names, under the owner's stored-object lock. A file that was
never read gets its first read queued instead. A crash or a deploy rolls the
transaction back and the next pass lands the file once. A refusal (reading
turned off, a lost grant) leaves the file in the Business unread with its
reason. A storage path names one content, so bytes already at the Business
owner's path are the copy, also when the held copy is gone.

The worker makes a landing pass (`land_owed`) on three triggers and has no
timer for it: its own start, each notification, and the existing sweep when it
first meets a queued file with no bytes and no job. A pass lists the files
that wait in one statement and tries each one once. Storage that refuses a
file ends the pass's tries: the files after it stay owed and still count as
found, so the pass does not ask a storage that is down file after file.
The copy needs no lock. The staged row names the copy's path from the
assignment on, and an erase removes only an object that no row names. The
landing marks the bytes as there only under the owner's locks, while the
staged row still stands. So no erase removes bytes that the landing then
marks as there. Every pass runs on the
sweep's task, in turn with the sweep (`LandingPasses` and `_rest` in
`documents/jobs.py`), so a pass adds no thread and the worker pool stays at
one connection for each read plus one. With WhatsApp intake off the worker
makes no pass at its start.

No clock ends an owed landing. The sweep's dispatch window settles only a
queued file with no bytes that no assignment staged, which is a capture that
died before its bytes arrived. A landing that waits (storage, the database
or a lock is not there) stays owed, the next pass tries it again, and each
try logs one line. Any other error fails the landing for good: in a second
transaction the file is left saved and unread with the error's code, or
`document_delivery_failed` when it names none, like a refused landing. No pass tries
it again, and the same bytes can arrive again. The same transaction marks
the source available when the owner's path holds the bytes, so a retry or a
download needs no new upload. The landing asks storage that before the
transaction, and only when the copy itself never answered. Storage
that cannot answer leaves the landing owed. The sweep makes one pass and
skips the files it found waiting without reading them. A pass that cannot list
them leaves every staged file to the next sweep.
The only unavailable end is inside the landing: the held copy is gone and
the owner's path does not hold the bytes. Then the file ends as
`document_source_unavailable`. A landing that cannot copy while the owner's
path holds the bytes ends saved with `document_delivery_failed` and its source
available.

**The same bytes arriving again land the file first.** When bytes arrive for
a Business that already holds a file with those bytes (a web upload or another sender's assignment),
`DocumentsService._upload` asks `land_first`. If that file still waits for
its landing, it lands before the arrival counts as a duplicate, so the read
it already has stays its only read and the sender's charge moves once. A
caller that is already inside a transaction (the one-step assignment) cannot
start a landing. It gets the retryable `document_busy`, as does an upload
whose landing could not finish, and the file stays owed. A Business that
already holds the bytes before the assignment takes the one-step path, which
places the saved read on that file and asks for no other read.

`_finish_read` writes only for the holder of a live lease on the file, so the
landing takes that lease inside its transaction and releases it before the
commit. It creates no read job. The landing borrows the service's stores with
`on_connection(db, recovers=False)`: no step of a landing recovers from a
failed statement, so a borrow marks no savepoint. A landing of a read file
makes 85 round trips, 37 of them inside `_finish_read`. A landing of an
unread file makes 43. The first of them is the read before the copy, with no
lock. The others run under the owner locks.

**The document worker owns everything after the save.** The read itself runs
in `python -m workflows.document_worker`, like every other read. The same
worker's sweep (`workflows/document_worker.py`) runs the WhatsApp passes.
`FailureReplyUpkeep` in `src/argus/domain/ingestion/whatsapp/document_step.py`
runs the pass that sends the one reply per forward, at most once a minute. It
also cleans reply bookkeeping, at most once an hour. `HeldFileExpiry` in
`src/argus/domain/ingestion/whatsapp/held.py` erases held files `HELD_FILE_WAIT`
after they became held. It runs in the worker's purge pass, at most once a day.
`ReadResume` in `workflows/read_resume.py` resumes reads the held budget refused
on the next Santo Domingo day. It queues the read and returns it to pending in
one transaction on that same existing pass. `HeldRecheck` checks waiting
files on the minute, with no new timer and one statement on unchanged input.

**The document purges run in one pass, once a day.** `Purges` in
`workflows/document_worker.py` is the only schedule they have. Each pass runs
`DocumentExpiry` (documents 7 days in Eliminados and supporting files unlinked
7 days ago) and `HeldFileExpiry` (held WhatsApp files nobody assigned in 30
days). The cadence is the default of `purge_every_seconds` in
`src/argus/domain/ingestion/documents/config.py` (86400 seconds). No hosted
file declares it, and neither purge has an interval of its own. A purge that
fails waits for the next pass. Each pass writes one `Purge pass` log line with
the counts of both purges. The pace is held in the worker's memory, so a worker
that restarts runs the pass again at start. The purges are idempotent. The
closed-Business purge and the account deletion retries are not in this pass.
An operator runs them by hand with the Render `resume-account-deletions` job
(see PRIVATE_LAUNCH_RUNBOOK.md).

**Off means gone.** `WhatsAppSettings` in
`src/argus/domain/ingestion/whatsapp/config.py` owns the switch.
`intake_ready` needs `CUADRAO_WHATSAPP_INTAKE_ENABLED` and a valid shared
`CUADRAO_INGESTION_SECRET_KEY`. `webhook_ready` also needs the verify token,
app secret, access token, sender key and number ID. `replies_ready` also needs
the outbound switch, access token, sender key and number ID. The API builds
the runtime only while `webhook_ready` is true; otherwise the webhook and
signed-in routes answer 404 `whatsapp_unavailable`, except unlinking. With
intake requested but no usable key, startup logs the missing prerequisite
once and internal readiness reports WhatsApp unavailable. The shared worker
keeps reading ordinary documents and skips WhatsApp work, including held
reads, expiry and held read resume. Past receipts keep their WhatsApp channel
and sender while intake is off, because Bandeja reads them from stored rows.

---
# 7. Communication Protocols

## Standard Request / Response (REST)

**Use for:**

- Auth
- Settings
- CRUD operations
- Detail fetches

## Notice push (#2913)

The bell learns by push that a person's notices changed. Nothing polls.

- **Push.** The trigger function `argus_private.nudge_notices()` sends one
  empty `changed` message on the private topic `notices:<user id>` for each
  person whose notices a write changed. The send stores the message as a row
  in the writer's own transaction, so a write that rolls back sends nothing.
  A send that fails never fails the write. [The data model](DATA_MODEL.md)
  § Notice nudges lists the triggers and the changes that send no nudge.
- **One owner of notice facts.** A nudge carries no notice data. It tells the
  listener to read GET `/api/v1/business/notifications` again. That read stays
  the only source of the list, the count and the unread state.
- **Events.** A listener must run no timer. It reads on page load, on every
  channel join or rejoin, when the tab or the window returns, when the browser
  comes back online, after the person's own action, on a nudge and on a click.
  Reads are single-flight. A nudge that arrives during a read causes exactly
  one more read.
- **Fallback.** Push adds speed and is never required. When the channel is
  refused or down, the same events still read. A failed read keeps the last
  list and dot, and the next event reads again.
- **Who may listen.** A signed-in person can listen to their own topic only,
  and no client can send. One policy on `realtime.messages` is that rule.
- **Idle cost.** Push adds no timer and no worker. A database without the push
  schema skips the send. With `CUADRAO_BUSINESS_NOTIFICATIONS_ENABLED` off
  there is no bell and no channel. The triggers still store their rows, and
  no client receives them.

The API serves no socket. App data moves over REST only.

## Deferred: WebSockets

Only introduce later if required for:

- Collaborative sessions
- Many concurrent background jobs

# 8. Stateful vs Stateless Systems

## Stateful Systems

### Supabase

Canonical state store.

**Owns:**

- Users
- Profiles
- Preferences
- Legacy onboarding state (inert compatibility JSON on old profile rows)
- Stored rows of the retired chat product (conversations, messages, chat-turn
  lifecycles). No route or worker reads or writes them; they wait for their
  drop migration. The backtest, research and memory tables are dropped
  ([data model](DATA_MODEL.md)).
- Archived / deleted records
- Feedback records

### Database connections

The API and the document worker are correct behind the Supabase pooler in
transaction mode (port 6543) and in session mode (port 5432). The hosted
`DATABASE_URL` is meant to name the transaction pooler
(`scripts/ops/staging_env_manifest.json`); switching a service is a port
change on `DATABASE_URL`, and so is switching it back. The pooler in
transaction mode lends a server connection for one transaction and takes it
back at commit, so the next transaction on the same client connection can run
on another server connection.

- **One owner of every number.** `src/argus/domain/connection_budget.py` holds
  the pooler's server connection and client limits, the share kept for
  session-mode tools, and each pool's size, warm minimum, borrow timeout,
  lifetime and idle time. `budget_for` reads the pooler mode from the
  `DATABASE_URL` port. In transaction mode one deploy generation's pools sum to
  the server connections left after the session-mode share. In session mode
  (port 5432 or a direct connection) each client pins a server connection, so
  both generations of a deploy fit at once. The worker takes what the API
  leaves. In addition to its SQL pool, each worker holds one listener session.
  Reserve both sessions when transaction-mode worker generations overlap, or
  one in each generation's session-mode budget. The worker's SQL pool gives up
  those slots, not the API pools. `tests/test_connection_budget.py` checks
  both modes.
- **One way to connect.** `TimedConnectionPool`, `connect` and
  `connect_document_listener` in
  `src/argus/domain/db_timing.py` build every pool and every single
  connection. They turn off prepared statements (`prepare_threshold=None`),
  which the pooler cannot keep across transactions, and set TCP keepalives.
  `tests/test_pool_construction.py` fails on any other way to open a
  connection or set a pool size.
- **No session state.** App SQL sets only transaction-scoped settings
  (`SET LOCAL`, `SET TRANSACTION`, `set_config(..., true)`), takes only transaction-scoped
  advisory locks (`pg_advisory_xact_lock`, `pg_advisory_xact_lock_shared`),
  and never uses `LISTEN`, temporary tables or held cursors on
  pooled SQL connections. The one exception is the document worker's
  dedicated socket, named `cuadrao-documents-listener`, which subscribes to
  `cuadrao_document_jobs` once per connection. A Supabase transaction-pooler
  URL uses the same host and credentials on the session port (5432) for this
  socket only. A direct or session URL keeps its port; unknown transaction
  endpoints stay polling-only. The listener does no SQL while waiting. A
  committed notification wakes the existing document pull loop without
  carrying any work data. The existing poll is the fallback for a missing
  notification and retries a lost listener connection. The senders are the
  manual assignment of a held WhatsApp file and the landing that queues a
  first read. Each calls `pg_notify(%s,'')` inside its own transaction, so the
  notification carries no data, leaves at commit and keeps no session state.
  No other pooled SQL sends a notification. The poll cadence does not change.
  `tests/test_session_state_guard.py` keeps the `LISTEN` exception on the
  dedicated connection path only, and the notification on those two senders
  only.
- **The Business lock.** `lock_owner` in
  `src/argus/domain/business/transactions.py` takes one advisory lock per
  Business (`financial_import:<owner>`), always alone. Only a save takes it:
  every write, the export freeze and the month close, so no two of them
  interleave. A read takes no lock and waits for none (#3095). `reading`
  opens one repeatable-read, read-only snapshot, so a read shows committed
  data whole and the database refuses a write or a row lock in it. It trusts
  the authority its request proved. Outside a request, or under a grant with
  an end time, it proves the authority inside the snapshot with no row lock,
  and the end time again when it ends. A `reading` on a transaction lent by a
  write is part of that write. A save holds the lock for its statements
  only. Nothing calls the reading provider while it holds a connection, and
  the landing of a WhatsApp file asks storage before it locks. The older
  WhatsApp paths that still ask storage inside their transaction are named in
  `tests/owner_lock_storage.py`, each with its reason. A real-Postgres test
  that reaches any other function holding this lock, or an owner's
  stored-object lock, across a storage call fails.
  `tests/test_business_owner_lock_postgres.py` proves these, and
  `tests/test_owner_lock_takers.py` names every function that takes the lock.
- **One read per fact.** A GET keeps each Business fact it reads until it
  ends: `once` in `src/argus/domain/request_reads.py`, opened by
  `BusinessRequestAuthorityMiddleware`. Each fact has one owner:
  `UploadIntake.stored` (WhatsApp and email arrivals), `people`,
  `record_context` (accounts), `PostgresSpaceStore.open_space` and
  `PostgresAccessStore.spaces_for`. A request of any other method reads every
  time and proves its authority again in `resolve_actor`, and a `transaction`
  drops what the request kept. The one exception is `READ_ONLY_REQUESTS` in
  `src/argus/api/app_setup.py`: a request of another method listed there
  reads as a GET does. It lists only the export preview, and
  `tests/test_business_export_preview_postgres.py` proves that the preview
  changes no row and sends the same statements however many 606 lines and
  suppliers the month holds. A route joins the list only with that proof.
  `registry_snapshot` reads the DGII register for every supplier of Registros
  in one statement. `shared_reading`
  holds one read transaction that every `reading` of the same Business inside
  it joins. The receipt list, one receipt and the overview read their views
  in one. A read of the Business's receipts takes its stored rows in one too:
  the uploads, their listed reads and the reading setting are read on its
  connection, lent by `DocumentsService.on_connection`. The receipt list, the
  counts, the overview and the Bandeja days of the month close read those
  rows and their views in the same one, so every row of an answer is from one
  moment (#3098). Nothing inside it borrows a second connection, and a
  `transaction` inside it raises (#2633).
  `tests/test_business_one_read_postgres.py` proves the answers stay the same,
  and `tests/test_business_one_snapshot_postgres.py` runs each read on a pool
  of one connection.
- **Closed receipts by their head.** The inbox list, the counts and the
  Bandeja days read the receipts with `BusinessService.open_receipts`. One
  statement reads a head of every upload. A receipt that its one linked draft
  closed is not read further: its status, deleted mark and place in the
  counts come from that head, through the same owners that a whole receipt
  uses (`_closed_views` in `src/argus/api/business_drafts.py`). Every other
  receipt is read whole. `_closed_head` in
  `src/argus/domain/business/receipts.py` is the one owner of the rule: a
  receipt is read whole when it does not link exactly one closed draft, when
  it is not a live upload with a stored draft, when its draft is joined into
  another record, or when a legacy review reads its draft. A reader that
  needs a fact that a head does not hold adds a condition there and never
  reads a head as a receipt. The whole list (`view=all`), the overview and
  one receipt read every receipt whole.
  `tests/business/test_receipt_heads.py` holds the rule, and
  `tests/test_business_open_receipts_postgres.py` proves that each read
  answers as it does from whole receipts (#3098).
- **The identity pool.** The per-request identity read and the legacy History
  readers borrow from `CappedReadPool`. Each borrow is one read-only
  transaction that sets its own statement timeout, because the pooler drops a
  connection's startup options. The transaction start, the timeout and the
  read travel in one round trip.
- **Session-mode tools.** The migration tool, the production migration gate
  and the DGII import keep session state or a session lock, so they use port
  5432. The migration tool and the DGII import refuse port 6543.
  `ARGUS_WORKFLOW_DATABASE_URL`, read before `DATABASE_URL` by the worker, must
  not be set on the worker services.

`tests/test_transaction_pooler_postgres.py` runs the pools through a local
pooler in transaction mode when `CUADRAO_DISPOSABLE_POOLER_URL` names one.

## Stateless Systems

### API Layer

`src/argus/api/main.py` registers the request routers, including
`src/argus/api/routers/auth.py`.

# 9. Third Party Systems

### Supabase

**Use for:**

- Auth
- Database
- Row Security
- Storage (if needed)
- Realtime job status updates

### OpenRouter

**Use for:**

- Receipt and document reading

### PostHog (Server-Side Product Analytics)

**Use for:**

- Measurement-only product analytics for the closed event registry
  (`src/argus/observability/analytics_events.py`): the wave 1 events and the
  Business pilot's six events (`src/argus/domain/business/analytics_events.py`,
  sent by `src/argus/domain/business/analytics.py`). `docs/DATA_MODEL.md`
  section 12.1.1 lists every event and property. The sink re-validates each
  event against the registry and refuses anything else.
- Aggregate funnels, retention, and loop-health questions, and per-Business
  document volume, read cost and correction rates for pricing.
- Unhandled API and document read exceptions, as class name, route or job,
  hashed actor and stack frames only (`capture_exception` in
  `src/argus/observability/envelope.py`).

**Do not use for:**

- Frontend autocapture or session replay.
- Person profiles.
- Feature flags or product behavior decisions in this slice.

### Observability Stack

Minimal but critical for Alpha stability.

- **Logs**: Structured logs (Loguru) sent to service provider logs.
- **Request Tracking**: `X-Request-Id` headers across all flows.
- **Error Alerts**: Error monitoring (e.g. Sentry) for exception tracking.
- **Latency Monitoring**: Request-time tracking for API and Engine.

# 10. Canonical Product Objects

- **User**: Identity + preferences.

Authenticated profile language is product state, not browser state. Signup
validates the selected language and creates the profile with its server-derived
locale in the same server-owned path. Login and reload hydrate the
authoritative profile before rendering the authenticated application.

The language a visitor sees is decided in this order: the account's saved
language once signed in; else a choice saved on the device (the one `i18nextLng`
key); else the default, which is `es-419` on a Cuadrao Business build that ships
Spanish and `en` otherwise. The browser's language is a logged-out hint on a
consumer build only; a Business build never reads it. The auth page offers the
other language by its own name; a press switches at once and the choice is saved
on the account at sign-in. A key the shown language lacks is read from that
language's own chain (`en` for English readers, `es-419` then `en` for Spanish
readers), and both locale files carry the same keys, which a test enforces.

# 13. Retired simulation execution

No application worker starts or finalizes a backtest. The receipt reader runs separately.

# 14. Search Architecture

- **Business records.** `public.business_search_index` is the only source of
  record matches. `src/argus/domain/business/search_index.py` uses the same
  matcher for grouped results and list IDs. `GET /business/search?q=` returns
  groups with totals and up to five rows per kind. Titles, Bandeja labels, 606
  answers and original media types for those rows come from their existing
  owners at read time (`src/argus/api/business_search_groups.py`). The old
  per-kind paged search was retired in [#2787](https://github.com/cuadrao-ai/argus/pull/2787).
- **List matches.** `GET /business/search/matches?q=&list=` returns IDs, not
  pages. `shared/cuadrao_shared/business_search_lists.json` defines the kinds:
  Bandeja uses documents and email deliveries; Registros uses expenses and
  sales. Bandeja filters by the returned IDs. The Registros report query uses
  the same matcher directly on the server. A document with a matching record
  still matches Bandeja; only the grouped search hides that duplicate when the
  record is also among the kinds shown.
- **Actividad.** `GET /business/activity` applies `q` and the person, area,
  action group and date filters in `src/argus/domain/business/activity/queries.py`,
  not on the loaded rows. Results continue through history by cursor. That
  query owns the actor facet; `catalog.filter_facets` in the same directory
  owns the area and action group facets allowed by permissions and invoicing
  availability.
- **Setting jumps.** `web/components/business-app/useVisibleBusinessSettings.ts`
  supplies the visible rows and tabs to search and Negocio from the current
  grant and Business state. A setting hit opens its tab and focuses its row.
- **Typing.** `web/lib/search-request.ts` owns the 150 ms wait, cancellation
  and retention of the last successful answer while a newer non-empty query
  loads in the same scope. The search window (`WorkspaceSearchResults.tsx`),
  Bandeja (`useIndexedListSearch.ts`) and Registros
  (`BusinessReportsPanel.tsx`) use it.

# 15. Deletion / Archival Model

## Soft Delete Preferred

Use soft-delete patterns where practical.

**Supports:**

- Recently deleted
- Recovery UX
- Analytics continuity

# 16. Security Model

## MVP Priorities

- Secure auth flows
- Row ownership enforcement
- Protected private user data
- Safe API boundaries

## Defer Complexity

- Enterprise roles
- Team accounts
- Advanced permissions

# 17. Scalability Philosophy

Design clean seams now, not heavy systems now.

## Good Now

- Stateless APIs
- Explicit contracts
- Durable job status
- Normalized data model

## Later

- Autoscaling workers
- Queue systems
- Advanced quotas
- Distributed tracing
- Realtime fanout systems

# 18. Deployment Shape

Simple, scalable, and practical Alpha hosting.

- **Frontend**: current Next.js Render web service; static/CDN only after a
  route/auth audit proves it preserves the app experience and authorization
  boundary.
- **Backend**: Render Web Service (FastAPI).
- **Database/Auth**: Supabase (Postgres + Auth).

Private-alpha release validation is governed by the founder-approved contract in
`docs/specs/private-alpha-release-integrity-contract.md`. One checked-in
machine-readable profile owns non-secret API, web, workflow, locale, capability,
and canary expectations. Candidate SHA is a runtime input, not profile content.
The profile is authoritative for desired release mode: release validation fails
if `render.yaml`, live Render configuration, or effective API/web/workflow mode
disagrees. Fast local memory/synthetic/mock-auth execution is useful development
evidence but cannot substitute for production-parity Supabase/Postgres/real-auth/
live-provider/Render-Workflow evidence.
The release manifest records the profile hash, environment fingerprints,
deployed service SHAs, and full real-user Spanish signup-to-evidence-to-decision-
to-recall canary evidence for that same candidate.

## Picture conversion

Every picture decode and encode (a person's photo, the Business logo, a
Business picture upload and its crop) goes through `converted` in
`src/argus/domain/profile_images/images.py`. It refuses to run on the event
loop, so the routes run it on a worker thread, and at most `CONVERSIONS` (2)
run at once in one API process. A conversion that waits more than
`CONVERSION_WAIT_SECONDS` (2) for a slot answers 503
`profile_image_storage_unavailable` and logs `picture_conversions_busy`
(#2680). A Business picture upload or save checks access in a short
transaction, converts with no database connection held, then checks access
again in the transaction that stores the result
(`src/argus/domain/business/workspace_postgres.py`, #2685).

## Person photos at API start

A person's photo is stored at `people/{user_id}/{sha256}.webp`.
`Subject.address` in `src/argus/domain/profile_images/service.py` is the one
owner of that rule, and the row's `sha256` is the published `photo_version`. A
stored address never changes content. Readers sign only that address. Photos
uploaded before this rule are at `people/{user_id}/256.webp`, and the API gives
no URL for such a photo until it has a copy at its versioned address.

The API makes the copies when it starts. `start_profile_images` in
`src/argus/api/profile_images.py` runs one pass of
`ProfileImages.copy_legacy_photos` before the API serves a request. No deploy
command and no Render setting is involved.

- The pass reads every `profile_photos` row and takes the rows oldest first,
  50 at a time (`LEGACY_PHOTO_BATCH`). The photos at `256.webp` are the oldest
  rows, so the pass reaches them first.
- For each batch the pass asks the bucket, in one call, whether every
  versioned address has an object (`ProfileImageObjects.all_stored`). A batch
  that is in place costs that one call.
- For a batch that is not in place, the pass lists each person's folder. When
  the versioned address is not there and `256.webp` is there and hashes to the
  row, the pass copies it. The pass finishes a batch before it asks about the
  next one.
- The pass handles each person under that person's photo lock
  (`ProfileImageStore.locked`), the same one a replace, a cleanup and an erase
  hold. Under it the pass reads the row again and skips a row that is gone or
  names another photo. An account deletion that erased the folder first left
  no `256.webp` to copy, and one that erases after removes the copy.
- A start that runs out of time keeps every copy it made. The next start gets
  past each finished batch in one call and goes on from the first unfinished
  one, so repeated starts copy every photo. A start copies at least one photo
  when its time covers one call for each finished batch and the folder lists
  of one batch.
- The pass removes nothing. The `256.webp` objects stay, so an earlier API
  version still finds every photo it stored.
- A row with no object at either address, or with a `256.webp` that is another
  photo, is counted in the log line and skipped.
- The start waits at most 15 seconds (`LEGACY_PHOTO_COPY_SECONDS`) for the
  pass. A pass that fails or runs out of time is logged and the API starts. A
  photo that has no copy yet shows as initials until the next start.
- The log lines are counts and error kinds, never a person.

A person's `256.webp` goes when that person next replaces or removes their
photo, or when their account is deleted. Removing the remaining `256.webp`
objects and this pass is a separate later cleanup.

Rolling the API back to a version from before versioned addresses is safe for
photos stored before this deploy. It is not safe for a photo uploaded or
replaced after it: that photo has no `256.webp`, and the earlier version fails
every read that lists its person, `GET /me` included. Before such a rollback,
give each of those people a `256.webp` copy of their photo or delete their
`profile_photos` row. The earlier version also removes only `256.webp`, so a
photo removed or an account deleted during the rollback leaves the versioned
object in the bucket.

Deploy the API before the web app. The web app works in either order:
`web/lib/identity-picture-cache.ts` downloads a picture on each page load when
the response has no version, and an older web build ignores the version.

## Registered-account boundary

The API accepts registered sessions only. The request identity check in
`src/argus/api/request_identity.py` refuses anonymous identities, including ones
created before #2170. Production sets
`CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED=false`, so the allowlist and qualifying
Business invitations or grants admit registered accounts, not the retired guest
switch. The [API contract](API_CONTRACT.md#7-authentication-endpoints) owns the
admission behavior.

No job expires stored guest data. The guest retention pass was removed in #2815,
and the [data model](DATA_MODEL.md#51-guest_workspaces) describes the tables that
remain until the separate database retirement.

# 19. Failure Handling Standards

## AI Failure

User must still receive graceful fallback and retry path.

## Partial Failure

Never leave user confused.
