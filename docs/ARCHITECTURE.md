# ARCHITECTURE.md

## Existing Runtime Architecture and Technical Contracts

**Status:** Active | **Alpha Architecture v1 Locked**
**Audience:** Engineers, AI agents, founders
**Purpose:** Define the existing runtime's technical boundaries and intended contracts. The [MVEE](specs/argus-minimum-viable-ecosystem-experience.md) owns product experience. New financial-record, ingestion, household, and native-client architecture remains to be designed through explicit scoped work.

> [!IMPORTANT]
> **Locked Status**: No structural architecture shifts (service ownership changes or protocol swaps) are allowed without explicit approval. Additive refinements and implementation detail documentation are permitted.

> [!NOTE]
> This document contains both existing system descriptions and intended runtime contracts. Check code and release evidence for availability. Resolve a concrete discrepancy in the assigned scope; this document does not select the architecture of the new ecosystem or authorize an unrelated migration.

---

# 1. Architecture Philosophy

The existing conversational runtime and backtesting engine are infrastructure
that the approved ecosystem carries forward.

Their architectural responsibilities remain:

- Preserve conversational state, grounded responses, and artifact continuity.
- Keep quantitative execution reproducible and separate from interpretation.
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
| Render Workflows | Extend the existing backtest execution foundation to assigned import and export jobs. Receipt reads run in a plain background worker instead, as recorded below. | Separate task families, persisted product state, duplicate-safe effects, bounded retries and recovery after interruption. This extension is not already delivered. |
| LangGraph | Start from the existing orchestration and checkpointing foundation. | Define Cuadrao's state and action contract. Preserve the active Argus runtime until its authorized transition; do not start a second chat brain per client. |
| Mem0 and pgvector | Reuse the existing semantic-recall integration; retain Supabase/Postgres as the storage foundation rather than adding a second memory database. | Define Cuadrao recall scope, consent, correction, revocation, deletion and first-release availability in #826. The current adapter configures pgvector and returns canonical record IDs; this is code evidence, not hosted enablement evidence. |
| On-demand context injection | Retrieve the permitted records and memories needed for the current request. | Resolve retrieved IDs through current authorization and canonical records before model dispatch. Define bounded context selection and stale/deleted/revoked-result handling; similarity is not authority or financial truth. |
| Supabase and financial services | Keep identity, storage and canonical financial operations under existing owners. | Complete the approved space contract and share the same actions across manual and conversational entry points. |
| OpenRouter, Perplexity and Grok voice | Retain the [selected provider direction](specs/argus-decision-log.md#ai-providers). | Connect only assigned capabilities with shared consent and server-side credentials. Voice selection does not settle first-release inclusion. |
| Resend and Apple push | Keep Resend for approved email uses; use direct APNs for iOS push. | Deliver the assigned inbox/push journey with private payloads. Email templates do not expand consumer Updates or household invitation channels. |

React Email and react-pdf are candidates for their assigned template and business
PDF work, not new consumer launch dependencies. Specialist OCR needs evidence of
lower total correction effort and cost against the existing vision path.

Founder-locked clarification, October 4: LangGraph, Mem0/pgvector, scoped
on-demand context injection and Render Workflows are the starting stack for
Cuadrao's continuous agentic chat. Temporal, Inngest, Trigger.dev and Novu are
not additional launch dependencies. Evaluate a replacement or addition only
against a demonstrated unmet requirement in the assigned slice, including
recovery, approval waits or scheduling. Braintrust is optional evaluation and
tracing tooling; quality evaluation remains required without selecting it.
Reconcile any external trace content and retention before transmitting user data.
This lock supersedes the earlier blanket pgvector deferral for Cuadrao memory;
it does not authorize a general vector-search rewrite, provider activation or a
new runtime. No library license or copied application-code rights are established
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
checkpoints or memory infrastructure needed by its successor. Preserve current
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

## Conversational Surface

### Chat Workspace

The existing conversational workspace. The MVEE defines its role alongside the other ecosystem surfaces.

Contains:

- conversation thread
- AI messages
- user messages
- starter prompts
- progress states
- result cards
- follow-up actions

## Retrieval and Account Surfaces

### Recents

Mixed chronological feed of:

- chats
- completed backtests
- durable idea/evidence activity

### Legacy Strategy and Collection Records

Retained only for owner-scoped historical reads. No dedicated UI, API router,
or write path remains; durable idea/evidence recall lives in Omnisearch.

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
        |
        +--> Render Workflow (Backtest Execution Plane)
                |
                +--> Supabase Market Data Cache
                |
                +--> Market Data Provider (Alpaca / Kraken)
                |
                +--> Backtest Engine (Simulation Logic)
                |
                +--> Supabase Result Records
```

**Later Optional:**
- **Static/CDN Frontend Delivery**: only after a route/auth audit proves the app
  experience and authorization model remain intact.
- **Alternate Execution Backend**: always-on workers or external compute if
  Render Workflows do not meet reliability or cost needs.
---
# 5. Frontend Architecture

## Existing Alpha web surface

The public website is built from `marketing/` and the signed-in Business web
app from `web/`. The personal mobile apps are archived.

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
ranges, financial-record and household design, ownership/task breakdown, and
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

- Chat UI
- Streaming responses
- Optimistic interactions
- Auth flows
- Surface navigation
- Rendering metrics/results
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
  a read runs (`useReceiptInboxRefresh.ts`). A write made on kept data wins
  over a read that was already out. Kept money and statuses are never final: the backend's answer replaces them,
  and a failed answer shows the screen's usual failure.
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
- Create durable backtest jobs
- Trigger execution workflows
- Hydrate job/result state from Supabase
- Stream responses
- Enforce quotas (Usage Counters)
- Enforce rate limits
- Enforce per-user and global backtest concurrency limits
- Enforce engine constraints
- Enforce asset_class coherence (Same-asset runs only)
- Expose clean APIs

## Non-Goals

- Rendering UI logic
- Storing long-term state in memory
- Becoming deeply stateful
- Importing or executing the heavy backtest stack in the API startup path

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
cap. No route saves a Personal document.

**Year check.** The reader often writes the wrong year. An issue date is a year
to check when the reader wrote it (origin `extracted`) and its year is not the
upload year: the year, in America/Santo_Domingo, when the record's first file or message arrived. A date from the QR or from a person is never checked.
Such a record stays out of Listos, in Por resolver with the reason
`check_details`. A single approval must name `check_details` and every other
gap in `accept_gaps`, and every gap must be confirmable. `year_to_check` in
`src/argus/domain/business/bandeja_group.py` owns the rule. The dossier carries
its answer (`upload_year`, `year_to_check`), and the review calendar offers the
date in the upload year from that answer. The web compares no years.

### Bandeja

What the person sees lives in
[the Business web app design](../.agent/designs/cuadrao-business-app/DESIGN.md#bandeja).
The server decides the group and the label of every Bandeja row. The web
renders them and decides neither.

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
| `bandeja_group`, `listo_gaps`, `confirmable`, `missing`, `reasons` | The Bandeja label, ordered draft gaps and gaps a person may accept over. For accepted records, the dossier and Registros return the same ordered `missing` codes. Each code has a field and locale key in `reasons`. | `bandeja_group.RULE` and `listo_gaps`, `reporting_projection.readiness` through the reporting store, and `missing_reasons.REASONS` |
| `review_flags`, `rnc_registry_status` | The checks on the amounts and numbers, and what the DGII register says of the RNC. | `review_flags.py`; `supplier_registry_read` in `actions/dossier.py` |
| `amounts_check` | Whether Montos adds up: `adds_up`, `difference` with the amount left over, or `unchecked`. | `amounts_check` in `review_flags.py`, which the `amounts_mismatch` flag also reads |
| `note_kind` | The note the record is: `credit`, `debit` or null. | `record_note` in `fact_blockers.py`, on the type table in `fiscal_identity.py` that the 606 and 607 checks read |
| `source_owned_fields` | The declaration fields that always follow their source, so their row is read-only: a purchase's Tipo de ID, and Propina legal. | `source_owned` in `amount_inheritance.py` |
| `history` | Every saved revision with its before and after. | `business_draft_revisions` |
| `approval_available`, `approval_action`, `delete_available`, `restore_available` | The actions the caller may take now. | `dossier` |

**One owner per fact.** The list row and the dossier read the same owner for a
shared fact. The pill is `bandeja_group.label`, from the same `group_of` rule
that labels the Bandeja row. The reasons are `listo_gaps`, and the approve
route reads that same rule again inside its transaction. A linked value comes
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
`purchase_review.remaining_amount`: the net less the typed side, or blank
when nothing is left.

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
holds how many digits an RNC and a cédula have.
`shared/cuadrao_shared/business_details_limits.json` holds the longest each
detail may be. The server validates with them and the web sizes its fields
with them.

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

**The API keeps only the webhook.** `receive_whatsapp_webhook` in
`src/argus/api/routers/whatsapp.py` checks the provider's signature, parses the
delivery, and calls `WhatsAppIntake.handle` in
`src/argus/domain/ingestion/whatsapp/intake.py` inside the request. For each
message the request commits a claim on its `whatsapp_inbound_messages` row,
finds the active sender link, downloads the media, saves it through
`DocumentsService.upload`, queues a read where one is allowed, and settles the
row. Only then does WhatsApp get its 200. If any message is unfinished, the
request answers 503 `whatsapp_webhook_retry` and WhatsApp delivers again. A
redelivery retakes a claim whose 90-second lease (`CLAIM_SECONDS`) has run out.
A message settled as `captured`, `linked` or `rejected` answers 200 with no new
work, and a `failed` one is tried again once its lease has run out. A crash
before the save therefore loses nothing. The API starts no WhatsApp task, timer or loop of its
own. The only tasks are the claim heartbeat and the work of the request itself.

**The sender link decides who sent a file.** The webhook keys every lookup on
an HMAC of the signed sender number under `CUADRAO_WHATSAPP_SENDER_KEY`
(`WhatsAppKeys` in `src/argus/domain/ingestion/whatsapp/identity.py`). Message
text, file names and captions never choose a person or a Business. A number
with no active link gets no download and no read. Only a code-shaped token in
its text is looked up, to finish linking.

**Eligible Businesses decide where a file can go.** `SenderBusinesses` in
`src/argus/domain/ingestion/whatsapp/senders.py` keeps the person's grants that
have the `prepare` permission, whose Business has an RNC or cédula, and whose
Business has automatic reading on. `DocumentsDestination` in
`src/argus/api/whatsapp.py` stages a file in the one eligible Business when
there is exactly one. With none, or with two or more, it saves a held file: a
private draft in the sender's Personal partition, marked `whatsapp_held`, with
a `whatsapp_held_files` row (`src/argus/domain/ingestion/whatsapp/held.py`).
When the sender has two or more eligible Businesses and the link's consent is
on, the held file gets one read under the sender's own held read count. `route_document` in
`src/argus/domain/ingestion/whatsapp/routing.py` then compares the issuer and
buyer RNC from that read with the eligible Businesses only. One match moves the
file and its read into that Business through `DocumentsService.adopt`, with no
second read. Any other result keeps it held with a reason.

**The document worker owns everything after the save.** The read itself runs
in `python -m workflows.document_worker`, like every other read. The same
worker's sweep (`workflows/document_worker.py`) runs three WhatsApp passes.
`FailureReplyUpkeep` in `src/argus/domain/ingestion/whatsapp/document_step.py`
runs the pass that sends the one reply per forward, at most once a minute. It
also cleans reply bookkeeping, at most once an hour. `HeldFileExpiry` in
`src/argus/domain/ingestion/whatsapp/held.py` erases held files `PURGE_AFTER`
after they arrived. It runs in the worker's purge pass, at most once a day.
`ReadResume` in
`workflows/read_resume.py` also resumes held reads that the held read count
refused, the next Santo Domingo day.

**The document purges run in one pass, once a day.** `Purges` in
`workflows/document_worker.py` is the only schedule they have. Each pass runs
`DocumentExpiry` (documents 7 days in Eliminados and supporting files unlinked
7 days ago) and `HeldFileExpiry` (held WhatsApp files nobody assigned in 7
days). The cadence is the default of `purge_every_seconds` in
`src/argus/domain/ingestion/documents/config.py` (86400 seconds). No hosted
file declares it, and neither purge has an interval of its own. A purge that
fails waits for the next pass. Each pass writes one `Purge pass` log line with
the counts of both purges. The pace is held in the worker's memory, so a worker
that restarts runs the pass again at start. The purges are idempotent. The
closed-Business purge and the account deletion retries are not in this pass.
An operator runs them by hand with `scripts/ops/scheduled_maintenance.py`
(see PRIVATE_LAUNCH_RUNBOOK.md).

**Off means gone.** `WhatsAppSettings` in
`src/argus/domain/ingestion/whatsapp/config.py` owns the switch.
`webhook_ready` is true only when `CUADRAO_WHATSAPP_INTAKE_ENABLED` is true and
the verify token, app secret, access token, sender key and number ID are all
set. `replies_ready` needs intake and `CUADRAO_WHATSAPP_OUTBOUND_ENABLED` on,
plus the access token, sender key and number ID. The API builds the WhatsApp
runtime at startup only while `webhook_ready` is true. While it is false, the
webhook and every signed-in WhatsApp route answer 404 `whatsapp_unavailable`,
except unlinking. On the worker, the reply pass sends
nothing without `replies_ready`. Held reads, held expiry and read resume run
whenever `CUADRAO_WHATSAPP_INTAKE_ENABLED` is true, with or without webhook
credentials (`held.py`, `workflows/read_resume.py`). With replies on and no
`CUADRAO_INGESTION_SECRET_KEY`, a service stops at startup
(`validate_whatsapp_startup`). Past receipts keep their WhatsApp channel and sender
while intake is off, because a Bandeja list reads them from stored rows.

---
# 7. Communication Protocols

## Chat Messaging

**Preferred MVP Transport:** SSE (Server Sent Events)

**Use for:**

- AI token streaming
- Progress updates
- Request-scoped stage updates
- Partial explanations

**Why:**

- Simpler than WebSockets
- Ideal for one-way streaming
- Lower implementation overhead

## Backtest Job Status

**Private-Alpha Transport:** API polling on durable job rows now; Supabase
Realtime is the selected target once the first workflow-backed path is stable.

**Use for:**

- queued/running/succeeded/failed/canceled/expired job updates
- result-card hydration after the chat request has ended
- refresh/reload recovery from durable state

API SSE remains request-scoped. Do not hold long-lived API streams open for
workflow-duration backtests.

## Standard Request / Response (REST)

**Use for:**

- Auth
- Settings
- CRUD operations
- History
- Run requests
- Detail fetches

## Deferred: WebSockets

Only introduce later if required for:

- Collaborative sessions
- Many concurrent background jobs
- Persistent live market feeds

# 8. Stateful vs Stateless Systems

## Stateful Systems

### Supabase

Canonical state store.

**Owns:**

- Users
- Profiles
- Preferences
- Legacy onboarding state (inert compatibility JSON on old profile rows)
- Conversations
- Messages
- Durable chat-turn lifecycle records
- Legacy Strategy and Collection rows (read compatibility only)
- Backtest jobs
- Backtest history
- Computed answers (a tool result card and its computation marker on an
  assistant message; no run)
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
  leaves. `tests/test_connection_budget.py` checks the arithmetic, so the port
  change is safe in either direction.
- **One way to connect.** `TimedConnectionPool` and `connect` in
  `src/argus/domain/db_timing.py` build every pool and every single
  connection. They turn off prepared statements (`prepare_threshold=None`),
  which the pooler cannot keep across transactions, and set TCP keepalives.
  `tests/test_pool_construction.py` fails on any other way to open a
  connection or set a pool size.
- **No session state.** App SQL sets only transaction-scoped settings
  (`SET LOCAL`, `set_config(..., true)`), takes only transaction-scoped
  advisory locks (`pg_advisory_xact_lock`, `pg_advisory_xact_lock_shared`),
  and never uses `LISTEN`, `NOTIFY`, temporary tables or held cursors.
  `tests/test_session_state_guard.py` enforces it.
- **The Business lock.** `lock_owner` in
  `src/argus/domain/business/transactions.py` takes one advisory lock per
  Business (`financial_import:<owner>`). Every write, the export freeze and
  the month close take it alone. `reading` takes it shared and makes the
  transaction read only in the same statement, so reads
  of one Business run together and a shared holder cannot write (#2697). A
  `reading` outside a request that proved the caller's authority, or under a
  grant with an end time, is a `transaction`. The document worker holds the
  lock only in short transactions, never while it waits on the provider or
  storage. `tests/test_business_owner_lock_postgres.py` proves both.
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
  in one. Nothing inside it borrows a second connection, and a `transaction`
  inside it raises (#2633).
  `tests/test_business_one_read_postgres.py` proves the answers stay the same.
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

### Market Data Cache

Temporary performance state owned by Supabase first. It accelerates repeat
provider reads across users and workflows, but it is not the source of truth for
portfolio results, persistence, or quotas.

**Owns:**

- Fresh market data snapshots keyed by provider, asset class, symbol, timeframe,
  data window, and schema version
- Expiry metadata based on market/timeframe clocks
- Cache hit/miss evidence for job execution metadata

## Stateless Systems

### API Layer

`src/argus/api/main.py` registers the request routers, including
`src/argus/api/routers/auth.py`.

### AI Orchestrator (Stateless Per Request)

Build prompt → call LLM → parse response → validate facts → route.
- **Rule**: The API opens no LangGraph checkpointer. The investing chat that used one was retired in #2001, and its checkpointer was removed after it. `InMemorySessionManager` is not used.
- One LLM call per turn for intent classification. Downstream calls (explain, clarify, name suggestion) are permitted but do not reclassify intent.

### Execution Workflow (Stateless)

The runtime compute process that executes simulations. In the private-alpha
target architecture this is a Render Workflow task, not the API process. It
loads pandas/numpy/vectorbt/numba and the backtest engine only for the lifetime
of the job.

### Backtest Engine (Domain Logic)

The simulation logic (Numba/Python) that calculates metrics and returns results.
It remains domain code in the monorepo, but the production runtime boundary is
the workflow execution plane. Execution realism (trading fees + slippage) is
modeled in the engine behind `ARGUS_ENABLE_EXECUTION_REALISM`. The capability is
active by default, while modeled costs remain opt-in per idea. An explicit
`false|0|off|no` value is the kill switch and preserves the pre-realism cost path
byte-identical, so evidence artifacts stay reproducible across the flag boundary.

*Stateless systems should scale horizontally later.*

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

- Chat intelligence
- Strategy extraction
- Explanations

### Market Data Provider

**Use for:**

- Historical price data
- Supported symbols

Provider ownership:

- Alpaca is primary for equity and crypto availability.
- Kraken public REST complements coverage for currency pairs and crypto fallback.
- Provider-specific windows are execution truth. Kraken OHLC returns only the latest 720 candles per interval, so the runtime must ask the user to shorten the request or widen the timeframe when the requested window cannot be served.
- Backtests remain single asset class per run: `equity`, `crypto`, or `currency_pair`.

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

Argus does not have one canonical object. It has multiple first-class objects.

- **User**: Identity + preferences.
- **Conversation**: A thread representing one isolated idea journey.
- **Message**: A unit inside a conversation.
- **Strategy definition**: A supported executable template + parameters used in
  conversational drafts and immutable run configuration, not a saved-record
  surface.
- **Backtest Run**: Immutable simulation result.
- **Legacy Strategy / Collection record**: Owner-scoped historical data kept
  read-compatible without a current create, manage, or navigation surface.
- **Asset**: Supported symbol/instrument metadata (includes `asset_class`).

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

# 11. Conversation Model

## Multi-Chat Required

Each conversation is isolated.

**Reasons:**

- Cleaner context windows
- Lower memory leakage
- Easier retrieval
- Idea-oriented UX
- Better organization

## Memory Boundary (Alpha)

**AI may use:**

- Current thread history
- User profile/preferences

*AI should not depend on unrelated thread memory.*

> [!TIP]
> **Global Rule**: Historical Collection rows may contain mixed asset classes.
> Backtest runs may not mix asset classes operationally, and no current flow
> creates or manages Collections.

## Conversational Runtime Architecture

The agent runtime is a **LangGraph `StateGraph`** executing a pipeline of named stages. The graph is the execution contract. No routing logic exists outside the graph's conditional edge functions.

This section describes the investing chat runtime retired in #2001. The API no
longer opens its LangGraph checkpointer or reserves a database connection for
it. The `checkpoint_migrations`, `checkpoints`, `checkpoint_blobs` and
`checkpoint_writes` tables remain in the database with no reader until a later
cleanup drops them.

### Tool Stack

| Tool | Role | Scope |
|---|---|---|
| **LangChain** (`langchain_openrouter`, `langchain_core`) | LLM call layer | `ChatOpenRouter`, `.with_structured_output()`, `.ainvoke()`, `SystemMessage`/`HumanMessage`/`AIMessage` types |
| **LangGraph** (`langgraph.graph`) | Graph execution layer | `StateGraph`, `astream_events()`, thread-scoped state |

These responsibilities are absolute and do not cross. Routing is not implemented inside LangChain calls.

### Pipeline (Per Turn)

```
HTTP POST /api/v1/chat/stream (SSE)
    │
    ▼
[Pre-flight] Auth validation, quota check (stateless, no LLM)
    │
    ▼
[LangGraph: astream_events()]
    ├── [interpret]  LLM classifies intent, extracts strategy fields, detects semantic_turn_act.
    │                Post-LLM validation only: symbol resolution, asset parity, date limits,
    │                missing required fields. → streams stage_start event immediately.
    │
    ├── [clarify]    if needs_clarification → LLM generates context-aware question.
    │                No hardcoded prompt templates. → streams question tokens.
    │
    ├── [confirm]    if ready_for_confirmation → deterministic confirmation card assembly.
    │                → streams stage_outcome event; frontend renders card.
    │
    ├── [execute]    declaration policy gates the actual callable before any launch payload.
    │                Local calls return immediately; backtests retain confirmation and jobs.
    │                → streams declaration-owned tool_progress with typed argument facts.
    │
    ├── [explain]    backtest success → LLM generates result narrative from metrics.
    │                Direct tool answers use their typed result/card binding without this call.
    │                → streams explanation tokens.
    │
    └── [next_step]  LLM suggests follow-up actions. → streams next-step chips.
    │
    ▼
SSE stream: done event with final payload
```

### Executable tool declarations

`domain/capability_registry.py:get_tool_catalog` is the catalog assembly point.
Each declaration binds a real callable's typed argument and return models to its
description, cross-argument rules, domain and units, failure semantics, execution
cost, confirmation callback, progress template, and versioned card presenter.
Its schema, catalog text, runtime dispatch and result projection derive from
those declarations. Availability derives from the existing feature-flag owner.
Strategy templates retain their registry and unsupported-admission checks.

The interpreter's system prompt, seven intents and response schema remain
unchanged. Catalog-driven model selection is parked for roadmap decision 9.
The existing validated Run action calls the declared backtest with its canonical
`StrategySummary`; the same confirmation owner checks the approved inputs.
Unapproved direct calls return `confirmation_required`, and one approval cannot
authorize a second backtest. Research declarations expose the typed query and
shape supported by the existing service, preserving its routing and retrieval
contracts. This lane adds no question-to-tool classifier or production calculator.

The callable's models generate a closed nested input tree for schema and runtime
validation. Unknown fields are rejected at their owning level; explicit maps
retain their declared openness. Legacy models retain their read behavior.
Neutral `domain/tool_contracts.py` transports import no catalog or backtest code;
serializer-pinned model paths remain unchanged. Outcomes distinguish `succeeded`,
`invalid`, `ambiguous`, `bounded`, and `unavailable`. Unsuccessful outcomes cannot
carry an answer. Cross-argument blank rules count `None`; zero remains known.

`tool_result_cards` and per-call `tool_jobs` retain each call's identity through
streaming, publication, worker completion and reload. Existing workers, quota,
cost ledger and persistence owners remain authoritative. The card presenter owns
display facts while the callable owns the typed result. Local editable tools
recompute through the guarded message-artifact writer: the original unknown
stays blank and the input revision advances with the result. Public sharing
freezes a computed answer's card as its own `calculation` leaf through the
shipped selected-turn contract.

A computed answer is an artifact without a run. The answering model, the
research provider or the no-search voicing answer, returns its prose and one
typed calculation request with each input's source; the runtime holds every
input to that source, computes in process, fills the prose's figures from the
card and publishes it, and the one marker owner
(`argus.domain.computation_marker`) writes `metadata.computation` from it. Every
later reader derives from that pair and nothing else: a decision stores its
inputs and re-runs the declaration's one compute function, Search projects an
answer dossier and counts results under an asset, the conversation rail ticks a
result, comparison lines up two cards' typed facts in Python, continuing copies
the card into a new chat, and sharing freezes it. None of these creates a
backtest run, a job, an evidence artifact or a strategy. The only paid read is
a refresh of cited inputs the user starts, which goes through the research
allowance and the cost ledger like a turn.

### Registered in-process calculations

`get_calculation_declarations()` in
`src/argus/domain/calculations/__init__.py` is the only catalog of free
calculations. Do not restate that inventory here: names, count, and modules
belong to that owner. Each registered calculation is local, never confirmed,
and recomputes in process through its own compute function. CI derives the
live set from the same owner (for example
`tests/domain/calculations/test_web_fixture.py` reads
`get_calculation_declarations()`), so a new registration cannot leave a
hand-maintained doc table behind.

Open product work that is not yet registered in that catalog, including
candidates under PR #634, is out of scope for this architecture summary until
it lands in `get_calculation_declarations()`.

Recovery preserves the current question's ownership. When interpreter candidates
fail, focused strategy repair requires a typed strategy read from that same turn;
an outage, a ticker, or a pending test cannot supply that intent. An unread turn
keeps the interpreter-unavailable recovery and retry contract. Likewise, the
current interpretation must identify an answer to a pending need before it can
block knowledge or arithmetic; the previous `await_user_reply` alone cannot.

Inline research attempts share the active turn's remaining deadline. The lookup
ladder reserves the normal knowledge-voicing timeout (at most half the remaining
turn) for the existing answer-without-lookup path, and bounds both the provider
transport and its async wait. The turn also owns a single-use call reservation
for that recovery answer, so interpreter retries cannot consume its last attempt.
A cancelled sync provider may still finish remotely,
so its admission charge is retained and its late result is never published or
cached. Interpreter-unavailable copy names failed question understanding in both
locales without assuming the user requested a test.

Progress is a declaration locale key with typed arguments, emitted when that
call executes. Graph-stage events retain operational meaning and cannot select
product prose. A stage without tool progress renders a neutral loader. This
path requires no extra model call.

### NLU Ownership Rule

The LLM is the **only NLU layer**. Deterministic code validates facts it cannot know — it does not classify intent, detect approval signals, or generate user-facing text.

Structured action chips are not natural-language NLU shortcuts. They enter LangGraph as explicit product operations attached to the current confirmation or result artifact. Normal user text still reaches the structured LLM interpreter before routing decisions.

| Layer | Owns |
|---|---|
| LLM (interpret node) | Intent, task_relation, semantic_turn_act, strategy field extraction, social/approval/education detection, assistant_response |
| Deterministic (post-LLM) | Asset class parity check, date range limit check, missing required fields check |

No regex gate intercepts a user message before the LLM sees it. No hardcoded natural language string competes with the LLM's response in any stage file.

User-facing prose is language-agnostic by construction. The runtime keeps no
per-language copy tables: LLM-authored prose is written in the detected turn
language, degraded/recovery copy renders from typed codes, and result chrome
renders from typed keys the frontend localizes (B4, #154). English/Spanish parity
is proven by the eval harness, not hardcoded. See `docs/CONVERSATIONAL_RUNTIME.md`
— "Language-Agnostic Prose Composition".

### Session State Rule

`TaskSnapshot` is the authoritative in-turn state. It stores only non-derivable fields:
- `pending_strategy_summary` — strategy under construction
- `confirmed_strategy_summary` — strategy approved for execution
- `last_stage_outcome` — what the runtime last did
- `latest_backtest_result_reference` — artifact pointer to last completed run

Derived state (missing fields, pending needs, field provenance) is computed fresh each turn from `pending_strategy_summary`. It is never persisted.

### Durable Chat-Turn Lifecycle Ownership

Supabase owns the current durable lifecycle of every accepted non-backtest chat
turn.
The lifecycle record answers whether accepted work is still running or reached
a durable terminal outcome. Chat turns admitted under `chat.run_backtest` use
the durable `backtest_jobs` lifecycle instead, so the two records do not compete
to own one execution. The chat-turn lifecycle does not store conversation
meaning, route the graph, queue work, or replace messages.

The chat request boundary durably creates `accepted` with the user message. The
runtime worker moves it to `running`. Terminal assistant persistence owns
`completed`, while the existing terminal-runtime-failure guard owns
`recoverable_failed`. A server-side reconciler, invoked on the next chat POST
and conversation-message read, owns stale `abandoned` or `reconciled` outcomes.
SSE delivery and the frontend never own these transitions: a lost response is
transport ambiguity until durable state proves otherwise. Exact transition and
read semantics live in `docs/API_CONTRACT.md` under
`contract-chat-turn-lifecycle`; the current-state persistence shape lives in
`docs/DATA_MODEL.md` section 8.1.

### Conversation Activity and Read Projection

The API combines `chat_turn_lifecycles`, conversation-scoped `backtest_jobs`,
fully finalized Run/evidence truth, and `conversation_read_states` into one
activity projection. Operation state and attention state are independent: a
task can be working while an older completion is still unseen. The frontend
renders this typed projection; it does not scan prose or infer completion from
transport events.

Conversation and History pages project activity only after pagination, in one
owner-scoped batch of at most 100 task ids. Reads may reconcile at most 20 stale
turns using the existing lifecycle evidence predicate, but never advance read
state. Mark-read mutations lock and revalidate the referenced terminal source
before advancing the monotonic boundary. Activity reads and mutations do not
change `conversations.updated_at`, previews, ordering, or list cursors.

### Conversation Artifact Continuity

Conversation text is input, not state truth. Once a confirmation card, result
card, saved strategy, or failed-action artifact exists, every subsequent turn
must first resolve the active artifact anchor before interpreting the user
message as a new task.

Artifact anchors are resolved in this order:

1. The structured action payload attached to the user turn.
2. The latest active confirmation card in the same conversation.
3. The latest completed backtest result referenced by the turn or conversation.
4. The latest retryable failed-action artifact, if the user is retrying that
   failure.
5. No artifact anchor, which means the turn starts a new idea.

After an anchor is resolved, the runtime builds the working draft from the
artifact's canonical configuration (`confirmation_payload`, completed
`backtest_run.config_snapshot`, saved strategy state, or failed-action launch
payload). The LLM may interpret the user's messy text as a patch over that
draft, but omitted artifact fields must carry forward. A date-only edit cannot
erase assets, contribution amount, cadence, timeframe, benchmark, or strategy
type that were already canonical in the anchored artifact.

The deterministic guardrail layer applies the patch and validates the resulting
draft. If the patched draft is executable, Argus emits a new confirmation card.
If required information is genuinely missing, Argus asks a targeted
clarification. Generic guidance such as "try next" must never replace an
artifact-patch response when the user is attempting to modify or rerun a known
setup.

Failure and retry artifacts follow the same rule. A retry button represents one
specific failed action and payload. Later turns that create a new active draft,
new confirmation, completed result, or explicit cancellation must supersede or
expire stale retry affordances so the user never has to guess what "Retry" will
do after reload.

# 12. Strategy Architecture (Alpha)

## Controlled Template System

Users speak freely. AI maps requests into supported templates.

**Example:**

User says: *"Buy Tesla after oversold dips."*

Mapped internally to:
```json
{
  "template": "rsi_mean_reversion",
  "symbol": "TSLA",
  "rsi_threshold": 30
}
```

## Why This Model

- Reliable execution
- Lower hallucination risk
- Simpler engine integration
- Faster shipping

# 13. Backtest Execution Flow

1. User requests simulation in chat
2. API validates request (symbol set, **asset_class parity**, and quota)
3. AI extracts supported strategy config if needed
4. API creates a durable `backtest_jobs` row with status `queued`
5. API triggers a Render Workflow with a compact job id or payload reference
6. Workflow marks the job `running`
7. Workflow reads fresh market data from Supabase cache or fetches from provider
   on cache miss
8. Strategy kernel produces raw signals
9. Execution reducer applies long-only position state, cash, sizing, and policy
   constraints
10. Engine computes metrics and chart markers from executed fills only
11. The shared typed finalizer idempotently commits the immutable run, Idea,
    IdeaVersion, EvidenceArtifact, and enriched result-card identity as one
    logical operation. Local/in-process execution uses this same boundary.
12. Workflow marks the job `succeeded` only after finalization returns the
    complete identity and links `result_run_id`; a recoverable finalization
    failure uses the existing `failed` status with
    `failure_code = finalization_failed` and `retryable = true`.
13. Supabase Realtime notifies the browser of job status changes.
14. The server reconciles a completed asynchronous job to its canonical
    finalized result before the chat UI hydrates durable Supabase records. The
    result, evidence, and decision identities therefore survive reload; reload,
    history, and search cannot expose partial or client-reconstructed state.
15. The finalized run appears in history.

The execution ledger is the boundary between strategy logic and result
presentation. Signals are diagnostics until they become order intents and fills.
Long-only runs must ignore exit signals while flat and duplicate full-position
entries while already long. Chart markers, trade counts, win-rate inputs, and
user-facing trade explanations consume fills, not raw triggers.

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

## Archive Preferred for Chats

Chats may be archived without loss.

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
- Render Workflow execution boundary
- Supabase-backed market data cache
- Durable job status
- Normalized data model

## Later

- Autoscaling workers
- Queue systems
- Advanced quotas
- Distributed tracing
- Realtime fanout systems
- **Mixed-Asset Support**: Deferred until custom benchmark and complex allocation systems exist.

# 18. Deployment Shape

Simple, scalable, and practical Alpha hosting.

- **Frontend**: current Next.js Render web service; static/CDN only after a
  route/auth audit proves it preserves the app experience and authorization
  boundary.
- **Backend**: Render Web Service (FastAPI).
- **Database/Auth**: Supabase (Postgres + Auth).
- **Backtest Execution**: Render Workflows for pay-per-run execution.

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

## Guest Identity and Policy Boundary

Supabase Auth owns both permanent and anonymous identities. Anonymous users
receive the ordinary `authenticated` Postgres role; verified Auth truth
(`is_anonymous`) plus an active `guest_workspaces` row determines guest status.
Editable profile metadata, browser state, and the frontend flag never determine
authorization.

One request-scoped typed account context is the server policy owner for guest
capabilities, fixed expiry, and lifetime allowances. The existing conversation,
LangGraph, message settlement, and backtest-admission paths remain the only
runtime and accounting owners.

Two server flags own separate policy boundaries:

- `CUADRAO_GUEST_ACCESS_ENABLED` defaults on; explicit `false` is the emergency
  bootstrap kill switch.
- `CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED=false` in production separately
  controls ordinary permanent-account access, so production is invite only.
  Staging sets it to `true` for internal use. Unlike the guest flag it fails
  closed when unset, so an environment that omits it denies public registration.
  The production rule in `scripts/ops/staging_env_manifest.json` owns the value.

`NEXT_PUBLIC_GUEST_ACCESS_ENABLED` also defaults on and selects presentation
only; explicit `false` restores the preserved auth-first landing. An explicit
client/server disagreement fails closed. With the flag false, as in
production, the allowlist owns signup and login admission: only an email with an
active row enters, and a disabled row still refuses it. When the flag is true,
the allowlist owns role elevation and explicit denial only, and an absent row no
longer blocks. With the flag false and `CUADRAO_BUSINESS_INVITE_ADMISSION_ENABLED`
true (default false; staging and production set it to true), the Business invitation and grant tables admit exactly the email a live
invitation or grant on an open Business names; a disabled allowlist row still
refuses it, and an email admitted only that way cannot start a Business or
invite anyone.
Turning the server guest flag off stops bootstrap only: active verified guests
drain through their fixed expiry or conversion instead of being abruptly
deauthorized.

Cleanup is a bounded privileged database operation. It locks the Auth identity
and workspace, removes an eligible conversation graph, guest feedback text,
and matching LangGraph checkpoint thread, then deletes the anonymous Auth row
inside that same transaction. Claimed source identities receive a
reconciliation grace and are deleted only after the transferred graph has zero
remaining source owners. This closes the cross-system check/delete race and
cannot delete a converted or permanent account.
Append-only cost and route/security evidence may remain only with privacy-safe
nullable attribution. No hosted Supabase setting is changed by the feature
branch.

# 19. Failure Handling Standards

## AI Failure

User must still receive graceful fallback and retry path.

## Engine Failure

Show honest error + preserve conversation.

## Market Data Failure

Retry or explain temporary issue.

## Partial Failure

Never leave user confused.

# 20. Implementation Dependency Order

### Layer 1: Truth Layer
- `PRODUCT.md`
- `ARCHITECTURE.md`
- `API_CONTRACT.md`
- `DATA_MODEL.md`

### Layer 2: Runtime Foundation
- Auth
- Conversations
- Messages
- Persistence

### Layer 3: Intelligence Layer
- Starter prompts
- Extraction prompts
- Response streaming

### Layer 4: Engine Layer
- Templates
- Execution
- Metrics
- History

### Layer 5: Polish Layer
- Search
- Feedback
- Feature flags

# 21. Architecture Decision Filter

When choosing any technical path, ask:

> *Does this preserve the separation between deterministic simulation truth, LLM-owned language, and contextual intelligence?*

If not, it likely should wait.

# 22. Agent Runtime Decision Filter

When writing any code that touches `src/argus/agent_runtime/`, ask:

1. **Does this add a regex, localized stop-word/alias table, display-label token matcher, or early-return gate before the LLM call?** If yes, stop. Move language interpretation to the LLM system prompt or consume typed action metadata instead.
2. **Does this store derived state in `TaskSnapshot`?** If yes, stop. Compute it fresh from `pending_strategy_summary` instead.
3. **Does this add natural language strings to a stage file?** If yes, stop. The LLM generates the response; stage files orchestrate only.
4. **Does this use `.invoke()` on the graph in production?** If yes, stop. Use `astream_events()` instead.
5. **Does this add a second LLM call for intent classification?** If yes, stop. One classification call per turn.

If the answer to any of these is "yes", the change reintroduces the brittleness the runtime remediation exists to eliminate.
