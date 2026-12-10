from __future__ import annotations

from typing import Any, Hashable


class RecentImagePosts:
    """Images each account posted in the last couple of minutes, in any channel.

    Outside the full-scan channels a post needs MIN_IMAGE_COUNT images to be
    scanned, so a scam split into single-image posts never qualified. Counted
    per account across posts, it does, and every post in the run is scanned.
    The caller decides how many different channels the run must span.
    """

    def __init__(self, window_s: float = 120.0) -> None:
        self._window_s = window_s
        # key -> {message_id: [posted_at, message, image_count, scanned, channel_id]}
        self._posts: dict[Hashable, dict[int, list[Any]]] = {}

    def record(self, key: Hashable, message: Any, image_count: int, now: float) -> tuple[int, int]:
        """Note a post; return the account's images and channels in the window."""
        posts = self._posts.setdefault(key, {})
        for message_id in [mid for mid, entry in posts.items() if now - entry[0] > self._window_s]:
            del posts[message_id]
        if message.id in posts:
            posts[message.id][1] = message
        else:
            posts[message.id] = [now, message, image_count, False, getattr(getattr(message, "channel", None), "id", None)]
        self._forget_idle(now)
        return sum(entry[2] for entry in posts.values()), len({entry[4] for entry in posts.values()})

    def mark_scanned(self, key: Hashable, message_id: int) -> None:
        entry = self._posts.get(key, {}).get(message_id)
        if entry is not None:
            entry[3] = True

    def claim_unscanned(self, key: Hashable) -> list[Any]:
        """The account's posts in the window not yet scanned, marked as scanned now."""
        claimed = []
        for entry in self._posts.get(key, {}).values():
            if not entry[3]:
                entry[3] = True
                claimed.append(entry[1])
        return claimed

    def _forget_idle(self, now: float) -> None:
        for key in [k for k, posts in self._posts.items() if not posts or all(now - e[0] > self._window_s for e in posts.values())]:
            del self._posts[key]
