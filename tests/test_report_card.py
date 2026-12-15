"""The report card is informative: it says what was removed, how fast and why.

Confidence, an empty indicators line and an empty to-do line are left off, the
message link is the title, Add hashes shows only when there are images to add,
and False positive is always there.
"""
import asyncio
import time
from datetime import datetime, timezone
from types import SimpleNamespace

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


def test_a_false_positive_card_offers_only_undo_and_says_who_marked_it():
    view = ReportCard(_card(suggestion=suggested_next_step(2, False)), ["attachment://image_1.png"], _actions(2),
                      marked_by="<@1>")
    text = _text(view)
    assert _button_ids(view) == {UNDO_FALSE_POSITIVE_ID}
    assert "To do" not in text
    assert "<@1>" in text


class _Presses:
    """Presses buttons the way Discord does: by custom id, through discord.py's own view store."""

    def __init__(self, view, monkeypatch):
        import discord
        from discord.ui.view import ViewStore

        monkeypatch.setattr(mod_report, "_is_mod", self._yes)
        self.store = ViewStore(SimpleNamespace())
        self.message = SimpleNamespace(id=7, components=[], attachments=[], flags=discord.MessageFlags(components_v2=True))
        self.shown = view
        self.store.add_view(view, 7)

    async def _yes(self, *_):
        return True

    async def _edit(self, *, view):
        self.shown = view
        if not view.is_finished() and view.is_dispatchable():
            self.store.add_view(view, 7)

    async def press(self, custom_id):
        item = self.store._views.get(7, {}).get((2, custom_id))
        assert item is not None, f"nothing is listening for {custom_id}"
        await item.callback(SimpleNamespace(
            message=self.message, user=SimpleNamespace(mention="<@1>"),
            response=SimpleNamespace(edit_message=self._edit)))


def test_a_false_positive_press_can_be_undone_and_made_again(monkeypatch):
    async def run():
        live = ReportCard(_card(suggestion=suggested_next_step(2, False)), [], _actions(2))
        mod = _Presses(live, monkeypatch)
        before = _text(live), _button_ids(live)
        for _ in range(2):
            await mod.press(FALSE_POSITIVE_ID)
            assert _button_ids(mod.shown) == {UNDO_FALSE_POSITIVE_ID}
            await mod.press(UNDO_FALSE_POSITIVE_ID)
            assert (_text(mod.shown), _button_ids(mod.shown)) == before

    asyncio.run(run())


def test_undo_still_works_after_a_restart(monkeypatch, tmp_path):
    """The bot redraws nothing on restart; it only has to listen for the right button."""
    async def run():
        card = _card(suggestion=suggested_next_step(2, False))
        store = ReportStore(tmp_path / "reports.json")
        record = ReportRecord(message_id=7, channel_id=1, guild_id=1, author_id=9, mod_role_id=1,
                              allow_hash_add=True, all_hashes=["a"], created_at=time.time(), card=card)
        store.save_report(record)
        actions = HashActions(hash_store=None, all_hashes=["a"], mod_role_id=1, report_store=store, record=record)
        await _Presses(ReportCard(card, [], actions), monkeypatch).press(FALSE_POSITIVE_ID)

        bot = CryptoSpamBot.__new__(CryptoSpamBot)
        bot.settings = SimpleNamespace(report_store_ttl_hours=1)
        bot.report_store = store
        bot.hash_store = None
        bot._get_resolved_settings = lambda _: SimpleNamespace(hash_role_ids=())
        greyed = SimpleNamespace(components=[SimpleNamespace(custom_id=UNDO_FALSE_POSITIVE_ID)])

        async def fetch_message(_):
            return greyed

        async def fetch_channel(_):
            return SimpleNamespace(fetch_message=fetch_message)

        listening = []
        bot._fetch_channel = fetch_channel
        bot.add_view = lambda view, message_id: listening.append(view)
        await bot._restore_persistent_views()
        mod = _Presses(listening[0], monkeypatch)
        await mod.press(UNDO_FALSE_POSITIVE_ID)
        assert FALSE_POSITIVE_ID in _button_ids(mod.shown)
        assert "Crypto scam removed" in _text(mod.shown)

    asyncio.run(run())


def test_new_images_get_a_to_do_line_and_the_add_button():
    view = ReportCard(_card(suggestion=suggested_next_step(2, False)), [], _actions(2))
    assert view.has_button
    assert view.is_persistent()
    assert "**To do:** Add the 2 images" in _text(view)
    labels = [getattr(i, "label", None) for i in view.walk_children() if getattr(i, "custom_id", None) == ADD_HASHES_ID]
    assert labels == ["Add 2 new hashes"]


def test_a_pressed_card_shows_who_did_what_and_loses_the_button():
    view = ReportCard(_card(suggestion="x"), [], None, note="-# <@1>: added 2 hashes to the denylist")
    assert not view.has_button
    assert "added 2 hashes" in _text(view)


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
