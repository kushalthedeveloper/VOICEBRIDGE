# Database backends

VOICEBRIDGE supports two database backends:

- **SQLite** is the default for local development and single-machine testing.
- **PostgreSQL 16+** is supported for a deployed single-school instance.

The API uses SQLAlchemy connection management and a versioned schema. Startup creates missing tables and applies the currently defined additive schema upgrades. The `/ready` endpoint checks both database connectivity and the schema version.

## PostgreSQL configuration

Install the project normally:

```bash
python -m pip install -e ".[dev]"
```

Set the database URL through the deployment secret/environment manager. Do not commit credentials to Git:

```text
VOICEBRIDGE_DATABASE_URL=postgresql+psycopg://USER:PASSWORD@DB-HOST:5432/voicebridge
```

Then start the API:

```bash
VOICEBRIDGE_ENV=production
VOICEBRIDGE_AUTH_MODE=oidc
uvicorn voicebridge.main:app --host 0.0.0.0 --port 8000
```

On Windows PowerShell, set variables with `$env:NAME = "value"` before starting the process. Use a managed secret store in a hosted deployment, require TLS to PostgreSQL, restrict network access to the API service, and configure regular encrypted backups and restore tests.

The connection pool currently defaults to five persistent connections plus up to ten overflow connections per API process. Set pool sizing according to the database's connection budget before running multiple API replicas.

## Existing SQLite data

Changing `VOICEBRIDGE_DATABASE_URL` does **not** copy data from an existing SQLite file. Keep the original database and a verified backup. Do not point a production instance at a new empty database and assume existing tasks/devices were transferred.

The PostgreSQL backend is covered by a dedicated PostgreSQL 16 CI integration job. A separately tested, operator-invoked data transfer utility and a production rollback runbook are still required before migrating a live school database.

## Current boundaries

- The current deployment model remains one database/API deployment per school.
- Shared-database multi-tenant isolation is not implemented.
- Schema startup migrations are additive and versioned, but are not a replacement for a reviewed migration framework for future destructive or complex schema changes.
- PostgreSQL support does not itself provide high availability, backups, encryption-at-rest configuration, or disaster recovery; these must be configured by the operator.
