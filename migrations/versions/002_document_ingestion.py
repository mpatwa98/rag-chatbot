from alembic import op

revision = "002_document_ingestion"
down_revision = "001_create_document_tables"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE tenants (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            name TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'suspended')),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)

    op.execute("""
        INSERT INTO tenants (id, name)
        SELECT DISTINCT tenant_id, 'Migrated tenant ' || tenant_id::text
        FROM documents
        ON CONFLICT (id) DO NOTHING
    """)

    op.execute("""
        CREATE TABLE tenant_memberships (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            user_id UUID NOT NULL,
            role TEXT NOT NULL DEFAULT 'member'
                CHECK (role IN ('owner', 'admin', 'member', 'viewer')),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'suspended', 'revoked')),
            created_by UUID,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            CONSTRAINT uq_tenant_memberships_tenant_user
                UNIQUE (tenant_id, user_id)
        )
    """)
    op.execute("""
        CREATE INDEX idx_tenant_memberships_user_status
        ON tenant_memberships(user_id, status)
    """)
    op.execute("""
        CREATE INDEX idx_tenant_memberships_tenant_status
        ON tenant_memberships(tenant_id, status)
    """)
    op.execute("""
        CREATE INDEX idx_documents_tenant_created
        ON documents(tenant_id, created_at DESC, id DESC)
    """)

    op.execute("""
        ALTER TABLE documents
        ADD COLUMN storage_key TEXT,
        ADD COLUMN content_type TEXT,
        ADD COLUMN file_size_bytes BIGINT
            CHECK (file_size_bytes IS NULL OR file_size_bytes >= 0),
        ADD COLUMN uploaded_by UUID,
        ADD COLUMN error_message TEXT
    """)

    op.execute("""
        CREATE TABLE document_ingestion_jobs (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            document_id UUID NOT NULL,
            tenant_id UUID NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'processing', 'completed', 'failed')),
            attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
            available_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            locked_at TIMESTAMPTZ,
            lock_token UUID,
            last_error TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            CONSTRAINT uq_document_ingestion_jobs_document
                UNIQUE (document_id),
            CONSTRAINT fk_ingestion_jobs_document_tenant
                FOREIGN KEY (document_id, tenant_id)
                REFERENCES documents(id, tenant_id)
                ON DELETE CASCADE
        )
    """)
    op.execute("""
        CREATE INDEX idx_document_ingestion_jobs_pending
        ON document_ingestion_jobs(status, available_at, created_at)
    """)


def downgrade():
    op.execute("DROP TABLE IF EXISTS document_ingestion_jobs")
    op.execute("ALTER TABLE documents DROP COLUMN IF EXISTS error_message")
    op.execute("ALTER TABLE documents DROP COLUMN IF EXISTS uploaded_by")
    op.execute("ALTER TABLE documents DROP COLUMN IF EXISTS file_size_bytes")
    op.execute("ALTER TABLE documents DROP COLUMN IF EXISTS content_type")
    op.execute("ALTER TABLE documents DROP COLUMN IF EXISTS storage_key")
    op.execute("DROP TABLE IF EXISTS tenant_memberships")
    op.execute("DROP INDEX IF EXISTS idx_documents_tenant_created")
    op.execute("DROP TABLE IF EXISTS tenants")
