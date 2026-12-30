"""The report card a moderator sees after the bot acts on a post.

It is an informative card built with Discord's components v2: what was removed,
how fast, why, and the images. "Add hashes" shows when some of the post's
images are not on the denylist yet. Moderators pressed it about 160 times in
seven months. Kick and Ban were never pressed in 933 cards, and Dismiss only
ever marked a card that had nothing left to do, so they are gone.

"False positive" is on every card, before and after Add hashes. It takes the
post's images off the denylist, so the bot stops acting on them, and greys the
card out. Undo puts back the card and exactly the images that press took off.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from datetime import datetime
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


def posted_line(channels: Sequence[object], when: datetime) -> str:
    """Where a run of posts went, each channel once, and when it started."""
    mentions = list(dict.fromkeys(getattr(channel, "mention", "#unknown") for channel in channels))
    return f"Posted in {', '.join(mentions)} {discord.utils.format_dt(when, 'f')}"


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
    footer: str | None = None,
) -> dict:
    """Everything the card says, as plain data, so it can be stored and redrawn."""
    roles = author_roles.strip().removeprefix("(").removesuffix(")")
    return {
        "title": "Crypto scam removed" if deleted else "Possible crypto scam",
        "message_url": message.jump_url,
        "author_line": f"{author.mention} · {author.name} · `{author.id}`",
        "roles": roles,
        "outcome": outcome,
        "reason": reason,
        "suggestion": suggestion,
        "footer": footer or posted_line([message.channel], message.created_at),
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
    """What the card's buttons need to do their job and redraw it."""

    hash_store: FileHashStore
    all_hashes: list[str]
    mod_role_id: int | None
    report_store: ReportStore
    record: ReportRecord | None = None
    new_hashes: int | None = None
    hash_role_ids: tuple[int, ...] = ()
    # The card as it stands now, shared by every redraw of it.
    card: dict | None = None


class ReportCard(ui.LayoutView):
    """The card, drawn from its stored data.

    What mods have pressed is part of that data, so a card looks and works the
    same after a restart: "added" is the line saying who added hashes, and
    "false_positive" is who marked it and which hashes that took off.
    """

    def __init__(self, card: dict, image_urls: Sequence[str], actions: HashActions | None = None) -> None:
        super().__init__(timeout=None)
        self.actions = actions
        if actions is not None:
            actions.card = card
        marked = card.get("false_positive")

        heading = f"### [{_title(card)}]({card['message_url']})\n{card['author_line']}"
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

        lines: list[str] = []
        buttons: list[ui.Button] = []
        if card.get("added"):
            lines.append(f"-# {card['added']}")
        if marked:
            lines.append(f"-# {_marked_line(marked)}")
            buttons.append(self._button("Undo", UNDO_FALSE_POSITIVE_ID, self._undo_false_positive))
        else:
            if card.get("suggestion") and not card.get("added"):
                lines.append(f"**To do:** {card['suggestion']}")
                if actions is not None and actions.new_hashes != 0:
                    label = hash_add_label(actions.new_hashes) if actions.new_hashes else "Add hashes"
                    buttons.append(
                        self._button(label, ADD_HASHES_ID, self._add_hashes, discord.ButtonStyle.primary)
                    )
            buttons.append(self._button("False positive", FALSE_POSITIVE_ID, self._false_positive))
        if actions is None:
            buttons = []
        if lines or buttons:
            children.append(ui.Separator())
        if lines:
            children.append(ui.TextDisplay("\n".join(lines)))
        if buttons:
            children.append(ui.ActionRow(*buttons))

        if marked:
            accent = ACCENT_FALSE_POSITIVE
        elif card.get("needs_review"):
            accent = ACCENT_REVIEW
        else:
            accent = ACCENT_REMOVED
        self.add_item(ui.Container(*children, accent_colour=accent))

    @staticmethod
    def _button(label: str, custom_id: str, callback, style=discord.ButtonStyle.secondary) -> ui.Button:
        button: ui.Button = ui.Button(label=label, style=style, custom_id=custom_id)
        button.callback = callback
        return button

    async def amend(self, sent: discord.Message, changes: dict) -> None:
        """Change what the posted card says, keeping anything mods have pressed on it."""
        # Fetched so the images carry URLs Discord has finished hosting.
        current = await sent.channel.fetch_message(sent.id)
        self._save({**self.actions.card, **changes})
        await current.edit(view=ReportCard(self.actions.card, gallery_urls(current), self.actions))

    @property
    def has_button(self) -> bool:
        return any(isinstance(item, ui.Button) for item in self.walk_children())

    # A second tap can arrive before the card has redrawn, or the redraw can
    # fail. Each press checks the card as it stands, so a repeat only redraws it.
    #
    # The old view is never stopped: the redrawn one can have a button with the
    # same id, and stopping the old one would stop discord.py listening for it.

    async def _add_hashes(self, interaction: discord.Interaction) -> None:
        if self.actions is None or not await _is_mod(interaction, self.actions):
            return
        card = self.actions.card
        if not card.get("added"):
            result = add_new_hashes(self.actions, interaction.user)
            self._save({**card, "added": f"{_mention(interaction)}: {result}"})
        await self._redraw(interaction)

    async def _false_positive(self, interaction: discord.Interaction) -> None:
        if self.actions is None or not await _is_mod(interaction, self.actions):
            return
        card = self.actions.card
        if not card.get("false_positive"):
            removed = self.actions.hash_store.remove(self.actions.all_hashes)
            self._log_press("false positive marked", interaction, removed, "taken off")
            self._save({**card, "false_positive": {"by": _mention(interaction), "removed": removed}})
        await self._redraw(interaction)

    async def _undo_false_positive(self, interaction: discord.Interaction) -> None:
        if self.actions is None or not await _is_mod(interaction, self.actions):
            return
        card = self.actions.card
        marked = card.get("false_positive")
        if marked:
            for phash in marked["removed"]:
                self.actions.hash_store.add(phash)
            self._log_press("false positive undone", interaction, marked["removed"], "put back on")
            self._save({key: value for key, value in card.items() if key != "false_positive"})
        await self._redraw(interaction)

    def _log_press(self, what: str, interaction: discord.Interaction, hashes: Sequence[str], change: str) -> None:
        logger.info(
            "Mod action: %s by %s on report %s (hashes %s the denylist: %s)",
            what,
            interaction.user,
            interaction.message.id if interaction.message else None,
            change,
            ", ".join(hashes) or "none",
        )

    def _save(self, card: dict) -> None:
        self.actions.card = card
        if self.actions.record is not None:
            self.actions.record = replace(self.actions.record, card=card)
            self.actions.report_store.save_report(self.actions.record)

    async def _redraw(self, interaction: discord.Interaction) -> None:
        image_urls = gallery_urls(interaction.message) if interaction.message else []
        await interaction.response.edit_message(view=ReportCard(self.actions.card, image_urls, self.actions))


def _mention(interaction: discord.Interaction) -> str:
    return interaction.user.mention if interaction.user else "Someone"


def _title(card: dict) -> str:
    if not card.get("false_positive"):
        return card["title"]
    return "Not a scam, removed by mistake" if card["title"] == "Crypto scam removed" else "Not a scam"


def _marked_line(marked: dict) -> str:
    line = f"{marked['by']} marked this a false positive"
    count = len(marked["removed"])
    if count:
        line += f" and took {count} {'image' if count == 1 else 'images'} off the denylist"
    return line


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
