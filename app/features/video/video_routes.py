"""Video routes — text→video and image→video generation (async via ARQ).

Video generation is asynchronous because it takes minutes.
The API returns a job ID immediately; the client polls for status.

Supports:
  - Text→video: Replicate (Kling), Fal (MiniMax)
  - Image→video: Upload an image + prompt to animate it
  - Job polling: GET /video/jobs/{job_id}
"""

import base64
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from starlette import status

from app.api.dependencies import get_current_user_id, get_video_jobs, rate_limit
from app.features.video.video_job_service import VideoJobService
from app.features.video.video_schemas import (
    ImageToVideoRequest,
    JobResponse,
    JobStatusResponse,
    TextToVideoRequest,
)

router = APIRouter(prefix="/video", tags=["video"], dependencies=[Depends(rate_limit)])

# ── Limits ───────────────────────────────────────────

MAX_IMAGE_SIZE_MB = 20
MAX_IMAGE_SIZE_BYTES = MAX_IMAGE_SIZE_MB * 1024 * 1024

ALLOWED_IMAGE_TYPES = {
    "image/png",
    "image/jpeg",
    "image/jpg",
    "image/webp",
}


# ── Endpoints ────────────────────────────────────────


@router.post("/generate/text", response_model=JobResponse)
async def text_to_video(
    req: TextToVideoRequest,
    user_id: uuid.UUID = Depends(get_current_user_id),
    jobs: VideoJobService = Depends(get_video_jobs),
):
    """Generate a video from a text prompt (async).

    Returns a job_id immediately. Poll GET /video/jobs/{job_id} for status.
    Video generation typically takes 1-5 minutes depending on duration.
    Max duration: 30 seconds. Max prompt: 4000 chars.
    """
    job_id = await jobs.enqueue(
        user_id,
        req.prompt,
        None,  # no image
        req.model,
        req.provider,
        {**(req.options or {}), "duration": req.duration, "aspect_ratio": req.aspect_ratio},
    )

    return JobResponse(
        job_id=job_id,
        estimated_time_seconds=int(req.duration * 20),  # rough estimate
    )


@router.post("/generate/image-to-video", response_model=JobResponse)
async def image_to_video(
    req: ImageToVideoRequest,
    user_id: uuid.UUID = Depends(get_current_user_id),
    jobs: VideoJobService = Depends(get_video_jobs),
):
    """Animate a still image into a video (async, via URL).

    Provide a public image URL. Returns a job_id immediately.
    Supported image formats: PNG, JPEG, WebP.
    Max video duration: 15 seconds.
    """
    job_id = await jobs.enqueue(
        user_id,
        req.prompt,
        req.image_url,
        req.model,
        req.provider,
        {**(req.options or {}), "duration": req.duration},
    )

    return JobResponse(
        job_id=job_id,
        estimated_time_seconds=int(req.duration * 15),
    )


@router.post("/generate/image-to-video/upload", response_model=JobResponse)
async def image_to_video_upload(
    file: UploadFile = File(..., description="Source image to animate"),
    prompt: str = Form("Animate this image"),
    model: str | None = Form(None),
    provider: str | None = Form(None),
    duration: float = Form(5.0),
    user_id: uuid.UUID = Depends(get_current_user_id),
    jobs: VideoJobService = Depends(get_video_jobs),
):
    """Animate an uploaded image into a video (async, via file upload).

    Accepted formats: PNG, JPEG, WebP.
    Max image size: 20 MB. Max video duration: 15 seconds.
    """
    # Validate content type
    content_type = file.content_type or "application/octet-stream"
    if content_type not in ALLOWED_IMAGE_TYPES:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"Unsupported image format: {content_type}. Allowed: {', '.join(sorted(ALLOWED_IMAGE_TYPES))}",
        )

    # Read and validate size
    content = await file.read()
    if len(content) > MAX_IMAGE_SIZE_BYTES:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            f"Image exceeds max size of {MAX_IMAGE_SIZE_MB} MB",
        )

    if duration < 1.0 or duration > 15.0:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Duration must be between 1 and 15 seconds",
        )

    # Convert to data URI
    b64 = base64.b64encode(content).decode("utf-8")
    data_uri = f"data:{content_type};base64,{b64}"

    job_id = await jobs.enqueue(
        user_id,
        prompt,
        data_uri,
        model,
        provider,
        {"duration": duration},
    )

    return JobResponse(
        job_id=job_id,
        estimated_time_seconds=int(duration * 15),
    )


@router.get("/jobs/{job_id}", response_model=JobStatusResponse)
async def get_job_status(
    job_id: str,
    user_id: uuid.UUID = Depends(get_current_user_id),
    jobs: VideoJobService = Depends(get_video_jobs),
):
    """Poll job status for async video generation.

    Status values: queued → processing → completed / failed.
    When completed, the `result` field contains the video download URL.
    """
    job = await jobs.get(job_id, user_id)
    return JobStatusResponse(
        job_id=job_id,
        status=job["status"],
        result=job.get("result"),
        error=job.get("error"),
        progress=float(job["progress"]) if job.get("progress") else None,
    )
 