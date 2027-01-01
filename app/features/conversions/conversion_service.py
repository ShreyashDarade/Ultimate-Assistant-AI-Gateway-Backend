"""Conversion service — handles any-to-any modality conversions."""

import uuid

from app.core.exceptions import CapabilityNotSupported
from app.core.id_generator import generate_id
from app.core.observability.logging_setup import get_logger
from app.features.conversions.conversion_pipeline import ConversionPipeline
from app.features.conversions.conversion_schemas import ConversionRequest, ConversionResponse
from app.features.model_routing.modality_router import ModalityRouter
from app.providers.contracts.provider_schemas import MediaResult, UnifiedRequest, UnifiedResponse

logger = get_logger(__name__)


class ConversionService:
    def __init__(self, router: ModalityRouter, pipeline: ConversionPipeline):
        self.router = router
        self.pipeline = pipeline

    async def convert(self, req: ConversionRequest, user_id: uuid.UUID) -> ConversionResponse:
        unified_req = UnifiedRequest(
            prompt=req.input,
            model=req.model,
            options=req.options,
        )

        # Try direct route first, then pipeline
        try:
            result = await self.router.route(
                unified_req, user_id,
                req.input_modality, req.output_modality,
                preferred_provider=req.provider,
                preferred_model=req.model,
            )
        except CapabilityNotSupported:
            # No single model does this; a chain of them might
            result = await self.pipeline.execute(
                user_id, req.input,
                req.input_modality, req.output_modality,
                preferred_provider=req.provider,
                options=req.options,
            )

        if isinstance(result, UnifiedResponse):
            return ConversionResponse(
                id=generate_id(),
                output=result.content or "",
                output_modality=req.output_modality,
                model=result.model or "",
                provider=result.provider or "",
                latency_ms=result.latency_ms,
            )
        elif isinstance(result, MediaResult):
            return ConversionResponse(
                id=generate_id(),
                output=result.file_url,
                output_modality=req.output_modality,
                model=result.model,
                provider=result.provider,
                latency_ms=result.latency_ms,
            )

        raise ValueError("Unexpected result type from routing")
 