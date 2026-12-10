import asyncio
import hashlib
import logging
from pathlib import Path
from uuid import UUID, uuid4

import asyncpg
from botocore.client import BaseClient
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import HTTPException, Response, UploadFile

from config.config import Settings
from dto.document_dto import DocumentDetailResponse, DocumentIngestionResponse
from entity.document import DocumentStatus, TenantContext
from service import document_service, storage_service
from service.ingestion_service import (
    ALLOWED_EXTENSIONS,
    MAX_UPLOAD_SIZE_BYTES,
    VECTOR_DIMENSIONS,
)

logger = logging.getLogger(__name__)


async def upload_document(
    *,
    upload: UploadFile,
    tenant: TenantContext,
    conn: asyncpg.Connection,
    s3_client: BaseClient,
    settings: Settings,
) -> DocumentIngestionResponse:
    if tenant.role == "viewer":
        raise HTTPException(status_code=403, detail="Viewer membership is read-only")
    if (
        not settings.openrouter_api_key
        or not settings.embedding_model
        or settings.embedding_dimensions != VECTOR_DIMENSIONS
    ):
        raise HTTPException(
            status_code=503,
            detail="Embedding configuration must include a model, API key, and 1536 dimensions",
        )

    original_name = (upload.filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    extension = Path(original_name).suffix.lower()
    if not original_name or extension not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=415,
            detail=(
                "Unsupported document type. Allowed extensions: "
                f"{', '.join(sorted(ALLOWED_EXTENSIONS))}"
            ),
        )

    contents = await upload.read(MAX_UPLOAD_SIZE_BYTES + 1)
    if len(contents) > MAX_UPLOAD_SIZE_BYTES:
        raise HTTPException(status_code=413, detail="Document exceeds the upload limit")
    if not contents:
        raise HTTPException(status_code=400, detail="Uploaded document is empty")

    document_id = uuid4()
    storage_key = f"{tenant.tenant_id}/{document_id}{extension}"
    content_hash = hashlib.sha256(contents).hexdigest()
    content_type = upload.content_type or "application/octet-stream"

    try:
        await asyncio.to_thread(
            storage_service.upload_object,
            s3_client,
            storage_key,
            contents,
            content_type,
        )
    except (BotoCoreError, ClientError) as exc:
        logger.exception("Supabase Storage upload failed for document %s", document_id)
        raise HTTPException(
            status_code=502, detail="Document could not be stored"
        ) from exc

    try:
        await document_service.create_document_and_job(
            conn,
            document_id=document_id,
            tenant_id=tenant.tenant_id,
            uploaded_by=tenant.user_id,
            filename=original_name[:255],
            storage_key=storage_key,
            content_hash=content_hash,
            content_type=content_type,
            file_size_bytes=len(contents),
        )
    except Exception:
        try:
            await asyncio.to_thread(
                storage_service.delete_object, s3_client, storage_key
            )
        except (BotoCoreError, ClientError):
            logger.exception(
                "Could not remove orphaned Supabase object for document %s",
                document_id,
            )
        raise

    return DocumentIngestionResponse(id=document_id, status=DocumentStatus.PENDING)


async def list_documents(
    *,
    tenant: TenantContext,
    conn: asyncpg.Connection,
    limit: int,
    offset: int,
) -> list[DocumentDetailResponse]:
    entities = await document_service.list_documents(
        conn, tenant_id=tenant.tenant_id, limit=limit, offset=offset
    )
    return [DocumentDetailResponse.model_validate(entity) for entity in entities]


async def get_document(
    *,
    document_id: UUID,
    tenant: TenantContext,
    conn: asyncpg.Connection,
) -> DocumentDetailResponse:
    entity = await document_service.get_document(
        conn, document_id=document_id, tenant_id=tenant.tenant_id
    )
    if entity is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return DocumentDetailResponse.model_validate(entity)


async def delete_document(
    *,
    document_id: UUID,
    tenant: TenantContext,
    conn: asyncpg.Connection,
    s3_client: BaseClient,
) -> Response:
    if tenant.role == "viewer":
        raise HTTPException(status_code=403, detail="Viewer membership is read-only")

    entity = await document_service.get_document(
        conn, document_id=document_id, tenant_id=tenant.tenant_id
    )
    if entity is None:
        raise HTTPException(status_code=404, detail="Document not found")

    if entity.storage_key:
        try:
            await asyncio.to_thread(
                storage_service.delete_object, s3_client, entity.storage_key
            )
        except (BotoCoreError, ClientError) as exc:
            logger.exception(
                "Supabase Storage deletion failed for document %s", document_id
            )
            raise HTTPException(
                status_code=502, detail="Document file could not be deleted"
            ) from exc

    deleted = await document_service.delete_document_record(
        conn, document_id=document_id, tenant_id=tenant.tenant_id
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="Document not found")
    return Response(status_code=204)
