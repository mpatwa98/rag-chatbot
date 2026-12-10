from collections.abc import AsyncIterator, Iterator
from functools import cache
from typing import Annotated

import asyncpg
import boto3
from botocore.client import BaseClient
from fastapi import Depends, HTTPException, Request
from openrouter import OpenRouter

from config.config import Settings, get_settings

SettingsDep = Annotated[Settings, Depends(get_settings)]


async def get_db_connection(request: Request) -> AsyncIterator[asyncpg.Connection]:
    async with request.app.state.pool.acquire() as connection:
        yield connection


DatabaseConnectionDep = Annotated[asyncpg.Connection, Depends(get_db_connection)]


@cache
def _create_s3_client(
    endpoint_url: str, access_key_id: str, secret_access_key: str, region_name: str
) -> BaseClient:
    return boto3.client(
        "s3",
        endpoint_url=endpoint_url,
        region_name=region_name,
        aws_access_key_id=access_key_id,
        aws_secret_access_key=secret_access_key,
    )


def get_s3_client(settings: SettingsDep) -> BaseClient:
    """Provide a cached S3 client configured from application settings."""
    if not all(
        (
            settings.blob_storage_bucket_url,
            settings.supabase_access_key_id,
            settings.supabase_secret_access_key,
            settings.supabase_storage_region,
        )
    ):
        raise HTTPException(
            status_code=503,
            detail="Supabase Storage is not configured",
        )
    return _create_s3_client(
        settings.blob_storage_bucket_url,
        settings.supabase_access_key_id,
        settings.supabase_secret_access_key,
        settings.supabase_storage_region,
    )


def get_openrouter_client(settings: SettingsDep) -> Iterator[OpenRouter]:
    """Provide a request-scoped OpenRouter client with automatic cleanup."""
    with OpenRouter(api_key=settings.openrouter_api_key) as client:
        yield client


S3ClientDep = Annotated[BaseClient, Depends(get_s3_client)]
OpenRouterDep = Annotated[OpenRouter, Depends(get_openrouter_client)]
