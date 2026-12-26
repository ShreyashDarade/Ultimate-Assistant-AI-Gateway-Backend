"""Mounts every feature's routes under /api/v1."""

from fastapi import APIRouter

from app.features.admin.admin_routes import router as admin_router
from app.features.api_keys.api_key_routes import router as api_keys_router
from app.features.audio.audio_routes import router as audio_router
from app.features.audit.audit_log_routes import router as audit_log_router
from app.features.auth.auth_routes import router as auth_router
from app.features.chat.chat_routes import router as chat_router
from app.features.chat.chat_routes import websocket_router as chat_websocket_router
from app.features.conversations.conversation_routes import router as conversations_router
from app.features.conversions.conversion_routes import router as conversions_router
from app.features.embeddings.embedding_routes import router as embeddings_router
from app.features.files.file_routes import router as files_router
from app.features.gateway_keys.gateway_key_routes import router as gateway_keys_router
from app.features.images.image_routes import router as images_router
from app.features.model_catalog.model_catalog_routes import router as model_catalog_router
from app.features.teams.team_routes import router as teams_router
from app.features.usage.usage_routes import router as usage_router
from app.features.video.video_routes import router as video_router

api_router = APIRouter(prefix="/api/v1")

for feature_router in (
    auth_router,
    api_keys_router,
    gateway_keys_router,
    teams_router,
    model_catalog_router,
    chat_router,
    chat_websocket_router,
    conversions_router,
    images_router,
    audio_router,
    video_router,
    embeddings_router,
    files_router,
    conversations_router,
    usage_router,
    admin_router,
    audit_log_router,
):
    api_router.include_router(feature_router)
 