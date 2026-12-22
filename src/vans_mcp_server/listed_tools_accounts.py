"""Which accounts get the Listed My Tools (ADR 0007).

``MY_TOOLS_DIRECT`` names each account as key kind and user id, divided by commas,
for example ``classroom:1234,personal:42``. Empty or not set: nobody.
"""

from __future__ import annotations

import logging
import os
import re

from vans_mcp_server.device_relay import Owner

logger = logging.getLogger(__name__)

_SETTING = "MY_TOOLS_DIRECT"
_ACCOUNT = re.compile(r"(classroom|personal):([0-9]+)")


class ListedToolsAccounts:
    def __init__(self, accounts: frozenset[tuple[str, int]]) -> None:
        self._accounts = accounts

    @classmethod
    def from_env(cls) -> ListedToolsAccounts:
        accounts = set()
        for entry in (os.environ.get(_SETTING) or "").split(","):
            entry = entry.strip()
            if not entry:
                continue
            account = _ACCOUNT.fullmatch(entry)
            if account is None:
                # A typing error must not stop the service for a whole class.
                logger.warning(
                    "%s: ignored %r; use classroom:<id> or personal:<id>", _SETTING, entry
                )
                continue
            accounts.add((account[1], int(account[2])))
        return cls(frozenset(accounts))

    def include(self, owner: Owner | None) -> bool:
        """An account on the list counts in each of its Class Sessions."""
        return owner is not None and (owner.kind, owner.user_id) in self._accounts
