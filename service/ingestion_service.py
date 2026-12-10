import asyncio
import hashlib
import json
import logging
import math
import tempfile
from pathlib import Path
from typing import Any
from uuid import uuid4

import asyncpg
from botocore.client import BaseClient
from langchain_docling.loader import DoclingLoader
from langchain_text_splitters import RecursiveCharacterTextSplitter
from openrouter import OpenRouter

from config.config import Settings, get_settings
from config.dependencies import get_s3_client
from entity.document import DocumentChunkEntity, DocumentStatus, IngestionJobEntity
from service.storage_service import download_object_to_path

logger = logging.getLogger(__name__)

VECTOR_DIMENSIONS = 1536
MAX_UPLOAD_SIZE_BYTES = 25 * 1024 * 1024
EMBEDDING_BATCH_SIZE = 64
MAX_INGESTION_ATTEMPTS = 3
JOB_LEASE_MINUTES = 30
WORKER_POLL_SECONDS = 2
ALLOWED_EXTENSIONS = {".pdf", ".docx", ".pptx", ".xlsx", ".html", ".htm", ".txt", ".md"}
PLAIN_TEXT_EXTENSIONS = {".txt", ".md"}


async def run_document_worker(app: Any) -> None:
    settings: Settings = get_settings()
    pool: asyncpg.Pool = app.state.pool

    while True:
        try:
            async with pool.acquire() as conn:
                job = await _claim_job(conn)
            if job is None:
                await asyncio.sleep(WORKER_POLL_SECONDS)
                continue

            if job.attempts > MAX_INGESTION_ATTEMPTS:
                await _fail_job(pool, job, "Ingestion retry limit exceeded")
                continue

            try:
                s3_client = get_s3_client(settings)
                chunks = await asyncio.to_thread(
                    _download_and_embed, s3_client, settings, job
                )
                await _save_chunks(pool, job, chunks)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Document ingestion failed for %s", job.document_id)
                await _fail_job(pool, job, f"{type(exc).__name__}: {exc}"[:1000])
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Document ingestion worker iteration failed")
            await asyncio.sleep(WORKER_POLL_SECONDS)


async def _claim_job(
    conn: asyncpg.Connection | asyncpg.pool.PoolConnectionProxy,
) -> IngestionJobEntity | None:
    async with conn.transaction():
        row = await conn.fetchrow(
            """
            WITH candidate AS (
                SELECT id
                FROM document_ingestion_jobs
                WHERE (
                    status = 'pending'
                    AND available_at <= NOW()
                ) OR (
                    status = 'processing'
                    AND locked_at < NOW() - ($2 * INTERVAL '1 minute')
                )
                ORDER BY available_at, created_at
                FOR UPDATE SKIP LOCKED
                LIMIT 1
            )
            UPDATE document_ingestion_jobs AS jobs
            SET status = 'processing',
                attempts = jobs.attempts + 1,
                locked_at = NOW(),
                lock_token = $1,
                updated_at = NOW()
            FROM candidate, documents
            WHERE jobs.id = candidate.id
              AND documents.id = jobs.document_id
              AND documents.tenant_id = jobs.tenant_id
            RETURNING jobs.id, jobs.document_id, jobs.tenant_id,
                      jobs.attempts, jobs.lock_token,
                      documents.filename, documents.storage_key,
                      documents.content_type
            """,
            uuid4(),
            JOB_LEASE_MINUTES,
        )
        if row is None:
            return None

        await conn.execute(
            """
            UPDATE documents
            SET status = $3, error_message = NULL, updated_at = NOW()
            WHERE id = $1 AND tenant_id = $2
            """,
            row["document_id"],
            row["tenant_id"],
            DocumentStatus.PROCESSING.value,
        )
        return IngestionJobEntity(
            id=row["id"],
            document_id=row["document_id"],
            tenant_id=row["tenant_id"],
            attempts=row["attempts"],
            lock_token=row["lock_token"],
            filename=row["filename"],
            storage_key=row["storage_key"],
            content_type=row["content_type"],
        )


def _extract_chunks(document_path: Path, suffix: str) -> list[str]:
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=1000,
        chunk_overlap=150,
    )
    if suffix in PLAIN_TEXT_EXTENSIONS:
        text = document_path.read_text(encoding="utf-8", errors="replace").strip()
        return [chunk.strip() for chunk in splitter.split_text(text) if chunk.strip()]

    loader = DoclingLoader(file_path=str(document_path))
    return [
        chunk.page_content.strip()
        for document in loader.lazy_load()
        for chunk in splitter.split_documents([document])
        if chunk.page_content.strip()
    ]


def _embed_chunks(settings: Settings, chunks: list[str]) -> list[DocumentChunkEntity]:
    embedded_chunks: list[DocumentChunkEntity] = []
    with OpenRouter(api_key=settings.openrouter_api_key) as client:
        for batch_start in range(0, len(chunks), EMBEDDING_BATCH_SIZE):
            batch = chunks[batch_start : batch_start + EMBEDDING_BATCH_SIZE]
            response = client.embeddings.generate(
                input=batch,
                model=settings.embedding_model,
                dimensions=VECTOR_DIMENSIONS,
                encoding_format="float",
                input_type="document",
            )
            if isinstance(response, str) or not response.data:
                raise RuntimeError("Embedding service returned no embeddings")
            if len(response.data) != len(batch):
                raise RuntimeError(
                    "Embedding service returned a different number of vectors "
                    "than input chunks"
                )

            indexes = [item.index for item in response.data]
            if any(index is None for index in indexes) or set(indexes) != set(
                range(len(batch))
            ):
                raise RuntimeError("Embedding response has invalid vector indexes")

            ordered_vectors = sorted(
                response.data,
                key=lambda item: item.index if item.index is not None else -1,
            )
            for chunk_index, (content, item) in enumerate(
                zip(batch, ordered_vectors, strict=True),
                start=batch_start,
            ):
                vector = item.embedding
                if isinstance(vector, str) or len(vector) != VECTOR_DIMENSIONS:
                    raise RuntimeError(
                        f"Expected a {VECTOR_DIMENSIONS}-dimension embedding"
                    )
                values = [float(value) for value in vector]
                if not all(math.isfinite(value) for value in values):
                    raise RuntimeError("Embedding contains a non-finite value")
                embedded_chunks.append(
                    DocumentChunkEntity(
                        chunk_index=chunk_index,
                        content=content,
                        embedding=f"[{','.join(map(str, values))}]",
                        content_hash=hashlib.sha256(
                            content.encode("utf-8")
                        ).hexdigest(),
                    )
                )
    return embedded_chunks


def _download_and_embed(
    s3_client: BaseClient, settings: Settings, job: IngestionJobEntity
) -> list[DocumentChunkEntity]:
    if not job.storage_key:
        raise ValueError("Document has no storage object key")

    suffix = Path(job.filename).suffix.lower()
    with tempfile.TemporaryDirectory() as temporary_directory:
        document_path = Path(temporary_directory) / f"source{suffix}"
        download_object_to_path(s3_client, job.storage_key, document_path)
        chunks = _extract_chunks(document_path, suffix)
        if not chunks:
            raise ValueError("No text could be extracted from the document")
        return _embed_chunks(settings, chunks)


async def _save_chunks(
    pool: asyncpg.Pool,
    job: IngestionJobEntity,
    chunks: list[DocumentChunkEntity],
) -> None:
    async with pool.acquire() as conn, conn.transaction():
        current_token = await conn.fetchval(
            """
            SELECT lock_token
            FROM document_ingestion_jobs
            WHERE id = $1 AND status = 'processing'
            FOR UPDATE
            """,
            job.id,
        )
        if current_token != job.lock_token:
            return

        await conn.execute(
            """
            DELETE FROM document_chunks
            WHERE document_id = $1 AND tenant_id = $2
            """,
            job.document_id,
            job.tenant_id,
        )
        await conn.executemany(
            """
            INSERT INTO document_chunks (
                document_id, tenant_id, chunk_index, content,
                embedding, content_hash, metadata
            )
            VALUES ($1, $2, $3, $4, $5::vector, $6, $7::jsonb)
            """,
            [
                (
                    job.document_id,
                    job.tenant_id,
                    chunk.chunk_index,
                    chunk.content,
                    chunk.embedding,
                    chunk.content_hash,
                    json.dumps({"filename": job.filename}),
                )
                for chunk in chunks
            ],
        )
        await conn.execute(
            """
            UPDATE documents
            SET status = $3, error_message = NULL, updated_at = NOW()
            WHERE id = $1 AND tenant_id = $2
            """,
            job.document_id,
            job.tenant_id,
            DocumentStatus.COMPLETED.value,
        )
        await conn.execute(
            """
            UPDATE document_ingestion_jobs
            SET status = 'completed', locked_at = NULL, lock_token = NULL,
                last_error = NULL, updated_at = NOW()
            WHERE id = $1 AND lock_token = $2
            """,
            job.id,
            job.lock_token,
        )


async def _fail_job(
    pool: asyncpg.Pool, job: IngestionJobEntity, message: str
) -> None:
    async with pool.acquire() as conn, conn.transaction():
        status = await conn.fetchval(
            """
            UPDATE document_ingestion_jobs
            SET status = CASE
                    WHEN attempts >= $2 THEN 'failed'
                    ELSE 'pending'
                END,
                available_at = NOW() + ($3 * INTERVAL '1 second'),
                locked_at = NULL,
                lock_token = NULL,
                last_error = $4,
                updated_at = NOW()
            WHERE id = $1 AND lock_token = $5
            RETURNING status
            """,
            job.id,
            MAX_INGESTION_ATTEMPTS,
            min(30, 2 ** job.attempts),
            message,
            job.lock_token,
        )
        if status is not None:
            doc_status = (
                DocumentStatus.FAILED.value
                if status == "failed"
                else DocumentStatus.PENDING.value
            )
            await conn.execute(
                """
                UPDATE documents
                SET status = $3, error_message = $4, updated_at = NOW()
                WHERE id = $1 AND tenant_id = $2
                """,
                job.document_id,
                job.tenant_id,
                doc_status,
                message,
            )
