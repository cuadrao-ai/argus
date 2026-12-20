"""Receipt reads act under the sender grant and preserve a refused read as saved."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

from argus.api import whatsapp as module
from argus.domain.ingestion.documents.service import DocumentsService
from argus.domain.ingestion.reconcile.service import ReconciliationService
from argus.domain.ingestion.reconcile.store import InMemoryImportStore


def _documents(owner_id: str):  # noqa: ANN202
    documents = Mock()
    documents.hub.sink = ReconciliationService(
        InMemoryImportStore(), Mock(), lambda: datetime.now(timezone.utc)
    )
    actions = Mock()
    actions.resolve_actor = Mock(return_value=SimpleNamespace(owner_id=owner_id))
    documents.business_actions = actions
    return documents


def test_the_read_binds_to_the_sender_when_storage_belongs_to_another_person(monkeypatch):  # noqa: ANN001
    owner, other = str(uuid4()), str(uuid4())
    scope = module.BusinessSpace(str(uuid4()))
    bound = []
    monkeypatch.setattr(
        "argus.api.business_drafts.bind_to_grant",
        lambda documents, hub, actions, context, capability: (
            bound.append(context) or (documents, None)
        ),
    )
    documents = _documents(other)
    assert DocumentsService.for_sender(documents, owner, scope) is documents
    assert len(bound) == 1
    (actor,) = documents.business_actions.resolve_actor.call_args.args
    assert str(actor.actor_id) == owner
