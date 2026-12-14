import json
from importlib.resources import files
from uuid import uuid4

import pytest
from argus.api.business_schemas import (
    RenameBusinessSpace,
    SaveBusinessName,
    StartBusinessSpace,
)
from argus.api.business_workspace import CreateAdditionalBusiness
from argus.domain.business.access import InMemoryAccessStore
from argus.domain.business.fiscal_profile import FiscalProfileChange
from argus.domain.business.space_name import MAX_NAME_LENGTH, business_name
from argus.domain.business.spaces import InMemorySpaceStore
from argus.domain.business.workspace import SaveWorkspace


def test_name_limit_matches_the_shared_file() -> None:
    limits = json.loads(files("cuadrao_shared").joinpath("business_name.json").read_text("utf-8"))
    assert MAX_NAME_LENGTH == limits["max_length"]


def _memory() -> tuple[InMemorySpaceStore, str]:
    access = InMemoryAccessStore()
    store = InMemorySpaceStore(access)
    actor = str(uuid4())
    first, _ = store.create(actor, "First")
    access.ensure_owner_grant(first.id, actor)
    return store, actor


def _created(name: str) -> str:
    return InMemorySpaceStore().create(str(uuid4()), name)[0].name


def _created_additional(name: str) -> str:
    store, actor = _memory()
    return store.create_additional(actor, name, "DO", "key")[0].name


def _renamed(name: str) -> str:
    store, actor = _memory()
    return store.rename(actor, name).name


ENTRIES = {
    "rule": business_name,
    "rename": lambda name: RenameBusinessSpace(name=name).name,
    "save_name": lambda name: SaveBusinessName(space_id=uuid4(), name=name).name,
    "start": lambda name: StartBusinessSpace(name=name).name,
    "create_additional": lambda name: CreateAdditionalBusiness(
        name=name, country="DO"
    ).name,
    "save_workspace": lambda name: SaveWorkspace(expected_revision=0, name=name).name,
    "fiscal_profile": lambda name: FiscalProfileChange(
        name=name, previous_name=None, tax_id=None, previous_tax_id=None
    ).name,
    "memory_create": _created,
    "memory_create_additional": _created_additional,
    "memory_rename": _renamed,
}


@pytest.fixture(params=ENTRIES.values(), ids=ENTRIES.keys())
def entry(request):
    return request.param


def test_every_entry_trims_a_name_and_takes_the_longest_one(entry):
    longest = "n" * MAX_NAME_LENGTH
    assert entry(f"  {longest}\t") == longest
    assert entry(" Colmado La Esquina ") == "Colmado La Esquina"


@pytest.mark.parametrize("name", ["", " \t ", "n" * (MAX_NAME_LENGTH + 1)])
def test_every_entry_refuses_a_blank_or_too_long_name(entry, name):
    with pytest.raises(ValueError):
        entry(name)
