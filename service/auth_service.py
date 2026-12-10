import asyncio
from functools import lru_cache
from typing import Annotated
from urllib.parse import urlsplit
from uuid import UUID

import jwt
from fastapi import Depends, Header, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import PyJWKClient, PyJWKClientConnectionError, PyJWKClientError

from config.dependencies import DatabaseConnectionDep, SettingsDep
from entity.document import TenantContext

bearer_scheme = HTTPBearer(auto_error=False)


def derive_supabase_url(blob_storage_bucket_url: str) -> str:
    """Derive the Supabase project URL from BLOB_STORAGE_BUCKET_URL."""
    parsed = urlsplit(blob_storage_bucket_url.strip())
    if not parsed.scheme or not parsed.netloc:
        return ""
    host = parsed.netloc
    if ".storage.supabase.co" in host:
        host = host.replace(".storage.supabase.co", ".supabase.co", 1)
    return f"{parsed.scheme}://{host}"


@lru_cache(maxsize=4)
def _jwks_client(supabase_url: str) -> PyJWKClient:
    return PyJWKClient(
        f"{supabase_url}/auth/v1/.well-known/jwks.json",
        cache_jwk_set=True,
        lifespan=300,
        timeout=5,
    )


def _verify_supabase_token(token: str, supabase_url: str) -> UUID:
    issuer = f"{supabase_url}/auth/v1"
    signing_key = _jwks_client(supabase_url).get_signing_key_from_jwt(token)
    claims = jwt.decode(
        token,
        signing_key.key,
        algorithms=["ES256", "RS256"],
        audience="authenticated",
        issuer=issuer,
        options={"require": ["exp", "sub"]},
    )
    return UUID(claims["sub"])


async def get_tenant_context(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    tenant_id: Annotated[UUID, Header(alias="X-Tenant-ID")],
    conn: DatabaseConnectionDep,
    settings: SettingsDep,
) -> TenantContext:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=401,
            detail="Bearer token required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    supabase_url = derive_supabase_url(settings.blob_storage_bucket_url)
    if not supabase_url:
        raise HTTPException(
            status_code=503,
            detail="Supabase Auth is not configured",
        )

    try:
        user_id = await asyncio.to_thread(
            _verify_supabase_token, credentials.credentials, supabase_url
        )
    except PyJWKClientConnectionError as exc:
        raise HTTPException(
            status_code=503,
            detail="Supabase Auth signing keys are unavailable",
        ) from exc
    except (jwt.PyJWTError, PyJWKClientError, ValueError, TypeError, KeyError) as exc:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    role = await conn.fetchval(
        """
        SELECT membership.role
        FROM tenant_memberships AS membership
        JOIN tenants ON tenants.id = membership.tenant_id
        WHERE membership.user_id = $1
          AND membership.tenant_id = $2
          AND membership.status = 'active'
          AND tenants.status = 'active'
        """,
        user_id,
        tenant_id,
    )
    if role is None:
        raise HTTPException(status_code=403, detail="No active membership in tenant")

    return TenantContext(user_id=user_id, tenant_id=tenant_id, role=role)


TenantContextDep = Annotated[TenantContext, Depends(get_tenant_context)]
