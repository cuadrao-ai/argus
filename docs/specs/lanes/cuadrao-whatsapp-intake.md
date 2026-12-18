# WhatsApp intake, as built

WhatsApp intake turns a photo or PDF that a linked person sends to the Cuadrao
number into a document in one of their Businesses. A file that no fact can place
waits privately for that person in their WhatsApp settings. WhatsApp is intake
only. No agent reads or answers text.

This page states what the code on the integration branch does. How the parts
fit together lives in
[the architecture section on WhatsApp intake](../../ARCHITECTURE.md#whatsapp-intake).
How to configure and run it lives in
[the WhatsApp pilot runbook](../../runbooks/cuadrao-whatsapp-pilot.md). Request
and response shapes live in [the API contract](../../API_CONTRACT.md). Tables
and row security live in [the data model](../../DATA_MODEL.md).

## One number belongs to one person

A sender link joins one WhatsApp number to one registered person, not to a
Business. Each person has at most one active link, and each number has at most
one active link. The link stores an HMAC of the number under
`CUADRAO_WHATSAPP_SENDER_KEY`, the last four digits, the reply language and the
link time. It never stores the number itself.

To link a number, the person opens **Ajustes** > **WhatsApp**
(`web/components/settings/WhatsAppLinkModal.tsx`). The Inicio setup step for
WhatsApp opens the same panel.

1. `GET /api/v1/whatsapp/link` returns the link state, the Businesses that
   receive, the held file count, and the current consent notice with its token.
   It answers 404 `whatsapp_unavailable` unless intake is on and the person has
   a link, a held file, or a grant with the `prepare` permission.
2. `POST /api/v1/whatsapp/link-codes` sends back that token. Pressing
   **Vincular mi WhatsApp** is the consent. The server keeps the exact notice
   text from `LINK_DISCLOSURES` in
   `src/argus/domain/ingestion/whatsapp/ai_consent.py`. The route refuses with
   409 `whatsapp_setup_required` when the person has no eligible Business, and
   with 409 `whatsapp_consent_disclosure_stale` when the notice changed. It
   allows five codes per person per ten minutes in each API process, then
   answers 429 `whatsapp_link_code_rate_limited`.
3. The response holds an 8-character code that lasts ten minutes and the
   message `CUADRAO <code>`. When `CUADRAO_WHATSAPP_DISPLAY_PHONE_NUMBER` is
   set, it also holds a `wa.me` link with that message filled in and a QR code
   of the link. A new code cancels every unused earlier code of that person.
4. The person sends the message from their own WhatsApp. The webhook looks up
   code-shaped tokens only for a number with no active link. The code links the
   number when it is unused and unexpired, its notice still matches, and the
   person still has an eligible Business. Linking ends any other active link
   of that number and of that person, then records the consent on the new link.

`DELETE /api/v1/whatsapp/link` ends the person's link and their unused codes.
It works whatever the switches say. A typed phone number proves nothing.

## Who can send, and to which Businesses

A Business is eligible for a person when all of these are true
(`SenderBusinesses` in `src/argus/domain/ingestion/whatsapp/senders.py`):

- The person holds a grant there whose role has the `prepare` permission. In
  `src/argus/domain/business/roles.py` those roles are `owner`, `admin` and
  `editor`. A `viewer` cannot send.
- The Business has an RNC or cédula.
- The Business has automatic reading on.

The code reads eligibility again at every capture, routing step, re-check,
assignment and read. The Business selected in the app plays no part.
`receiving_channels.whatsapp.available` on `GET /api/v1/business/workspace` is
true when that Business is eligible for the signed-in person.

## One fiscal ID per open Business

Routing by RNC needs each number to name one Business. The unique index
`spaces_open_business_rnc_uidx` (migration
`20261127214124_open_business_rnc.sql`) allows one open Business per RNC or
cédula. Closed Businesses do not count. A fiscal profile save or a Business
reopen that would repeat a number answers 409 `business_rnc_registered`. The
save response carries `context.existing_grant_id` only when the caller already
holds a live grant on the Business that has the number. A save that changes the
fiscal ID counts toward a limit of five checks per person per ten minutes, then
answers 429 `too_many_requests`.

## What happens to each message

The webhook is `POST /api/v1/webhooks/whatsapp`. It accepts a body of at most
512 KiB with a valid `X-Hub-Signature-256`, and it keeps only messages sent to
the configured `CUADRAO_WHATSAPP_NUMBER_ID`. It answers 200 only after every
message in the delivery is settled. Otherwise it answers 503
`whatsapp_webhook_retry`, and WhatsApp delivers again.

| The message | What Cuadrao does |
| --- | --- |
| Any message from a number with no active link | Settles it with no download, no read and no file. A code-shaped text tries to link (above). |
| Text, or a type other than image and document, from a linked number | Settles it as `rejected`. The sender gets the guidance reply (below). |
| An image or document from a linked number that is not JPEG, PNG or PDF | Settles it as `rejected` with `whatsapp_media_unsupported`, with no download. |
| A JPEG, PNG or PDF from a linked number | Downloads it from the messaging provider, saves it, and places it (next section). A file over the document size limit, or one whose provider media link has expired, is not saved and is reported as not received. |

A caption is kept as the document's `source_text`. It never chooses a person or
a Business. A file whose bytes the sender already has waiting, or that is
already in one of their eligible Businesses, is a duplicate. A duplicate keeps
the one existing file and starts no new read.

## Where a file goes

One rule places a file, and it runs only on the file's read (`route_read` and
`route_document` in `src/argus/domain/ingestion/whatsapp/routing.py`). The
file lands in the one eligible Business whose RNC or cédula is the issuer or
the buyer of that read. A sale matches the issuer's Business and a purchase
matches the buyer's Business. No match, or more than one, keeps the file held
with that reason. Nothing else places a file: not the number of Businesses the
sender has, and not the Business selected in the app. A sender with one
Business who sends a file for another RNC keeps that file held.

Every new file is first held for its sender (next section). `DocumentsDestination`
in `src/argus/api/whatsapp.py` saves it, and then:

- **The sender has an eligible Business.** While the number stays linked, the
  file gets one read under the sender's held read count. The rule runs in the
  transaction that saves that read. A file it places reaches the Bandeja
  already read, with no second read, and it is never shown in a Business its
  read did not name. A read the Bandeja would label «No se pudo leer» is never
  placed by an RNC it shows. The file waits as `read_failed`.
- **The sender has none.** The file is held unread, with no read.

The document worker checks held files again once a minute (`HeldRecheck` in
`workflows/held_recheck.py`). When a Business becomes able to take a file, the
file moves on its own, with no action from the sender:

- A held file that was read goes through the same rule again. One match lands
  it through the same path as an assignment (`DocumentsService.adopt`). Any
  other result stores the reason of that latest decision.
- A file held unread as `no_eligible_business` is read once the sender has an
  eligible Business and the number is still linked. Its read then routes it.

The re-check acts on a sender only when something that decides where their
files go has changed: a Business they can reach was created, closed or
reopened, its RNC or its reading setting changed, a grant on it changed, or
one of their held files changed. A worker that restarts checks every sender
with a held file once.

Each routing decision writes one log line, `whatsapp_file_routed`. It carries
the held file's connection ID, the route (`business` or the reason), the
number of eligible Businesses, whether the read had a buyer and an issuer RNC,
and the trigger: `read_finished`, `recheck`, or `delivery` for a file sent
again whose earlier read is still saved. It never carries an RNC or a phone
number.

## Held files

A held file is a private draft in the sender's own Personal partition, marked
`whatsapp_held`, with one row in `whatsapp_held_files`. Row security lets a
person read only their own rows. A held draft makes no record and does not
appear in the document list. The row's `reason` is one of these:

| `reason` | When |
| --- | --- |
| `no_buyer_rnc` | The read found no match and no buyer RNC or cédula. |
| `no_match` | The read found a buyer RNC or cédula that is not one of the sender's eligible Businesses. A Business the sender cannot reach and a number that no Business holds get this same reason, so a reason never shows that another Business exists. |
| `two_matches` | More than one eligible Business matches. |
| `no_eligible_business` | The sender has no eligible Business. The file was not read, or its read ended after the last one stopped being eligible. |
| `held_read_cap` | The held read count for the day is spent. The read runs again the next Santo Domingo day. |
| `read_failed` | The read failed or found nothing to read, or the link ended before the read started. |

The reason is the outcome of the file's latest routing decision
(`routing.py` decides every value, and `set_reason` in `held.py` stores it).
No reason is written before the read that decides it. While a file's read is
queued or running, the list shows the file as being read and not its reason.
The stored reason is then `read_failed`, which stays true if that read never
ends.

The held read count allows `CUADRAO_WHATSAPP_HELD_READS_PER_DAY` reads per
person per Santo Domingo day (default 100). Every WhatsApp read starts on it,
because no Business is known before the read. A read whose file lands in a
Business moves to that Business's count, as in an assignment (below). A
Business at its read limit therefore does not delay a WhatsApp read. The held
read count does. `src/argus/domain/business/read_budget.py` owns it.

The sender works with held files in the same WhatsApp settings panel
(`web/components/settings/WhatsAppHeldFiles.tsx`):

- `GET /api/v1/whatsapp/held-files` lists each waiting file with its reason,
  arrival, expiry, media type and preview link. It also lists the eligible
  Businesses for the picker. It names no other Business.
- `GET /api/v1/whatsapp/held-files/{held_id}/preview` returns the file. An
  unread photo comes back as a copy rebuilt without its metadata.
- `POST /api/v1/whatsapp/held-files/{held_id}/assign` moves the file to a
  chosen Business through `DocumentsService.adopt`. It checks eligibility again
  and refuses with 403 `business_permission_denied` when the sender lost it. A
  file that was read keeps that read and is never read again. When the
  Business has reads left today, the read moves from the held count to the
  Business count. When the Business is at its limit, the read stays on the held
  count, the file still lands, and the Business count does not go over. An
  unread file starts one read in the Business.

A held file that nobody assigns is erased, objects included, `PURGE_AFTER`
after it arrived. `PURGE_AFTER` is seven days, in
`src/argus/domain/business/contracts/deletion.py`.

After the person unlinks, their held files stay until they assign them or the
files expire, and the panel stays while any file waits. A read that already
reached the provider finishes and places or holds its file. A held read that
had not started does not run, and its file shows `read_failed`. No reply goes to
a number after it is unlinked.

## Replies

Every reply answers the sender's own message inside WhatsApp's 24-hour service
window. It uses the link's reply language: the web language at the time the
person made the code. Cuadrao never sends a template and never starts a
conversation. No reply carries a link. The words live in `REPLIES` in
`src/argus/domain/ingestion/whatsapp/replies.py`. Replies go out only while
`CUADRAO_WHATSAPP_OUTBOUND_ENABLED` is on.

- **A new file.** The webhook marks the message as read. That is the only
  thing the API sends for a file.
- **Linking.** A linked number hears `linked`. A code that cannot link hears
  `whatsapp_link_code_invalid`. Each number gets at most one of these per Santo
  Domingo day. Any other message from an unlinked number gets no reply.
- **Text from a linked number.** The guidance reply, at most once per Santo
  Domingo day.
- **Files.** The document worker sends one reply per forward. Files from one
  sender join one group until a minute passes with no new file. While a file is
  still being read, the reply waits, up to three minutes after the last file.
  The reply then says how many files arrived, how many are in each Business's
  Bandeja (up to five Businesses by name), how many wait without a Business,
  how many were duplicates, which ones could not be received, how many will be
  read tomorrow, and how many are still being read.
- **Daily limit.** A reply that reports a file that was not received counts
  toward `CUADRAO_WHATSAPP_REPLY_DAILY_LIMIT` per sender per UTC day (default
  10). The last allowed one says that no more such notices go out that day.

## Enviado por

A WhatsApp receipt names the person linked to the sending number
(`receipt_senders` in `src/argus/domain/business/sent_by.py`). When that person
has no display name, it shows the last four digits. The link belongs to the
person, so closing a Business leaves the link alone.

## Actividad

A receipt that reaches a Business gets one Actividad row: an upload by the
person linked to the sending number, with the WhatsApp channel after the
action. The row is written in the transaction that publishes the receipt in
the Business (`record_whatsapp_upload` in
`src/argus/domain/business/transactions.py`). That is the routing, re-check or
assignment of a held file. A redelivery, a receipt the Business already holds,
a refused message and a file still held privately add no row.

## While WhatsApp is off

`CUADRAO_WHATSAPP_INTAKE_ENABLED` is the one switch, and it is `false` by
default. Intake also needs every WhatsApp credential, the document surface and
document extraction. While intake is off:

- The webhook and every signed-in WhatsApp route answer 404
  `whatsapp_unavailable`, except `DELETE /api/v1/whatsapp/link`.
- The WhatsApp settings panel and the WhatsApp row in Agregar do not show.
- The API runs no WhatsApp work. The document worker sends no reply, runs no
  held read, checks no held file again and erases no held file.
- Past receipts keep their WhatsApp channel and Enviado por.

## Where the code lives

| Part | Owner |
| --- | --- |
| Settings and the switch | `src/argus/domain/ingestion/whatsapp/config.py` |
| Webhook and signed-in routes | `src/argus/api/routers/whatsapp.py` |
| Startup, surface gate and destination | `src/argus/api/whatsapp.py` |
| Claim, link check, download and settle | `src/argus/domain/ingestion/whatsapp/intake.py` |
| Sender links, codes and messages | `src/argus/domain/ingestion/whatsapp/store_postgres.py` |
| Eligible Businesses | `src/argus/domain/ingestion/whatsapp/senders.py` |
| Routing rule and every held reason | `src/argus/domain/ingestion/whatsapp/routing.py` |
| Held files and their expiry | `src/argus/domain/ingestion/whatsapp/held.py` |
| Re-check of held files | `workflows/held_recheck.py` |
| Held read count and hand-over | `src/argus/domain/business/read_budget.py` |
| Assignment, and routing after a held read or a re-check | `DocumentsService` in `src/argus/domain/ingestion/documents/service.py` |
| Reply words | `src/argus/domain/ingestion/whatsapp/replies.py` |
| Reply grouping | `src/argus/domain/ingestion/whatsapp/reply_groups.py` and `reply_groups_postgres.py` |
| Worker passes | `src/argus/domain/ingestion/whatsapp/document_step.py` and `workflows/document_worker.py` |
| Settings panel | `web/components/settings/WhatsAppLinkModal.tsx` and `WhatsAppHeldFiles.tsx` |
