"""The report card is informative: it says what was removed, how fast and why.

Confidence, an empty indicators line and an empty to-do line are left off, the
message link is the title, Add hashes shows only when there are images to add,
and False positive is always there.
"""
import asyncio
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from discord.ui.view import ViewStore

from discord_crypto_spam_destroyer.bot import CryptoSpamBot
from discord_crypto_spam_destroyer.discord_ui import mod_report
from discord_crypto_spam_destroyer.discord_ui.report_store import ReportRecord, ReportStore
from discord_crypto_spam_destroyer.discord_ui.mod_report import (
    ADD_HASHES_ID,
    FALSE_POSITIVE_ID,
    UNDO_FALSE_POSITIVE_ID,
    HashActions,
    ReportCard,
    attachment_names,
    card_text,
    describe_outcome,
    suggested_next_step,
)
from discord_crypto_spam_destroyer.hashes.store import FileHashStore
from discord_crypto_spam_destroyer.utils.image import DownloadedImage


def _card(**overrides):
    message = SimpleNamespace(
        jump_url="https://discord.com/channels/1/2/3",
        channel=SimpleNamespace(mention="<#2>"),
        created_at=datetime(2026, 11, 16, 14, 30, tzinfo=timezone.utc),
    )
    author = SimpleNamespace(mention="<@9>", name="spammer", id=9)
    args = dict(reason="Known scam image: 4 of 4 images are on the denylist",
                suggestion=None, outcome=describe_outcome(True, 0.52, "softban"),
                deleted=True, needs_review=False)
    args.update(overrides)
    return card_text(message, author, "(Member, PoE-2)", **args)


def _text(view) -> str:
    return "\n".join(getattr(item, "content", "") for item in view.walk_children())


def _actions(new_hashes):
    return HashActions(hash_store=None, all_hashes=["a"], mod_role_id=1, report_store=None, new_hashes=new_hashes)


def test_the_card_says_how_fast_and_why_and_links_the_post():
    text = _text(ReportCard(_card(), ["attachment://image_1.png"], _actions(0)))
    assert "Removed **0.52s** after it was posted · author kicked" in text
    assert "softban" not in text
    assert "[Crypto scam removed](https://discord.com/channels/1/2/3)" in text
    assert "4 of 4 images" in text


def test_no_avatar_and_no_indicator_line():
    view = ReportCard(_card(), [], _actions(0))
    assert not any(type(item).__name__ in ("Thumbnail", "Section") for item in view.walk_children())


def test_no_confidence_no_empty_lines():
    text = _text(ReportCard(_card(), [], _actions(0))).lower()
    assert "confidence" not in text
    assert "indicators" not in text
    assert "none" not in text
    assert "to do" not in text


def _button_ids(view):
    return {getattr(i, "custom_id", None) for i in view.walk_children()} - {None}


def test_nothing_to_add_means_no_add_button_but_a_mistake_can_still_be_flagged():
    view = ReportCard(_card(), [], _actions(0))
    assert _button_ids(view) == {FALSE_POSITIVE_ID}
    assert view.has_button


def test_a_card_with_images_to_add_offers_both_buttons():
    view = ReportCard(_card(suggestion=suggested_next_step(2, False)), [], _actions(2))
    assert _button_ids(view) == {ADD_HASHES_ID, FALSE_POSITIVE_ID}


SHIPPED, ADDED, NEW, ELSEWHERE = "a5a5a5a5a5a5a5a5", "c3c3c3c3c3c3c3c3", "5a5a5a5a5a5a5a5a", "3c3c3c3c3c3c3c3c"


class _Channel:
    """One posted card, pressed the way Discord does it: by custom id, through discord.py's own view store."""

    def __init__(self, tmp_path, monkeypatch):
        async def yes(*_):
            return True

        monkeypatch.setattr(mod_report, "_is_mod", yes)
        (tmp_path / "default.txt").write_text(f"{SHIPPED}\n{ELSEWHERE}\n")
        self.denylist = FileHashStore(tmp_path / "local.txt", tmp_path / "default.txt")
        self.denylist.add(ADDED)
        self.reports = ReportStore(tmp_path / "reports.json")
        card = _card(suggestion=suggested_next_step(1, False))
        record = ReportRecord(message_id=7, channel_id=1, guild_id=1, author_id=9, mod_role_id=1, allow_hash_add=True,
                              all_hashes=[SHIPPED, ADDED, NEW], created_at=time.time(), card=card)
        self.reports.save_report(record)
        self.actions = HashActions(hash_store=self.denylist, all_hashes=record.all_hashes, mod_role_id=1,
                                   report_store=self.reports, record=record, new_hashes=1)
        self.message = SimpleNamespace(id=7, components=[], attachments=[])
        self._listen(ReportCard(card, [], self.actions))

    def _listen(self, view):
        self.views = ViewStore(SimpleNamespace())
        self.shown = view
        self.views.add_view(view, 7)

    async def _edit(self, *, view):
        self.shown = view
        self.views.add_view(view, 7)

    def button(self, custom_id):
        item = self.views._views.get(7, {}).get((2, custom_id))
        assert item is not None, f"nothing is listening for {custom_id}"
        return item

    async def press(self, custom_id, button=None):
        await (button or self.button(custom_id)).callback(SimpleNamespace(
            message=self.message, user=SimpleNamespace(mention="<@1>"),
            response=SimpleNamespace(edit_message=self._edit)))

    async def restart(self):
        async def found(_):
            return SimpleNamespace(fetch_message=found)

        bot = CryptoSpamBot.__new__(CryptoSpamBot)
        bot.settings = SimpleNamespace(report_store_ttl_hours=1)
        bot.report_store, bot.hash_store = self.reports, self.denylist
        bot._get_resolved_settings = lambda _: SimpleNamespace(hash_role_ids=())
        bot._fetch_channel = found
        bot.add_view = lambda view, message_id: self._listen(view)
        self.views = None
        await bot._restore_persistent_views()


@pytest.fixture
def channel(tmp_path, monkeypatch):
    return _Channel(tmp_path, monkeypatch)


def test_a_false_positive_takes_only_that_posts_images_off_the_denylist(channel):
    asyncio.run(channel.press(FALSE_POSITIVE_ID))
    assert channel.denylist.load() == {ELSEWHERE}
    assert _button_ids(channel.shown) == {UNDO_FALSE_POSITIVE_ID}
    assert "<@1>" in _text(channel.shown) and "2 images" in _text(channel.shown)


@pytest.mark.parametrize("restart", [False, True])
def test_undo_puts_back_the_card_and_the_denylist(channel, restart):
    async def run():
        before = channel.denylist.load(), _text(channel.shown), _button_ids(channel.shown)
        for _ in range(2):
            await channel.press(FALSE_POSITIVE_ID)
            if restart:
                await channel.restart()
            await channel.press(UNDO_FALSE_POSITIVE_ID)
            assert (channel.denylist.load(), _text(channel.shown), _button_ids(channel.shown)) == before

    asyncio.run(run())


@pytest.mark.parametrize("restart", [False, True])
def test_hashes_added_by_mistake_can_be_taken_off_again(channel, restart):
    async def run():
        await channel.press(ADD_HASHES_ID)
        assert NEW in channel.denylist.load()
        if restart:
            await channel.restart()
        assert _button_ids(channel.shown) == {FALSE_POSITIVE_ID}
        await channel.press(FALSE_POSITIVE_ID)
        assert channel.denylist.load() == {ELSEWHERE}
        await channel.press(UNDO_FALSE_POSITIVE_ID)
        assert channel.denylist.load() == {ELSEWHERE, SHIPPED, ADDED, NEW}

    asyncio.run(run())


@pytest.mark.parametrize("first_redraw_fails", [False, True])
def test_a_second_tap_does_not_lose_what_undo_puts_back(channel, first_redraw_fails):
    async def run():
        tapped = channel.button(FALSE_POSITIVE_ID)
        if first_redraw_fails:
            async def fail(**_):
                raise ConnectionError

            edit, channel._edit = channel._edit, fail
            with pytest.raises(ConnectionError):
                await channel.press(FALSE_POSITIVE_ID, tapped)
            channel._edit = edit
        await channel.press(FALSE_POSITIVE_ID, tapped)
        await channel.press(FALSE_POSITIVE_ID, tapped)
        await channel.press(UNDO_FALSE_POSITIVE_ID)
        assert channel.denylist.load() == {ELSEWHERE, SHIPPED, ADDED}

    asyncio.run(run())


def test_new_images_get_a_to_do_line_and_the_add_button():
    view = ReportCard(_card(suggestion=suggested_next_step(2, False)), [], _actions(2))
    assert view.has_button
    assert view.is_persistent()
    assert "**To do:** Add the 2 images" in _text(view)
    labels = [getattr(i, "label", None) for i in view.walk_children() if getattr(i, "custom_id", None) == ADD_HASHES_ID]
    assert labels == ["Add 2 new hashes"]


def test_outcomes_read_plainly():
    assert describe_outcome(True, 1.234, "no softban (cooldown)") == (
        "Removed **1.23s** after it was posted · author already actioned for an earlier post")
    assert describe_outcome(False, None, "report only (allowlisted)") == "**Not removed** · reported only (allowlisted)"


def test_gallery_names_are_unique_even_when_uploads_share_one():
    images = [DownloadedImage(data=b"", content_type="image/png", filename="image.png", url="u")] * 3
    assert attachment_names(images) == ["image_1.png", "image_2.png", "image_3.png"]


def test_the_layout_stays_inside_discords_limits():
    view = ReportCard(_card(suggestion=suggested_next_step(4, True)),
                      [f"attachment://image_{i}.png" for i in range(1, 5)], _actions(4))
    assert view.total_children_count <= 40
    assert view.content_length() <= 4000


def test_a_redrawn_card_keeps_its_images():
    """A v2 message has no attachments of its own; the URLs live in the gallery."""
    import discord
    from discord_crypto_spam_destroyer.discord_ui.mod_report import gallery_urls

    gallery = discord.MediaGalleryComponent.__new__(discord.MediaGalleryComponent)
    gallery.items = [SimpleNamespace(media=SimpleNamespace(url="https://cdn.discordapp.com/x/1.png"))]
    container = SimpleNamespace(children=[SimpleNamespace(children=None, components=None), gallery])
    message = SimpleNamespace(components=[container], attachments=[])
    assert gallery_urls(message) == ["https://cdn.discordapp.com/x/1.png"]
