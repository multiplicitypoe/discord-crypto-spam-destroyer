"""An image too big to use as posted is scanned from Discord's scaled-down copy.

Files over the byte limit used to be skipped, and an image with too many
pixels failed both the hash and the scan, so size alone could get a scam past.
"""
import asyncio
import io
from types import SimpleNamespace

from PIL import Image

from discord_crypto_spam_destroyer.utils.image import read_attachment


def _png(size) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, "red").save(buffer, format="PNG")
    return buffer.getvalue()


class FakeHttp:
    def __init__(self) -> None:
        self.fetched = []

    async def get_from_cdn(self, url):
        self.fetched.append(url)
        return _png((64, 64))


def _attachment(data: bytes, size: int, http: FakeHttp):
    async def read():
        return data
    return SimpleNamespace(id=1, size=size, read=read, content_type="image/png", filename="big.png",
                           url="https://cdn.discordapp.com/a/big.png",
                           proxy_url="https://media.discordapp.net/a/big.png", _http=http)


def test_a_file_over_the_limit_is_fetched_scaled_down_instead_of_skipped() -> None:
    http = FakeHttp()
    image = asyncio.run(read_attachment(_attachment(b"", 40_000_000, http), 25_000_000, 5))
    assert image is not None
    assert http.fetched and "width=" in http.fetched[0]


def test_too_many_pixels_is_fetched_scaled_down(monkeypatch) -> None:
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 100)
    http = FakeHttp()
    image = asyncio.run(read_attachment(_attachment(_png((20, 20)), 1000, http), 25_000_000, 5))
    assert image is not None and http.fetched


def test_a_normal_image_is_used_as_posted() -> None:
    http = FakeHttp()
    data = _png((20, 20))
    image = asyncio.run(read_attachment(_attachment(data, len(data), http), 25_000_000, 5))
    assert image.data == data and http.fetched == []


def test_the_scaled_copy_keeps_the_images_shape() -> None:
    """The proxy stretches to the size asked for; a 6016x4000 photo came back square."""
    http = FakeHttp()
    attachment = _attachment(b"", 40_000_000, http)
    attachment.width, attachment.height = 6016, 4000
    asyncio.run(read_attachment(attachment, 25_000_000, 5))
    assert "width=2048&height=1362" in http.fetched[0]
