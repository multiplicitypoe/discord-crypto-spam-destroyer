"""A phone screenshot reaches the model big enough to read.

The scan kicked a member for two poe2db.tw screenshots. Shrunk to 209px wide,
the address bar was unreadable and the model guessed it was a crypto casino.
"""
from io import BytesIO

from PIL import Image

from discord_crypto_spam_destroyer.config import (
    DEFAULT_OPENAI_IMAGE_DETAIL,
    DEFAULT_OPENAI_MAX_IMAGE_DIM,
)
from discord_crypto_spam_destroyer.utils.image import DownloadedImage, resize_image_for_openai


def _png(width: int, height: int) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (width, height), "black").save(buffer, format="PNG")
    return buffer.getvalue()


def test_default_settings_keep_a_tall_phone_screenshot_readable() -> None:
    image = DownloadedImage(data=_png(1224, 2992), content_type="image/png", filename="s.png", url="")
    _, _, width, _, _ = resize_image_for_openai(image, DEFAULT_OPENAI_MAX_IMAGE_DIM)
    assert DEFAULT_OPENAI_IMAGE_DETAIL == "high"
    assert width is not None and width >= 500
