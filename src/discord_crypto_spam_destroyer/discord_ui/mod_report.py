"""The report card a moderator sees after the bot acts on a post.

It is an informative card built with Discord's components v2: what was removed,
how fast, why, and the images. "Add hashes" shows when some of the post's
images are not on the denylist yet. Moderators pressed it about 160 times in
seven months. Kick and Ban were never pressed in 933 cards, and Dismiss only
ever marked a card that had nothing left to do, so they are gone.

"False positive" is on every card. The scan once kicked a member for two poe2db
screenshots, and that card still offered to put both on the denylist, where they
would have banned the next person to post them. Pressing it takes the Add hashes
button away and greys the card out. It is easy to press by accident, so the
greyed card has an Undo button that puts the card back as it was.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Sequence

import discord
from discord import ui

from discord_crypto_spam_destroyer.discord_ui.report_store import ReportRecord, ReportStore
from discord_crypto_spam_destroyer.hashes.store import FileHashStore
from discord_crypto_spam_destroyer.moderation.permissions import may_add_hashes
from discord_crypto_spam_destroyer.utils.image import DownloadedImage

logger = logging.getLogger("discord_crypto_spam_destroyer")

ADD_HASHES_ID = "report_add_hashes"
FALSE_POSITIVE_ID = "report_false_positive"
UNDO_FALSE_POSITIVE_ID = "report_undo_false_positive"
CARD_BUTTON_IDS = frozenset({ADD_HASHES_ID, FALSE_POSITIVE_ID, UNDO_FALSE_POSITIVE_ID})
# Buttons on the older embed cards, stripped from them when the bot restarts.
RETIRED_BUTTON_IDS = frozenset({"report_kick", "report_ban", "report_ignore"})

ACCENT_REMOVED = discord.Colour.red()
ACCENT_REVIEW = discord.Colour.orange()
ACCENT_FALSE_POSITIVE = discord.Colour.dark_grey()


def hash_add_label(new_count: int) -> str:
    """What the add button says, with the count, so a moderator knows the size first."""
    if new_count == 1:
        return "Add 1 new hash"
    return f"Add {new_count} new hashes"


def suggested_next_step(new_hashes: int, needs_review: bool) -> str | None:
    """What is left for a moderator to do, or None when nothing is."""
    if new_hashes:
        missing = (
            "the 1 image that isn't on the denylist yet"
            if new_hashes == 1
            else f"the {new_hashes} images that aren't on the denylist yet"
        )
        if needs_review:
            return f"Check this is a scam, then add {missing}"
        return f"Add {missing}"
    if needs_review:
        return "Check this is a scam. Every image is already on the denylist"
    return None


# A softban is a ban and an unban, so for a mod it is a kick that also clears
# their recent messages. The card says what it amounts to.
_ACTIONS = {
    "softban": "author kicked",
    "ban": "author banned",
    "kick": "author kicked",
    "report_only": "reported only",
    "report only": "reported only",
    "report only (allowlisted)": "reported only (allowlisted)",
    "no kick (author is Mod)": "author is a mod, not actioned",
    "kick failed": "action on the author failed",
}


def describe_action(action_result: str | None) -> str | None:
    if not action_result:
        return None
    if action_result.endswith("(cooldown)"):
        return "author already actioned for an earlier post"
    return _ACTIONS.get(action_result, action_result)


def describe_outcome(
    deleted: bool, removed_after_s: float | None, action_result: str | None, edited: bool = False
) -> str:
    if deleted and removed_after_s is not None:
        head = f"Removed **{removed_after_s:.2f}s** after it was {'edited' if edited else 'posted'}"
    elif deleted:
        head = "Removed"
    else:
        head = "**Not removed**"
    action = describe_action(action_result)
    return f"{head} · {action}" if action else head


def card_text(
    message: discord.Message,
    author: discord.abc.User,
    author_roles: str,
    *,
    reason: str,
    suggestion: str | None,
    outcome: str,
    deleted: bool,
    needs_review: bool,
) -> dict:
    """Everything the card says, as plain data, so it can be stored and redrawn."""
    roles = author_roles.strip().removeprefix("(").removesuffix(")")
    channel = getattr(message.channel, "mention", "#unknown")
    return {
        "title": "Crypto scam removed" if deleted else "Possible crypto scam",
        "message_url": message.jump_url,
        "author_line": f"{author.mention} · {author.name} · `{author.id}`",
        "roles": roles,
        "outcome": outcome,
        "reason": reason,
        "suggestion": suggestion,
        "footer": f"Posted in {channel} {discord.utils.format_dt(message.created_at, 'f')}",
        "needs_review": needs_review,
    }


def attachment_names(images: Sequence[DownloadedImage]) -> list[str]:
    """Unique names, since a gallery points at attachments by name and scam posts reuse image.png."""
    names = []
    for index, image in enumerate(images, start=1):
        extension = (image.filename.rsplit(".", 1)[-1] if "." in image.filename else "png").lower()
        names.append(f"image_{index}.{extension}")
    return names


def build_files(images: Sequence[DownloadedImage]) -> list[discord.File]:
    from io import BytesIO

    return [
        discord.File(fp=BytesIO(image.data), filename=name)
        for image, name in zip(images, attachment_names(images))
    ]


@dataclass
class HashActions:
    """What the Add hashes button needs to do its job and redraw the card."""

    hash_store: FileHashStore
    all_hashes: list[str]
    mod_role_id: int | None
    report_store: ReportStore
    record: ReportRecord | None = None
    new_hashes: int | None = None
    hash_role_ids: tuple[int, ...] = ()


class ReportCard(ui.LayoutView):
    def __init__(
        self,
        card: dict,
        image_urls: Sequence[str],
        actions: HashActions | None = None,
        note: str | None = None,
        marked_by: str | None = None,
    ) -> None:
        """marked_by is the mod who called it a false positive; the card is then drawn greyed out with Undo."""
        super().__init__(timeout=None)
        self.card = card  # always the card as first posted, so Undo can put it back
        self.actions = actions
        if marked_by is not None:
            card = false_positive_card(card)
            note = f"-# {marked_by} marked this a false positive. Nothing from it went on the denylist."

        heading = f"### [{card['title']}]({card['message_url']})\n{card['author_line']}"
        if card.get("roles"):
            heading += f"\n-# {card['roles']}"
        # No avatar: on a scam post it is the scammer's, which tells a mod nothing.
        children: list[ui.Item] = [
            ui.TextDisplay(heading),
            ui.TextDisplay(f"{card['outcome']}\n{card['reason']}"),
        ]
        if image_urls:
            children.append(ui.MediaGallery(*(discord.MediaGalleryItem(url) for url in image_urls[:10])))
        children.append(ui.TextDisplay(f"-# {card['footer']}"))

        if note:
            children.append(ui.Separator())
            children.append(ui.TextDisplay(note))
            if marked_by is not None and actions is not None:
                undo: ui.Button = ui.Button(
                    label="Undo", style=discord.ButtonStyle.secondary, custom_id=UNDO_FALSE_POSITIVE_ID
                )
                undo.callback = self._undo_false_positive
                children.append(ui.ActionRow(undo))
        else:
            buttons: list[ui.Button] = []
            if card.get("suggestion"):
                children.append(ui.Separator())
                children.append(ui.TextDisplay(f"**To do:** {card['suggestion']}"))
                if actions is not None and actions.new_hashes != 0:
                    label = hash_add_label(actions.new_hashes) if actions.new_hashes else "Add hashes"
                    add: ui.Button = ui.Button(
                        label=label, style=discord.ButtonStyle.primary, custom_id=ADD_HASHES_ID
                    )
                    add.callback = self._add_hashes
                    buttons.append(add)
            if actions is not None:
                wrong: ui.Button = ui.Button(
                    label="False positive", style=discord.ButtonStyle.secondary, custom_id=FALSE_POSITIVE_ID
                )
                wrong.callback = self._false_positive
                buttons.append(wrong)
            if buttons:
                if not card.get("suggestion"):
                    children.append(ui.Separator())
                children.append(ui.ActionRow(*buttons))

        if card.get("false_positive"):
            accent = ACCENT_FALSE_POSITIVE
        elif card.get("needs_review"):
            accent = ACCENT_REVIEW
        else:
            accent = ACCENT_REMOVED
        self.add_item(ui.Container(*children, accent_colour=accent))

    @property
    def has_button(self) -> bool:
        return any(getattr(item, "custom_id", None) in CARD_BUTTON_IDS for item in self.walk_children())

    async def _add_hashes(self, interaction: discord.Interaction) -> None:
        if self.actions is None or not await _is_mod(interaction, self.actions):
            return
        result = add_new_hashes(self.actions, interaction.user)
        image_urls = gallery_urls(interaction.message) if interaction.message else []
        actor = interaction.user.mention if interaction.user else "Someone"
        redrawn = ReportCard(self.card, image_urls, note=f"-# {actor}: {result}")
        await interaction.response.edit_message(view=redrawn)
        if self.actions.record is not None:
            self.actions.report_store.delete_report(self.actions.record.message_id)
        self.stop()

    async def _false_positive(self, interaction: discord.Interaction) -> None:
        if self.actions is None or not await _is_mod(interaction, self.actions):
            return
        logger.info(
            "Mod action: false positive marked by %s on report %s",
            interaction.user,
            interaction.message.id if interaction.message else None,
        )
        image_urls = gallery_urls(interaction.message) if interaction.message else []
        actor = interaction.user.mention if interaction.user else "Someone"
        # The report stays in the store, so Undo still works after a restart.
        await interaction.response.edit_message(
            view=ReportCard(self.card, image_urls, self.actions, marked_by=actor)
        )
        self.stop()

    async def _undo_false_positive(self, interaction: discord.Interaction) -> None:
        if self.actions is None or not await _is_mod(interaction, self.actions):
            return
        logger.info(
            "Mod action: false positive undone by %s on report %s",
            interaction.user,
            interaction.message.id if interaction.message else None,
        )
        image_urls = gallery_urls(interaction.message) if interaction.message else []
        await interaction.response.edit_message(view=ReportCard(self.card, image_urls, self.actions))
        self.stop()


def false_positive_card(card: dict) -> dict:
    """The card redrawn as a mistake: retitled, greyed out, nothing left to do."""
    title = "Not a scam, removed by mistake" if card.get("title") == "Crypto scam removed" else "Not a scam"
    return {**card, "title": title, "suggestion": None, "needs_review": False, "false_positive": True}


def button_ids(message: discord.Message) -> set[str]:
    """The custom ids of every button on a message, components v2 or not."""
    ids: set[str] = set()

    def walk(components) -> None:
        for component in components or []:
            custom_id = getattr(component, "custom_id", None)
            if custom_id:
                ids.add(custom_id)
            walk(getattr(component, "children", None) or getattr(component, "components", None))

    walk(message.components)
    return ids


class LegacyReportView(discord.ui.View):
    """Keeps Add hashes working on embed cards posted before the redesign.

    Those cards age out of the report store after a week; then this can go.
    """

    def __init__(self, actions: HashActions) -> None:
        super().__init__(timeout=None)
        self.actions = actions

    @discord.ui.button(label="Add hashes", style=discord.ButtonStyle.primary, custom_id=ADD_HASHES_ID)
    async def add_hash_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await _is_mod(interaction, self.actions):
            return
        result = add_new_hashes(self.actions, interaction.user)
        actor = interaction.user.mention if interaction.user else "Someone"
        embed = interaction.message.embeds[0] if interaction.message and interaction.message.embeds else None
        if embed is not None:
            embed.add_field(name="Action taken", value=f"Action by {actor}: {result}", inline=False)
            await interaction.response.edit_message(embed=embed, view=None)
        else:
            await interaction.response.edit_message(view=None)
        if self.actions.record is not None:
            self.actions.report_store.delete_report(self.actions.record.message_id)
        self.stop()


def gallery_urls(message: discord.Message) -> list[str]:
    """The image URLs a card shows.

    A components v2 message folds its uploads into the gallery, so
    message.attachments comes back empty. The URLs are signed, and a message
    fetched for an interaction carries fresh ones.
    """
    urls: list[str] = []

    def walk(components) -> None:
        for component in components or []:
            if isinstance(component, discord.MediaGalleryComponent):
                urls.extend(item.media.url for item in component.items)
            walk(getattr(component, "children", None) or getattr(component, "components", None))

    walk(message.components)
    return urls or [attachment.url for attachment in message.attachments]


def add_new_hashes(actions: HashActions, user: object) -> str:
    existing = actions.hash_store.load()
    new_hashes = list(dict.fromkeys(p for p in actions.all_hashes if p not in existing))
    if not new_hashes:
        logger.info("Mod action: add hashes pressed by %s (no-op)", user)
        return "every image was already on the denylist"
    for phash in new_hashes:
        actions.hash_store.add(phash)
    logger.info("Mod action: add hashes pressed by %s (%s added)", user, len(new_hashes))
    return f"added {len(new_hashes)} {'hash' if len(new_hashes) == 1 else 'hashes'} to the denylist"


async def _is_mod(interaction: discord.Interaction, actions: HashActions) -> bool:
    user = interaction.user
    if not isinstance(user, discord.Member):
        await interaction.response.send_message("Permissions check failed.", ephemeral=True)
        return False
    if may_add_hashes(user, actions.mod_role_id, actions.hash_role_ids):
        return True
    await interaction.response.send_message("Only mods can do this.", ephemeral=True)
    return False
