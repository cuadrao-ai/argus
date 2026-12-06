"""A held WhatsApp file lists in Actividad once it reaches a Business, as an
upload by the member who sent it, however it got there."""

from uuid import UUID

import pytest
from argus.domain.business.activity.queries import read_activity
from argus.domain.business.contracts.activity import ActivityFilters
from argus.domain.business.contracts.authority import TrustedActor
from faker import Faker

from tests import test_whatsapp_adopt_postgres as adopt
from tests import test_whatsapp_held_files_postgres as held

users, pool, desk, actions, sender = (
    adopt.users,
    adopt.pool,
    adopt.desk,
    adopt.actions,
    adopt.sender,
)
reads_finish_inside_the_request = adopt.reads_finish_inside_the_request
pytestmark = adopt.pytestmark


def uploads(sender, actions):
    authority = actions[0].authority
    reader = authority.resolve_actor(
        TrustedActor(
            actor_id=UUID(sender.custodian),
            actor_kind="member",
            space_id=UUID(sender.space),
        )
    )
    page = read_activity(
        authority,
        reader,
        limit=25,
        filters=ActivityFilters(areas=("documents",), groups=("uploads",)),
    )
    return [item for item in page.items if item.action == "receipt_upload"]


@pytest.mark.parametrize("automatic", [False, True], ids=["assignment", "worker"])
def test_a_held_file_lists_once_when_it_reaches_the_business(
    sender, actions, monkeypatch, automatic
):
    name = Faker().name()
    with sender.pool.connection() as db:
        db.execute(
            "update public.profiles set display_name=%s where id=%s", (name, sender.owner)
        )
    row = adopt.capture(sender)
    if automatic:
        adopt.enable(sender)
        adopt.extract_for_business(sender, monkeypatch)
    assert held.read(sender, row) == "prepared"
    if not automatic:
        # Held privately: no Business holds it, so no Business lists it.
        assert uploads(sender, actions) == []
        adopt.enable(sender)
    assigned = adopt.assign(sender, row)
    adopt.assign(sender, row)

    [listed] = uploads(sender, actions)
    assert (listed.channel, listed.actor.display_name, listed.actor.kind) == (
        "whatsapp",
        name,
        "member",
    )
    assert (listed.object.kind, str(listed.object.id)) == (
        "receipt",
        assigned.connection_id,
    )
