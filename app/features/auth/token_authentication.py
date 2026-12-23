"""Works out who is calling, from a login token or a gateway key."""

import uuid

from redis.asyncio import Redis

from app.core.security.access_tokens import decode_token, is_token_revoked
from app.features.gateway_keys.gateway_key_service import (
    KEY_PREFIX,
    GatewayKeyContext,
    authenticate_gateway_key,
)


async def authenticate(credential: str, redis: Redis) -> tuple[uuid.UUID, GatewayKeyContext | None]:
    """The caller, and the gateway key if one was used. Raises ValueError if it is not valid."""
    if credential.startswith(KEY_PREFIX):
        key = await authenticate_gateway_key(credential, redis)
        if not key:
            raise ValueError("Unknown, expired or revoked gateway key")
        return key.user_id, key

    payload = decode_token(credential)
    try:
        if payload["type"] != "access":
            raise ValueError("Not an access token")
        if await is_token_revoked(payload["jti"], redis):
            raise ValueError("Token has been revoked")
        return uuid.UUID(payload["sub"]), None
    except KeyError as e:
        raise ValueError("Malformed token") from e
