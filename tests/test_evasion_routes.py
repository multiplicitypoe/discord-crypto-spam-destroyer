"""Every way a post can show a picture reaches the scan.

The bot used to read only message.attachments, and only five image formats.
A scam could get past by: forwarding the post, adding images in an edit,
pasting an image link that Discord unfurls, using a custom sticker, using a
format off the list (AVIF), animating the scam past an innocent first frame,
splitting the post into single images outside the full-scan channels, or
posting through an app installed on the account.
"""
import asyncio
import io
from types import SimpleNamespace

from PIL import Image

from discord_crypto_spam_destroyer.bot import CryptoSpamBot
from discord_crypto_spam_destroyer.moderation.posters import PostedBy, responsible_user
from discord_crypto_spam_destroyer.moderation.recent_images import RecentImagePosts
from discord_crypto_spam_destroyer.moderation.seen_images import SeenImages
from discord_crypto_spam_destroyer.utils.image import (
    DownloadedImage,
    image_attachments,
    is_image_attachment,
    resize_image_for_openai,
)


def _file(content_type=None, filename="file", width=None):
    return SimpleNamespace(id=hash((content_type, filename, width)), content_type=content_type, filename=filename, width=width)


def _post(**fields):
    base = dict(id=1, guild=SimpleNamespace(id=1), author=SimpleNamespace(bot=False, id=7),
                attachments=[], embeds=[], stickers=[], message_snapshots=[])
    base.update(fields)
    return SimpleNamespace(**base)


def _media(url):
    return SimpleNamespace(url=url, proxy_url="https://media.discordapp.net/" + url.rsplit("/", 1)[-1])


# Formats

def test_any_picture_format_discord_shows_counts() -> None:
    assert is_image_attachment(_file("image/avif", "scam.avif"))
    assert is_image_attachment(_file(None, "scam", width=800))


def test_videos_and_unreadable_formats_do_not() -> None:
    assert not is_image_attachment(_file("video/mp4", "clip.mp4", width=1280))
    assert not is_image_attachment(_file("image/svg+xml", "logo.svg"))


def _encoded(image, fmt, **kwargs) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format=fmt, **kwargs)
    return buffer.getvalue()


def test_avif_is_converted_to_something_the_scan_accepts() -> None:
    data = _encoded(Image.new("RGB", (40, 30), "red"), "AVIF")
    out, content_type, *_ = resize_image_for_openai(DownloadedImage(data, "image/avif", "x.avif", ""), 1536)
    assert content_type == "image/jpeg"
    Image.open(io.BytesIO(out)).verify()


def test_an_animation_is_judged_on_more_than_its_first_frame() -> None:
    frames = [Image.new("RGB", (40, 40), "white") for _ in range(5)] + [Image.new("RGB", (40, 40), "red")]
    data = _encoded(frames[0], "GIF", save_all=True, append_images=frames[1:], duration=100)
    out, content_type, *_ = resize_image_for_openai(DownloadedImage(data, "image/gif", "x.gif", ""), 1536)
    sheet = Image.open(io.BytesIO(out)).convert("RGB")
    assert content_type == "image/jpeg"
    assert any(r > 200 and g < 80 and b < 80 for r, g, b in sheet.getdata())


# Pictures that are not attachments

def test_a_pasted_image_link_counts_once_discord_unfurls_it() -> None:
    embed = SimpleNamespace(type="image", image=None, thumbnail=_media("https://cdn.example/casino.png"))
    assert len(image_attachments(_post(embeds=[embed]))) == 1


def test_a_link_preview_with_large_images_counts() -> None:
    tweet = SimpleNamespace(type="rich", image=_media("https://pbs.example/withdrawal.jpg"), thumbnail=None)
    assert len(image_attachments(_post(embeds=[tweet]))) == 1


def test_gif_search_results_and_small_thumbnails_do_not() -> None:
    gif = SimpleNamespace(type="gifv", image=None, thumbnail=_media("https://media.tenor.com/x.gif"))
    article = SimpleNamespace(type="article", image=None, thumbnail=_media("https://news.example/t.jpg"))
    assert image_attachments(_post(embeds=[gif, article])) == []


def test_a_custom_sticker_counts_and_a_built_in_animated_one_does_not() -> None:
    png = SimpleNamespace(id=5, format=SimpleNamespace(name="png"), url="https://media.discordapp.net/stickers/5.png")
    lottie = SimpleNamespace(id=6, format=SimpleNamespace(name="lottie"), url="https://media.discordapp.net/stickers/6.json")
    assert [i.id for i in image_attachments(_post(stickers=[png, lottie]))] == ["sticker:5"]


def test_an_image_link_unfurled_after_posting_is_scanned() -> None:
    bot = CryptoSpamBot.__new__(CryptoSpamBot)
    bot.seen_images = SeenImages()
    scanned = []

    async def record(message, force_scan=False):
        scanned.append(message.id)

    bot._process_message = record
    asyncio.run(bot.on_message(_post(content="https://cdn.example/casino.png")))
    embed = SimpleNamespace(type="image", image=None, thumbnail=_media("https://cdn.example/casino.png"))
    asyncio.run(bot.on_raw_message_edit(SimpleNamespace(message=_post(embeds=[embed]))))
    assert scanned == [1]


# Who is responsible

def _app_post(user_app: bool):
    member = SimpleNamespace(id=99, bot=False)
    metadata = SimpleNamespace(user=member, is_user_integration=lambda: user_app)
    return _post(author=SimpleNamespace(id=500, bot=True), interaction_metadata=metadata), member


def test_a_post_through_a_members_own_app_is_held_to_the_member() -> None:
    post, member = _app_post(user_app=True)
    assert responsible_user(post) is member
    assert PostedBy(post, member).author is member and PostedBy(post, member).id == post.id


def test_server_bots_are_still_left_alone() -> None:
    post, _ = _app_post(user_app=False)
    assert responsible_user(post) is None
    assert responsible_user(_post(author=SimpleNamespace(id=3, bot=True))) is None


# Splitting a post

def _in(channel_id, message_id):
    return SimpleNamespace(id=message_id, channel=SimpleNamespace(id=channel_id))


def test_single_images_posted_in_a_run_add_up_with_their_channels() -> None:
    recent = RecentImagePosts(window_s=120)
    posts = [_in(10, 0), _in(10, 1), _in(20, 2)]
    assert [recent.record("acct", p, 1, now=10.0 + i) for i, p in enumerate(posts)] == [(1, 1), (2, 1), (3, 2)]
    assert {p.id for p in recent.claim_unscanned("acct")} == {0, 1, 2}
    assert recent.claim_unscanned("acct") == []


def test_posts_far_apart_do_not() -> None:
    recent = RecentImagePosts(window_s=120)
    recent.record("acct", _in(10, 1), 1, now=0.0)
    recent.record("acct", _in(20, 2), 1, now=500.0)
    assert recent.record("acct", _in(30, 3), 1, now=501.0) == (2, 2)
