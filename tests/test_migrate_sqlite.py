import sqlite3

import pytest
from sqlalchemy import create_engine, text

from voicebridge.migrate_sqlite import migrate_sqlite
from voicebridge.store import Store


def _url(path):
    return f"sqlite+pysqlite:///{path.resolve().as_posix()}"


def _seed(source_path):
    Store(str(source_path))
    with sqlite3.connect(source_path) as db:
        db.execute(
            "INSERT INTO previews(preview_id, payload) VALUES (?, ?)",
            ("preview-1", '{"preview_id":"preview-1"}'),
        )
        db.execute(
            "INSERT INTO tasks(task_id, preview_id, payload) VALUES (?, ?, ?)",
            ("task-1", "preview-1", '{"task_id":"task-1"}'),
        )
        db.execute(
            "INSERT INTO audit(event_id, payload) VALUES (?, ?)",
            ("audit-1", '{"event_id":"audit-1"}'),
        )
        db.execute(
            "INSERT INTO device_pairings(code_hash, created_by, created_by_role, expires_at, claimed_at) "
            "VALUES (?, ?, ?, ?, ?)",
            ("code-hash", "admin-1", "principal", "2099-01-01T00:00:00+00:00", None),
        )
        db.execute(
            "INSERT INTO devices(device_id, payload) VALUES (?, ?)",
            ("device-1", '{"device_id":"device-1"}'),
        )
        db.execute(
            "INSERT INTO device_credentials(device_id, token_hash, expires_at, revoked_at) "
            "VALUES (?, ?, ?, ?)",
            ("device-1", "token-hash", "2099-01-01T00:00:00+00:00", None),
        )


def test_sqlite_migration_preflight_does_not_copy_rows(tmp_path):
    source = tmp_path / "source.sqlite3"
    destination = tmp_path / "destination.sqlite3"
    _seed(source)
    Store(str(destination))

    report = migrate_sqlite(str(source), _url(destination))

    assert report["mode"] == "preflight"
    assert report["applied"] is False
    assert report["source_rows"]["previews"] == 1
    engine = create_engine(_url(destination))
    try:
        with engine.connect() as db:
            assert db.execute(text("SELECT COUNT(*) FROM previews")).scalar_one() == 0
    finally:
        engine.dispose()


def test_sqlite_migration_apply_copies_and_verifies_rows(tmp_path):
    source = tmp_path / "source.sqlite3"
    destination = tmp_path / "destination.sqlite3"
    _seed(source)
    Store(str(destination))

    report = migrate_sqlite(str(source), _url(destination), apply=True)

    assert report["applied"] is True
    engine = create_engine(_url(destination))
    try:
        with engine.connect() as db:
            assert db.execute(
                text("SELECT payload FROM previews WHERE preview_id = 'preview-1'")
            ).scalar_one() == '{"preview_id":"preview-1"}'
            assert db.execute(text("SELECT COUNT(*) FROM tasks")).scalar_one() == 1
            assert db.execute(text("SELECT COUNT(*) FROM audit")).scalar_one() == 1
            assert db.execute(text("SELECT COUNT(*) FROM device_pairings")).scalar_one() == 1
            assert db.execute(text("SELECT COUNT(*) FROM devices")).scalar_one() == 1
            assert db.execute(text("SELECT COUNT(*) FROM device_credentials")).scalar_one() == 1
            assert db.execute(text("SELECT COUNT(*) FROM notifications")).scalar_one() == 0
            assert db.execute(text("SELECT COUNT(*) FROM notification_preferences")).scalar_one() == 0
            assert db.execute(text("SELECT COUNT(*) FROM notification_deliveries")).scalar_one() == 0
            assert db.execute(text("SELECT COUNT(*) FROM notification_channel_consents")).scalar_one() == 0
    finally:
        engine.dispose()


def test_sqlite_migration_accepts_legacy_source_without_notifications_table(tmp_path):
    source = tmp_path / "legacy-source.sqlite3"
    destination = tmp_path / "destination.sqlite3"
    _seed(source)
    with sqlite3.connect(source) as db:
        db.execute("DROP TABLE notifications")
        db.execute("DROP TABLE notification_preferences")
        db.execute("DROP TABLE notification_deliveries")
        db.execute("DROP TABLE notification_channel_consents")
    Store(str(destination))

    report = migrate_sqlite(str(source), _url(destination), apply=True)

    assert report["applied"] is True
    assert report["source_rows"]["notifications"] == 0


def test_sqlite_migration_refuses_nonempty_destination(tmp_path):
    source = tmp_path / "source.sqlite3"
    destination = tmp_path / "destination.sqlite3"
    _seed(source)
    Store(str(destination))
    with sqlite3.connect(destination) as db:
        db.execute(
            "INSERT INTO previews(preview_id, payload) VALUES (?, ?)",
            ("existing", "{}"),
        )

    with pytest.raises(RuntimeError, match="Destination is not empty"):
        migrate_sqlite(str(source), _url(destination), apply=True)


def test_sqlite_migration_rolls_back_all_tables_on_insert_failure(tmp_path):
    source = tmp_path / "source.sqlite3"
    destination = tmp_path / "destination.sqlite3"
    _seed(source)
    Store(str(destination))
    with sqlite3.connect(destination) as db:
        db.execute(
            "CREATE TRIGGER reject_task BEFORE INSERT ON tasks "
            "BEGIN SELECT RAISE(ABORT, 'simulated destination failure'); END"
        )

    with pytest.raises(Exception, match="simulated destination failure"):
        migrate_sqlite(str(source), _url(destination), apply=True)

    engine = create_engine(_url(destination))
    try:
        with engine.connect() as db:
            assert db.execute(text("SELECT COUNT(*) FROM previews")).scalar_one() == 0
            assert db.execute(text("SELECT COUNT(*) FROM tasks")).scalar_one() == 0
            assert db.execute(text("SELECT COUNT(*) FROM audit")).scalar_one() == 0
    finally:
        engine.dispose()


def test_sqlite_migration_refuses_to_drop_source_columns(tmp_path):
    source = tmp_path / "source.sqlite3"
    destination = tmp_path / "destination.sqlite3"
    _seed(source)
    Store(str(destination))
    with sqlite3.connect(source) as db:
        db.execute("ALTER TABLE previews ADD COLUMN legacy_metadata TEXT")
        db.execute(
            "UPDATE previews SET legacy_metadata = 'must-not-be-dropped' "
            "WHERE preview_id = 'preview-1'"
        )

    with pytest.raises(RuntimeError, match="cannot preserve source columns"):
        migrate_sqlite(str(source), _url(destination), apply=True)

    engine = create_engine(_url(destination))
    try:
        with engine.connect() as db:
            assert db.execute(text("SELECT COUNT(*) FROM previews")).scalar_one() == 0
    finally:
        engine.dispose()


def test_sqlite_migration_refuses_same_source_and_destination(tmp_path):
    source = tmp_path / "source.sqlite3"
    _seed(source)

    with pytest.raises(ValueError, match="different database files"):
        migrate_sqlite(str(source), _url(source), apply=True)


def test_sqlite_migration_refuses_ephemeral_memory_destination(tmp_path):
    source = tmp_path / "source.sqlite3"
    _seed(source)

    with pytest.raises(ValueError, match="file-backed"):
        migrate_sqlite(str(source), "sqlite+pysqlite:///:memory:", apply=True)
