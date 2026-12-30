"""OpenAI request bodies for images, speech, transcription and embeddings."""

from app.providers.contracts.provider_schemas import UnifiedRequest

SPEECH_MIME_TYPES = {
    "mp3": "audio/mpeg", "opus": "audio/ogg", "aac": "audio/aac",
    "flac": "audio/flac", "wav": "audio/wav", "pcm": "audio/pcm",
}


def to_image_request(req: UnifiedRequest, model: str | None = None) -> dict:
    return {
        "model": model or req.model or "gpt-image-1",
        "prompt": req.prompt,
        "n": 1,
        "size": req.options.get("size", "1024x1024") if req.options else "1024x1024",
    }


def to_tts_request(req: UnifiedRequest, model: str | None = None) -> dict:
    return {
        "model": model or req.model or "tts-1",
        "input": req.prompt,
        "voice": req.options.get("voice", "alloy") if req.options else "alloy",
        "response_format": req.options.get("format", "mp3") if req.options else "mp3",
        "speed": req.options.get("speed", 1.0) if req.options else 1.0,
    }


def to_stt_request(req: UnifiedRequest, model: str | None = None) -> dict:
    return {
        "model": model or req.model or "whisper-1",
    }
 