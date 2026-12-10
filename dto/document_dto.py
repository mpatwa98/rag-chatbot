from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from entity.document import DocumentStatus


class DocumentIngestionResponse(BaseModel):
    id: UUID
    status: DocumentStatus


class DocumentDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    filename: str
    source_type: str
    status: DocumentStatus
    content_type: str | None
    file_size_bytes: int | None
    error_message: str | None
    created_at: datetime
    updated_at: datetime
