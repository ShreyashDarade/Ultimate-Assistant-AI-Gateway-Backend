"""Audio request and response schemas."""


from pydantic import BaseModel, Field

SUPPORTED_TTS_FORMATS = {"mp3", "opus", "aac", "flac", "wav", "pcm"}
SUPPORTED_VOICES = {"alloy", "ash", "ballad", "coral", "echo", "fable", "onyx", "nova", "sage", "shimmer"}


class TTSRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=4096, description="Text to convert to speech")
    model: str | None = Field(None, description="TTS model (e.g. tts-1, tts-1-hd)")
    provider: str | None = None
    voice: str = Field("alloy", description=f"Voice: {', '.join(sorted(SUPPORTED_VOICES))}")
    format: str = Field("mp3", description=f"Output format: {', '.join(sorted(SUPPORTED_TTS_FORMATS))}")
    speed: float = Field(1.0, ge=0.25, le=4.0, description="Playback speed (0.25-4.0)")


class TTSResponse(BaseModel):
    file_url: str
    mime_type: str
    model: str
    provider: str
    format: str
    latency_ms: int | None = None


class STTResponse(BaseModel):
    text: str
    model: str | None = None
    provider: str | None = None
    language: str | None = None
    duration_seconds: float | None = None
    input_tokens: int | None = None
    latency_ms: int | None = None
