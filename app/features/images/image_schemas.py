"""Images request and response schemas."""


from pydantic import BaseModel, Field


class ImageGenRequest(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=4000, description="Text prompt for image generation")
    model: str | None = None
    provider: str | None = None
    size: str = Field("1024x1024", pattern=r"^\d+x\d+$", description="Image dimensions (e.g. 1024x1024)")
    quality: str = Field("standard", pattern=r"^(standard|hd)$")
    style: str = Field("vivid", pattern=r"^(vivid|natural)$")
    n: int = Field(1, ge=1, le=4, description="Number of images (1-4)")
    options: dict | None = None


class VisionRequest(BaseModel):
    """Analyze an image via URL — use /images/vision/upload for file uploads."""
    image_url: str = Field(..., description="Public URL of the image to analyze")
    prompt: str = Field("Describe this image in detail.", max_length=4000)
    model: str | None = None
    provider: str | None = None
    max_tokens: int | None = Field(None, ge=1, le=4096)


class VisionResponse(BaseModel):
    content: str
    model: str | None = None
    provider: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    latency_ms: int | None = None
 