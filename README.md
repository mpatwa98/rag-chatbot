# Database schema migrations

The application opens a PostgreSQL connection pool at startup, but does not
change the database schema. Alembic migrations are the source of truth for
schema changes.

## Local development

Set `DATABASE_URL` in `.env` to the Aiven PostgreSQL URL, including its required
TLS options. The API and Alembic use this setting. Do not commit `.env` or put
credentials in `alembic.ini`. For a new database, apply all migrations:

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
Use a migration role with only the permissions required to alter the schema,
and keep `DATABASE_URL` on application instances limited to runtime queries.
Back up important data before applying migrations and review generated SQL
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

## Document ingestion

The ingestion API stores originals in Supabase Storage and stores chunk vectors
in the Aiven PostgreSQL `document_chunks` table using pgvector (1536 dimensions).
Configure these environment variables:

- `DATABASE_URL`: Aiven PostgreSQL connection URL.
- `SUPABASE_URL`: Supabase project URL, used to validate Supabase Auth JWTs.
- `BLOB_STORAGE_BUCKET_URL`: Supabase Storage S3-compatible endpoint URL.
- `SUPABASE_ACCESS_KEY_ID` and `SUPABASE_SECRET_ACCESS_KEY`: Supabase Storage S3
  credentials; keep them server-side.
- `SUPABASE_STORAGE_BUCKET`: Storage bucket name (defaults to `rag_documents`).
- `OPENROUTER_API_KEY` and `EMBEDDING_MODEL`: embedding provider settings.
- `EMBEDDING_DIMENSIONS`: must remain `1536` to match the pgvector schema.
- `MAX_UPLOAD_SIZE_BYTES` and `EMBEDDING_BATCH_SIZE`: optional ingestion limits.

Requests to `/documents` require a Supabase Auth bearer token and an
`X-Tenant-ID` header. The API validates the JWT against the Supabase project's
JWKS, then checks for an active membership in Aiven's `tenant_memberships`
table. Because Aiven is a separate database from Supabase Auth, provision
tenants and memberships in Aiven after creating users in Supabase Auth. Store
the Supabase Auth user UUID as `tenant_memberships.user_id`; do not add a
cross-database foreign key.

`POST /documents` enqueues ingestion and returns `202`. The API process polls
the durable `document_ingestion_jobs` table, so pending jobs survive restarts
and multiple API instances can safely compete for work. Apply migrations with
`uv run alembic upgrade head` before deploying the API.

To grant a Supabase Auth user access, create a tenant and membership in Aiven
using the UUID from that user's verified `sub` claim:

```sql
INSERT INTO tenants (name) VALUES ('Example tenant') RETURNING id;
INSERT INTO tenant_memberships (tenant_id, user_id, role)
VALUES ('<tenant-uuid>', '<supabase-user-uuid>', 'owner');
```