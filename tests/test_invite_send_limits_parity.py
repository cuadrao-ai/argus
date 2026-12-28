"""The decision and wait at each edge of the Business and personal limits."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from argus.domain.business.invite_sends import (
    InviteSendCounts,
    InviteSendLimits,
    PersonalInviteSendCounts,
    PersonalInviteSendLimits,
    PersonalSendRefusal,
    send_refusal,
)

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)
QUIET = InviteSendCounts(0, None, 0, 0, 0, NOW)


@pytest.mark.parametrize(("resend", "counts", "answer"), [
    (False, {"invite_sends": 4}, None),
    (False, {"invite_sends": 5}, ("business_invite_send_cap_reached", 0)),
    (True, {"invite_sends": 5}, ("business_invite_send_cap_reached", 0)),
    (True, {"business_sends_today": 99}, None),
    (True, {"business_sends_today": 100}, ("business_invite_daily_cap_reached", 0)),
    (False, {"business_sends_today": 100}, ("business_invite_daily_cap_reached", 0)),
    (True, {"business_resends_today": 19}, None),
    (True, {"business_resends_today": 20}, ("business_invite_daily_cap_reached", 0)),
    (False, {"business_resends_today": 20}, None),
    (True, {"address_sends_today": 4}, None),
    (True, {"address_sends_today": 5}, ("business_invite_send_cap_reached", 0)),
    (False, {"address_sends_today": 5}, ("business_invite_send_cap_reached", 0)),
    (True, {"last_sent_at": NOW - timedelta(seconds=60)}, None),
    (True, {"last_sent_at": NOW - timedelta(seconds=59, microseconds=900000)}, ("business_invite_resend_cooldown", 1)),
    (True, {"last_sent_at": NOW}, ("business_invite_resend_cooldown", 60)),
    (False, {"last_sent_at": NOW}, None),
    (True, {"invite_sends": 5, "business_sends_today": 100}, ("business_invite_send_cap_reached", 0)),
    (True, {"business_sends_today": 100, "address_sends_today": 5}, ("business_invite_daily_cap_reached", 0)),
    (True, {"business_resends_today": 20, "address_sends_today": 5}, ("business_invite_daily_cap_reached", 0)),
])
def test_business_limit_edge_decision_matches_original(resend, counts, answer):
    assert send_refusal(replace(QUIET, **counts), InviteSendLimits(), resend=resend) == answer


@pytest.mark.parametrize(("sender", "address", "total", "answer"), [
    (9, 4, 49, None),
    (10, 4, 49, (PersonalSendRefusal.SENDER, 0)),
    (9, 5, 49, (PersonalSendRefusal.ADDRESS, 0)),
    (9, 4, 50, (PersonalSendRefusal.DAILY, 0)),
])
def test_personal_limits_refuse_the_send_after_the_last_one(sender, address, total, answer):
    counts = PersonalInviteSendCounts(sender, address, total)
    assert send_refusal(counts, PersonalInviteSendLimits()) == answer
