from enum import Enum


class Modality(str, Enum):
    TEXT = "text"
    IMAGE = "image"
    AUDIO = "audio"
    VIDEO = "video"
    VECTOR = "vector"


# A conversion is (input_modality, output_modality)
ModalityPair = tuple[Modality, Modality]


TEXT_TO_TEXT: ModalityPair = (Modality.TEXT, Modality.TEXT)
TEXT_TO_IMAGE: ModalityPair = (Modality.TEXT, Modality.IMAGE)
TEXT_TO_AUDIO: ModalityPair = (Modality.TEXT, Modality.AUDIO)
TEXT_TO_VIDEO: ModalityPair = (Modality.TEXT, Modality.VIDEO)
TEXT_TO_VECTOR: ModalityPair = (Modality.TEXT, Modality.VECTOR)
IMAGE_TO_TEXT: ModalityPair = (Modality.IMAGE, Modality.TEXT)
IMAGE_TO_VIDEO: ModalityPair = (Modality.IMAGE, Modality.VIDEO)
AUDIO_TO_TEXT: ModalityPair = (Modality.AUDIO, Modality.TEXT)


def pair_label(pair: ModalityPair) -> str:
    return f"{pair[0].value}→{pair[1].value}"


# Capability map: (input, output) → list of (provider_name, model_id)
CapabilityMap = dict[ModalityPair, list[tuple[str, str]]]


def build_capability_map(providers: dict) -> CapabilityMap:
    """Build a capability map from all registered providers."""
    cap_map: CapabilityMap = {}
    for provider_name, adapter in providers.items():
        for modality_pair, models in adapter.get_capabilities().items():
            if modality_pair not in cap_map:
                cap_map[modality_pair] = []
            for model_id in models:
                cap_map[modality_pair].append((provider_name, model_id))
    return cap_map
