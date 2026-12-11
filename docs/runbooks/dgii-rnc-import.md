# Import the DGII RNC registry

The operator runs the refresh as a one-off job on the existing Render API build.
It downloads and checks the two public RNC zips in the job. Only an explicit
`--apply` publishes the registry. There is no scheduled refresh or laptop load.

## What the job does

The Render job and the parse-only workflow share the download helper and parser.
The workflow has no database credential, has no schedule, and never loads.

The publisher has one zip for each button on its page, and each zip holds one file.

| Saved as | URL | Holds | When the download fails |
| --- | --- | --- | --- |
| `rnc-csv.zip` | `https://dgii.gov.do/app/WebApps/Consultas/RNC/RNC_CONTRIBUYENTES.zip` | `RNC_Contribuyentes_Actualizado_<date>.csv`, the canonical source | The job stops and loads nothing. |
| `rnc-txt.zip` | `https://dgii.gov.do/app/WebApps/Consultas/RNC/DGII_RNC.zip` | `DGII_RNC.TXT`, read only for the trade name | The load goes on, and each RNC keeps its previous `trade_name`. |

A download fails on a curl error or on any HTTP status other than 200.

The job finds the CSV by that name pattern in any folder of `rnc-csv.zip`. It reads the CSV as comma separated, double quoted Latin-1 with a quote-aware parser, and finds each column by its header. A file that is not a zip, or a zip without that entry, fails the job, prints the entries it found, and loads nothing.

`file_date` is the CSV entry's modification date, read as the America/Santo_Domingo calendar date.

```bash
python3 scripts/ops/dgii_rnc_import.py parse rnc-csv.zip rnc-txt.zip
```

The job checks the files, database privileges and size before any load. A load copies `rnc`, `name`, `trade_name`, `status`, `file_date`, `activity`, `start_date`, and `regime` into `public.dgii_rnc_load` and commits the copy. The same session then calls `public.dgii_rnc_swap(min_rows integer)`, which returns the integer row count now in `public.dgii_rnc`. `min_rows` is 700000. The job prints that integer as `swap_rows` and fails if it is below 700000. The job does not call `public.dgii_rnc_lookup`.

`name` is the razón social, `activity` the actividad económica, `start_date` the fecha de inicio, and `regime` the régimen. A blank value is NULL. A `fecha` that is not a real dd/mm/yyyy date is NULL. On the first real parse, 729443 rows held a date of that shape and 729442 of them parsed. Status is copied as written, and the load keeps every estado.

`trade_name` is the only value that does not come from the CSV. It is column 3 of the `DGII_RNC.TXT` entry in `rnc-txt.zip`, joined by RNC. The TXT adds no rows and changes no other field. A row with no match stores NULL, and a blank column 3 is NULL. On the first real parse the column looked like a trade name: 448071 values all joined a CSV row, 435062 were distinct, the average was 20 characters, 52 held no letter, and 24911 equaled the legal name. Those are counts, and nobody has read the values.

A failed or empty TXT never erases a name and never stops the load. A missing file, a file that is not a zip, a torn zip, a zip without exactly one `DGII_RNC.TXT`, and a TXT that parses to 0 names all count as failed. The summary then prints `trade_names=unavailable reason=<why>: previous names stay`, and `load` reads the current names from `public.dgii_rnc` and joins them by RNC. A new RNC stays NULL until the next good TXT. If that read fails, the job fails and the previous rows stay.

The TXT parser accepts CRLF and LF line ends. It joins a wrapped record over at most 5 lines and drops it after that, and a line over 1 MiB counts as a failed TXT. So a TXT with no pipes ends in linear time with 0 names.

The loader keeps a row only when the RNC normalizes to 9 or 11 digits and the trimmed name is not blank. The file has one eight-digit RNC. It is quarantined, which means it is counted in `dropped`, reported in a `dropped_sample` line with its reason and digit count, not padded, and not loaded. Repeated RNCs keep the last row. A row with the wrong number of fields counts as an anomaly, and more than 25 anomalies fail the job. A header without one RNC, razón social, actividad, fecha, estado, and régimen column fails the job. The error prints the column count and the header words it found, and no cell, because a headerless file has a row in that place.

More than 25 lost rows fail the job and load nothing. A lost row is a dropped row or a kept row with a blank estado. RNC and name are the other fields the table requires, and a row without either is already a dropped row. The file dated 2026-10-31 has 1 dropped row and 0 blank estados. A blank `activity`, `start_date`, `regime`, or `trade_name` is not a lost row, because the table allows NULL there.

`parse` and `load` print the summary before they apply the checks, so a failed check still leaves the file facts in the log. No line and no error prints a name, an RNC, or a row. Database failures log the error type, not database driver details.

| Line | What it tells you |
| --- | --- |
| `rows`, `anomalies`, `dropped`, `blank_status`, `duplicates`, `parsed_bytes` | The counts the checks use and the size of the load. |
| `trade_name_filled`, `activity_filled`, `start_date_filled`, `regime_filled` | The rows with a value in each optional column. |
| `activity_avg_length` | The average characters in a filled actividad. |
| `csv_header` | The header cells as written, so a renamed column shows here. |
| `date_shape` | The most common shapes of the date cell, with digits as `d` and letters as `a`. A `start_date_filled` far below the `dd/dd/dddd` count means the date format is not dd/mm/yyyy. |
| `trade_names`, `trade_name_txt_*`, `trade_name_same_as_name` | Whether the TXT loaded, and counts that describe column 3. The `trade_name_txt_*` counts are 0 when the TXT failed. |
| `status`, `rnc_length` | One count for each estado and each RNC length. |

## Run the refresh on Render

1. Use `cuadrao-api-staging` first. Verify its deployed build includes this tool
   and copy the full 40-character build SHA. The job uses that service's
   existing `DATABASE_URL`, `SUPABASE_URL`, and
   `CUADRAO_MIGRATION_SSL_ROOT_CERT_PEM`. The job takes no database target argument.
2. Create a [one-off job](https://render.com/docs/one-off-jobs) on that service.
   Put this in its start command and replace `<deployed-build-sha>` with the
   build SHA from step 1. Keep the default compute plan for the first check.

   ```sh
   poetry run python -m scripts.ops.render_operator_job --build-sha '<deployed-build-sha>' refresh-dgii-registry --check-only
   ```

3. Open the service's **One-Off Jobs** tab. Match the job's build SHA and wait
   for a successful exit. The log ends with `check-only: would publish N
   registry rows; nothing changed`. The check runs in a read-only database
   transaction. It verifies the schema, grants, size and registry file; it
   does not truncate, copy or publish anything.
4. After Lucas approves the write, run the same command with `--apply` in
   place of `--check-only`. Do not run other registry jobs at the same time.
   After both jobs succeed on staging, use `cuadrao-api` and its own deployed
   build SHA for the same check-first process, only with separate approval.

### Verify a load

The job must succeed and log `swap_rows` equal to `rows`, followed by database
and relation sizes. `public.dgii_rnc_load` is empty after success. The swap
changes the live registry in one transaction; a failed swap keeps the previous
published registry. A workflow parse is not evidence of a load.

### Capacity and scheduling

[Render documents](https://render.com/docs/one-off-jobs) that a one-off job uses
its base service's compute plan by default, with its own temporary storage.
The Blueprint declares 512 MB for staging and 2 GB for production. The job
streams the CSV and COPY payload through temporary files and needs no persistent
disk. Fit for the current published zips on these instances is **not verified**.
Use the first staging check-only run to confirm before applying. If the default
plan is too small, choose an explicit larger one-off job plan; no service
resize is needed.

There is no cron. Scheduling later needs a separately approved trigger for
this same job, with the deployed build SHA, a check before apply, and a
way to report failed or overlapping runs.

## Watch the database size

The first real parse ran on 2026-11-02 against the CSV dated 2026-10-31. It printed `rows=796924`, `parsed_bytes=127691030`, `activity_filled=772164`, and `activity_avg_length=70.4`. The free database limit is 500 MB.

The sizes below are measured on a local Postgres 16 database, not on staging. 796924 synthetic rows matched those real counts and that exact `parsed_bytes`, and each of two file orders loaded four times through the real importer. The results matched to 0.1 MiB, because the swap builds the key in one pass, so file order does not change its size. Write-ahead log and sort temp files are not counted.

| Measure | Size |
| --- | --- |
| Table heap | 137.6 MiB |
| Primary key | 24.0 MiB |
| Table plus key | 161.7 MiB |
| Growth during any load | 161.7 MiB |
| First load peak, base database 7.7 MiB | 169.4 MiB |
| Reload peak, base database 7.7 MiB | 331.0 MiB |

A reload holds two copies at its peak: the old table and the new table. So `7.7 + 161.7 + 161.7 = 331.1 MiB`, which matches the measured 331.0 MiB. With 31 MiB outside the table, a reload peaks near 354 MiB.

Before the truncate or the copy, the load reads `pg_database_size(current_database())` and `pg_total_relation_size` of `public.dgii_rnc` and `public.dgii_rnc_load`. A missing table counts as zero. The check predicts `database size - load table + headroom`. It leaves out the load table because the copy truncates that table first, so a failed swap does not block the next day. The headroom is the larger of the live table size and a floor of 170 MB, which is 178257920 bytes. The floor is the measured growth plus 5 percent. The load fails without loading when the prediction exceeds the threshold. The default threshold is 450 MB, which is 471859200 bytes, under the 500 MB limit.

| Case | Database before | Predicted peak | Real peak | Result |
| --- | --- | --- | --- | --- |
| First load, 31 MiB outside the table | 31 MiB | 201 MiB | 193 MiB | Passes |
| Reload, 31 MiB outside the table | 193 MiB | 363 MiB | 354 MiB | Passes |
| Any load, table under 170 MB | Above 280 MiB | Above 450 MiB | Above 442 MiB | Refused |

The floor is a fixed number, so it follows the table only through the live table size. A file much larger than the last load can pass the check and peak above its prediction.

Set the variables `DGII_RNC_LOAD_HEADROOM_FLOOR` and `DGII_RNC_SIZE_LIMIT` to change the floor and the threshold. An empty value keeps the default. The value is a number plus `B`, `KB`, `MB`, or `GB`.

The workflow parse prints `parsed_bytes`. After the swap, the log prints `database_bytes_after` and `relation_bytes` for `public.dgii_rnc` and `public.dgii_rnc_load`. The load table ends empty after a good swap, and a failed swap leaves its rows until the next copy.

The three DGII migrations set no function timeout.

## Set the swap timeout

The job uses one session on explicit port 5432 with verified TLS. It holds
a registry lock across the checks, copy and swap. The timeout defaults to
5 minutes per statement. It never runs the lookup function.

Set the variable `DGII_RNC_STATEMENT_TIMEOUT` to another interval, such as `10min`, when the swap of about 800000 rows needs longer. An empty value keeps 5 minutes. The value must be a number followed by `ms`, `s`, `min`, or `h`.

## Wait for the migration

Loading waits on migrations `20261018190000_dgii_rnc_registry.sql`, `20261102204200_dgii_rnc_csv_columns.sql`, and `20261102225200_dgii_rnc_rename_swap.sql`, and on separate approval to apply on the selected service. The importer copies the three new columns, so it fails on a database without the second migration. `public.dgii_rnc_swap(min_rows integer)` is security definer with an empty search path. It renames the load table into place, then sets each table's grants again, because grants stay with a table through a rename. A null or non-positive `min_rows` raises before the swap locks `public.dgii_rnc_load`. `public.dgii_rnc_lookup(p_rnc text)` is volatile and is not security definer. `anon` and `authenticated` cannot execute it. The load job does not call lookup. This runbook does not record a completed load.
