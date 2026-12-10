from __future__ import annotations

from collections import OrderedDict
from typing import Iterable


class SeenImages:
    """Which images on recent messages the bot has already looked at.

    A message can gain images after it is posted: an account's script can post
    plain text and then add the scam images in an edit, which the new-message
    check never sees. Edits also arrive for harmless reasons, such as a link
    preview loading, so an edit is only worth a scan when it brings an image
    this message has not had before.
    """

    def __init__(self, limit: int = 5000) -> None:
        self._limit = limit
        self._seen: OrderedDict[int, set[int]] = OrderedDict()

    def take_new(self, message_id: int, attachment_ids: Iterable[int]) -> bool:
        """Record these images and say whether any were new for this message."""
        ids = set(attachment_ids)
        known = self._seen.get(message_id)
        new = known is None and bool(ids) or (known is not None and bool(ids - known))
        self._seen[message_id] = (known or set()) | ids
        self._seen.move_to_end(message_id)
        while len(self._seen) > self._limit:
            self._seen.popitem(last=False)
        return new
