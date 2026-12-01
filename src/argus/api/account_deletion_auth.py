"""Who may call ``POST /api/v1/account/delete`` (Lane 6).

Every other route refuses a person whose deletion run is in flight: the account
is locked from the run's start until the auth user is gone. This door alone
admits that person, so a retry resumes their own run instead of ending in a 401.
The token and the account are checked the same way as on every route
(``request_identity``); only the door differs.
"""

from __future__ import annotations

from fastapi import Request

from argus.api.dependencies import signed_in_user
from argus.api.request_identity import Door
from argus.api.schemas import User
from argus.api.server_timing import AUTH, timed


def deletion_requester(request: Request) -> User:
    """The signed-in person asking to delete their account, locked or not."""

    with timed(request, AUTH):
        return signed_in_user(request, Door.ACCOUNT_DELETION)
