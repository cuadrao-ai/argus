# Cuadrao: repository guide for coding agents

Cuadrao is a Spanish-first web app for small businesses in the Dominican Republic
and their accountants. It turns receipts and invoices into reviewed records and
the 606/607 reports. The personal iOS and Android apps are archived. The old investing chat is being removed. Guest mode is gone from the Business app. Legacy code remains under
`src/argus/`, and many settings keep an `ARGUS_` prefix.

This file holds codebase facts. Team process lives outside the repo and arrives in
your launch prompt. On process, follow the prompt; on codebase facts, this file wins.

## How to work

- Work in poteto mode: one job per PR, no slop, proven before you call it done.
- Base and PR target: `codex/private-alpha-next`, never `main`. Record its fetched SHA first.
- Edit only the files your brief names. Stop and report if you need a file someone
  else holds, hit contradicting contracts, lack permission, or fail the same way twice.
- Start with `git status`; keep others' changes. Use a sibling worktree, never a nested
  one: it inherits the parent `.env` and turns mocked runs into live calls.
- Scratch goes in `temp/`. Delete what you create. No new Markdown notes outside docs.

## Where truth lives

Read `README.md` and `docs/specs/cuadrao-pilot-review-spec.md` first for current
product and pilot behavior. `docs/PRODUCT.md` is the short overview.
`docs/DOCUMENTATION_AUTHORITY.md` maps current contracts and historical context.
Services: `docs/ARCHITECTURE.md`. Endpoints: `docs/API_CONTRACT.md` and
`docs/api/openapi.yaml`. Tables and row security: `docs/DATA_MODEL.md`. Core flows:
`docs/CORE_FLOWS.md` retains dated walk evidence. Business web design lives in
`.agent/designs/cuadrao-business-app/DESIGN.md`. Bandeja (Inbox) behavior lives in
that DESIGN.md § Bandeja, and how Bandeja is built lives in `docs/ARCHITECTURE.md`
§ Bandeja. Record dossier behavior lives in that DESIGN.md § Receipt detail, and how
the dossier is built lives in `docs/ARCHITECTURE.md` § The record dossier.
Negocio behavior lives in that DESIGN.md § Negocio, and how it is built lives in
`docs/ARCHITECTURE.md` § Negocio.
Search behavior lives in that DESIGN.md § Top bar, canvas and search, and how Search is built lives in `docs/ARCHITECTURE.md` § Search Architecture.
WhatsApp is document intake only, with no agent. Its behavior lives in `docs/specs/lanes/cuadrao-whatsapp-intake.md`.
Marketing design lives in `.agent/designs/cuadrao-business/DESIGN.md`.
The execution history is in
`docs/specs/argus-execution-board.md`; its older mobile assignments are historical.
A spec, roadmap or green test does not assign work. Your brief does.

Layout: `src/argus/api/` API, `src/argus/domain/business/` Business domain,
`src/argus/agent_runtime/` research question types, interpretation types,
recovery codes and state models,
`web/` web app, `marketing/` marketing site, `native/Packages/` legacy Swift
packages with no personal app, `supabase/migrations/`,
`tests/` (with `tests/evals/`), `scripts/` checks and ops tools, `.github/` CI and setup.

## Setup and run

- Python is pinned by `.python-version` (3.10.20); run it through `poetry run`. Frontend
  packages use bun, not npm. Docs-only work skips setup and every env write.
- Run `.github/setup.sh` once per runtime worktree. Fast dev needs no secrets.
  Select an external private store with `CUADRAO_LOCAL_ENV_STORE=/absolute/path/local.env`
  to generate private worktree files. No staging or production store is selected by default.
  Validate without writes or value output: `bash .github/setup-worktree-env.sh --check "$PWD"`.
  Remove legacy env symlinks yourself before setup. Setup never follows or replaces them.
- Fast mode: `.github/dev.sh` (memory store, synthetic fixtures, mock auth), then
  `cd web && bun run dev` with `NEXT_PUBLIC_MOCK_AUTH=true`. Parity: `.github/qa.sh`.
- The `web/` framework breaks older APIs: read `web/node_modules/next/dist/docs/` first.

## Checks (CI runs these)

```bash
poetry run ruff check src tests workflows scripts
poetry run python scripts/check_modularity_budget.py
python scripts/check_cross_folder_links.py
poetry run pytest tests -q --no-cov
python scripts/check_config_credentials.py
python .agent/scripts/ownership/verify_branch_ownership.py
cd web && bun run lint && bun test && bun run build
cd marketing && bun run lint && bun run typecheck && bun test && bun run build
```

- Web tests never hand a DOM node to an assertion, because a failed one prints without end. Compare first:
  `assert.ok(a === b, "...")`. `bun run lint` refuses the rest. Every `bun test` in `web/` stops at the
  memory ceiling in `web/__tests__/memory-ceiling-worker.ts`.
- Postgres tests need `ARGUS_DISPOSABLE_DATABASE_URL` on a throwaway local DB, never staging/prod.
- When changing the remaining runtime types, blank the local model credential:
  `CUADRAO_OPENROUTER_API_KEY_DEV= ARGUS_MARKET_DATA_PROVIDER_MODE=synthetic_unit_fixture poetry run pytest tests/test_spine_guardrails.py -q --no-cov`
- Modularity budgets (`.agent/modularity_budget.json`) are shared: check the merged tree.

## Codebase rules

- One owner per fact. Ask of every change who else holds this fact and what forces
  them to agree. Derive from one source; never keep two copies in sync.
- A fact used by more than one of the API, app and marketing site lives only in `shared/`, and each one lists it as a dependency. Never copy files between those folders or read another one's files. scripts/check_cross_folder_links.py enforces this.
- The backend owns truth; the frontend renders its state and never invents progress,
  totals, statuses or options. Money is exact. Business approval belongs to the Dueño and Admin roles.
- A schema change updates `docs/API_CONTRACT.md` and `docs/api/openapi.yaml` in the
  same PR. Data changes update `docs/DATA_MODEL.md`.
- Shared hot files (locales, `docs/api/openapi.yaml`, `docs/API_CONTRACT.md`, `docs/DATA_MODEL.md`,
  ownership manifest): add your block where its key sorts. Never reorder or reformat.
- Python: `loguru` not `print()`, `pydantic-settings` not `os.environ`, typed signatures.
- Tests: failing test first for a bug. Shared fixtures and parametrize, Faker data.
- Unfinished features ship behind a default-off switch (`web/lib/private-alpha-flags.ts`,
  `web/lib/language-features.ts`, backend settings), never on a parked branch.

## Migrations, security and data

- New migration: `supabase/migrations/<UTC timestamp>_<name>.sql`, unique version
  (`tests/test_migration_versions_unique.py`). Never edit an applied migration; fix forward.
- Every new table gets row-level security (own rows only), proven by disposable Postgres tests.
- Hosted databases change only via `scripts/ops/apply_approved_migrations.py` with a
  committed approval record, and staging gets a migration only from a merged PR.
- Staging only. Never touch production databases, services or keys. Keep paid hosted
  jobs off locally (`ARGUS_BACKTEST_WORKFLOW_EXECUTION_ENABLED` unset).
- Never commit secrets or env files (`.example` files hold placeholders). Never print
  secret values or write through a linked `.env`. The web gets only `NEXT_PUBLIC_*`.
- New settings use `CUADRAO_*` names (`ARGUS_*` is a read-only fallback). Declare hosted
  ones in `.env.example`, `render.yaml` and `scripts/ops/staging_env_manifest.json`,
  which owns each setting's staging and production rule.
- Synthetic data only (Faker, the seed script). No real customer data anywhere.

## Copy

- Spanish first (`es-419`), in natural Dominican wording. Every user-facing string lives
  in `web/public/locales/es-419/common.json` and its `en` twin. No hardcoded strings.
- User-facing words come only from your brief. If it lacks the exact words for a string,
  stop and ask. Never invent words and never add a placeholder key.
- No em dash in user-facing copy, in any language (`src/argus/domain/visible_reply.py`).
- No "Argus", provider or vendor names in user-facing copy. Never name outside
  companies or competitors in code, comments, docs, PRs, issues or commit messages.

## Commits, PRs and review

- Conventional commits: `type(scope): summary (#issue)`. One job per PR, no stacks.
- Every pull request description opens with the Merge Danger block in `.github/pull_request_template.md`.
  Its `Door:` value is exactly `one-way` or `two-way`. Put no other lines between its fields: the
  checker (`scripts/ci/check_pr_body.py`) reads any extra line as part of the field above.
- The body also carries an issue reference (`Closes|Fixes|Refs #N`, anywhere on a line) and a `Pilot flow:` line, checked by `scripts/ci/check_pr_body.py`. Bot authors are exempt.
- Hotspot files need the lead's `landing-next` label, and a pull request over about 800 non-test lines needs `size-approved`.
- Merge `codex/private-alpha-next` in before the last push. Never rebase a published branch.
- Capture visual evidence at the exact head and keep it local under `temp/<lane>/`. Report its paths; the founder sees it in the session. Never attach it to a pull request or issue, upload it, or commit it.
- CI fails a pull request that adds or changes a file over 2 MiB, including renames with new content and type changes. Only existing files the pull request leaves unchanged are exempt. Site assets under `marketing/public/` are allowed.
- Never merge your own PR. Report the PR link, head SHA, tests added and the proof.
- Review against the named parent branch; never assume `main` is the comparison base.
- Findings give file and line, severity, impact and the smallest safe fix.
- Fixing a review finding, fix its bug class: name the class, sweep the pull request's scope for every
  instance, and test the invariant. A bug the pull request introduces is fixed in it. A finding outside
  its scope or this sprint gets its own `deferred` issue, a reply with the reason and link, and a resolved thread.
- No broad rewrites, future-slice work or new product surfaces unless they block the job.
