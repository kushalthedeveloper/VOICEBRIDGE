from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, inspect, make_url, text
from sqlalchemy.engine import Engine

from voicebridge.models import NotificationDelivery
from voicebridge.store import Store

DATA_TABLES = ("previews", "tasks", "audit", "device_pairings", "devices", "device_credentials", "notifications", "notification_preferences", "notification_deliveries", "notification_channel_consents")
REQUIRED_TABLES = DATA_TABLES[:-4]


def _sqlite_engine(path: str) -> Engine:
    resolved = Path(path).expanduser().resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"SQLite source database does not exist: {resolved}")
    return create_engine(f"sqlite+pysqlite:///{resolved.as_posix()}")


def _integrity_check(engine: Engine) -> None:
    if engine.dialect.name == "sqlite":
        with engine.connect() as connection:
            result = connection.execute(text("PRAGMA integrity_check")).scalar_one()
        if result != "ok":
            raise RuntimeError(f"SQLite integrity check failed: {result}")


def migrate_sqlite(
    source_path: str,
    destination_url: str,
    *,
    apply: bool = False,
) -> dict[str, Any]:
    """Copy a SQLite VOICEBRIDGE database into an empty supported destination.

    Default mode is a read-only preflight. Applying is explicit, and all destination
    inserts occur in one transaction. This intentionally does not delete source data.
    """
    if not destination_url:
        raise ValueError("Destination must be a SQLite or PostgreSQL SQLAlchemy URL.")
    normalized_url = destination_url
    if normalized_url.startswith("postgres://"):
        normalized_url = "postgresql+psycopg://" + normalized_url[len("postgres://"):]
    elif normalized_url.startswith("postgresql://"):
        normalized_url = "postgresql+psycopg://" + normalized_url[len("postgresql://"):]
    try:
        parsed_destination = make_url(normalized_url)
    except Exception as exc:
        raise ValueError("Destination database URL is invalid.") from exc
    if parsed_destination.drivername.split("+", 1)[0] not in {"sqlite", "postgresql"}:
        raise ValueError("Destination must use SQLite or PostgreSQL.")
    if parsed_destination.drivername.startswith("sqlite"):
        destination_database = parsed_destination.database
        if not destination_database or destination_database == ":memory:":
            raise ValueError("A file-backed SQLite or PostgreSQL destination is required.")
        source_resolved = Path(source_path).expanduser().resolve()
        destination_resolved = Path(destination_database).expanduser().resolve()
        if source_resolved == destination_resolved:
            raise ValueError("Source and destination must be different database files.")

    source = _sqlite_engine(source_path)
    destination = Store(normalized_url)
    try:
        _integrity_check(source)
        source_inspector = inspect(source)
        destination_inspector = inspect(destination.engine)
        source_tables = set(source_inspector.get_table_names())
        destination_tables = set(destination_inspector.get_table_names())

        # Older databases predate optional notification tables. Treat absent optional
        # tables as empty while preserving all rows whenever those tables exist.
        missing = set(REQUIRED_TABLES) - source_tables
        if missing:
            raise RuntimeError(f"Source database is missing required tables: {sorted(missing)}")
        missing_destination = set(DATA_TABLES) - destination_tables
        if missing_destination:
            raise RuntimeError(
                f"Destination schema is missing required tables: {sorted(missing_destination)}"
            )

        source_counts: dict[str, int] = {}
        destination_counts: dict[str, int] = {}
        copy_columns: dict[str, list[str]] = {}

        with source.connect() as source_db, destination.engine.connect() as target_db:
            for table in DATA_TABLES:
                if table not in source_tables:
                    copy_columns[table] = []
                    source_counts[table] = 0
                    destination_counts[table] = target_db.execute(
                        text(f"SELECT COUNT(*) FROM {table}")
                    ).scalar_one()
                    continue
                source_columns = [column["name"] for column in source_inspector.get_columns(table)]
                target_columns = {column["name"] for column in destination_inspector.get_columns(table)}
                unsupported = sorted(set(source_columns) - target_columns)
                if unsupported:
                    raise RuntimeError(
                        f"Destination table {table} cannot preserve source columns: {unsupported}"
                    )
                # Copy every source column. New destination-only columns retain their
                # schema defaults, but no source data is silently discarded.
                copy_columns[table] = source_columns
                source_counts[table] = source_db.execute(
                    text(f"SELECT COUNT(*) FROM {table}")
                ).scalar_one()
                destination_counts[table] = target_db.execute(
                    text(f"SELECT COUNT(*) FROM {table}")
                ).scalar_one()

        occupied = {name: count for name, count in destination_counts.items() if count}
        if occupied:
            raise RuntimeError(
                "Destination is not empty; refusing to merge or overwrite data: "
                + json.dumps(occupied, sort_keys=True)
            )

        report: dict[str, Any] = {
            "mode": "apply" if apply else "preflight",
            "source": str(Path(source_path).expanduser().resolve()),
            "destination_dialect": destination.dialect,
            "source_rows": source_counts,
            "destination_rows_before": destination_counts,
            "copied_columns": copy_columns,
            "applied": False,
        }
        if not apply:
            return report

        with source.connect() as source_db, destination.engine.begin() as target_db:
            for table in DATA_TABLES:
                columns = copy_columns[table]
                if not columns or source_counts[table] == 0:
                    continue
                quoted_columns = ", ".join(f'"{column}"' for column in columns)
                bind_names = ", ".join(f":{column}" for column in columns)
                statement = text(
                    f'INSERT INTO "{table}" ({quoted_columns}) VALUES ({bind_names})'
                )
                result = source_db.execute(
                    text(f'SELECT {quoted_columns} FROM "{table}"')
                ).mappings()
                while True:
                    batch = result.fetchmany(500)
                    if not batch:
                        break
                    target_db.execute(statement, [dict(row) for row in batch])

            # Populate destination-only indexed columns for legacy delivery rows.
            # The JSON payload remains the canonical record during this additive migration.
            legacy_delivery_rows = target_db.execute(
                text("SELECT delivery_id, payload FROM notification_deliveries "
                     "WHERE tenant_id IS NULL OR recipient_id IS NULL OR recipient_role IS NULL OR updated_at IS NULL")
            ).mappings().all()
            for legacy_row in legacy_delivery_rows:
                delivery = NotificationDelivery.model_validate_json(legacy_row["payload"])
                target_db.execute(
                    text("UPDATE notification_deliveries SET tenant_id = :tenant, recipient_id = :recipient, "
                         "recipient_role = :role, updated_at = :updated WHERE delivery_id = :id"),
                    {"tenant": delivery.tenant_id, "recipient": delivery.recipient_id,
                     "role": delivery.recipient_role.value, "updated": delivery.updated_at.isoformat(),
                     "id": legacy_row["delivery_id"]},
                )

            # Verify all table counts before committing the destination transaction.
            for table in DATA_TABLES:
                copied = target_db.execute(
                    text(f'SELECT COUNT(*) FROM "{table}"')
                ).scalar_one()
                if copied != source_counts[table]:
                    raise RuntimeError(
                        f"Verification failed for {table}: expected "
                        f"{source_counts[table]} rows, found {copied}."
                    )

        _integrity_check(destination.engine)
        report["applied"] = True
        report["destination_rows_after"] = source_counts
        return report
    finally:
        source.dispose()
        destination.engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Preflight or copy a VOICEBRIDGE SQLite database to an empty SQL database."
    )
    parser.add_argument("--source", required=True, help="Path to the existing SQLite database.")
    parser.add_argument(
        "--destination-url",
        default=os.getenv("VOICEBRIDGE_MIGRATION_DESTINATION_URL", ""),
        help="Destination SQLAlchemy URL. Prefer the VOICEBRIDGE_MIGRATION_DESTINATION_URL secret.",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Actually copy rows. Without this flag, the tool only performs a preflight.",
    )
    args = parser.parse_args()
    if not args.destination_url:
        parser.error("Set --destination-url or VOICEBRIDGE_MIGRATION_DESTINATION_URL.")

    try:
        report = migrate_sqlite(args.source, args.destination_url, apply=args.apply)
    except Exception as exc:
        print(f"Migration stopped safely: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
