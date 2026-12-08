"""One player: the three records kept under a username, read together.

The files stay separate (accounts.json holds password data, solo.json the Almanac, profiles.json the counters), so this is a
view to read from; each store remains the only writer of its own file.
"""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from accounts import AccountStore
from profiles import ProfileStore
from records import Account, Almanac, Profile
from solo import SoloStore


class Player(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, hide_input_in_errors=True)

    account: Account
    almanac: Almanac       # empty for an account that never played solo
    profile: Profile       # empty for an account with nothing counted

    @property
    def name(self) -> str:
        return self.account.name

    @classmethod
    def load(cls, username: str, accounts: AccountStore, solo: SoloStore, profiles: ProfileStore) -> "Player | None":
        """None if there is no such account (or its record is damaged); a damaged Almanac raises, as it does everywhere."""
        account = accounts.stored(username)
        if account is None:
            return None
        return cls(account=account, almanac=solo.stored(username), profile=profiles.stored(username))
