"""Junior mods can add hashes; ordinary members still can't.

Junior mods hold neither the mod role nor kick or ban permission, so /add_hash
refused them and a senior mod had to add every hash on their behalf.
"""
from types import SimpleNamespace

from discord_crypto_spam_destroyer.moderation.permissions import may_add_hashes

MOD, JUNIOR, MEMBER = 410676614674907136, 579063710941708289, 1


def _member(*role_ids: int, kick: bool = False) -> SimpleNamespace:
    return SimpleNamespace(
        roles=[SimpleNamespace(id=r) for r in role_ids],
        guild_permissions=SimpleNamespace(kick_members=kick, ban_members=False),
    )


def test_a_junior_mod_listed_in_hash_roles_can_add() -> None:
    assert may_add_hashes(_member(MEMBER, JUNIOR), MOD, (JUNIOR,))


def test_an_ordinary_member_cannot() -> None:
    assert not may_add_hashes(_member(MEMBER), MOD, (JUNIOR,))


def test_mods_and_anyone_who_can_kick_still_can() -> None:
    assert may_add_hashes(_member(MOD), MOD, ())
    assert may_add_hashes(_member(MEMBER, kick=True), MOD, ())
