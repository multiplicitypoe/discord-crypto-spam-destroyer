from __future__ import annotations

from typing import Iterable

import discord


def may_add_hashes(member: discord.Member, mod_role_id: int | None, hash_role_ids: Iterable[int] = ()) -> bool:
    """Who may put images on the denylist: /add_hash and the report card's buttons.

    The mod role, any role in hash_role_ids (junior mods, who hold no kick or
    ban permission), or anyone who can kick or ban.
    """
    role_ids = {role.id for role in getattr(member, "roles", [])}
    if mod_role_id and mod_role_id in role_ids:
        return True
    if role_ids.intersection(hash_role_ids):
        return True
    permissions = member.guild_permissions
    return bool(permissions.kick_members or permissions.ban_members)
