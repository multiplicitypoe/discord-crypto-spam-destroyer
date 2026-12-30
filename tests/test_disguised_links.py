"""A post whose link hides its site is removed on that alone, and one card covers the whole run."""
import asyncio
from types import SimpleNamespace

import discord
import pytest

from discord_crypto_spam_destroyer.bot import CryptoSpamBot
from discord_crypto_spam_destroyer.discord_ui.report_store import ReportStore
from discord_crypto_spam_destroyer.moderation.disguised_links import disguised_link_host
from tests.test_early_action import _message, _verdict, harness  # noqa: F401

# example.com, broken up the way the scams break theirs up
LINK = "only profitable chain rn\n<h\n\nttps\n\n:///%65%78%61%6d\n\n%70%6c%65%2e%63%6f%6d/login>"


def _said(text, **fields):
    return SimpleNamespace(content=text, message_snapshots=[], **fields)


def test_the_real_site_is_read_through_the_disguise():
    assert disguised_link_host(_said(LINK)) == "example.com"
    assert disguised_link_host(_said("see https://%65xample.com/x")) == "example.com"
    forward = _said("")
    forward.message_snapshots = [_said(LINK)]
    assert disguised_link_host(forward) == "example.com"


@pytest.mark.parametrize("text", [
    "https://poe.ninja/builds?class=Slayer%20Berserker&q=%22rick%20astley%22",
    "https://www.poewiki.net/wiki/Kaom%27s_Heart",
    "<https://pobb.in/abc> gives 20%de more",
    "https://pobb.in 100%ab",
    "htt ps://pastebin.com/b55rUN0v",
    "",
])
def test_ordinary_links_are_left_alone(text):
    assert disguised_link_host(_said(text)) is None


class _ModChannel:
    id = 555

    def __init__(self):
        self.cards = []
        self.sent = {}

    async def send(self, view, files):
        self.cards.append(view)
        index = len(self.cards) - 1

        async def edit(view):
            self.cards[index] = view

        sent = SimpleNamespace(id=1000 + index, components=[], attachments=[], edit=edit, channel=self)
        self.sent[sent.id] = sent
        return sent

    async def fetch_message(self, message_id):
        return self.sent[message_id]

    def text(self, index=0):
        return "\n".join(getattr(item, "content", "") for item in self.cards[index].walk_children())


@pytest.fixture
def scene(harness, tmp_path):  # noqa: F811
    bot, log, delays = harness
    delays.clear()
    channel = _ModChannel()

    async def resolve(guild, settings):
        return channel

    bot._resolve_mod_channel = resolve
    bot.report_store = ReportStore(tmp_path / "reports.json")
    bot._report_cooldown = {}
    del bot._report_allowed
    return bot, log, channel


def _post(message_id, channel_id, text=LINK, mod=False, channel_staff=False):
    message = _message([4])
    message.id = discord.utils.time_snowflake(discord.utils.utcnow()) + message_id
    message.content = text
    message.created_at = discord.utils.utcnow()
    message.channel.id = channel_id
    message.channel.mention = f"<#{channel_id}>"
    message.channel.permissions_for = lambda member: SimpleNamespace(manage_messages=channel_staff)
    message.jump_url = f"https://discord.com/channels/1/{channel_id}/{message_id}"
    message.author.mention = "<@7>"
    message.author.name = "gary"
    message.author.guild_permissions = SimpleNamespace(kick_members=mod, ban_members=mod)
    return message


def _scan_says(bot, scam):
    async def classify(message_id, settings, downloaded):
        return _verdict(scam, 0.97)

    bot._classify_images = classify


def test_one_image_and_a_disguised_link_is_removed_and_kicked_when_the_scan_agrees(scene):
    bot, log, channel = scene
    asyncio.run(bot.on_message(_post(1, 10)))
    assert log.count("deleted") == 1 and "softban" in log
    assert len(channel.cards) == 1 and "example.com" in channel.text()


def test_it_is_removed_and_reported_but_not_kicked_when_the_scan_disagrees(scene):
    bot, log, channel = scene
    _scan_says(bot, False)
    asyncio.run(bot.on_message(_post(1, 10)))
    assert "deleted" in log and "softban" not in log
    assert channel.cards[0].actions.card["needs_review"]


def test_a_failed_scan_still_removes_and_reports(scene):
    bot, log, channel = scene

    async def broken(*args):
        raise RuntimeError("down")

    bot._classify_images = broken
    asyncio.run(bot.on_message(_post(1, 10)))
    assert "deleted" in log and "softban" not in log and len(channel.cards) == 1


@pytest.mark.parametrize("who", ["mod", "channel_staff"])
def test_a_mod_sharing_the_scam_is_left_alone(scene, who):
    bot, log, channel = scene
    asyncio.run(bot.on_message(_post(1, 10, **{who: True})))
    assert "deleted" not in log and not channel.cards


def test_one_image_with_an_ordinary_link_is_not_scanned(scene):
    bot, log, channel = scene
    asyncio.run(bot.on_message(_post(1, 10, text="https://poe.ninja/builds?q=%20")))
    assert not any(entry.startswith("classified") for entry in log) and "deleted" not in log


def test_every_channel_in_the_run_is_on_one_card(scene):
    bot, _, channel = scene

    async def run():
        await asyncio.gather(*(bot.on_message(_post(i, c)) for i, c in enumerate((10, 20, 30, 20))))

    asyncio.run(run())
    assert len(channel.cards) == 1
    assert all(channel.text().count(f"<#{c}>") == 1 for c in (10, 20, 30))
    saved, = bot.report_store.load_reports()
    assert saved.card["footer"] == channel.cards[0].actions.card["footer"]


def test_adding_a_channel_keeps_what_a_mod_pressed(scene):
    bot, _, channel = scene

    async def run():
        await bot.on_message(_post(1, 10))
        view = channel.cards[0]
        view._save({**view.actions.card, "added": "<@2>: added 1 hash to the denylist"})
        await bot.on_message(_post(2, 20))

    asyncio.run(run())
    assert "added 1 hash" in channel.text() and "<#20>" in channel.text()


def test_a_later_post_the_scan_confirms_settles_the_card(scene):
    bot, _, channel = scene

    async def run():
        _scan_says(bot, False)
        await bot.on_message(_post(1, 10))
        _scan_says(bot, True)
        await bot.on_message(_post(2, 20))

    asyncio.run(run())
    card = channel.cards[0].actions.card
    assert len(channel.cards) == 1 and not card["needs_review"] and "author kicked" in card["outcome"]
