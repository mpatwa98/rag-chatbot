import asyncio
from contextlib import asynccontextmanager, suppress

import asyncpg
from fastapi import FastAPI

from config.config import get_settings
from config.dependencies import (
    DatabaseConnectionDep,
    OpenRouterDep,
    SettingsDep,
)
from dto.chat_request import ChatRequest
from router.document_router import router as document_router
from service.ingestion_service import run_document_worker


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    # Create the connection pool on startup
    app.state.pool = await asyncpg.create_pool(
        dsn=settings.database_url,
        min_size=5,  # Minimum connections kept open
        max_size=20,  # Maximum concurrent connections
    )
    worker = asyncio.create_task(run_document_worker(app))
    try:
        yield {}
    finally:
        worker.cancel()
        with suppress(asyncio.CancelledError):
            await worker
        await app.state.pool.close()


app = FastAPI(title="RAG Chatbot", lifespan=lifespan)
app.include_router(document_router)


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


# Example Route
@app.get("/users")
async def read_users(conn: DatabaseConnectionDep):
    rows = await conn.fetch("SELECT id, name FROM users;")
    return [dict(row) for row in rows]
