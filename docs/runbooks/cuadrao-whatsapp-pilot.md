# Run WhatsApp intake on staging and production

This runbook sets up, turns on, turns off and checks WhatsApp intake in one
environment. What intake does lives in
[the WhatsApp intake spec](../specs/lanes/cuadrao-whatsapp-intake.md). How it is
built lives in
[the architecture section on WhatsApp intake](../ARCHITECTURE.md#whatsapp-intake).

Use synthetic receipts and approved test accounts only. Keep secret values out of
commands, evidence, logs and chat. Never copy a runtime secret into a developer
worktree. The release owner handles the messaging provider's developer console,
credentials, the hosting dashboard's configuration and deploys.

## Read the known gaps first

These gaps are true at the integration branch today. Each one changes a step
below.

- **Staging and production share one messaging provider app.** The target is one
  provider app per environment, each with its own number, callback, app secret,
  access token and verify token. Until that exists, two settings keep the
  environments apart. Each environment's `CUADRAO_WHATSAPP_NUMBER_ID` drops
  every delivery for another number (`parse_delivery` in
  `src/argus/domain/ingestion/whatsapp/payload.py`). Each environment's
  `CUADRAO_WHATSAPP_SENDER_KEY` is different, so a link made in one environment
  never matches in the other.
- **The document worker needs the verify token and the app secret.** The worker
  treats intake as ready only when all five credentials are set
  (`intake_ready` in `src/argus/domain/ingestion/whatsapp/config.py`).
  `render.yaml` and `scripts/ops/staging_env_manifest.json` do not declare
  `CUADRAO_WHATSAPP_VERIFY_TOKEN` or `CUADRAO_WHATSAPP_APP_SECRET` on the worker.
  Without them, the worker runs no held read and erases no held file. Replies
  still go out, because they need only `replies_ready`.
- **The API needs the ingestion key when replies are on.** With
  `CUADRAO_WHATSAPP_OUTBOUND_ENABLED` on and no `CUADRAO_INGESTION_SECRET_KEY`,
  every message from a linked number answers 503 and is never saved. The
  staging API declares the key. The production API in `render.yaml` does not,
  and the manifest marks it unset for production.
- **`CUADRAO_WHATSAPP_REPLY_GROUP_WAIT_SECONDS` does nothing.** The code reads it
  and never uses it. A forward's reply waits for one quiet minute (`QUIET` in
  `src/argus/domain/ingestion/whatsapp/reply_groups_postgres.py`).

## Settings each service needs

The API is `cuadrao-api` or `cuadrao-api-staging`. The document worker is
`cuadrao-documents-worker` or `cuadrao-documents-worker-staging`. Every WhatsApp
setting reads only its `CUADRAO_WHATSAPP_*` name. There is no fallback name.

| Setting | API | Document worker | Why |
| --- | --- | --- | --- |
| `CUADRAO_WHATSAPP_INTAKE_ENABLED` | Yes | Yes, the same value | The one switch. `false` by default. |
| `CUADRAO_WHATSAPP_OUTBOUND_ENABLED` | Yes | Yes, the same value | Replies go out only while it is on. |
| `CUADRAO_WHATSAPP_VERIFY_TOKEN` | Yes | Yes (see the gaps) | The API answers the provider's callback check with it. |
| `CUADRAO_WHATSAPP_APP_SECRET` | Yes | Yes (see the gaps) | The API checks each delivery's signature with it. |
| `CUADRAO_WHATSAPP_ACCESS_TOKEN` | Yes | Yes | The API downloads media and marks messages read. The worker sends replies. |
| `CUADRAO_WHATSAPP_SENDER_KEY` | Yes | Yes, the same value | Keys every link and message. Never change it. |
| `CUADRAO_WHATSAPP_NUMBER_ID` | Yes | Yes | The only receiving number the environment accepts, and the number replies come from. |
| `CUADRAO_WHATSAPP_DISPLAY_PHONE_NUMBER` | Yes | No | Builds the `wa.me` link and QR code. Without it, the person types the code. |
| `CUADRAO_WHATSAPP_HELD_READS_PER_DAY` | Declared | Yes | Held reads per person per day. The worker charges them. Default 100. |
| `CUADRAO_WHATSAPP_REPLY_DAILY_LIMIT` | No | Optional | Not-received notices per sender per UTC day. Default 10. |
| `CUADRAO_WHATSAPP_GRAPH_API_VERSION` | Optional | Optional | Default `v23.0`. A malformed value keeps intake off. |
| `CUADRAO_INGESTION_SECRET_KEY` | Yes, when replies are on | Yes, when replies are on, the same value | Seals the sender's number for the reply. |

The API also needs `CUADRAO_FINANCIAL_ACCOUNTS_ENABLED`,
`CUADRAO_INGESTION_ENABLED` and `CUADRAO_DOCUMENT_EXTRACTION_ENABLED` set to
`true`. The worker needs `CUADRAO_DOCUMENT_EXTRACTION_ENABLED` to read. The
manifest copies the worker's intake and outbound switches from the API.

In `render.yaml`, production declares intake and outbound `false`. The staging
API declares both `true`. The staging worker reads both from the dashboard.

## Never change the sender key

Set `CUADRAO_WHATSAPP_SENDER_KEY` once per environment, from a new random value.
Give the API and the worker of that environment the same value. Never reuse one
environment's value in another.

The code stores each number, message ID and link code only as an HMAC under this
key (`WhatsAppKeys` in `src/argus/domain/ingestion/whatsapp/identity.py`). If the
key changes, these things happen:

- Every linked number stops matching its link. Its files are not downloaded and
  it gets no reply, as for a number that was never linked. Every person must
  link again.
- Every unused link code stops working.
- A redelivery of an earlier message looks like a new message.
- Replies that were waiting to go out are dropped.

## Set up the provider callback

Do these steps once for each environment's provider app.

1. In the provider's developer console, open the environment's provider app.
   Note the receiving **Phone number ID**, generate the access token, and copy
   the **App secret**.
2. Choose a verify token: a long random string that you keep private.
3. Set the settings in the table above on both services. Keep
   `CUADRAO_WHATSAPP_OUTBOUND_ENABLED` at `false`.
4. Turn intake on (next section). The callback check answers 404 while intake
   is off, so the provider cannot verify it before that.
5. In the provider app's WhatsApp webhook settings, set the callback URL to
   `https://<API host>/api/v1/webhooks/whatsapp` and enter the verify token.
   Verify and save.
6. Subscribe the webhook to the `messages` field only.

The provider shows the callback as verified only after the API answered its
challenge.

## Turn WhatsApp on

1. Confirm that both services have every setting in the table above.
2. Set `CUADRAO_WHATSAPP_INTAKE_ENABLED=true` on the API and the worker.
3. Deploy both services. The API builds the WhatsApp runtime only at startup,
   and only while intake is ready.
4. Search the API log for `WhatsApp intake is enabled without its credentials`.
   If it is there, a credential is missing and intake stays off.
5. Run the configuration check (below).
6. To send replies, set `CUADRAO_WHATSAPP_OUTBOUND_ENABLED=true` on both
   services, confirm `CUADRAO_INGESTION_SECRET_KEY` on both, and deploy both.

## Turn WhatsApp off

1. To stop replies only, set `CUADRAO_WHATSAPP_OUTBOUND_ENABLED=false` on both
   services and deploy both. Files still arrive and are placed.
2. To stop intake, set `CUADRAO_WHATSAPP_INTAKE_ENABLED=false` on both services
   and deploy both.

While intake is off, the webhook answers 404 `whatsapp_unavailable` and keeps
nothing from the delivery. The WhatsApp settings panel and the Agregar row are
gone. A person can still unlink. Held files stay, and while intake is off no
held read runs and no held file expires.

## Check the configuration

1. Record the API and web commit IDs that the environment runs.
2. Run the offline check inside that environment's runtime. Do not source a local
   secrets file.

   ```bash
   poetry run python scripts/ops/check_whatsapp_pilot.py
   ```

3. If a credential check is approved, run it once in the same runtime.

   ```bash
   poetry run python scripts/ops/check_whatsapp_pilot.py --probe-credential
   ```

   The check makes one read-only request for the configured number ID. It follows
   no redirect and does no retry. Each network step has a five-second timeout,
   and the check stops past 64 KiB or ten seconds.

4. To look at delivery failures, export a staging JSONL log window of at most
   1 MiB. Record its start and end times. Pass it to the check, then delete the
   export.

   ```bash
   poetry run python scripts/ops/check_whatsapp_pilot.py --events temp/pilot-events.jsonl
   ```

5. Read each result on its own. `configuration=configured` means the switch and
   the required values are present. `credential.status=authorized` means the token
   can read the number. Neither one proves a callback, a download, a draft or a
   delivered reply.
6. If the check exits with code 2, follow its `actions`. Exit code 0 means the
   check found no problem. It is not acceptance.

## Replace the access token

1. Have the release owner confirm that the new token belongs to the approved
   system user, app and messaging account, with access to the receiving number
   only.
2. Record its expiry and data-access expiry from the provider's developer
   console. Record an absent expiry as absent.
3. If the old token fails with code `190` and subcode `463`, it expired. Subcode
   `464` concerns the token user's unconfirmed account. Other `190` failures need
   validity and revocation checks. A permission denial needs the app, account and
   number assignments checked.
4. Update `CUADRAO_WHATSAPP_ACCESS_TOKEN` on both services. Leave the verify
   token, app secret and sender key alone.
5. Deploy both services. The API builds its media and reply clients at startup.
6. Run the credential check once and record the result with the revision.
7. Revoke the old token only when separately approved.

## Find a receipt that did not arrive

1. Look in the Bandeja of each Business the sender can upload to. Then ask the
   sender to open **Ajustes** > **WhatsApp** and look under the files that wait
   without a Business.
2. A 200 from the webhook means every message in that delivery was settled. A 503
   means WhatsApp delivers it again.
3. Do not build or replay a webhook payload, and do not change database rows.
4. If the file is in neither place, ask the sender to send the original file once
   more. The same bytes are a duplicate when they already arrived, and a
   duplicate starts no second read.
5. A file in **Se lee mañana** waits for its Business's read limit. A held file
   with `held_read_cap` waits for the sender's held read count. The worker reads
   each one again once its limit resets, with no action from anyone. For a held
   file, the worker also needs the settings in the known gaps.

## Prove one receipt on staging

1. Confirm the callback, the `messages` subscription, the token, the receiving
   number and the staging switches.
2. Confirm that the approved test sender is linked and has at least one eligible
   Business: a `prepare` grant, an RNC or cédula, and automatic reading on.
3. Have that sender send one fresh synthetic receipt to the staging number.
4. Confirm the signed callback in the API log, one draft in the intended
   Business's Bandeja or the sender's held files, and, with replies on, the
   sender's reply.
5. Send the same file again. Confirm one receipt and one read.
6. Stop before approval. Remove only temporary exports and test data that the
   owner approved for removal. Keep the link, the subscription and the switches.

Logs never hold a phone number, message text, media ID or provider message ID.
They hold a short digest prefix.

## Environment record

The release owner fills this record after the callback check and the
configuration check in each environment. Record only `number_id_reference`, the
last four digits of the configured number ID, never the full ID or a secret.

| Environment | Verified callback URL | Accepted number ID reference | Verified at and revision |
| --- | --- | --- | --- |
| Staging | Pending | Pending | Pending |
| Production | Pending | Pending | Pending |
