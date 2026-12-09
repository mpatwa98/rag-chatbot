from alembic import op

revision = "001_create_document_tables"
down_revision = "23deedba5391"
branch_labels = None
depends_on = None


def upgrade():
    # One-time default tenant for the existing data.
    # Replace with your actual tenant ID if you already have one.
    tenant_id = "00000000-0000-0000-0000-000000000001"

    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    # Normalize embeddings created by the previous migration before copying
    # them into the fixed 1536-dimensional document chunk table.
    op.execute("""
        ALTER TABLE embeddings
        ALTER COLUMN embedding TYPE vector(1536)
        USING subvector(embedding, 1, 1536)
    """)

    op.execute("""
        CREATE TABLE documents (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

            tenant_id UUID NOT NULL,

            filename TEXT NOT NULL,
            source_type TEXT NOT NULL,
            source_uri TEXT,

            content_hash TEXT,

            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (
                    status IN (
                        'pending',
                        'processing',
                        'completed',
                        'failed'
                    )
                ),

            metadata JSONB NOT NULL DEFAULT '{}'::jsonb,

            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

            CONSTRAINT uq_documents_id_tenant
                UNIQUE (id, tenant_id)
        )
    """)

    op.execute("""
        CREATE TABLE document_chunks (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

            document_id UUID NOT NULL,
            tenant_id UUID NOT NULL,

            chunk_index INTEGER NOT NULL
                CHECK (chunk_index >= 0),

            content TEXT NOT NULL,

            embedding vector(1536) NOT NULL,

            content_hash TEXT NOT NULL,

            metadata JSONB NOT NULL DEFAULT '{}'::jsonb,

            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

            legacy_embedding_id BIGINT UNIQUE,

            CONSTRAINT fk_chunks_document_tenant
                FOREIGN KEY (document_id, tenant_id)
                REFERENCES documents(id, tenant_id)
                ON DELETE CASCADE,

            CONSTRAINT uq_document_chunk
                UNIQUE (document_id, chunk_index)
        )
    """)

    # Indexes
    op.execute("""
        CREATE INDEX idx_documents_tenant
        ON documents(tenant_id)
    """)

    op.execute("""
        CREATE INDEX idx_chunks_document
        ON document_chunks(document_id)
    """)

    op.execute("""
        CREATE INDEX idx_chunks_tenant
        ON document_chunks(tenant_id)
    """)

    op.execute("""
        CREATE INDEX idx_chunks_embedding
        ON document_chunks
        USING hnsw (embedding vector_cosine_ops)
    """)

    op.execute("""
        CREATE INDEX idx_chunks_metadata
        ON document_chunks
        USING gin (metadata)
    """)

    # Migrate existing embeddings.
    # All old rows are grouped under one synthetic document.

    op.execute(f"""
        WITH legacy_document AS (
            INSERT INTO documents (
                tenant_id,
                filename,
                source_type,
                status,
                metadata
            )
            VALUES (
                '{tenant_id}'::uuid,
                'legacy-import',
                'legacy',
                'completed',
                '{{"migration_source": "embeddings"}}'::jsonb
            )
            RETURNING id, tenant_id
        ),

        legacy_rows AS (
            SELECT
                id,
                content,
                embedding,
                created_at,
                ROW_NUMBER() OVER (ORDER BY id) - 1 AS chunk_index
            FROM embeddings
        )

        INSERT INTO document_chunks (
            document_id,
            tenant_id,
            chunk_index,
            content,
            embedding,
            content_hash,
            metadata,
            created_at,
            legacy_embedding_id
        )

        SELECT
            d.id,
            d.tenant_id,
            l.chunk_index::INTEGER,
            l.content,
            l.embedding,
            md5(l.content),
            jsonb_build_object(
                'migration_source', 'embeddings'
            ),
            l.created_at,
            l.id

        FROM legacy_rows l
        CROSS JOIN legacy_document d
    """)


def downgrade():
    # Original embeddings table is deliberately untouched.
    op.execute("DROP TABLE IF EXISTS document_chunks")
    op.execute("DROP TABLE IF EXISTS documents")
