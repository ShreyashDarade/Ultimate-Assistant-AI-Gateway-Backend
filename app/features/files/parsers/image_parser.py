"""Media file metadata extraction."""

from io import BytesIO

from PIL import Image


def get_image_info(content: bytes) -> dict:
    img = Image.open(BytesIO(content))
    return {
        "width": img.width,
        "height": img.height,
        "format": img.format,
        "mode": img.mode,
    }
 