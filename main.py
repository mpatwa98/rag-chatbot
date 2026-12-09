import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

import asyncpg
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from langchain_docling.loader import DoclingLoader
from langchain_text_splitters import RecursiveCharacterTextSplitter

from config.config import get_settings
from config.dependencies import OpenRouterDep, S3ClientDep, SettingsDep
from dto.chat_request import ChatRequest

router = APIRouter()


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


@app.post("/parse")
async def parse_documents(file_path: str):
    source_scheme = urlsplit(file_path).scheme.lower()
    if not source_scheme and not Path(file_path).is_file():
        raise HTTPException(status_code=404, detail=f"File not found: {file_path}")

    loader = DoclingLoader(file_path=file_path)
    text_splitter = RecursiveCharacterTextSplitter(chunk_size=100, chunk_overlap=0)

    texts: list[str] = []
    for document in loader.lazy_load():
        chunks = text_splitter.split_documents([document])
        texts.extend(chunk.page_content for chunk in chunks)

    return {"text": texts}


@app.post("/embedding")
async def create_embeddings(
    client: OpenRouterDep, conn: DatabaseConnectionDep, settings=Depends(get_settings)
):
    text = "The quick brown fox jumps over the lazy dog"
    res = client.embeddings.generate(
        input=text,
        model=settings.embedding_model,
        dimensions=settings.embedding_dimensions,
        encoding_format="float",
    )
    if isinstance(res, str):
        raise TypeError(f"Expected an embedding response, received: {res}")
    if not res.data:
        raise RuntimeError("The embedding service returned no embeddings")

    embedding = res.data[0].embedding
    if isinstance(embedding, str):
        raise TypeError("Expected the embedding service to return float values")
    if len(embedding) != settings.embedding_dimensions:
        raise RuntimeError(
            f"Expected a {settings.embedding_dimensions}-dimension embedding, "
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
