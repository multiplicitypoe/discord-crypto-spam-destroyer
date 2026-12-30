from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Awaitable, Callable

import discord
from discord import app_commands

from discord_crypto_spam_destroyer.config import ResolvedSettings, Settings, load_settings, resolve_settings
from discord_crypto_spam_destroyer.models import VisionResult
from discord_crypto_spam_destroyer.utils.image import DownloadedImage
from discord_crypto_spam_destroyer.discord_ui.mod_report import (
    HashActions,
    ReportCard,
    attachment_names,
    build_files,
    card_text,
    describe_action,
    describe_outcome,
    posted_line,
    suggested_next_step,
)
from discord_crypto_spam_destroyer.discord_ui.report_store import ReportRecord, ReportStore
from discord_crypto_spam_destroyer.hashes.phash import compute_phash_or_none, compute_phashes
from discord_crypto_spam_destroyer.hashes.store import FileHashStore, is_degenerate_phash, match_hashes
from discord_crypto_spam_destroyer.moderation.actions import apply_high_action, safe_delete
from discord_crypto_spam_destroyer.moderation.decision import decision_from_result
from discord_crypto_spam_destroyer.moderation.disguised_links import disguised_link_host
from discord_crypto_spam_destroyer.moderation.whitelist import is_channel_in_list
from discord_crypto_spam_destroyer.moderation.permissions import may_add_hashes
from discord_crypto_spam_destroyer.moderation.seen_images import SeenImages
from discord_crypto_spam_destroyer.moderation.posters import PostedBy, responsible_user
from discord_crypto_spam_destroyer.moderation.recent_images import RecentImagePosts
from discord_crypto_spam_destroyer.moderation.gating import min_images_for_channel, select_images
from discord_crypto_spam_destroyer.utils.image import image_attachments, read_attachment, to_data_url
from discord_crypto_spam_destroyer.vision.openai_client import classify_images

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("discord_crypto_spam_destroyer")

# A 2 MB PNG takes about 0.15s to decode on a Raspberry Pi 4 and a cold start
# can take several times that. The old 2s limit for the whole post dropped
# posts entirely, so the limit is now per image and generous, and an image that
# hits it still goes to the OpenAI scan.
HASH_TIMEOUT_S = 5.0


def _is_known(phash: str | None, known_bad: set[str]) -> bool:
    return bool(phash) and phash in known_bad and not is_degenerate_phash(phash)


class _Timing:
    """Seconds from the moment a post had its images: when it was made, or the edit that added them."""

    def __init__(self, message_id: int, received: float, edited_at: datetime | None = None) -> None:
        self.posted = discord.utils.snowflake_time(message_id).timestamp()
        # A link preview loading is an edit event too, but has no edit time.
        self.edited = edited_at is not None
        self.start = edited_at.timestamp() if edited_at is not None else self.posted
        self.received = received
        self.matched: float | None = None
        self.deleted: float | None = None

    def describe(self) -> str:
        parts = [f"received +{self.received - self.start:.2f}s"]
        if self.matched is not None:
            parts.append(f"detected +{self.matched - self.start:.2f}s")
        if self.deleted is not None:
            parts.append(f"deleted +{self.deleted - self.start:.2f}s")
        if self.edited:
            parts.append(f"edited {self.start - self.posted:.2f}s after posting")
        return ", ".join(parts)


class _ReportedRun:
    """One account's removed posts in a row, which share a single report card."""

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.last = time.monotonic()
        self.posts: dict[int, discord.Message] = {}
        self.view: ReportCard | None = None
        self.sent: discord.Message | None = None

    def posted_line(self) -> str:
        posts = [self.posts[message_id] for message_id in sorted(self.posts)]
        return posted_line([post.channel for post in posts], posts[0].created_at)


# A post this long after an account's last one starts a new run.
RUN_WINDOW_S = 120.0

# How far back to look for posts missed while the bot was offline.
CATCH_UP_MINUTES = 15


class CryptoSpamBot(discord.Client):
    def __init__(self, settings: Settings) -> None:
        intents = discord.Intents.default()
        intents.message_content = True
        intents.guilds = True
        super().__init__(intents=intents)
        self.settings = settings
        self.hash_store = FileHashStore(
            Path(settings.known_bad_hash_path), Path(settings.default_bad_hash_path)
        )
        self.tree = app_commands.CommandTree(self)
        self._report_cooldown: dict[tuple[int, int], float] = {}
        self._reported_runs: dict[tuple[int, int], _ReportedRun] = {}
        self._action_cooldown: dict[tuple[int, int], float] = {}
        self._action_locks: dict[tuple[int, int], asyncio.Lock] = {}
        self._settings_cache: dict[int, ResolvedSettings] = {}
        self._missing_mod_channel_warned: set[int] = set()
        self.report_store = ReportStore(Path("data") / "report_store.json")
        self.seen_images = SeenImages()
        self.recent_images = RecentImagePosts()

    async def on_ready(self) -> None:
        logger.info("Logged in as %s", self.user)
        await self._validate_guild_settings()
        await self._register_commands()
        await self._restore_persistent_views()
        asyncio.create_task(self._catch_up())

    async def _catch_up(self) -> None:
        """Scan image posts made in the full-scan channels while the bot was away.

        A restart or a gateway session that could not be resumed drops every
        post made in the gap, and a deploy takes two or three minutes. Posts
        already looked at are skipped.
        """
        since = discord.utils.utcnow() - timedelta(minutes=CATCH_UP_MINUTES)
        checked = 0
        for guild in self.guilds:
            for channel_id in self._get_resolved_settings(guild.id).full_scan_channels:
                channel = guild.get_channel(channel_id)
                if channel is None or not hasattr(channel, "history"):
                    continue
                try:
                    async for message in channel.history(after=since, limit=50, oldest_first=True):
                        await self._handle(message, only_if_new=True)
                        checked += 1
                except (discord.Forbidden, discord.HTTPException):
                    logger.warning("Catch-up could not read channel %s", channel_id)
        logger.info("Catch-up looked at %s posts from the last %s minutes", checked, CATCH_UP_MINUTES)

    async def on_message(self, message: discord.Message) -> None:
        await self._handle(message)

    async def on_raw_message_edit(self, payload: discord.RawMessageUpdateEvent) -> None:
        # Images can arrive after a post is made: an image link once Discord has
        # unfurled it, or files a script adds in an edit.
        await self._handle(payload.message, only_if_new=True, edit=payload)

    def _as_posted(self, message: discord.Message):
        """The message with its responsible member as author, or None to ignore it."""
        if not getattr(message, "guild", None):
            return None
        person = responsible_user(message)
        me = getattr(getattr(self, "_connection", None), "user", None)
        if person is None or (me is not None and person.id == me.id):
            return None
        return message if person is message.author else PostedBy(message, person)

    async def _handle(
        self,
        message: discord.Message,
        only_if_new: bool = False,
        edit: discord.RawMessageUpdateEvent | None = None,
    ) -> None:
        posted = self._as_posted(message)
        if posted is None:
            return
        attachments = image_attachments(posted)
        # Recorded even when there are none, so images added later count as new.
        new = self.seen_images.take_new(posted.id, (a.id for a in attachments))
        if not attachments or (only_if_new and not new):
            return
        if edit is not None:
            logger.info("Message %s gained images after it was posted; scanning it", posted.id)
        if posted is not message:
            logger.info("Message %s was posted by an app %s ran", posted.id, posted.author.id)
        await self._process_message(posted, edit=edit)

    def _log_catch(
        self, message_id: int, how: str, timing: _Timing, edit: discord.RawMessageUpdateEvent | None
    ) -> None:
        logger.info("Message %s timing (%s): %s", message_id, how, timing.describe())
        if edit is not None:
            # What the post said first might give these away before the images arrive.
            before = edit.cached_message
            logger.info(
                "Message %s text before the edit: %s",
                message_id,
                "not cached" if before is None else repr(before.content),
            )

    async def _process_message(
        self,
        message: discord.Message,
        force_scan: bool = False,
        edit: discord.RawMessageUpdateEvent | None = None,
    ) -> None:
        attachments = image_attachments(message)
        if not attachments:
            return

        handler_start = time.monotonic()
        timing = _Timing(
            message.id, received=time.time(), edited_at=edit.message.edited_at if edit is not None else None
        )
        if message.guild is None:
            logger.info("Message %s missing guild before processing", message.id)
            return
        guild = message.guild
        settings = self._get_resolved_settings(guild.id)

        # --- Resolve channel hierarchy once for both lists ---
        channel = message.channel
        parent_id = getattr(channel, "parent_id", None)
        try:
            cat_id: int | None = channel.category_id  # type: ignore[union-attr]
        except Exception:
            cat_id = None

        # Ignorelist: skip entirely (no scanning)
        if settings.channel_ignorelist:
            ignore_match = is_channel_in_list(channel.id, parent_id, cat_id, settings.channel_ignorelist)
            if ignore_match is not None:
                if settings.debug_logs:
                    logger.info("Message %s skipped: channel ignored (matched %s)", message.id, ignore_match)
                return

        if settings.role_ignorelist:
            author_role_ids = {role.id for role in getattr(message.author, "roles", [])}
            if author_role_ids.intersection(settings.role_ignorelist):
                if settings.debug_logs:
                    logger.info("Message %s skipped: author %s has ignored role", message.id, message.author.id)
                return

        # Allowlist: scan + report only (suppress delete/kick/ban)
        is_allowlisted = False
        if settings.channel_allowlist:
            allow_match = is_channel_in_list(channel.id, parent_id, cat_id, settings.channel_allowlist)
            if allow_match is not None:
                is_allowlisted = True
                if settings.debug_logs:
                    logger.info("Message %s allowlisted (matched %s): scan only", message.id, allow_match)

        if not is_allowlisted and settings.role_allowlist:
            author_role_ids = {role.id for role in getattr(message.author, "roles", [])}
            if author_role_ids.intersection(settings.role_allowlist):
                is_allowlisted = True
                if settings.debug_logs:
                    logger.info("Message %s author %s has allowlisted role: scan only", message.id, message.author.id)

        # Full-scan channel: the OpenAI scan runs on every image post here, not
        # only on posts with MIN_IMAGE_COUNT or more images. Hash checks run
        # everywhere regardless.
        min_images = min_images_for_channel(
            settings.min_image_count, channel.id, parent_id, cat_id, settings.full_scan_channels
        )
        if settings.debug_logs and min_images != settings.min_image_count:
            logger.info("Message %s is in a full-scan channel: scanning from %s image", message.id, min_images)

        if settings.message_processing_delay_s > 0:
            delay_start = time.monotonic()
            await asyncio.sleep(settings.message_processing_delay_s)
            if settings.debug_logs:
                logger.info(
                    "Message %s processing delay took %.2fs",
                    message.id,
                    time.monotonic() - delay_start,
                )
            try:
                refetched = await message.channel.fetch_message(message.id)
                # Keep the member responsible for an app's post as its author.
                message = PostedBy(refetched, message.author) if isinstance(message, PostedBy) else refetched
            except discord.NotFound:
                logger.info("Message %s was deleted before processing", message.id)
                return
            except discord.Forbidden:
                logger.info("Message %s became inaccessible before processing", message.id)
                return
            except discord.HTTPException:
                logger.exception("Message %s could not be fetched before processing", message.id)
                return

            if message.guild is None:
                logger.info("Message %s missing guild after delay", message.id)
                return

            attachments = image_attachments(message)
            if not attachments:
                return

        if settings.debug_logs:
            logger.info(
                "Message %s in #%s: %s attachments (%s images)",
                message.id,
                getattr(message.channel, "name", "unknown"),
                len(message.attachments),
                len(attachments),
            )
        # Every image is fetched and hashed at once, and the post is actioned as
        # soon as any one of them matches. Waiting for the whole post first made
        # the slowest download decide how long a known scam stayed visible.
        targets = attachments[: settings.max_images_to_analyze]
        known_bad = self.hash_store.load()
        fetches = [asyncio.create_task(self._fetch_and_hash(a, settings)) for a in targets]
        early_action: asyncio.Task[tuple[bool, str, str]] | None = None
        pending: set[asyncio.Task] = set(fetches)
        while pending:
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            if early_action is not None or is_allowlisted:
                continue
            if any(_is_known(task.result()[1], known_bad) for task in done):
                timing.matched = time.time()
                early_action = asyncio.create_task(
                    self._act_on_hash_match(message, guild, settings, timing)
                )

        results = [task.result() for task in fetches]
        downloaded = [image for image, _ in results if image is not None]
        phashes = [phash for image, phash in results if image is not None and phash]
        if settings.debug_logs:
            logger.info(
                "Message %s fetched and hashed %s/%s images in %.2fs",
                message.id,
                len(downloaded),
                len(targets),
                time.monotonic() - handler_start,
            )

        if not downloaded:
            # Always logged: a post with images that is never scanned should not
            # vanish from the log.
            logger.warning(
                "Message %s skipped: could not download any of %s images (channel %s, author %s)",
                message.id,
                len(targets),
                getattr(message.channel, "id", None),
                message.author.id,
            )
            return

        match = match_hashes(phashes, known_bad)
        if match.matched:
            logger.info(
                "Message %s matched known bad hashes (%d of %d images known, %d new)",
                message.id,
                len(match.matched_hashes),
                len(phashes),
                len(match.unmatched_hashes),
            )
            if is_allowlisted:
                delete_result = False
                action_result = "report only (allowlisted)"
                author_roles = await self._format_author_roles(guild, message.author)
            else:
                if early_action is None:
                    timing.matched = timing.matched or time.time()
                    early_action = asyncio.create_task(
                        self._act_on_hash_match(message, guild, settings, timing)
                    )
                delete_result, author_roles, action_result = await early_action
            logger.info(
                "Message %s action outcome: %s",
                message.id,
                self._format_action_taken(delete_result, action_result),
            )
            self._log_catch(message.id, "hash", timing, edit)

            known = len(match.matched_hashes)
            await self._report(
                message,
                settings,
                downloaded=downloaded,
                all_hashes=phashes,
                reason=(
                    f"Known scam image: {known} of {len(phashes)} "
                    f"{'image is' if len(phashes) == 1 else 'images are'} on the denylist"
                ),
                deleted=delete_result,
                action_result=action_result,
                timing=timing,
                # The rest of the post is usually not on the list yet, so
                # leave the button available for those images too.
                allow_hash_add=bool(match.unmatched_hashes),
                needs_review=False,
                author_roles=author_roles,
            )
            return

        # No hash is not a reason to stop: an image whose hash timed out or
        # could not be computed still goes to the OpenAI scan below.

        # A link that hides its site is enough to remove the post. The scan still
        # runs, and only decides whether the author is kicked.
        link_host = disguised_link_host(message)
        if link_host is not None and await self._is_moderator(message, settings):
            link_host = None
        delete_result: bool | None = None
        if link_host is not None:
            logger.info("Message %s has a disguised link to %s", message.id, link_host)
            timing.matched = time.time()
            if is_allowlisted:
                delete_result = False
            else:
                delete_result = await safe_delete(message)
                timing.deleted = time.time()
            self._log_catch(message.id, "disguised link", timing, edit)

        selection = select_images(
            [a.url for a in attachments],
            min_images,
            settings.max_images_to_analyze,
        )
        burst_key = (guild.id, message.author.id)
        recent_total, recent_channels = self.recent_images.record(
            burst_key, message, len(attachments), time.monotonic()
        )
        if selection.qualifies or force_scan or link_host is not None:
            self.recent_images.mark_scanned(burst_key, message.id)
        elif (
            settings.split_post_min_channels > 0
            and recent_total >= settings.min_image_count
            and recent_channels >= settings.split_post_min_channels
        ):
            # A post split into single images: scan the whole run.
            earlier = [m for m in self.recent_images.claim_unscanned(burst_key) if m.id != message.id]
            logger.info(
                "Message %s: author %s posted %s images across %s channels in recent posts; scanning this one and %s earlier",
                message.id,
                message.author.id,
                recent_total,
                recent_channels,
                len(earlier),
            )
            for previous in earlier:
                asyncio.create_task(self._process_message(previous, force_scan=True))
        else:
            if settings.debug_logs:
                logger.info(
                    "Message %s skipped: need %s images, got %s",
                    message.id,
                    min_images,
                    selection.total_images,
                )
            return

        vision_result = await self._scan(message.id, settings, downloaded)
        decision = None
        if vision_result is not None:
            logger.info(
                "Message %s vision result: scam=%s confidence=%.2f",
                message.id,
                vision_result.is_crypto_scam,
                vision_result.confidence,
            )
            decision = decision_from_result(
                vision_result,
                settings.confidence_high,
                settings.confidence_medium,
            )
        flagged = decision is not None and decision.is_scam
        if not flagged and link_host is None:
            if settings.debug_logs and decision is not None:
                logger.info("Message %s not flagged: %s", message.id, decision.reason)
            return

        if link_host is None:
            timing.matched = time.time()
            if is_allowlisted:
                delete_result = False
            else:
                delete_result = await safe_delete(message)
                timing.deleted = time.time()
            self._log_catch(message.id, "vision", timing, edit)
        author_roles = await self._format_author_roles(guild, message.author)

        high = flagged and decision.confidence_band.value == "high"
        action_result = None
        if is_allowlisted:
            action_result = "report only (allowlisted)" if high else None
        elif high:
            action_result = await self._apply_high_action_with_mod_check(
                guild,
                message.author,
                confidence=vision_result.confidence,
                reason="High confidence crypto scam",
                settings=settings,
            )
        elif link_host is not None:
            action_result = "author not kicked"
        logger.info(
            "Message %s action outcome: %s",
            message.id,
            self._format_action_taken(bool(delete_result), action_result),
        )

        if high and not settings.report_high:
            return
        if not high and link_host is None and settings.action_medium == "delete_only" and not is_allowlisted:
            if settings.debug_logs:
                logger.info("Message %s deleted without report", message.id)
            return

        reasons = []
        if link_host is not None:
            reasons.append(f"Disguised link to `{link_host}`")
        if flagged:
            reasons.append("Flagged by the OpenAI scan: " + ("; ".join(vision_result.reasons) or "no reason given"))
        elif vision_result is not None:
            reasons.append("The OpenAI scan didn't flag the image")
        else:
            reasons.append("The image wasn't scanned")
        await self._report(
            message,
            settings,
            downloaded=downloaded,
            all_hashes=phashes,
            reason="\n".join(reasons),
            deleted=bool(delete_result),
            action_result=action_result,
            timing=timing,
            allow_hash_add=True,
            needs_review=not high,
            author_roles=author_roles,
        )

    async def _scan(
        self, message_id: int, settings: ResolvedSettings, downloaded: list[DownloadedImage]
    ) -> VisionResult | None:
        """The OpenAI verdict, or None when the scan is off or failed."""
        if settings.hash_only_mode or not settings.openai_api_key:
            if settings.debug_logs:
                logger.info(
                    "Message %s not scanned: %s",
                    message_id,
                    "hash-only mode" if settings.hash_only_mode else "OPENAI_API_KEY not set",
                )
            return None
        started = time.monotonic()
        try:
            result = await self._classify_images(message_id, settings, downloaded)
        except Exception:
            logger.exception("OpenAI vision classification failed")
            return None
        if settings.debug_logs:
            logger.info("Message %s vision classification took %.2fs", message_id, time.monotonic() - started)
        return result

    async def _is_moderator(self, message: discord.Message, settings: ResolvedSettings) -> bool:
        """Mods paste and forward scams to each other, links included.

        Manage Messages in the channel counts too: a server can give its staff
        that per channel and nothing server-wide.
        """
        member = message.author
        if not hasattr(member, "guild_permissions"):
            member = await self._get_member(message.guild, member.id)
        if member is None:
            return False
        if may_add_hashes(member, settings.mod_role_id, settings.hash_role_ids):
            return True
        return bool(message.channel.permissions_for(member).manage_messages)

    async def _fetch_and_hash(
        self,
        attachment: discord.Attachment,
        settings: ResolvedSettings,
    ) -> tuple[DownloadedImage | None, str | None]:
        """Download one attachment and hash it. Never raises."""
        try:
            image = await read_attachment(
                attachment,
                settings.max_image_bytes,
                settings.download_timeout_s,
            )
        except Exception:
            logger.exception("Attachment %s could not be downloaded", getattr(attachment, "url", "?"))
            return None, None
        if image is None:
            return None, None
        try:
            phash = await asyncio.wait_for(
                asyncio.to_thread(compute_phash_or_none, image.data),
                timeout=HASH_TIMEOUT_S,
            )
        except asyncio.TimeoutError:
            logger.warning("Hashing %s timed out; it can still be scanned", image.filename)
            phash = None
        return image, phash

    async def _act_on_hash_match(
        self,
        message: discord.Message,
        guild: discord.Guild,
        settings: ResolvedSettings,
        timing: "_Timing",
    ) -> tuple[bool, str, str]:
        async def delete() -> bool:
            deleted = await safe_delete(message)
            timing.deleted = time.time()
            return deleted

        return await self._delete_capture_roles_then_act(
            delete=delete,
            capture_roles=lambda: self._format_author_roles(guild, message.author),
            act=lambda: self._apply_high_action_with_mod_check(
                guild,
                message.author,
                confidence=1.0,
                reason="Known bad crypto scam hash",
                settings=settings,
            ),
        )

    async def _classify_images(
        self,
        message_id: int,
        settings: ResolvedSettings,
        downloaded: list[DownloadedImage],
    ) -> VisionResult:
        best_scam: VisionResult | None = None
        best_non_scam: VisionResult | None = None
        total = len(downloaded)
        api_key = settings.openai_api_key
        if not api_key:
            raise RuntimeError("OPENAI_API_KEY not set")
        if settings.parallel_image_classification:
            prepared: list[tuple[str, dict[str, object]]] = []
            for index, image in enumerate(downloaded, start=1):
                data_url, byte_size, content_type, width, height, quality = to_data_url(
                    image,
                    settings.openai_max_image_dim,
                )
                image_meta: dict[str, object] = {
                    "w": width,
                    "h": height,
                    "bytes": byte_size,
                    "format": content_type,
                }
                if quality is not None:
                    image_meta["quality"] = quality
                prepared.append((data_url, image_meta))
                if settings.debug_logs:
                    logger.info(
                        "Message %s image %s/%s prepared for OpenAI: %s bytes (%s, detail=%s, size=%sx%s, quality=%s)",
                        message_id,
                        index,
                        total,
                        byte_size,
                        content_type,
                        settings.openai_image_detail,
                        width,
                        height,
                        quality,
                    )
            # Each image is its own request, and the first confident scam
            # verdict ends the wait. The remaining requests still finish in
            # their threads, but nothing waits on them.
            tasks = [
                asyncio.create_task(
                    asyncio.to_thread(
                        classify_images,
                        api_key,
                        settings.openai_model,
                        [data_url],
                        settings.openai_image_detail,
                        [image_meta],
                        settings.debug_logs,
                    )
                )
                for data_url, image_meta in prepared
            ]
            pending_scans: set[asyncio.Task] = set(tasks)
            while pending_scans:
                done, pending_scans = await asyncio.wait(
                    pending_scans, return_when=asyncio.FIRST_COMPLETED
                )
                for task in done:
                    try:
                        result = task.result()
                    except Exception:
                        logger.exception("OpenAI request failed for one image of message %s", message_id)
                        continue
                    if result.is_crypto_scam:
                        if result.confidence >= settings.confidence_high:
                            for other in pending_scans:
                                other.cancel()
                            return result
                        if best_scam is None or result.confidence > best_scam.confidence:
                            best_scam = result
                    else:
                        if best_non_scam is None or result.confidence > best_non_scam.confidence:
                            best_non_scam = result
        else:
            for index, image in enumerate(downloaded, start=1):
                data_url, byte_size, content_type, width, height, quality = to_data_url(
                    image,
                    settings.openai_max_image_dim,
                )
                image_meta: dict[str, object] = {
                    "w": width,
                    "h": height,
                    "bytes": byte_size,
                    "format": content_type,
                }
                if quality is not None:
                    image_meta["quality"] = quality
                if settings.debug_logs:
                    logger.info(
                        "Classifying image %s/%s for message %s",
                        index,
                        total,
                        message_id,
                    )
                    logger.info(
                        "Message %s image %s/%s prepared for OpenAI: %s bytes (%s, detail=%s, size=%sx%s, quality=%s)",
                        message_id,
                        index,
                        total,
                        byte_size,
                        content_type,
                        settings.openai_image_detail,
                        width,
                        height,
                        quality,
                    )
                image_start = time.monotonic()
                result = await asyncio.to_thread(
                    classify_images,
                    api_key,
                    settings.openai_model,
                    [data_url],
                    settings.openai_image_detail,
                    [image_meta],
                    settings.debug_logs,
                )
                if settings.debug_logs:
                    logger.info(
                        "Message %s image %s/%s OpenAI took %.2fs",
                        message_id,
                        index,
                        total,
                        time.monotonic() - image_start,
                    )
                if result.is_crypto_scam:
                    if best_scam is None or result.confidence > best_scam.confidence:
                        best_scam = result
                    if result.confidence >= settings.confidence_high:
                        if settings.debug_logs:
                            logger.info(
                                "Message %s early exit: high confidence scam on image %s/%s",
                                message_id,
                                index,
                                total,
                            )
                        return result
                else:
                    if best_non_scam is None or result.confidence > best_non_scam.confidence:
                        best_non_scam = result
        if best_scam:
            return best_scam
        if best_non_scam:
            return best_non_scam
        raise RuntimeError("No images available for classification")

    async def _report(
        self,
        message: discord.Message,
        settings: ResolvedSettings,
        *,
        action_result: str | None,
        needs_review: bool,
        **details,
    ) -> None:
        """Post a report card, or add this post's channel to the card its run already has."""
        key = (message.guild.id, message.author.id)
        now = time.monotonic()
        for idle in [k for k, r in self._reported_runs.items() if now - r.last > RUN_WINDOW_S]:
            del self._reported_runs[idle]
        run = self._reported_runs.setdefault(key, _ReportedRun())
        run.last = now
        async with run.lock:
            if self._report_allowed(message.guild.id, message.author.id, settings):
                run.posts = {message.id: message}
                await self._send_report(
                    message, run, action_result=action_result, needs_review=needs_review, **details
                )
                logger.info("Report sent for message %s", message.id)
                return
            if run.view is None or run.sent is None:
                return
            run.posts[message.id] = message
            card = run.view.actions.card
            changes = {}
            if card["footer"] != run.posted_line():
                changes["footer"] = run.posted_line()
            if card["needs_review"] and not needs_review:
                # A later post in the run settled it.
                action = describe_action(action_result)
                changes |= {
                    "needs_review": False,
                    "reason": details["reason"],
                    "suggestion": suggested_next_step(run.view.actions.new_hashes or 0, False),
                    "outcome": " · ".join(filter(None, [card["outcome"].split(" · ")[0], action])),
                }
            if not changes:
                return
            try:
                await run.view.amend(run.sent, changes)
            except discord.HTTPException:
                logger.exception("Report card %s could not be updated", run.sent.id)

    async def _send_report(
        self,
        message: discord.Message,
        run: _ReportedRun,
        *,
        downloaded: list[DownloadedImage],
        all_hashes: list[str],
        reason: str,
        deleted: bool,
        action_result: str | None,
        timing: _Timing,
        allow_hash_add: bool,
        needs_review: bool,
        author_roles: str,
    ) -> None:
        settings = self._get_resolved_settings(message.guild.id)
        channel = await self._resolve_mod_channel(message.guild, settings)
        if channel is None:
            await self._warn_missing_mod_channel(message.guild, settings)
            return
        # What is left to do, worked out from the state rather than fixed at the
        # call site, so a card never says "nothing to do" while images are
        # still missing from the denylist.
        try:
            known = self.hash_store.load()
        except Exception:
            known = set()
        new_hash_count = (
            len({phash for phash in all_hashes if phash not in known}) if allow_hash_add else 0
        )
        removed_after = timing.deleted - timing.start if timing.deleted is not None else None
        card = card_text(
            message,
            message.author,
            author_roles,
            reason=reason,
            suggestion=suggested_next_step(new_hash_count, needs_review),
            outcome=describe_outcome(deleted, removed_after, action_result, edited=timing.edited),
            deleted=deleted,
            needs_review=needs_review,
            footer=run.posted_line(),
        )
        actions = HashActions(
            hash_store=self.hash_store,
            all_hashes=list(all_hashes),
            mod_role_id=settings.mod_role_id,
            report_store=self.report_store,
            new_hashes=new_hash_count,
            hash_role_ids=settings.hash_role_ids,
        )
        view = ReportCard(
            card,
            [f"attachment://{name}" for name in attachment_names(downloaded)],
            actions,
        )
        sent_message = await channel.send(view=view, files=build_files(downloaded))
        record = ReportRecord(
            message_id=sent_message.id,
            channel_id=channel.id,
            guild_id=message.guild.id,
            author_id=message.author.id,
            mod_role_id=settings.mod_role_id,
            allow_hash_add=allow_hash_add,
            all_hashes=list(all_hashes),
            created_at=time.time(),
            card=card,
        )
        self.report_store.save_report(record)
        actions.record = record
        run.view, run.sent = view, sent_message

    async def _register_commands(self) -> None:
        command = app_commands.Command(
            name="add_hash",
            description="Add an image hash to the denylist.",
            callback=self._add_hash_command,
        )
        self.tree.add_command(command)
        await self.tree.sync()

    async def _add_hash_command(
        self,
        interaction: discord.Interaction,
        image: discord.Attachment,
    ) -> None:
        if not interaction.guild:
            await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
            return
        settings = self._get_resolved_settings(interaction.guild.id)
        if not interaction.user or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Permission check failed.", ephemeral=True)
            return
        if not may_add_hashes(interaction.user, settings.mod_role_id, settings.hash_role_ids):
            await interaction.response.send_message("Only mods can add hashes.", ephemeral=True)
            return
        mod_channel = await self._resolve_mod_channel(interaction.guild, settings)
        if not mod_channel:
            await self._warn_missing_mod_channel(interaction.guild, settings)
            await interaction.response.send_message("Mod channel not found.", ephemeral=True)
            return
        downloaded = await read_attachment(image, settings.max_image_bytes, settings.download_timeout_s)
        if not downloaded:
            await interaction.response.send_message("Failed to read image.", ephemeral=True)
            return
        phashes = compute_phashes([downloaded.data])
        if not phashes:
            await interaction.response.send_message("No hash generated from image.", ephemeral=True)
            return
        unique_hashes: list[str] = []
        seen: set[str] = set()
        for phash in phashes:
            if phash in seen:
                continue
            unique_hashes.append(phash)
            seen.add(phash)
        existing = self.hash_store.load()
        new_hashes = [phash for phash in unique_hashes if phash not in existing]
        already_known = [phash for phash in unique_hashes if phash in existing]
        for phash in new_hashes:
            self.hash_store.add(phash)
        added = len(new_hashes)
        already_count = len(already_known)
        added_label = "hash" if added == 1 else "hashes"
        if added == 0:
            result_detail = f"Hashes already known ({already_count})."
        elif already_count:
            result_detail = f"Added {added} {added_label} ({already_count} already known)."
        else:
            result_detail = f"Added {added} {added_label}."
        actor = interaction.user.mention if interaction.user else "Unknown"
        actor_id = interaction.user.id if interaction.user else "unknown"
        channel = interaction.channel
        if isinstance(channel, discord.abc.GuildChannel):
            source_channel = channel.mention
        else:
            source_channel = "Unknown channel"
        embed = discord.Embed(title="Manual hash add", color=discord.Color.red())
        embed.add_field(name="Added by", value=f"{actor} ({actor_id})", inline=False)
        embed.add_field(name="Source", value=source_channel, inline=False)
        embed.add_field(name="Image", value=f"{image.filename}\n{image.url}", inline=False)
        embed.add_field(name="Hashes", value=", ".join(unique_hashes), inline=False)
        embed.add_field(name="Result", value=result_detail, inline=False)
        embed.set_image(url=image.url)
        await mod_channel.send(embed=embed)
        await interaction.response.send_message(
            f"{result_detail} Logged to {mod_channel.mention}.",
        )

    async def _resolve_mod_channel(
        self,
        guild: discord.Guild,
        settings: ResolvedSettings,
    ) -> discord.TextChannel | None:
        if not settings.mod_channel:
            return None
        if settings.mod_channel.isdigit():
            channel = guild.get_channel(int(settings.mod_channel))
            if isinstance(channel, discord.TextChannel):
                return channel
            return None
        for channel in guild.text_channels:
            if channel.name == settings.mod_channel:
                return channel
        return None

    async def _warn_missing_mod_channel(
        self,
        guild: discord.Guild,
        settings: ResolvedSettings,
    ) -> None:
        if guild.id in self._missing_mod_channel_warned:
            return
        logger.info("Mod channel is not configured for guild %s", guild.id)
        self._missing_mod_channel_warned.add(guild.id)
        channel = await self._select_fallback_channel(guild)
        if not channel:
            return
        role_mention = f"<@&{settings.mod_role_id}> " if settings.mod_role_id else ""
        await channel.send(
            f"{role_mention}Mod channel is not configured for this server. "
            "Set MOD_CHANNEL or a per-guild mod_channel in the multi-server config."
        )

    async def _select_fallback_channel(
        self,
        guild: discord.Guild,
    ) -> discord.TextChannel | None:
        me = guild.me
        if me is None:
            return None
        if guild.system_channel and guild.system_channel.permissions_for(me).send_messages:
            return guild.system_channel
        for channel in guild.text_channels:
            if channel.permissions_for(me).send_messages:
                return channel
        return None

    async def _apply_high_action_with_mod_check(
        self,
        guild: discord.Guild,
        author: discord.abc.User,
        confidence: float,
        reason: str,
        settings: ResolvedSettings,
    ) -> str:
        if settings.action_high == "report_only":
            return "report only"
        if settings.mod_role_id:
            member = await self._get_member(guild, author.id)
            if member and any(role.id == settings.mod_role_id for role in member.roles):
                return "no kick (author is Mod)"
        action = settings.action_high
        cooldown = settings.action_cooldown_s
        if action in {"kick", "ban", "softban"} and cooldown > 0:
            key = (guild.id, author.id)
            lock = self._action_locks.get(key)
            if lock is None:
                lock = asyncio.Lock()
                self._action_locks[key] = lock
            async with lock:
                now = time.monotonic()
                last = self._action_cooldown.get(key)
                if last and now - last < cooldown:
                    return f"no {action} (cooldown)"
                success = await apply_high_action(
                    guild,
                    author.id,
                    action,
                    reason,
                    softban_delete_days=settings.softban_delete_days,
                )
                if success:
                    self._action_cooldown[key] = time.monotonic()
        else:
            success = await apply_high_action(
                guild,
                author.id,
                action,
                reason,
                softban_delete_days=settings.softban_delete_days,
            )
        if not success:
            return "kick failed"
        if action == "softban":
            return "softban"
        if action == "ban":
            return "ban"
        return "kick"

    def _format_action_taken(self, deleted: bool, action_result: str | None) -> str:
        actions = ["deleted" if deleted else "not deleted"]
        if action_result:
            actions.append(action_result)
        return ", ".join(actions)

    def _report_allowed(self, guild_id: int, user_id: int, settings: ResolvedSettings) -> bool:
        cooldown = settings.report_cooldown_s
        if cooldown <= 0:
            return True
        now = time.monotonic()
        key = (guild_id, user_id)
        last = self._report_cooldown.get(key)
        if last and now - last < cooldown:
            return False
        self._report_cooldown[key] = now
        return True

    async def _get_member(self, guild: discord.Guild, user_id: int) -> discord.Member | None:
        member = guild.get_member(user_id)
        if member:
            return member
        try:
            return await guild.fetch_member(user_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            return None

    async def _fetch_channel(self, channel_id: int) -> discord.TextChannel | None:
        channel = self.get_channel(channel_id)
        if isinstance(channel, discord.TextChannel):
            return channel
        try:
            fetched = await self.fetch_channel(channel_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            return None
        return fetched if isinstance(fetched, discord.TextChannel) else None

    async def _restore_persistent_views(self) -> None:
        ttl_s = self.settings.report_store_ttl_hours * 3600
        self.report_store.prune(ttl_s)
        records = self.report_store.load_reports()
        restored = 0
        for record in records:
            channel = await self._fetch_channel(record.channel_id)
            if not channel or record.card is None:
                self.report_store.delete_report(record.message_id)
                continue
            try:
                await channel.fetch_message(record.message_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                self.report_store.delete_report(record.message_id)
                continue
            actions = HashActions(
                hash_store=self.hash_store,
                all_hashes=list(record.all_hashes),
                mod_role_id=record.mod_role_id,
                report_store=self.report_store,
                record=record,
                hash_role_ids=self._get_resolved_settings(record.guild_id).hash_role_ids,
            )
            # The view only routes the button press; the card is redrawn from
            # the clicked message, so no images are needed here.
            self.add_view(ReportCard(record.card, [], actions), message_id=record.message_id)
            restored += 1
        if restored:
            logger.info("Restored %s report views", restored)

    def _get_resolved_settings(self, guild_id: int) -> ResolvedSettings:
        cached = self._settings_cache.get(guild_id)
        if cached:
            return cached
        resolved = resolve_settings(self.settings, guild_id)
        self._settings_cache[guild_id] = resolved
        return resolved

    async def _validate_guild_settings(self) -> None:
        missing: list[str] = []
        for guild in self.guilds:
            resolved = self._get_resolved_settings(guild.id)
            missing_fields: list[str] = []
            if not resolved.mod_channel:
                missing_fields.append("MOD_CHANNEL")
            if not resolved.mod_role_id:
                missing_fields.append("MOD_ROLE_ID")
            if missing_fields:
                missing.append(f"{guild.id} ({', '.join(missing_fields)})")
            for channel_id in resolved.full_scan_channels:
                if guild.get_channel(channel_id) is None and guild.get_thread(channel_id) is None:
                    logger.warning(
                        "Guild %s: full-scan channel %s was not found; check FULL_SCAN_CHANNELS",
                        guild.id,
                        channel_id,
                    )
                else:
                    logger.info(
                        "Guild %s: scanning every image post in channel %s (no minimum image count)",
                        guild.id,
                        channel_id,
                    )
        if missing:
            missing_ids = ", ".join(missing)
            logger.error("Missing required settings for guild(s): %s", missing_ids)
            await self.close()
            raise RuntimeError("Missing required settings for guild(s): " + missing_ids)

    async def _delete_capture_roles_then_act(
        self,
        *,
        delete: Callable[[], Awaitable[bool]],
        capture_roles: Callable[[], Awaitable[str]],
        act: Callable[[], Awaitable[str]],
    ) -> tuple[bool, str, str]:
        """Look up the author's roles before acting, never after.

        A kick, ban, or softban removes the author from the guild. A role
        lookup that runs after one of those genuinely finds nothing -- it's
        not a permissions problem, the member is just gone -- which is why
        report cards for auto-actioned posts were showing "(roles unknown)".
        """
        delete_result = await delete()
        author_roles = await capture_roles()
        action_result = await act()
        return delete_result, author_roles, action_result

    async def _format_author_roles(self, guild: discord.Guild, author: discord.abc.User) -> str:
        member = await self._get_member(guild, author.id)
        if not member:
            return "(roles unknown)"
        roles = [role.name for role in member.roles if role.name != "@everyone"]
        if not roles:
            return "(no roles)"
        return f"({', '.join(roles)})"


def main() -> None:
    settings = load_settings()
    bot = CryptoSpamBot(settings)
    bot.run(settings.discord_token)


if __name__ == "__main__":
    main()
