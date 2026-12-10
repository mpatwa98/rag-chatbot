from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID


class DocumentStatus(StrEnum):
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


@dataclass(frozen=True)
class TenantContext:
    user_id: UUID
    tenant_id: UUID
    role: str


@dataclass(frozen=True)
class DocumentEntity:
    id: UUID
    tenant_id: UUID
    filename: str
    source_type: str
    status: DocumentStatus
    storage_key: str | None
    content_type: str | None
    file_size_bytes: int | None
    error_message: str | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class DocumentChunkEntity:
    chunk_index: int
    content: str
    embedding: str
    content_hash: str


@dataclass(frozen=True)
class IngestionJobEntity:
    id: UUID
    document_id: UUID
    tenant_id: UUID
    attempts: int
    lock_token: UUID
    filename: str
    storage_key: str | None
    content_type: str | None
