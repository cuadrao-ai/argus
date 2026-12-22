# Docs-only CI checks

The policy introduced in [PR #668](https://github.com/lagarcess/argus/pull/668)
is unchanged: docs-only PRs run docs-checks and ownership-gate; the existing
heavy jobs may skip. See [the integration verification rules](specs/private-alpha-next-integration.md#verification-expectations).

## Test selection

[The selector](../.github/docs-reading-tests.sh) conservatively finds Python files
under `tests/` containing `docs/` or a quoted `docs` path component. It selects
direct test readers and, for helper/conftest readers, their entire folder.
Pytest owns recursive collection and exclusions; helpers are never passed as
explicit test files. Covered descendants are removed to avoid duplicate runs.
This is intentionally not import/dependency analysis or changed-file matching.
A helper at the root of `tests/` selects the whole backend suite. Current
promotion-evidence helpers have that shape. Folder selection can therefore cost
more than the previous incomplete reader list; it does not enable other jobs.
Docs-checks installs the same pinned Bun and frontend dependencies as backend-checks
because selected backend tests execute the shared TypeScript contract and canary
session tools. It does not run frontend lint, tests, build, or browser jobs.

Search failures propagate. A successful search with no matches returns an empty
list, which the workflow rejects before pytest. Both command captures preserve
failure status, including failures after partial output.

## Changed-document local-file policy

[The checker](../scripts/check_docs_links.py) checks added/modified `.md` and
`.markdown` files under `docs/` in `BASE...HEAD`. Renames are treated as deletion
plus addition. Deleted documents and unchanged historical documents are not
opened. All links in each changed document are checked, including existing links
in that document; this does not scan the entire historical documentation tree.

It reuses the installed CommonMark parser for inline links, images, reference
links and nested/escaped destinations, plus HTML `href`/`src` attributes.
Inline/fenced code and HTML comments are examples, not checked links.

- Relative paths resolve from the document's directory.
- Leading `/` resolves from the repository root, including links to code.
- Percent escapes are decoded; spaces, parentheses, file and directory links work.
- Query strings and fragments are ignored; heading/anchor validity is not checked.
- External schemes (including HTTPS and mailto), protocol-relative URLs, and
  fragment-only links are ignored. There are no network requests.
- Destinations must exist inside the repository. Traversal or symlinks outside
  the checkout fail. This also applies to a changed document itself.
- Bare prose/code paths, undefined reference labels and application-specific
  templated links are not a Markdown local-file contract. Use a real link to
  make a local dependency checkable. HTML `srcset` is outside this small check.

Run with `poetry run python scripts/check_docs_links.py --base <base-sha>`.
Invalid bases, unreadable files, and checker errors fail the job.

## Job selection

[The classifier](../.github/docs-only-changes.sh) reads `BASE...HEAD` without
rename detection, so a rename or deletion counts its old path too. On a ready
pull request:

| Changed paths | Jobs |
| --- | --- |
| Only `docs/`, or only the root `README.md` | docs-checks |
| Anything else | backend-checks, frontend-test-checks, database-checks |
| Also `web/`, `shared/`, `temp/home-setup/`, `.github/workflows/ci.yml` or `.github/docs-only-changes.sh` | plus frontend-checks |
| Also `marketing/`, `supabase/functions/`, `shared/`, `.github/workflows/ci.yml` or `.github/docs-only-changes.sh` | plus marketing-checks |

Backend tests and web unit tests cannot narrow: backend tests scan
`git ls-files`, and a web unit test runs `git grep` over the whole checkout.
frontend-checks runs lint, the build and the browser specs. It reads only
`web/`, the linked `shared/` package and `temp/home-setup/`, which a design
route reads. Nearly every browser spec asserts visible words, so a locale
change runs them. database-checks holds the guest
gates and the real-Postgres `tests/test_*_postgres.py` proofs. Its tests read
`docs/`, `web/`, `scripts/` and `fixtures/`, so it runs with the backend. It was
named guest-release-gates before; no branch setting requires either name.
ci.yml defines frontend-checks and marketing-checks and the classifier selects
them, so editing either runs both. Neither reads anything else outside its
inputs; [the guard](../tests/test_ci_job_selection.py) proves that against the
tree.

database-checks starts a local Supabase once. The start applies every migration
and the seed, and nothing replays them. It skips the containers no test in the
job reads: Studio, postgres-meta, Realtime, imgproxy, Edge Runtime and Mailpit.
Auth, REST and Storage stay.

Which Postgres tests run depends on the event:

| Event | Supabase CLI | Postgres tests |
| --- | --- | --- |
| Pull request | pinned | The pilot set: `test_business*`, `test_whatsapp*`, `test_ingestion*`, `test_fiscal*`, `test_registros*`, `test_document*`, `test_rls*` and `test_access*` (each as `*_postgres.py`), plus `test_client_grants_postgres.py`, `test_account_deletion_fk_census_postgres.py`, `test_email_daily_budget_postgres.py`, `test_dgii_rnc_postgres.py` and `test_flags_off_removal_postgres.py` |
| Push, or a manual run with `full_run` checked | pinned and latest | Every `tests/test_*_postgres.py` |
| Weekly schedule, or a manual run without `full_run` | latest | Every `tests/test_*_postgres.py` |

A pilot glob that matches no file fails the step. A Postgres proof outside the
pilot set is not gated on its pull request. It is gated by the push run after
merge, so a new proof file is covered without editing the workflow. The anonymous
Auth matrix runs on the pinned CLI only. A git failure fails the
classifier and so the `ci` check. The docs-only lane still skips web and Postgres
tests that read `docs/` (for example `docs/api/openapi.yaml`), as it did before.

## Aggregation and regression proof

The aggregate accepts only the exact strings `true` and `false` for `DOCS_ONLY`,
`RUN_HEAVY` and `RUN_MARKETING`, and rejects inconsistent combinations. It always
requires classifier and ownership success. A selected job must succeed; only an
unselected job may skip. Failure and cancellation never pass.

[Executable regression tests](../tests/test_docs_ci_gate.py) load and execute
the actual workflow Bash with temporary commands and dependency results.
[Link fixtures](../tests/test_docs_links.py) execute the production checker in
small Git repositories. Hosted backend CI runs these tests under Ubuntu Bash
and the `.python-version` Python. A normal code PR's docs-checks job still skips; a successful
backend fixture run is executable docs-path proof, not a claim that the hosted
docs-checks job ran on that PR.
