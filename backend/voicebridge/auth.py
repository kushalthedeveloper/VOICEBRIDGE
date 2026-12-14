from __future__ import annotations

import os
from functools import lru_cache
from typing import Any

import jwt

from voicebridge.models import Actor, Role


class OIDCAuthError(Exception):
    pass


@lru_cache(maxsize=8)
def _jwks_client(jwks_url: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(jwks_url, cache_jwk_set=True, lifespan=300)


def _decode_claims(token: str) -> dict[str, Any]:
    issuer = os.getenv("VOICEBRIDGE_OIDC_ISSUER", "").strip()
    audience = os.getenv("VOICEBRIDGE_OIDC_AUDIENCE", "").strip()
    jwks_url = os.getenv("VOICEBRIDGE_OIDC_JWKS_URL", "").strip()
    if not issuer or not audience or not jwks_url:
        raise OIDCAuthError("OIDC issuer, audience, and JWKS URL must be configured.")
    if not issuer.startswith("https://") or not jwks_url.startswith("https://"):
        raise OIDCAuthError("Production OIDC issuer and JWKS endpoints must use HTTPS.")

    try:
        signing_key = _jwks_client(jwks_url).get_signing_key_from_jwt(token)
        return jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256", "ES256"],
            audience=audience,
            issuer=issuer,
            options={"require": ["exp", "iat", "sub"]},
            leeway=30,
        )
    except Exception as exc:
        raise OIDCAuthError("Token validation failed.") from exc


def authenticate_oidc(token: str) -> Actor:
    if not token:
        raise OIDCAuthError("Bearer token is empty.")
    tenant_id = os.getenv("VOICEBRIDGE_TENANT_ID", "").strip()
    if not tenant_id:
        raise OIDCAuthError("VOICEBRIDGE_TENANT_ID must be configured.")

    claims = _decode_claims(token)
    subject = claims.get("sub")
    tenant_claim = os.getenv("VOICEBRIDGE_TENANT_CLAIM", "tenant_id")
    token_tenant = claims.get(tenant_claim)
    if not isinstance(subject, str) or not subject.strip():
        raise OIDCAuthError("Token subject is missing.")
    if not isinstance(token_tenant, str) or token_tenant != tenant_id:
        raise OIDCAuthError("Token tenant does not match this VOICEBRIDGE instance.")

    role_claim = os.getenv("VOICEBRIDGE_ROLE_CLAIM", "role")
    role_value = claims.get(role_claim)
    if isinstance(role_value, list):
        role_value = next(
            (value for value in ("admin", "principal", "teacher") if value in role_value),
            None,
        )
    try:
        role = Role(role_value)
    except (TypeError, ValueError) as exc:
        raise OIDCAuthError("Token does not contain an allowed VOICEBRIDGE role.") from exc

    return Actor(actor_id=subject, role=role, tenant_id=tenant_id)
