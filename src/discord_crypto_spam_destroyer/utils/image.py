from __future__ import annotations

import asyncio
import logging
import base64
from dataclasses import dataclass
from io import BytesIO
from typing import Iterable

import discord
from PIL import Image

logger = logging.getLogger("discord_crypto_spam_destroyer")

IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".avif")
# What OpenAI accepts as is. Anything else, and anything animated, is redrawn
# as a JPEG before it is sent.
OPENAI_IMAGE_TYPES = {"image/png", "image/jpeg", "image/webp"}
# Discord shows these inline but Pillow cannot read them, so they are left out
# rather than failing later.
UNREADABLE_IMAGE_TYPES = {"image/svg+xml", "image/heic", "image/heif"}
# Discord sticker formats that are pictures. Lottie stickers are vector
# animations Discord draws itself, and only its own built-in stickers use them.
PICTURE_STICKER_FORMATS = {"png", "apng", "gif"}
# Link previews that are video players or GIF-search results. Tenor and Giphy
# GIFs are most of the image traffic in chat and are not where scams come from.
SKIPPED_EMBED_TYPES = {"gifv", "video"}
ANIMATION_FRAMES_SAMPLED = 4


@dataclass(frozen=True)
class DownloadedImage:
    data: bytes
    content_type: str
    filename: str
    url: str


def _frames_sheet(original: Image.Image) -> Image.Image:
    """A 2x2 sheet of frames spread through an animation.

    The scan sees one still picture. An animated GIF, APNG or WebP whose first
    frame is harmless would otherwise pass however its later frames look.
    """
    count = getattr(original, "n_frames", 1)
    picks = sorted({round(i * (count - 1) / (ANIMATION_FRAMES_SAMPLED - 1)) for i in range(ANIMATION_FRAMES_SAMPLED)})
    frames = []
    for index in picks:
        original.seek(index)
        frames.append(original.convert("RGB"))
    width, height = frames[0].size
    sheet = Image.new("RGB", (width * 2, height * ((len(frames) + 1) // 2)), "black")
    for slot, frame in enumerate(frames):
        sheet.paste(frame.resize((width, height)), ((slot % 2) * width, (slot // 2) * height))
    return sheet


def resize_image_for_openai(
    image: DownloadedImage,
    max_dim: int,
) -> tuple[bytes, str, int | None, int | None, int | None]:
    content_type = (image.content_type or "").split(";", 1)[0].strip().lower()
    try:
        with Image.open(BytesIO(image.data)) as original:
            animated = getattr(original, "n_frames", 1) > 1
            width, height = original.size
            fits = max_dim <= 0 or max(width, height) <= max_dim
            if fits and not animated and content_type in OPENAI_IMAGE_TYPES:
                return image.data, image.content_type, width, height, None
            picture = _frames_sheet(original) if animated else original.convert("RGB")
            if max_dim > 0 and max(picture.size) > max_dim:
                scale = max_dim / float(max(picture.size))
                picture = picture.resize(
                    (max(1, int(picture.width * scale)), max(1, int(picture.height * scale))),
                    resample=Image.Resampling.LANCZOS,
                )
            buffer = BytesIO()
            picture.save(buffer, format="JPEG", quality=82)
            return buffer.getvalue(), "image/jpeg", picture.width, picture.height, 82
    except Exception:
        return image.data, image.content_type, None, None, None


class LinkedImage:
    """An image the post shows without attaching it: an unfurled image link or a sticker.

    It looks like an attachment to the rest of the bot. It is fetched through
    Discord's own media proxy, so the bot never contacts a host a post names.
    """

    def __init__(self, key: str, url: str, filename: str, content_type: str | None, http: object) -> None:
        self.id = key
        self.url = url
        self.proxy_url = url
        self.filename = filename
        self.content_type = content_type
        self.size = 0
        self.width = None
        self.height = None
        self._http = http

    async def read(self) -> bytes:
        if self._http is None:
            raise discord.HTTPException(_NoResponse(), "no HTTP client to fetch a linked image")
        return await self._http.get_from_cdn(self.url)  # type: ignore[attr-defined]


class _NoResponse:
    status = 0
    reason = "no client"


def _embed_images(embed: object, http: object) -> list[LinkedImage]:
    if getattr(embed, "type", None) in SKIPPED_EMBED_TYPES:
        return []
    found = []
    # A pasted image link unfurls as an "image" embed carrying the picture as
    # its thumbnail. Any other preview's large image (a tweet's photos, say) is
    # in embed.image; small thumbnails beside an article are left alone.
    parts = [getattr(embed, "image", None)]
    if getattr(embed, "type", None) == "image":
        parts.append(getattr(embed, "thumbnail", None))
    for part in parts:
        proxy = getattr(part, "proxy_url", None) if part is not None else None
        if proxy:
            found.append(LinkedImage(f"embed:{getattr(part, 'url', proxy)}", proxy, "linked_image.png", None, http))
    return found


def _sticker_images(sticker: object, http: object) -> list[LinkedImage]:
    fmt = getattr(getattr(sticker, "format", None), "name", "")
    url = getattr(sticker, "url", None)
    if fmt not in PICTURE_STICKER_FORMATS or not url:
        return []
    extension = "gif" if fmt == "gif" else "png"
    return [LinkedImage(f"sticker:{sticker.id}", url, f"sticker.{extension}", f"image/{extension}", http)]


def image_attachments(message: discord.Message) -> list:
    """Every image a post shows: attached, forwarded, linked or as a sticker.

    A forward keeps its images in message_snapshots and leaves
    message.attachments empty. A pasted image link arrives as an embed, often
    only in an edit once Discord has unfurled it, and a custom sticker is a
    picture too. Reading message.attachments alone missed every one of these.
    """
    http = getattr(getattr(message, "_state", None), "http", None)
    carriers = [message, *(getattr(message, "message_snapshots", None) or [])]
    images: list = []
    for carrier in carriers:
        images.extend(a for a in getattr(carrier, "attachments", None) or [] if is_image_attachment(a))
        for embed in getattr(carrier, "embeds", None) or []:
            images.extend(_embed_images(embed, http))
        for sticker in getattr(carrier, "stickers", None) or []:
            images.extend(_sticker_images(sticker, http))
    unique: dict[object, object] = {}
    for image in images:
        unique.setdefault(getattr(image, "id", None) or getattr(image, "url", None) or id(image), image)
    return list(unique.values())


def is_image_attachment(attachment: discord.Attachment) -> bool:
    """Whether Discord shows this attachment as a picture.

    Decided by what Discord itself reports, not a fixed list of formats: a
    format left off the list (AVIF was) let an image through unscanned.
    """
    content_type = (getattr(attachment, "content_type", None) or "").split(";", 1)[0].strip().lower()
    if content_type in UNREADABLE_IMAGE_TYPES:
        return False
    if content_type:
        return content_type.startswith("image/")
    # No type given: Discord measures pictures (and videos, but a video has a type).
    if getattr(attachment, "width", None):
        return True
    return (getattr(attachment, "filename", "") or "").lower().endswith(IMAGE_EXTENSIONS)


# The size Discord's media proxy is asked to scale an oversized image down to.
PROXY_DIM = 2048


def _too_many_pixels(data: bytes) -> bool:
    """Whether decoding would exceed Pillow's decompression-bomb limit.

    Opening reads only the header, so this is cheap. Such an image would fail
    both the hash and the scan, so it is fetched scaled down instead.
    """
    limit = Image.MAX_IMAGE_PIXELS
    if not limit:
        return False
    try:
        with Image.open(BytesIO(data)) as image:
            width, height = image.size
    except Image.DecompressionBombError:
        return True
    except Exception:
        return False
    return width * height > limit


async def _read_scaled_down(attachment: discord.Attachment, timeout_s: float) -> bytes | None:
    """The image as Discord's media proxy serves it, scaled to fit PROXY_DIM."""
    proxy = getattr(attachment, "proxy_url", None)
    http = getattr(attachment, "_http", None)
    if not proxy or http is None:
        return None
    # The proxy stretches to whatever width and height it is given, so both are
    # worked out from the image's own shape. Without a known shape, width alone.
    width, height = getattr(attachment, "width", None), getattr(attachment, "height", None)
    if width and height:
        scale = min(1.0, PROXY_DIM / max(width, height))
        size = f"width={max(1, round(width * scale))}&height={max(1, round(height * scale))}"
    else:
        size = f"width={PROXY_DIM}"
    url = f"{proxy}{'&' if '?' in proxy else '?'}{size}&format=png"
    try:
        return await asyncio.wait_for(http.get_from_cdn(url), timeout=timeout_s)
    except (asyncio.TimeoutError, discord.HTTPException) as exc:
        logger.warning("Attachment %s could not be fetched scaled down: %s", attachment.id, exc)
        return None


async def read_attachment(
    attachment: discord.Attachment,
    max_bytes: int,
    timeout_s: float,
) -> DownloadedImage | None:
    """Download an image, or a scaled-down copy when the original is too big to use.

    Too big means over max_bytes or too many pixels to decode. Skipping those
    would let a scam through just by being large.
    """
    data: bytes | None = None
    if not (attachment.size and attachment.size > max_bytes):
        try:
            data = await asyncio.wait_for(attachment.read(), timeout=timeout_s)
        except asyncio.TimeoutError:
            logger.warning("Attachment %s did not download within %ss", attachment.id, timeout_s)
            return None
        except discord.HTTPException as exc:
            # Includes NotFound: the post was deleted before the download finished.
            logger.warning("Attachment %s could not be downloaded: %s", attachment.id, exc)
            return None
    if data is None or len(data) > max_bytes or _too_many_pixels(data):
        scaled = await _read_scaled_down(attachment, timeout_s)
        if scaled is None:
            logger.warning("Attachment %s is too big to use and has no scaled-down copy", attachment.id)
            return None
        logger.info("Attachment %s is too big to use as posted; using Discord's scaled-down copy", attachment.id)
        return DownloadedImage(data=scaled, content_type="image/png",
                               filename=attachment.filename or "image.png", url=attachment.url)
    return DownloadedImage(
        data=data,
        content_type=attachment.content_type or "image/png",
        filename=attachment.filename or "image.png",
        url=attachment.url,
    )


def to_data_url(
    image: DownloadedImage,
    max_dim: int,
) -> tuple[str, int, str, int | None, int | None, int | None]:
    resized, content_type, width, height, quality = resize_image_for_openai(image, max_dim)
    encoded = base64.b64encode(resized).decode("ascii")
    return f"data:{content_type};base64,{encoded}", len(resized), content_type, width, height, quality


def build_discord_files(images: Iterable[DownloadedImage]) -> list[discord.File]:
    files: list[discord.File] = []
    for index, image in enumerate(images, start=1):
        filename = image.filename or f"image_{index}.png"
        files.append(discord.File(fp=BytesIO(image.data), filename=filename))
    return files
