"""Stability AI adapter — image generation (Stable Diffusion, Stable Image)."""

from app.providers.contracts.base_provider import BaseProvider, ImageGenCapable, to_data_uri
from app.providers.contracts.capabilities import Modality, ModalityPair
from app.providers.contracts.provider_schemas import MediaResult, ModelInfo, UnifiedRequest
from app.providers.resilience.retry_policy import with_retry


class StabilityAdapter(BaseProvider, ImageGenCapable):
    name = "stability"
    base_url = "https://api.stability.ai"

    def _headers(self, api_key: str) -> dict:
        return {"Authorization": f"Bearer {api_key}", "Accept": "application/json"}

    def get_capabilities(self) -> dict[ModalityPair, list[str]]:
        return {
            (Modality.TEXT, Modality.IMAGE): ["sd3.5-large", "sd3.5-medium", "sd3-turbo"],
        }

    async def list_models(self, api_key: str) -> list[ModelInfo]:
        # Stability has no per-key model list: any valid key can call the SD3 family.
        await self._get_listing("/v1/user/account", api_key)
        return self.get_models()

    def get_models(self) -> list[ModelInfo]:
        return [
            ModelInfo(id="sd3.5-large", name="Stable Diffusion 3.5 Large", provider="stability", modalities=["text→image"], context_window=None, max_output_tokens=None),
            ModelInfo(id="sd3.5-medium", name="Stable Diffusion 3.5 Medium", provider="stability", modalities=["text→image"], context_window=None, max_output_tokens=None),
            ModelInfo(id="sd3-turbo", name="Stable Diffusion 3 Turbo", provider="stability", modalities=["text→image"], context_window=None, max_output_tokens=None),
        ]

    @with_retry()
    async def text_to_image(self, req: UnifiedRequest, api_key: str) -> MediaResult:
        model = req.model or "sd3.5-large"
        form_data = {
            "prompt": req.prompt,
            "model": model,
            "output_format": "png",
        }
        if req.options:
            if "negative_prompt" in req.options:
                form_data["negative_prompt"] = req.options["negative_prompt"]
            if "aspect_ratio" in req.options:
                form_data["aspect_ratio"] = req.options["aspect_ratio"]

        resp = await self.client.post(
            "/v2beta/stable-image/generate/sd3",
            data=form_data,
            files={"none": ""},  # the API only accepts multipart, which httpx sends when files is set
            headers=self._headers(api_key),
        )
        resp.raise_for_status()
        return MediaResult(
            file_url=to_data_uri(resp.json()["image"], "image/png"),
            mime_type="image/png",
            model=model,
            provider="stability",
        )
 