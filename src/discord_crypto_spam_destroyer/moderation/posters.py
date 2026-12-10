from __future__ import annotations

from typing import Any


def responsible_user(message: Any) -> Any | None:
    """The person to hold to account for a message, or None to leave it alone.

    A member's message is theirs. An app a member installed on their own
    account posts as the app, so the message looks like a bot's, but the
    member ran it: Discord records them in interaction_metadata. Members with
    Use External Apps (Helpful and Tool-Developers in the PoE server) can post
    images that way. Server bots, webhooks and anything else automated return
    None.
    """
    author = getattr(message, "author", None)
    if author is None:
        return None
    if not getattr(author, "bot", False):
        return author
    metadata = getattr(message, "interaction_metadata", None)
    is_user_app = getattr(metadata, "is_user_integration", None)
    if metadata is not None and callable(is_user_app) and is_user_app():
        return getattr(metadata, "user", None)
    return None


class PostedBy:
    """A message whose author is the person responsible for it.

    Everything else reads through to the real message, so deleting it, linking
    to it and reporting it behave as usual, while kicks, cooldowns and the
    report card name the member rather than their app.
    """

    def __init__(self, message: Any, author: Any) -> None:
        self._message = message
        self.author = author

    def __getattr__(self, name: str) -> Any:
        return getattr(self._message, name)
