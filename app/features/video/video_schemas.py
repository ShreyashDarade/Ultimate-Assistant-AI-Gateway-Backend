"""Video request and response schemas."""


from pydantic import BaseModel, Field


class TextToVideoRequest(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=4000, description="Text prompt for video generation")
    model: str | None = None
    provider: str | None = None
    duration: float = Field(5.0, ge=1.0, le=30.0, description="Video duration in seconds (1-30)")
    aspect_ratio: str = Field("16:9", pattern=r"^\d+:\d+$", description="Aspect ratio (e.g. 16:9, 9:16, 1:1)")
    options: dict | None = None


class ImageToVideoRequest(BaseModel):
    """Animate a still image into a video — provide image_url."""
    image_url: str = Field(..., description="URL of the source image")
    prompt: str = Field("Animate this image", max_length=4000)
    model: str | None = None
    provider: str | None = None
    duration: float = Field(5.0, ge=1.0, le=15.0, description="Video duration (1-15 seconds)")
    options: dict | None = None


class JobResponse(BaseModel):
    job_id: str
    status: str = "queued"
    message: str = "Generation queued. Poll GET /video/jobs/{job_id} for status."
    estimated_time_seconds: int | None = None


class JobStatusResponse(BaseModel):
    job_id: str
    status: str  # queued / processing / completed / failed
    result: str | None = None  # video URL when completed
    error: str | None = None
    progress: float | None = None  # 0.0 - 1.0
