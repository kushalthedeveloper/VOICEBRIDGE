import sqlite3

from voicebridge.store import Store


def test_store_initializes_versioned_schema_and_closes_connections(tmp_path):
    database = tmp_path / "voicebridge.sqlite3"
    store = Store(str(database))

    assert store.check_health() is True
    with sqlite3.connect(database) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == Store.SCHEMA_VERSION
        assert db.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"


def test_store_upgrades_legacy_device_tables(tmp_path):
    database = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(database) as db:
        db.execute("""
            CREATE TABLE device_pairings (
                code_hash TEXT PRIMARY KEY,
                created_by TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                claimed_at TEXT
            )
        """)
        db.execute("""
            CREATE TABLE device_credentials (
                device_id TEXT PRIMARY KEY,
                token_hash TEXT NOT NULL UNIQUE,
                revoked_at TEXT
            )
        """)

    store = Store(str(database))

    with sqlite3.connect(database) as db:
        pairing_columns = {
            row[1] for row in db.execute("PRAGMA table_info(device_pairings)")
        }
        credential_columns = {
            row[1] for row in db.execute("PRAGMA table_info(device_credentials)")
        }
        assert "created_by_role" in pairing_columns
        assert "expires_at" in credential_columns
        assert db.execute("PRAGMA user_version").fetchone()[0] == Store.SCHEMA_VERSION

    assert store.check_health() is True


def test_store_initialization_is_idempotent(tmp_path):
    database = tmp_path / "repeat.sqlite3"
    first = Store(str(database))
    second = Store(str(database))

    assert first.check_health() is True
    assert second.check_health() is True
