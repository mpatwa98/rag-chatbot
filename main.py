import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

import asyncpg
from fastapi import APIRouter, Depends, FastAPI, Request

from config.config import get_settings
from config.dependencies import OpenRouterDep, S3ClientDep, SettingsDep
from dto.chat_request import ChatRequest

router = APIRouter()

EMBEDDING_MODEL = "nvidia/nemotron-3.5-embed-8b:free"
EMBEDDING_DIMENSIONS = 2000


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    # Create the connection pool on startup
    app.state.pool = await asyncpg.create_pool(
        dsn=settings.vector_database_url,
        min_size=5,  # Minimum connections kept open
        max_size=20,  # Maximum concurrent connections
    )
    try:
        yield {}
    finally:
        await app.state.pool.close()


app = FastAPI(title="RAG Chatbot", lifespan=lifespan)


async def get_db_connection(request: Request) -> AsyncIterator[asyncpg.Connection]:
    async with request.app.state.pool.acquire() as connection:
        yield connection


DatabaseConnectionDep = Annotated[asyncpg.Connection, Depends(get_db_connection)]


@app.get("/")
async def read_root():
    return {
        "Hello": "World from RAG Chatbot",
    }


@app.post("/chat")
async def chat(
    chat_req: ChatRequest,
    client: OpenRouterDep,
    settings: SettingsDep,
):
    response = client.responses.send(
        model=settings.text_generation_model,
        input=chat_req.user_query,
    )
    if response.status != "completed":
        message = (
            response.error.message
            if response.error
            else f"Response ended as {response.status}"
        )
        raise RuntimeError(message)

    text = "".join(
        part.text
        for item in response.output
        if item.type == "message"
        for part in item.content
        if part.type == "output_text"
    )
    if not text:
        # A completed response can still carry no text. Handle it instead of showing a blank.
        raise RuntimeError(f"Empty reply (response {response.id})")
    print(text)
    return {"message": text}


@app.post("/upload")
async def attach_file(s3_client: S3ClientDep):
    file_content = await asyncio.to_thread(Path("./public/paper.pdf").read_bytes)

    response = await asyncio.to_thread(
        s3_client.put_object,
        Bucket="rag_documents",
        Key="paper.pdf",
        Body=file_content,
        CacheControl="max-age=3600",
        ContentType="application/pdf",
    )

    return {"status": "completed", "data": response}


@app.post("/embedding")
async def create_embeddings(
    client: OpenRouterDep,
    conn: DatabaseConnectionDep,
):
    text = "The quick brown fox jumps over the lazy dog"
    res = client.embeddings.generate(
        input=text,
        model=EMBEDDING_MODEL,
        dimensions=EMBEDDING_DIMENSIONS,
        encoding_format="float",
    )
    if isinstance(res, str):
        raise TypeError(f"Expected an embedding response, received: {res}")
    if not res.data:
        raise RuntimeError("The embedding service returned no embeddings")

    embedding = res.data[0].embedding
    if isinstance(embedding, str):
        raise TypeError("Expected the embedding service to return float values")
    if len(embedding) != EMBEDDING_DIMENSIONS:
        raise RuntimeError(
            f"Expected a {EMBEDDING_DIMENSIONS}-dimension embedding, "
            f"received {len(embedding)} dimensions"
        )

    embedding_literal = f"[{','.join(map(str, embedding))}]"
    row_id = await conn.fetchval(
        """
        INSERT INTO embeddings (content, embedding)
        VALUES ($1, $2::vector)
        RETURNING id
        """,
        text,
        embedding_literal,
    )
    return {"status": "ok", "id": row_id, "dimensions": len(embedding)}


# Example Route
@app.get("/users")
async def read_users(conn: DatabaseConnectionDep):
    rows = await conn.fetch("SELECT id, name FROM users;")
    return [dict(row) for row in rows]
