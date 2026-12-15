"""Images added to a post by an edit still get scanned.

A compromised account posted the same four casino screenshots in several
voice-channel chats. Every copy showed "(edited)" and the bot logged nothing
for any of them: it only looked at a post when it was created, and a post
that gains its images in an edit had none then.
"""
import asyncio
from types import SimpleNamespace

from discord_crypto_spam_destroyer.bot import CryptoSpamBot
from discord_crypto_spam_destroyer.moderation.seen_images import SeenImages


def _image(attachment_id: int) -> SimpleNamespace:
    return SimpleNamespace(id=attachment_id, content_type="image/png", filename="image.png")


def _message(*images: SimpleNamespace) -> SimpleNamespace:
    return SimpleNamespace(
        id=42,
        guild=SimpleNamespace(id=1),
        author=SimpleNamespace(bot=False, id=7),
        attachments=list(images),
        message_snapshots=[],
    )


def _bot() -> CryptoSpamBot:
    bot = CryptoSpamBot.__new__(CryptoSpamBot)
    bot.seen_images = SeenImages()
    bot.scanned = []

    async def record(message, **_):
        bot.scanned.append([a.id for a in message.attachments])

    bot._process_message = record
    return bot


def _edit(message) -> SimpleNamespace:
    return SimpleNamespace(message=message)


def test_images_added_after_a_plain_text_post_are_scanned() -> None:
    bot = _bot()
    asyncio.run(bot.on_message(_message()))
    asyncio.run(bot.on_raw_message_edit(_edit(_message(_image(1), _image(2)))))
    assert bot.scanned == [[1, 2]]


def test_an_edit_that_adds_nothing_new_is_not_rescanned() -> None:
    """Link previews loading and text edits arrive as edits too."""
    bot = _bot()
    asyncio.run(bot.on_message(_message(_image(1))))
    asyncio.run(bot.on_raw_message_edit(_edit(_message(_image(1)))))
    assert bot.scanned == [[1]]


def test_a_bots_edit_is_ignored() -> None:
    bot = _bot()
    message = _message(_image(1))
    message.author.bot = True
    asyncio.run(bot.on_raw_message_edit(_edit(message)))
    assert bot.scanned == []


def test_the_record_stays_bounded() -> None:
    seen = SeenImages(limit=3)
    for message_id in range(10):
        seen.take_new(message_id, [message_id])
    assert seen.take_new(0, [0])  # long forgotten, so it counts as new again
