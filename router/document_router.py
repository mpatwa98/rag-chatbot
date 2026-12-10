from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, File, Query, Response, UploadFile

from config.dependencies import DatabaseConnectionDep, S3ClientDep, SettingsDep
from controller import document_controller
from dto.document_dto import DocumentDetailResponse, DocumentIngestionResponse
from service.auth_service import TenantContextDep

router = APIRouter(prefix="/documents", tags=["Documents"])


@router.post(
    "",
    status_code=202,
    response_model=DocumentIngestionResponse,
    summary="Upload a document and queue ingestion",
)
async def upload_document(
    upload: Annotated[UploadFile, File()],
    tenant: TenantContextDep,
    conn: DatabaseConnectionDep,
    s3_client: S3ClientDep,
    settings: SettingsDep,
) -> DocumentIngestionResponse:
    return await document_controller.upload_document(
        upload=upload,
        tenant=tenant,
        conn=conn,
        s3_client=s3_client,
        settings=settings,
    )


@router.get(
    "",
    response_model=list[DocumentDetailResponse],
    summary="List documents for the authenticated tenant",
)
async def list_documents(
    tenant: TenantContextDep,
    conn: DatabaseConnectionDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[DocumentDetailResponse]:
    return await document_controller.list_documents(
        tenant=tenant,
        conn=conn,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{document_id}",
    response_model=DocumentDetailResponse,
    summary="Get document status and failure reason",
)
async def get_document(
    document_id: UUID,
    tenant: TenantContextDep,
    conn: DatabaseConnectionDep,
) -> DocumentDetailResponse:
    return await document_controller.get_document(
        document_id=document_id,
        tenant=tenant,
        conn=conn,
    )


@router.delete(
    "/{document_id}",
    status_code=204,
    summary="Delete a document, its chunks, and its stored object",
)
async def delete_document(
    document_id: UUID,
    tenant: TenantContextDep,
    conn: DatabaseConnectionDep,
    s3_client: S3ClientDep,
) -> Response:
    return await document_controller.delete_document(
        document_id=document_id,
        tenant=tenant,
        conn=conn,
        s3_client=s3_client,
    )
