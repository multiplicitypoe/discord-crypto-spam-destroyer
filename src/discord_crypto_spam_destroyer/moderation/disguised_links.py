from __future__ import annotations

import re
from typing import Any
from urllib.parse import unquote

# Discord ignores line breaks inside <...>, so scams break the address up there.
_BRACKETED = re.compile(r"<([^<>]*)>")
_ENCODED_HOST = re.compile(r"https?:/+([^/?#\s<>()\[\]]*%[0-9a-f]{2}[^/?#\s<>()\[\]]*)", re.I)


def disguised_link_host(message: Any) -> str | None:
    """The real site behind a link whose site name is percent-encoded, if the post has one.

    <h\\nttps:///%65%78...> opens example.com while showing nobody where it goes.
    Browsers and share buttons never write a site name that way. In 21.9 million
    PoE server messages every link like this was a crypto scam. Percent codes
    later in a link (a path or search) are ordinary and don't count.
    """
    for carrier in (message, *(getattr(message, "message_snapshots", None) or [])):
        text = getattr(carrier, "content", None) or ""
        if "%" not in text:
            continue
        joined = ["".join(inner.split()) for inner in _BRACKETED.findall(text)]
        for candidate in (*joined, text):
            found = _ENCODED_HOST.search(candidate)
            if found:
                return re.sub(r"[\s`]", "", unquote(found.group(1))).lower()[:100]
    return None
