# Database schema migrations

The application opens a PostgreSQL connection pool at startup, but does not
change the database schema. Alembic migrations are the source of truth for
schema changes.

## Local development

Set `VECTOR_DATABASE_URL` in `.env` to a PostgreSQL URL. Alembic can use a
separate `MIGRATION_DATABASE_URL`; when omitted, it falls back to
`VECTOR_DATABASE_URL` for local development. Do not commit `.env` or put
credentials in `alembic.ini`. For a new database, apply the initial migration:

```sh
uv run alembic upgrade head
uv run alembic current
```

The migration ensures the `vector` extension exists. On managed PostgreSQL,
enable pgvector with the provider or a database administrator if the migration
role cannot create extensions.

For future schema changes, create a revision, review and edit its `upgrade()`
and `downgrade()` functions, then apply it:

```sh
uv run alembic revision -m "describe the schema change"
uv run alembic upgrade head
```

This project uses pgvector-specific DDL rather than SQLAlchemy model metadata,
so revisions are written and reviewed manually; do not use `--autogenerate`
until the project has SQLAlchemy metadata describing the schema.

## Production

Run `alembic upgrade head` once as a deployment/release step before starting
new application instances. Do not run migrations in FastAPI startup: multiple
workers can race, and the runtime database role should not need DDL privileges.
Set `MIGRATION_DATABASE_URL` to a migration role with only the permissions
required to alter the schema, and keep `VECTOR_DATABASE_URL` on the application
instances limited to runtime queries. Back up important data before applying
migrations and review generated SQL
(`alembic upgrade head --sql`) where practical.

Prefer forward-only, backward-compatible changes during rolling deployments.
Treat downgrades as potentially destructive: this initial downgrade drops the
embeddings table and all its data. The pgvector extension is intentionally
left installed because other tables may use it.

If an older app instance has already created the embeddings table, verify that
the table and extension exactly match the initial migration before marking the
revision as applied:

```sh
uv run alembic stamp 23deedba5391
```

Use `stamp` only for an existing, verified schema; it records migration
history but does not execute the migration.