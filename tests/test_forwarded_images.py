"""A forwarded scam reaches the scan.

Discord keeps a forward's images in message_snapshots and leaves
message.attachments empty. Two four-image casino posts in a full-scan channel
were never scanned or logged, which is what reading message.attachments alone
does to a forward.
"""
from types import SimpleNamespace

from discord_crypto_spam_destroyer.utils.image import image_attachments


def _image(name: str = "image.jpg") -> SimpleNamespace:
    return SimpleNamespace(content_type="image/jpeg", filename=name)


def test_a_forwarded_posts_images_are_found() -> None:
    snapshot = SimpleNamespace(attachments=[_image() for _ in range(4)])
    forward = SimpleNamespace(attachments=[], message_snapshots=[snapshot])
    assert len(image_attachments(forward)) == 4


def test_a_plain_post_still_works() -> None:
    post = SimpleNamespace(attachments=[_image(), _image()], message_snapshots=[])
    assert len(image_attachments(post)) == 2


def test_files_that_are_not_images_are_left_out() -> None:
    text_file = SimpleNamespace(content_type="text/plain", filename="notes.txt")
    post = SimpleNamespace(attachments=[text_file], message_snapshots=[])
    assert image_attachments(post) == []
