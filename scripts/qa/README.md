# Local real-auth QA setup

These scripts prepare a worktree for QA against real Supabase Auth. Everything
here targets the worktree-local Supabase stack (or one approved QA branch) and is
blocked from production by `assert-nonprod-target.sh`.

## Setup

```bash
poetry run python scripts/qa/local_signing_key.py  # once: the stack's ES256 key
supabase start -x vector,edge-runtime,imgproxy   # once per machine boot
supabase db reset --local                        # migrations from zero + seed
bash scripts/qa/write-local-env.sh               # untracked .env + web/.env.local
```

The API checks sign-in tokens against the stack's published key and refuses
HS256 tokens, so the stack must sign with the ES256 key in the untracked
`supabase/signing_keys.json`. A stack started before that file existed signs
HS256: write the key, then run `supabase stop` and `supabase start` again.

New worktrees have no shared env links. For credentials, set
`CUADRAO_LOCAL_ENV_STORE=/absolute/path/local-secrets.env` before setup or a QA
command. The store must be external, owned by you, and mode `0600`. The manifest
owns the required names. Run `python3 scripts/ops/staging_env.py names local api required`
to list them. See [worktree setup](../../.github/WORKTREE_CLEANUP.md) for the literal
value format and replacement rules.

`write-local-env.sh` reads local stack discovery as data and uses the same
manifest resolver. It creates regular private files in this worktree. Existing
user-owned files need `--replace`. Legacy symlinks must be removed by the user
first. Never write into a linked `.env` or `web/.env.local`.

Later setup and QA commands refuse a selected store that conflicts with the
generated database target or credentials. This applies to every generated target,
including ordinary store regeneration. `--replace` does not bypass it, and
`--check` reports the same conflict. Provider and model settings can still change.
Unset `CUADRAO_LOCAL_ENV_STORE` to keep using discovered files, or rerun
`write-local-env.sh` to discover the local target and credentials again. For a
deliberate store target change, first remove the worktree `.env` and
`web/.env.local` files yourself, then rerun setup. Keep or remove the pair together;
a generated web file without its generated root file refuses regeneration.

The browser guard uses the installed web framework environment loader, including
its file precedence, comments, quotes, and variable expansion. Install web
dependencies before QA. Set `NODE_ENV=production` when checking a production
build; otherwise the guard follows development mode (or test mode when selected).

The local stack uses the stable `project_id = "argus-qa"` (containers such as
`supabase_db_argus-qa`) and a same-site topology — app on
`http://localhost:3000`, API on `http://localhost:8000` — so the Argus
HttpOnly cookie transport is real in local QA.

For a free Business receipt walk, use a disposable local stack. Set the
following in both the API and document worker environments before starting them:

```bash
export CUADRAO_LOCAL_READER_FIXTURES=true
export CUADRAO_DOCUMENT_EXTRACTION_ENABLED=true
export CUADRAO_OPENROUTER_API_KEY_DEV=local-placeholder
```

Keep the configured vision model from `.env.example`. Start the API and web app
as usual and run `poetry run python -m workflows.document_worker` from the
repository root. As the Business owner, turn on receipt reading and upload a
synthetic one-page image. The default response is a paid hardware receipt for
DOP 3,450.00. Open it in Bandeja, choose **Aceptar**, then check Registros and
Actividad. For a receipt that needs attention, upload
`tests/document_extraction_fixtures/receipt-dop.png`. Its bytes select the
DOP 250.50 colmado receipt with missing fiscal identifiers, even after a rename.
Unset the fixture setting and restart both processes to return to live reading.

## Identities

`setup-local-identities.sh` creates two disposable users through the real
Argus signup path (allowlist rows come from `supabase/seed.sql`), verifies
login, and writes runtime credentials to untracked `.qa-identities.env`.
It talks only to the stack's HTTP surface (auth admin + PostgREST), so it
needs no Docker access.
`--teardown` removes users, profiles, and the credential file. Passwords are
generated per setup run and never committed.

## Hosted QA branch mode

Export `ARGUS_QA_APPROVED_SUPABASE_REF=<branch project ref>` and point the
generated env files at that branch before running; the guard then admits
exactly that ref and still hard-fails on any production reference.

## Backend tests

The focused backend matrix must run hermetically, per `AGENTS.md`:

```bash
CUADRAO_OPENROUTER_API_KEY_DEV= \
ARGUS_MARKET_DATA_PROVIDER_MODE=synthetic_unit_fixture \
poetry run pytest tests/test_request_identity.py tests/test_alpha_api_supabase.py \
  tests/test_alpha_artifacts.py tests/test_environment_scripts.py -q --no-cov
```

For the #2624 read baseline, start your own disposable Supabase with a unique project ID and the +100 ports (+200 if occupied). With no root `.env`, export its `ARGUS_DISPOSABLE_DATABASE_URL`, `ARGUS_LOCAL_SUPABASE_URL`, `ARGUS_LOCAL_SUPABASE_ANON_KEY`, and `ARGUS_LOCAL_SUPABASE_SERVICE_ROLE_KEY`, then run `OPENROUTER_API_KEY= ARGUS_MARKET_DATA_PROVIDER_MODE=synthetic_unit_fixture poetry run python -m scripts.qa.business_read_baseline temp/business-read-baseline.json`. Keep the report local and stop only your project with `supabase stop --no-backup`.
