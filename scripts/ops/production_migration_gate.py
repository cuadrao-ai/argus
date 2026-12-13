"""Block production promotion when candidate migrations are not applied."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import (
    Collection,
    Literal,
    Mapping,
    Protocol,
    Sequence,
    TypedDict,
    TypeVar,
    cast,
)
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator

MigrationClassification = Literal[
    "additive",
    "contract-replacing",
    "destructive",
]

_MIGRATION_PATH = re.compile(
    r"^supabase/migrations/(?P<version>\d{14})_(?P<name>[a-z0-9_]+)\.sql$"
)
_EXACT_COMMIT_SHA = re.compile(r"^[0-9a-f]{40}$")
_PROJECT_REF = re.compile(r"^[a-z0-9]{20}$")
_RENDER_PATH = "render.yaml"
_ENV_MANIFEST_PATH = "scripts/ops/staging_env_manifest.json"
GateTarget = Literal["production", "staging"]
SERVICE_ID_PATTERN = r"^srv-[a-z0-9]+$"
_MIGRATION_APPLY = "never"
# Production history was hand-reconciled through this pre-gate migration.
_LEDGER_RECONCILIATION_THROUGH = "20260811210000"
# The candidate tree holds no file at or below the threshold since the baseline
# (#1890) moved them to supabase/migrations_archive/: the catalog digest of an empty
# history, sha256 of the JSON list "[]".
_RECONCILED_CANDIDATE_CATALOG_SHA256 = (
    "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945"
)
_RECONCILED_PRODUCTION_LEDGER_SHA256S = (
    # The hand-reconciled 63-row history production held on 2026-08-13.
    "e352a2c003572611f0fb201305e085e3736eefbfae0d62ef29f4322a18062032",
    # The 61-row history a Supabase CLI push of main 980d56ba3 records.
    "b46b42afac8c07b413c436bb90c448b4eb60d8325340d1117d266ebd28654c03",
    # The empty history a reset production (#1789) holds below the threshold.
    "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945",
)


class MigrationGateError(RuntimeError):
    """Raised when the gate cannot prove a safe, exact comparison."""


class DatabaseCursor(Protocol):
    def __enter__(self) -> DatabaseCursor: ...

    def __exit__(self, *args: object) -> object: ...

    def execute(self, query: str) -> object: ...

    def fetchone(self) -> Sequence[object] | None: ...

    def fetchall(self) -> Sequence[Sequence[object]]: ...


class DatabaseConnection(Protocol):
    def cursor(self) -> DatabaseCursor: ...

    def close(self) -> None: ...


class ConnectFactory(Protocol):
    def __call__(
        self,
        database_url: str,
        **kwargs: object,
    ) -> DatabaseConnection: ...


class MigrationRecord(TypedDict):
    version: str
    name: str
    path: str
    sha256: str
    statement_count: int
    statements_sha256: str


class MissingMigrationRecord(MigrationRecord):
    classification: MigrationClassification
    classification_basis: str
    live_requirement: str


class AppliedMigrationRecord(TypedDict):
    version: str
    name: str
    statement_count: int | None
    statements_sha256: str | None


@dataclass(frozen=True)
class ProductionDatabaseTarget:
    """Sanitized production database identity for release evidence."""

    project_ref: str
    database_host: str


@dataclass(frozen=True)
class MigrationGateContract:
    """Expected identity from the protected release configuration."""

    project_ref: str
    service_id: str


@dataclass(frozen=True)
class AppliedMigration:
    """One migration row read from production's Supabase ledger."""

    version: str
    name: str
    statements: tuple[str, ...] | None

    def snapshot(self) -> LedgerMigration:
        return LedgerMigration(
            version=self.version,
            name=self.name,
            statement_count=None if self.statements is None else len(self.statements),
            statements_sha256=(
                None if self.statements is None else _statements_sha256(self.statements)
            ),
            singleton_sha256=(
                _trimmed_sha256(self.statements[0])
                if self.statements is not None and len(self.statements) == 1
                else None
            ),
        )


class LedgerMigration(BaseModel):
    """The comparison needs digests and counts, never the stored SQL itself."""

    model_config = ConfigDict(
        extra="forbid", frozen=True, strict=True, hide_input_in_errors=True
    )
    version: str = Field(pattern=r"^[0-9]{14}$")
    name: str = Field(pattern=r"^[A-Za-z0-9_ -]*$", max_length=200)
    statement_count: int | None = Field(ge=0)
    statements_sha256: str | None = Field(pattern=r"^[0-9a-f]{64}$")
    singleton_sha256: str | None = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _consistent_digests(self) -> LedgerMigration:
        if (self.statement_count is None) != (self.statements_sha256 is None) or (
            (self.statement_count == 1) != (self.singleton_sha256 is not None)
        ):
            raise ValueError("inconsistent ledger digest metadata")
        return self

    def as_record(self) -> AppliedMigrationRecord:
        # Preserve the historical fingerprint input exactly.
        return {
            "version": self.version,
            "name": self.name,
            "statement_count": self.statement_count,
            "statements_sha256": self.statements_sha256,
        }


@dataclass(frozen=True)
class CandidateMigration:
    """One migration read from the exact candidate Git tree."""

    version: str
    name: str
    path: str
    sha256: str
    source: str
    statements: tuple[str, ...]

    @classmethod
    def from_source(cls, path: str, source: str) -> CandidateMigration:
        match = _MIGRATION_PATH.fullmatch(path)
        if match is None:
            raise ValueError(f"invalid migration path: {path}")
        return cls(
            version=match.group("version"),
            name=match.group("name"),
            path=path,
            sha256=hashlib.sha256(source.encode("utf-8")).hexdigest(),
            source=source,
            statements=_split_supabase_statements(source),
        )

    @property
    def statements_sha256(self) -> str:
        return _statements_sha256(self.statements)

    def as_record(self) -> MigrationRecord:
        return {
            "version": self.version,
            "name": self.name,
            "path": self.path,
            "sha256": self.sha256,
            "statement_count": len(self.statements),
            "statements_sha256": self.statements_sha256,
        }

    def as_missing_record(self) -> MissingMigrationRecord:
        classification, requirement = classify_migration(self.source)
        return {
            **self.as_record(),
            "classification": classification,
            "classification_basis": "conservative_top_level_sql",
            "live_requirement": requirement,
        }


MigrationT = TypeVar("MigrationT", CandidateMigration, AppliedMigration, LedgerMigration)


def ledger_service_ids(manifest: bytes, production_ids: bytes) -> dict[GateTarget, str]:
    """Read the two API service ids from their owners.

    The environment manifest owns the staging id. The production ids file owns
    the production id. A service keeps its id when someone renames it.
    """

    # Imported here so the migration classifier loads without the settings tools.
    from scripts.ops import settings_drift

    try:
        services: dict[GateTarget, str] = {
            "staging": json.loads(manifest)["services"]["api"]["service_id"],
            "production": settings_drift.production_service_id_in(
                production_ids.decode("utf-8"), "api"
            ),
        }
    except (TypeError, KeyError, ValueError, settings_drift.ManifestError) as exc:
        raise MigrationGateError("API service ids are missing from their owners") from exc
    if services["staging"] == services["production"] or any(
        not isinstance(service_id, str) or not re.fullmatch(SERVICE_ID_PATTERN, service_id)
        for service_id in services.values()
    ):
        raise MigrationGateError("API service identities are not distinct and valid")
    return services


def _production_service_name(manifest: bytes) -> str:
    try:
        name = json.loads(manifest)["services"]["api"]["production"]["service_name"]
    except (TypeError, KeyError, ValueError) as exc:
        raise MigrationGateError(
            "the production API is missing from the environment manifest"
        ) from exc
    if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9-]+", name):
        raise MigrationGateError("the production API name is not valid")
    return name


def load_gate_contract(
    repo_root: Path,
    trusted_sha: str,
    *,
    target: GateTarget = "production",
) -> MigrationGateContract:
    """Read canonical service and project identities from trusted Git.

    The service name only finds the production block in the blueprint. The
    service id is the identity the ledger job must match.
    """

    _verify_candidate_sha(repo_root, trusted_sha)
    manifest = _read_git_file(repo_root, trusted_sha, _ENV_MANIFEST_PATH)
    from scripts.ops import settings_drift

    ids_path = settings_drift.PRODUCTION_IDS_FILE.relative_to(settings_drift.REPO_ROOT)
    services = ledger_service_ids(
        manifest, _read_git_file(repo_root, trusted_sha, ids_path.as_posix())
    )
    production_name = _production_service_name(manifest)
    raw = _read_git_file(repo_root, trusted_sha, _RENDER_PATH)
    try:
        render_source = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise MigrationGateError(f"trusted {_RENDER_PATH} must be valid UTF-8") from exc
    production_service = re.escape(production_name)
    api_block = re.search(
        r"(?ms)^  - type:[^\n]*\n(?:(?!^  - type:).)*?"
        rf"^    name: {production_service}\s*$(?:(?!^  - type:).)*",
        render_source,
    )
    if api_block is None:
        raise MigrationGateError(
            f"trusted render.yaml does not declare {production_name}"
        )
    supabase_url = re.search(
        r"(?m)^      - key: SUPABASE_URL\s*$\n" r"^        value:\s*([^\s#]+)\s*$",
        api_block.group(0),
    )
    if supabase_url is None:
        raise MigrationGateError("production API does not declare a literal SUPABASE_URL")
    production_ref = _project_ref_from_supabase_url(supabase_url.group(1).strip("'\""))
    if target == "production":
        return MigrationGateContract(production_ref, services[target])
    staging_project_ref = _manifest_staging_project_ref(manifest)
    if staging_project_ref == production_ref:
        raise MigrationGateError("staging project matches the production project")
    return MigrationGateContract(staging_project_ref, services[target])


def _manifest_staging_project_ref(manifest: bytes) -> str:
    try:
        (entry,) = (
            value
            for value in json.loads(manifest)["services"]["web"]["entries"]
            if value["name"] == "CUADRAO_AUTH_EMAIL_PROJECT_REF"
        )
        project_ref = entry["value"]
        if (
            entry["kind"] != "plain"
            or not isinstance(project_ref, str)
            or not _PROJECT_REF.fullmatch(project_ref)
        ):
            raise ValueError("invalid project reference")
    except (TypeError, KeyError, ValueError) as exc:
        raise MigrationGateError(
            "staging project is missing or invalid in the manifest"
        ) from exc
    return project_ref


def read_candidate_migrations(
    repo_root: Path,
    candidate_sha: str,
) -> list[CandidateMigration]:
    """Enumerate migration sources from an exact candidate Git tree."""

    _verify_candidate_sha(repo_root, candidate_sha)
    listing = _run_git(
        repo_root,
        "ls-tree",
        "-r",
        "--name-only",
        candidate_sha,
        "--",
        "supabase/migrations",
    )
    try:
        paths = listing.decode("utf-8").splitlines()
    except UnicodeDecodeError as exc:
        raise MigrationGateError("candidate migration paths are not UTF-8") from exc
    migrations: list[CandidateMigration] = []
    for path in paths:
        if not path.endswith(".sql"):
            continue
        source_bytes = _read_git_file(repo_root, candidate_sha, path)
        try:
            source = source_bytes.decode("utf-8")
            migration = CandidateMigration.from_source(path, source)
        except (UnicodeDecodeError, ValueError) as exc:
            raise MigrationGateError(f"candidate migration is malformed: {path}") from exc
        migrations.append(migration)
    migrations.sort(key=lambda migration: (migration.version, migration.path))
    if not migrations:
        raise MigrationGateError("candidate contains no Supabase migrations")
    _unique_by_version(migrations, source="candidate")
    return migrations


def read_applied_migrations(
    database_url: str,
    *,
    ssl_root_cert: str,
    connect_factory: ConnectFactory | None = None,
) -> list[AppliedMigration]:
    """Read production's migration ledger in one verified read-only transaction."""

    if connect_factory is None:
        from psycopg import connect

        connect_factory = cast(ConnectFactory, connect)
    connection: DatabaseConnection | None = None
    try:
        connection = connect_factory(
            database_url,
            application_name="argus-production-migration-gate",
            autocommit=True,
            connect_timeout=10,
            gssencmode="disable",
            sslmode="verify-full",
            sslrootcert=ssl_root_cert,
        )
        with connection.cursor() as cursor:
            _begin_read_only_transaction(cursor)
            try:
                cursor.execute("set local statement_timeout = '10s'")
                _assert_ledger_reader_privileges(cursor)
                cursor.execute(
                    "select version, coalesce(name, ''), statements "
                    "from supabase_migrations.schema_migrations order by version"
                )
                rows = cursor.fetchall()
            finally:
                cursor.execute("rollback")
        if any(len(row) < 3 for row in rows):
            raise MigrationGateError(
                "production migration ledger returned a malformed row"
            )
        applied = [
            AppliedMigration(
                version=str(row[0]),
                name=str(row[1]),
                statements=_read_applied_statements(row[2]),
            )
            for row in rows
        ]
        _unique_by_version(applied, source="production")
    except MigrationGateError:
        raise
    except Exception as exc:
        raise MigrationGateError(
            f"production migration ledger read failed ({_ledger_failure_detail(exc)})"
        ) from exc
    finally:
        if connection is not None:
            try:
                connection.close()
            except Exception:
                pass
    return applied


@dataclass(frozen=True)
class _LedgerFailureKind:
    """A failure kind, matched by SQLSTATE or, with none, by a fixed libpq phrase."""

    name: str
    sqlstate_prefixes: tuple[str, ...] = ()
    connect_phrases: tuple[str, ...] = ()


# psycopg gives a failed connect no SQLSTATE, so those match on libpq wording.
_LEDGER_FAILURE_KINDS = (
    _LedgerFailureKind(
        "authentication",
        sqlstate_prefixes=("28",),
        connect_phrases=(
            "password authentication failed",
            "no password supplied",
            "pg_hba.conf",
        ),
    ),
    _LedgerFailureKind(
        "tls",
        connect_phrases=(
            "ssl error",
            "ssl syscall",
            "ssl connection",
            "support ssl",
            "certificate",
        ),
    ),
    _LedgerFailureKind("privilege", sqlstate_prefixes=("42501",)),
    _LedgerFailureKind(
        "connection",
        sqlstate_prefixes=("08",),
        connect_phrases=(
            "could not translate host name",
            "connection refused",
            "timeout expired",
            "timed out",
            "network is unreachable",
            "no route to host",
            "server closed the connection",
        ),
    ),
)
_SQLSTATE = re.compile(r"^[0-9A-Z]{5}$")


def _ledger_failure_detail(exc: Exception) -> str:
    """Name a ledger failure without its message, which may hold credentials."""

    sqlstate = getattr(exc, "sqlstate", None)
    if not isinstance(sqlstate, str) or not _SQLSTATE.match(sqlstate):
        sqlstate = None
    message = str(exc).lower()
    kind = next(
        (
            kind.name
            for kind in _LEDGER_FAILURE_KINDS
            if (
                sqlstate.startswith(kind.sqlstate_prefixes)
                if sqlstate
                else any(phrase in message for phrase in kind.connect_phrases)
            )
        ),
        None,
    )
    sqlstate_detail = f"SQLSTATE {sqlstate}" if sqlstate else None
    return ", ".join(part for part in (kind, sqlstate_detail, type(exc).__name__) if part)


def _assert_ledger_reader_privileges(cursor: DatabaseCursor) -> None:
    """Reject privileged sessions before reading any ledger rows."""

    cursor.execute(
        """
        select rolsuper or rolbypassrls or rolcreaterole or rolcreatedb or rolreplication
                   or not rolcanlogin or session_user <> current_user,
               exists (select 1 from pg_catalog.pg_auth_members where member = r.oid),
               not coalesce(has_schema_privilege(ledger_schema.oid, 'USAGE'), false)
                   or not coalesce(has_table_privilege(ledger.oid, 'SELECT'), false)
                   or has_table_privilege(
                       ledger.oid, 'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'
                   )
                   or has_any_column_privilege(ledger.oid, 'INSERT,UPDATE,REFERENCES'),
               has_database_privilege(current_database(), 'CREATE')
                   or exists (
                       select 1 from pg_catalog.pg_namespace n
                       where left(n.nspname, 3) <> 'pg_' and n.nspname <> 'information_schema'
                         and (n.nspowner = r.oid or has_schema_privilege(n.oid, 'CREATE'))
                   )
                   or exists (
                       select 1 from pg_catalog.pg_class c
                       join pg_catalog.pg_namespace n on n.oid = c.relnamespace
                       where left(n.nspname, 3) <> 'pg_' and n.nspname <> 'information_schema'
                         and (c.relowner = r.oid
                           or (c.oid is distinct from ledger.oid and case
                               when c.relkind = 'v' and n.nspname = 'extensions'
                                 and c.relname in ('pg_stat_statements', 'pg_stat_statements_info')
                               then exists (
                                   select 1 from pg_catalog.aclexplode(c.relacl) acl
                                   where acl.grantee in (0, r.oid)
                                     and (acl.privilege_type <> 'SELECT' or acl.is_grantable)
                               ) or has_any_column_privilege(
                                   c.oid, 'INSERT,UPDATE,REFERENCES,SELECT WITH GRANT OPTION'
                               )
                               when c.relkind in ('r','p','v','m','f')
                               then has_table_privilege(
                                   c.oid, 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'
                               ) or has_any_column_privilege(c.oid, 'SELECT,INSERT,UPDATE,REFERENCES')
                               when c.relkind = 'S' then has_sequence_privilege(
                                   c.oid, 'SELECT,USAGE,UPDATE'
                               )
                               else false end))
                   )
                   or exists (
                       select 1 from pg_catalog.pg_proc p
                       join pg_catalog.pg_namespace n on n.oid = p.pronamespace
                       where p.prosecdef
                         and n.nspname not in ('pg_catalog', 'information_schema')
                         and has_function_privilege(p.oid, 'EXECUTE')
                   )
          from pg_catalog.pg_roles r
          left join pg_catalog.pg_namespace ledger_schema
            on ledger_schema.nspname = 'supabase_migrations'
          left join pg_catalog.pg_class ledger
            on ledger.relnamespace = ledger_schema.oid and ledger.relname = 'schema_migrations'
         where r.rolname = current_user
        """.strip()
    )
    privileges = cursor.fetchone()
    checks = ("role attributes", "memberships", "ledger grant", "other object access")
    refusal = "production ledger role is not proven least-privilege"
    if privileges is None or len(privileges) != len(checks):
        raise MigrationGateError(f"{refusal}: privilege checks unavailable")
    failed = [name for name, value in zip(checks, privileges, strict=True) if value is not False]
    if failed:
        raise MigrationGateError(f"{refusal}: {', '.join(failed)}")


def _begin_read_only_transaction(cursor: DatabaseCursor) -> None:
    """Open and verify the transaction that contains the production read."""

    cursor.execute("begin transaction read only")
    try:
        cursor.execute("show transaction_read_only")
        read_only = cursor.fetchone()
        if read_only is None or str(read_only[0]).lower() != "on":
            raise MigrationGateError(
                "production database transaction did not enter read-only mode"
            )
    except Exception:
        cursor.execute("rollback")
        raise


def classify_migration(
    source: str,
) -> tuple[MigrationClassification, str]:
    """Classify top-level SQL conservatively for live-database review."""

    statements = _top_level_statements(source)
    if any(_is_destructive(statement) for statement in statements):
        return (
            "destructive",
            "maintenance_backup_and_founder_approval_required",
        )
    if statements and all(_is_additive(statement) for statement in statements):
        return "additive", "human_review_and_live_readback"
    return (
        "contract-replacing",
        "expand_contract_or_maintenance_required",
    )


def build_migration_report(
    *,
    candidate_sha: str,
    target: ProductionDatabaseTarget,
    candidate_migrations: Sequence[CandidateMigration],
    applied_migrations: Sequence[AppliedMigration | LedgerMigration],
    reconciled_candidate_catalog_sha256: str | None = None,
    reconciled_production_ledger_sha256s: Collection[str] | None = None,
) -> dict[str, object]:
    """Build a fail-closed comparison report for release evidence."""

    candidate_by_version = _unique_by_version(
        candidate_migrations,
        source="candidate",
    )
    ledger = [
        row.snapshot() if isinstance(row, AppliedMigration) else row
        for row in applied_migrations
    ]
    applied_by_version = _unique_by_version(ledger, source="production")
    candidate_catalog_sha256 = _candidate_catalog_sha256(candidate_migrations)
    candidate_catalog_matches_reconciliation = (
        reconciled_candidate_catalog_sha256 is None
        or candidate_catalog_sha256 == reconciled_candidate_catalog_sha256
    )
    production_ledger_sha256 = _production_ledger_sha256(ledger)
    production_ledger_matches_reconciliation = (
        reconciled_production_ledger_sha256s is None
        or production_ledger_sha256 in reconciled_production_ledger_sha256s
    )
    historical_mappings, mapped_candidate_versions, mapped_applied_versions = (
        _historical_migration_mappings(candidate_by_version, applied_by_version)
    )
    missing = [
        migration.as_missing_record()
        for version, migration in candidate_by_version.items()
        if version > _LEDGER_RECONCILIATION_THROUGH and version not in applied_by_version
    ]
    historical_candidate_without_ledger_identity = [
        migration.as_record()
        for version, migration in candidate_by_version.items()
        if version <= _LEDGER_RECONCILIATION_THROUGH
        and version not in applied_by_version
        and version not in mapped_candidate_versions
    ]
    unexpected = [
        migration.as_record()
        for version, migration in applied_by_version.items()
        if version not in candidate_by_version and version not in mapped_applied_versions
    ]
    name_drift = [
        {
            "version": version,
            "candidate_name": candidate.name,
            "applied_name": applied_by_version[version].name,
        }
        for version, candidate in candidate_by_version.items()
        if version > _LEDGER_RECONCILIATION_THROUGH
        if version in applied_by_version
        and applied_by_version[version].name != candidate.name
    ]
    content_drift = [
        _content_drift_record(candidate, applied_by_version[version])
        for version, candidate in candidate_by_version.items()
        if version > _LEDGER_RECONCILIATION_THROUGH
        if version in applied_by_version
        and not _migration_content_matches(candidate, applied_by_version[version])
    ]
    historical_name_drift = [
        {
            "version": version,
            "candidate_name": candidate.name,
            "applied_name": applied_by_version[version].name,
        }
        for version, candidate in candidate_by_version.items()
        if version <= _LEDGER_RECONCILIATION_THROUGH
        if version in applied_by_version
        and applied_by_version[version].name != candidate.name
    ]
    historical_content_drift = [
        _content_drift_record(candidate, applied_by_version[version])
        for version, candidate in candidate_by_version.items()
        if version <= _LEDGER_RECONCILIATION_THROUGH
        if version in applied_by_version
        and not _migration_content_matches(candidate, applied_by_version[version])
    ]
    historical_applied_without_candidate_identity = [
        migration
        for migration in unexpected
        if str(migration["version"]) <= _LEDGER_RECONCILIATION_THROUGH
    ]
    strict_unexpected = [
        migration
        for migration in unexpected
        if str(migration["version"]) > _LEDGER_RECONCILIATION_THROUGH
    ]
    candidate_rows_through_reconciliation = sum(
        version <= _LEDGER_RECONCILIATION_THROUGH for version in candidate_by_version
    )
    applied_rows_through_reconciliation = sum(
        version <= _LEDGER_RECONCILIATION_THROUGH for version in applied_by_version
    )
    applied_row_surplus = max(
        applied_rows_through_reconciliation - candidate_rows_through_reconciliation,
        0,
    )
    has_historical_variance = bool(
        not candidate_catalog_matches_reconciliation
        or not production_ledger_matches_reconciliation
        or historical_mappings
        or historical_candidate_without_ledger_identity
        or historical_applied_without_candidate_identity
        or historical_name_drift
        or historical_content_drift
        or applied_row_surplus
    )
    stop_reasons: list[str] = []
    advisories: list[str] = []
    if not candidate_catalog_matches_reconciliation:
        stop_reasons.append("historical_candidate_catalog_drift")
    if not production_ledger_matches_reconciliation:
        stop_reasons.append("historical_production_ledger_drift")
    if missing:
        stop_reasons.append("missing_candidate_migrations")
    if has_historical_variance:
        advisories.append("historical_migration_ledger_variance")
    if strict_unexpected:
        stop_reasons.append("unexpected_applied_migrations")
    if name_drift:
        stop_reasons.append("applied_migration_name_drift")
    if content_drift:
        stop_reasons.append("applied_migration_content_drift")
    candidate_coverage_verified = not stop_reasons
    return {
        "schema_version": "argus.production_migration_gate.v1",
        "status": "pass" if candidate_coverage_verified else "blocked",
        "candidate_sha": candidate_sha,
        "production_target": {
            "project_ref": target.project_ref,
            "database_host": target.database_host,
        },
        "candidate_migrations": [
            migration.as_record() for migration in candidate_migrations
        ],
        "applied_migrations": [migration.as_record() for migration in ledger],
        "missing_migrations": missing,
        "unexpected_applied_migrations": unexpected,
        "name_drift": name_drift,
        "content_drift": content_drift,
        "historical_ledger_variance": {
            "reconciled_through_version": _LEDGER_RECONCILIATION_THROUGH,
            "candidate_catalog_sha256": candidate_catalog_sha256,
            "candidate_catalog_matches_reconciliation": (
                candidate_catalog_matches_reconciliation
            ),
            "production_ledger_sha256": production_ledger_sha256,
            "production_ledger_matches_reconciliation": (
                production_ledger_matches_reconciliation
            ),
            "version_mappings": historical_mappings,
            "candidate_without_ledger_identity": (
                historical_candidate_without_ledger_identity
            ),
            "applied_without_candidate_identity": (
                historical_applied_without_candidate_identity
            ),
            "name_drift": historical_name_drift,
            "content_drift": historical_content_drift,
            "applied_row_surplus": applied_row_surplus,
        },
        "stop_reasons": stop_reasons,
        "advisories": advisories,
        "latest_candidate_version": max(candidate_by_version, default=None),
        "latest_applied_version": max(applied_by_version, default=None),
        "human_approval": (
            "not_required_no_gap"
            if candidate_coverage_verified
            else (
                "required_before_out_of_band_apply"
                if missing
                else "required_for_migration_drift_reconciliation"
            )
        ),
        "apply_result": "not_performed_by_gate",
        "readback": (
            (
                "candidate_migration_coverage_verified_with_" "historical_ledger_variance"
                if has_historical_variance
                else "migration_ledger_parity_verified"
            )
            if candidate_coverage_verified
            else "blocked_pending_schema_parity"
        ),
        "counts": {
            "candidate": len(candidate_migrations),
            "applied": len(applied_migrations),
            "missing": len(missing),
            "unexpected": len(unexpected),
            "name_drift": len(name_drift),
            "content_drift": len(content_drift),
            "historical_candidate_without_ledger_identity": len(
                historical_candidate_without_ledger_identity
            ),
            "historical_applied_without_candidate_identity": len(
                historical_applied_without_candidate_identity
            ),
            "applied_row_surplus": applied_row_surplus,
        },
        "database_access": "read_only",
        "database_transport": "tls_verify_full",
        "migration_apply": _MIGRATION_APPLY,
    }


def _unique_by_version(
    migrations: Sequence[MigrationT],
    *,
    source: str,
) -> dict[str, MigrationT]:
    by_version: dict[str, MigrationT] = {}
    for migration in migrations:
        if migration.version in by_version:
            raise MigrationGateError(
                f"duplicate {source} migration version: {migration.version}"
            )
        by_version[migration.version] = migration
    return by_version


def _read_applied_statements(value: object) -> tuple[str, ...] | None:
    if value is None:
        return None
    if not isinstance(value, (list, tuple)) or not all(
        isinstance(statement, str) for statement in value
    ):
        raise MigrationGateError(
            "production migration ledger returned malformed statements"
        )
    return tuple(value)


def _candidate_catalog_sha256(
    candidate_migrations: Sequence[CandidateMigration],
) -> str:
    payload = [
        {
            "version": migration.version,
            "name": migration.name,
            "path": migration.path,
            "sha256": migration.sha256,
        }
        for migration in sorted(
            candidate_migrations,
            key=lambda migration: migration.version,
        )
        if migration.version <= _LEDGER_RECONCILIATION_THROUGH
    ]
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _production_ledger_sha256(
    applied_migrations: Sequence[LedgerMigration],
) -> str:
    payload = [
        migration.as_record()
        for migration in sorted(
            applied_migrations,
            key=lambda migration: migration.version,
        )
        if migration.version <= _LEDGER_RECONCILIATION_THROUGH
    ]
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _historical_migration_mappings(
    candidate_by_version: Mapping[str, CandidateMigration],
    applied_by_version: Mapping[str, LedgerMigration],
) -> tuple[list[dict[str, object]], set[str], set[str]]:
    mappings: list[dict[str, object]] = []
    mapped_candidate_versions: set[str] = set()
    mapped_applied_versions: set[str] = set()
    available_applied_versions = {
        version
        for version in applied_by_version
        if version <= _LEDGER_RECONCILIATION_THROUGH
        and version not in candidate_by_version
    }
    for candidate_version, candidate in candidate_by_version.items():
        if (
            candidate_version > _LEDGER_RECONCILIATION_THROUGH
            or candidate_version in applied_by_version
        ):
            continue
        accepted_names = {
            candidate.name,
            f"{candidate.version}_{candidate.name}",
        }
        matches = [
            version
            for version in available_applied_versions
            if applied_by_version[version].name in accepted_names
        ]
        if len(matches) != 1:
            continue
        applied_version = matches[0]
        applied = applied_by_version[applied_version]
        mappings.append(
            {
                "candidate_version": candidate.version,
                "candidate_name": candidate.name,
                "applied_version": applied.version,
                "applied_name": applied.name,
                "content_match": _migration_content_matches(candidate, applied),
            }
        )
        mapped_candidate_versions.add(candidate_version)
        mapped_applied_versions.add(applied_version)
        available_applied_versions.remove(applied_version)
    return mappings, mapped_candidate_versions, mapped_applied_versions


def _migration_content_matches(
    candidate: CandidateMigration, applied: LedgerMigration
) -> bool:
    return applied.statements_sha256 == candidate.statements_sha256 or (
        applied.singleton_sha256 == _trimmed_sha256(candidate.source)
    )


def _content_drift_record(
    candidate: CandidateMigration,
    applied: LedgerMigration,
) -> dict[str, object]:
    return {
        "version": candidate.version,
        "reason": (
            "missing_applied_statements"
            if applied.statement_count is None
            else "statements_mismatch"
        ),
        "candidate_statement_count": len(candidate.statements),
        "candidate_statements_sha256": candidate.statements_sha256,
        "applied_statement_count": applied.statement_count,
        "applied_statements_sha256": applied.statements_sha256,
    }


def _trimmed_sha256(source: str) -> str:
    return hashlib.sha256(source.strip().encode("utf-8")).hexdigest()


def _statements_sha256(statements: Sequence[str]) -> str:
    canonical = json.dumps(
        list(statements),
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _split_supabase_statements(source: str) -> tuple[str, ...]:
    """Mirror Supabase CLI SplitAndTrim boundaries for ledger comparison."""

    statements: list[str] = []
    start = 0
    index = 0
    atomic_delimiters: list[str] = []
    while index < len(source):
        if source.startswith("--", index):
            newline = source.find("\n", index + 2)
            if newline == -1:
                index = len(source)
                break
            index = newline + 1
            continue
        if source.startswith("/*", index):
            index = _skip_block_comment(source, index)
            continue
        character = source[index]
        if character in {"'", '"'}:
            index = _skip_quoted(source, index, character)
            continue
        dollar_tag = _supabase_dollar_tag_at(source, index)
        if dollar_tag is not None:
            end = source.find(dollar_tag, index + len(dollar_tag))
            index = len(source) if end == -1 else end + len(dollar_tag)
            continue
        if character == "\\":
            index = min(index + 2, len(source))
            continue
        if character == "(":
            atomic_delimiters.append(")")
            index += 1
            continue
        if _ends_begin_atomic(source, index):
            atomic_delimiters.append("end")
            index += 1
            continue
        if atomic_delimiters:
            delimiter = atomic_delimiters[-1]
            if delimiter == ")" and character == ")":
                atomic_delimiters.pop()
            elif (
                delimiter == "end"
                and source[max(0, index - 2) : index + 1].lower() == "end"
            ):
                atomic_delimiters.pop()
            index += 1
            continue
        if character == ";":
            statement = source[start : index + 1].rstrip(";").strip()
            if statement:
                statements.append(statement)
            start = index + 1
        index += 1
    final_statement = source[start:].rstrip(";").strip()
    if final_statement:
        statements.append(final_statement)
    return tuple(statements)


def _supabase_dollar_tag_at(source: str, index: int) -> str | None:
    if source[index] != "$":
        return None
    end = index + 1
    while end < len(source) and _is_supabase_tag_character(source[end]):
        end += 1
    if end < len(source) and source[end] == "$":
        return source[index : end + 1]
    return None


def _is_supabase_tag_character(character: str) -> bool:
    category = unicodedata.category(character)
    return character == "_" or category.startswith("L") or category == "Nd"


def _ends_begin_atomic(source: str, index: int) -> bool:
    """Does `begin <whitespace> atomic` end at index? Scans back, so a long file stays linear."""

    if source[max(0, index - 5) : index + 1].lower() != "atomic":
        return False
    begin_end = index - 6
    while begin_end >= 0 and source[begin_end].isspace():
        begin_end -= 1
    if (
        begin_end == index - 6
        or source[max(0, begin_end - 4) : begin_end + 1].lower() != "begin"
    ):
        return False
    before = begin_end - 5
    return before < 0 or not (source[before].isalnum() or source[before] in "_$")


def _top_level_statements(source: str) -> list[str]:
    sanitized = _strip_sql_literals_and_comments(source)
    return [
        " ".join(statement.lower().split())
        for statement in sanitized.split(";")
        if statement.strip()
    ]


def _strip_sql_literals_and_comments(source: str) -> str:
    output: list[str] = []
    index = 0
    length = len(source)
    while index < length:
        if source.startswith("--", index):
            newline = source.find("\n", index + 2)
            if newline == -1:
                break
            output.append("\n")
            index = newline + 1
            continue
        if source.startswith("/*", index):
            index = _skip_block_comment(source, index)
            output.append(" ")
            continue
        if source[index] == "'":
            index = _skip_quoted(source, index, "'")
            output.append(" ")
            continue
        if source[index] == '"':
            index = _skip_quoted(source, index, '"')
            output.append(" quoted_identifier ")
            continue
        dollar_tag = _dollar_tag_at(source, index)
        if dollar_tag is not None:
            end = source.find(dollar_tag, index + len(dollar_tag))
            index = length if end == -1 else end + len(dollar_tag)
            output.append(" ")
            continue
        output.append(source[index])
        index += 1
    return "".join(output)


def _skip_block_comment(source: str, start: int) -> int:
    depth = 1
    index = start + 2
    while index < len(source) and depth:
        if source.startswith("/*", index):
            depth += 1
            index += 2
        elif source.startswith("*/", index):
            depth -= 1
            index += 2
        else:
            index += 1
    return index


def _skip_quoted(source: str, start: int, quote: str) -> int:
    index = start + 1
    while index < len(source):
        if source[index] != quote:
            index += 1
            continue
        if index + 1 < len(source) and source[index + 1] == quote:
            index += 2
            continue
        return index + 1
    return index


def _dollar_tag_at(source: str, index: int) -> str | None:
    if source[index] != "$":
        return None
    match = re.match(r"\$(?:[A-Za-z_][A-Za-z0-9_]*)?\$", source[index:])
    return match.group(0) if match else None


def _is_destructive(statement: str) -> bool:
    return bool(
        statement == "do"
        or statement.startswith("do ")
        or re.search(r"\b(?:truncate|delete\s+from)\b", statement)
        or re.search(r"\bdrop\b", statement)
    )


def _is_additive(statement: str) -> bool:
    if statement.startswith("create or replace "):
        return False
    additive_prefixes = (
        "create table ",
        "create table if not exists ",
        "create schema ",
        "create schema if not exists ",
        "create type ",
        "create sequence ",
        "create index ",
        "create index if not exists ",
        "create unique index ",
        "create unique index if not exists ",
        "create function ",
        "create policy ",
        "comment on ",
        "grant ",
    )
    if statement.startswith(additive_prefixes):
        return True
    if statement.startswith("alter table "):
        return _alter_table_actions_are_additive(statement)
    return False


def _alter_table_actions_are_additive(statement: str) -> bool:
    match = re.fullmatch(
        r"alter table (?:if exists )?(?:only )?\S+(?: \*)? (?P<actions>.+)",
        statement,
    )
    if match is None:
        return False
    actions = _split_top_level_commas(match.group("actions"))
    return bool(actions) and all(action.startswith("add ") for action in actions)


def _split_top_level_commas(value: str) -> list[str]:
    parts: list[str] = []
    start = 0
    depth = 0
    for index, character in enumerate(value):
        if character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
            if depth < 0:
                return []
        elif character == "," and depth == 0:
            parts.append(value[start:index].strip())
            start = index + 1
    if depth != 0:
        return []
    parts.append(value[start:].strip())
    return parts if all(parts) else []


def _verify_candidate_sha(repo_root: Path, candidate_sha: str) -> None:
    if not _EXACT_COMMIT_SHA.fullmatch(candidate_sha):
        raise MigrationGateError(
            "candidate SHA must be an exact 40-character lowercase commit SHA"
        )
    resolved = (
        _run_git(
            repo_root,
            "rev-parse",
            "--verify",
            f"{candidate_sha}^{{commit}}",
        )
        .decode("ascii", errors="strict")
        .strip()
    )
    if resolved != candidate_sha:
        raise MigrationGateError("candidate SHA did not resolve exactly")


def _verify_checkout_head(repo_root: Path, candidate_sha: str) -> None:
    _verify_candidate_sha(repo_root, candidate_sha)
    head = _run_git(repo_root, "rev-parse", "HEAD").decode("ascii").strip()
    if head != candidate_sha:
        raise MigrationGateError("checkout HEAD does not match the candidate SHA")
    tracked_status = _run_git(
        repo_root,
        "status",
        "--porcelain",
        "--untracked-files=no",
    )
    if tracked_status.strip():
        raise MigrationGateError("checkout has tracked changes outside the candidate")


def _read_git_file(repo_root: Path, candidate_sha: str, path: str) -> bytes:
    return _run_git(repo_root, "show", f"{candidate_sha}:{path}")


def _project_ref_from_supabase_url(supabase_url: str) -> str:
    try:
        parsed = urlsplit(supabase_url)
        host = (parsed.hostname or "").lower()
        _ = parsed.port
    except ValueError as exc:
        raise MigrationGateError(
            "candidate cuadrao-api SUPABASE_URL is malformed"
        ) from exc
    host_match = re.fullmatch(r"([a-z0-9]{20})\.supabase\.co", host)
    if parsed.scheme.lower() != "https" or host_match is None:
        raise MigrationGateError(
            "candidate cuadrao-api SUPABASE_URL must identify one Supabase project"
        )
    return host_match.group(1)


def _run_git(repo_root: Path, *args: str) -> bytes:
    result = subprocess.run(
        [shutil.which("git") or "git", *args],
        cwd=repo_root,
        env={"GIT_TERMINAL_PROMPT": "0"},
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        raise MigrationGateError(f"Git candidate read failed: git {args[0]}")
    return result.stdout
