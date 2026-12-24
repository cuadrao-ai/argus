"""The Business decision and wait at each edge are unchanged."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from argus.domain.business.invite_sends import (
    InviteSendCounts,
    InviteSendLimits,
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


def test_personal_limits_are_independent_settings(monkeypatch):
    from argus.domain.business.invite_sends import PersonalInviteSendLimits

    values = PersonalInviteSendLimits()
    assert (values.sends_per_sender, values.sends_per_address, values.sends_per_day) == (10, 5, 50)
    monkeypatch.setenv("CUADRAO_PERSONAL_INVITE_SENDS_PER_SENDER_DAY", "2")
    monkeypatch.setenv("CUADRAO_PERSONAL_INVITE_SENDS_PER_ADDRESS_DAY", "3")
    monkeypatch.setenv("CUADRAO_PERSONAL_INVITE_SENDS_PER_DAY", "4")
    values = PersonalInviteSendLimits()
    assert (values.sends_per_sender, values.sends_per_address, values.sends_per_day) == (2, 3, 4)
    assert InviteSendLimits().model_dump() == {
        "cooldown_seconds": 60, "sends_per_invite": 5, "resends_per_day": 20
    }
