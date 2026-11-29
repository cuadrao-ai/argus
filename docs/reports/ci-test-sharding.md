# CI test sharding

Two backend workers and three database workers per variant collect their complete
existing test selection before
assigning whole files to shards. Files stay together to retain module fixtures and
test order. The counts use measured test costs and the elapsed time of the other
CI jobs to limit repeated setup. The partitioner assigns the longest measured file to the least loaded
shard, with stable tie breaks. New files use the median measured cost per test.

Each database worker starts its own disposable local database on its own runner.
Database variants retain the existing event rules. Pull requests run the pilot
selection on the pinned variant. Pushes and full manual runs use the complete
database glob on both variants. Scheduled and probe runs use the complete glob on
the latest variant. Anonymous-auth tests run once, on pinned shard zero.

The `backend-checks`, `database-checks (pinned)`, `database-checks (latest)` and `ci`
checks retain their public names. A suite gate requires successful workers and
verifies their downloaded inventories before it can pass. It checks exact node
identity union, zero duplicates, complete shard indices and completed execution
reports. Database proofs additionally require every selected test to pass. Worker
artifacts use stable names within a run so failed-job retries can retain evidence
from successful shards.

## Reproduce the evidence

Balancing weights come from the successful backend and pinned database inventories of
[run 46307380239](https://github.com/cuadrao-ai/argus/actions/runs/46307380239)
on PR #2560, head `83d454cb6dcfe878d0f81b623afee1064643b878`. The sharding comparison baseline below
is [run 41581850298](https://github.com/cuadrao-ai/argus/actions/runs/41581850298)
on PR #1724, head `60f8c6196fb5546c04ded11fd720366e96cd9eb8`.
The generated files contain seconds summed over setup, call and teardown for each
test file. They are balancing inputs, not wall-time measurements.

Ten parametrized cases originally used generated values as node IDs. Their
explicit labels are now stable; the generated values and assertions are unchanged.
Both comparison runs use those labels and the same target revision. Download the
baseline inventories for exact identity comparisons and weight regeneration.

To regenerate the weights, download every `ci-inventory-backend-*` and
`ci-inventory-database-pinned-*` artifact of one successful full run into
`temp/weights/`, then pass all shards of each suite at once:

```bash
poetry run python -m scripts.ci.update_shard_timings temp/weights/backend-*.json --output scripts/ci/timings/backend.generated.json
poetry run python -m scripts.ci.update_shard_timings temp/weights/postgres-*.json --output scripts/ci/timings/postgres.generated.json --require-passed
```

The generator rejects a run with a missing shard. `tests/test_ci_shard_timings.py`
fails when a weight names a test file that no longer exists, so delete its line
when you delete the file.

Each aggregate gate uploads a `ci-proof-*` artifact with the full exact node list,
a digest, selected counts, skipped identities and the union result. To compare
backend shard inventories against the baseline as well as the current collection:

```bash
python scripts/ci/test_shards.py temp/after/backend-*.json --baseline temp/baseline/backend.json --allow-added-file tests/test_ci_test_shards.py --allow-added-file tests/test_ci_shard_workflow.py --allow-added-file tests/test_ci_shard_timings.py --output temp/backend-comparison.json
python scripts/ci/test_shards.py temp/after/postgres-*.json --baseline temp/baseline/postgres.json --require-passed --output temp/postgres-comparison.json
python scripts/ci/test_shards.py temp/after/auth.json --baseline temp/baseline/auth.json --require-passed --output temp/auth-comparison.json
```

The comparison rejects removed identities and newly skipped existing tests. Only
the named new sharding-test files may add identities. The PR records the actual
before and after run links, wall times and runner execution minutes. Use job
start/end timestamps for elapsed time and summed job durations for runner minutes;
test phase durations omit collection, dependency installation and database startup.
Keep workflow-wide time separate from the time of the two changed suites.
