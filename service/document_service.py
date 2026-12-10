import json
from uuid import UUID

import asyncpg

from entity.document import DocumentEntity, DocumentStatus
from service.storage_service import STORAGE_BUCKET


def _row_to_document(row: asyncpg.Record) -> DocumentEntity:
    return DocumentEntity(
        id=row["id"],
        tenant_id=row["tenant_id"],
        filename=row["filename"],
        source_type=row["source_type"],
        status=DocumentStatus(row["status"]),
        storage_key=row["storage_key"],
        content_type=row["content_type"],
        file_size_bytes=row["file_size_bytes"],
        error_message=row["error_message"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


async def create_document_and_job(
    conn: asyncpg.Connection,
    *,
    document_id: UUID,
    tenant_id: UUID,
    uploaded_by: UUID,
    filename: str,
    storage_key: str,
    content_hash: str,
    content_type: str,
    file_size_bytes: int,
) -> None:
    async with conn.transaction():
        await conn.execute(
            """
            INSERT INTO documents (
                id, tenant_id, filename, source_type, source_uri,
                content_hash, status, metadata, storage_key, content_type,
                file_size_bytes, uploaded_by
            )
            VALUES (
                $1, $2, $3, 'upload', $4, $5, 'pending', $6::jsonb,
                $7, $8, $9, $10
            )
            """,
            document_id,
            tenant_id,
            filename,
            f"s3://{STORAGE_BUCKET}/{storage_key}",
            content_hash,
            json.dumps({"original_filename": filename}),
            storage_key,
            content_type,
            file_size_bytes,
            uploaded_by,
        )
        await conn.execute(
            """
            INSERT INTO document_ingestion_jobs (document_id, tenant_id)
            VALUES ($1, $2)
            """,
            document_id,
            tenant_id,
        )


async def list_documents(
    conn: asyncpg.Connection,
    *,
    tenant_id: UUID,
    limit: int,
    offset: int,
) -> list[DocumentEntity]:
    rows = await conn.fetch(
        """
        SELECT id, tenant_id, filename, source_type, status, storage_key,
               content_type, file_size_bytes, error_message, created_at, updated_at
        FROM documents
        WHERE tenant_id = $1
        ORDER BY created_at DESC, id DESC
        LIMIT $2 OFFSET $3
        """,
        tenant_id,
        limit,
        offset,
    )
    return [_row_to_document(row) for row in rows]


async def get_document(
    conn: asyncpg.Connection,
    *,
    document_id: UUID,
    tenant_id: UUID,
) -> DocumentEntity | None:
    row = await conn.fetchrow(
        """
        SELECT id, tenant_id, filename, source_type, status, storage_key,
               content_type, file_size_bytes, error_message, created_at, updated_at
        FROM documents
        WHERE id = $1 AND tenant_id = $2
        """,
        document_id,
        tenant_id,
    )
    return _row_to_document(row) if row is not None else None


async def delete_document_record(
    conn: asyncpg.Connection,
    *,
    document_id: UUID,
    tenant_id: UUID,
) -> bool:
    async with conn.transaction():
        deleted_id = await conn.fetchval(
            """
            DELETE FROM documents
            WHERE id = $1 AND tenant_id = $2
            RETURNING id
            """,
            document_id,
            tenant_id,
        )
    return deleted_id is not None
