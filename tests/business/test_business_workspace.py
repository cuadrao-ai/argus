import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import cuadrao_shared
import pytest
from argus.domain.business.access import InMemoryAccessStore
from argus.domain.business.fiscal_identity import (
    FILER_TAX_ID_LENGTH,
    filer_tax_id,
    normalized_taxpayer_id,
)
from argus.domain.business.spaces import InMemorySpaceStore
from argus.domain.business.workspace import (
    BusinessDetails,
    BusinessDetailsInput,
    SaveWorkspace,
    WorkspaceError,
)
from pydantic import ValidationError


@pytest.mark.parametrize(
    "field,limit",
    [
        ("province", 80),
        ("municipality", 80),
        ("phone", 40),
        ("description", 280),
    ],
)
def test_detail_limits_apply_after_trimming(field, limit):
    assert (
        getattr(BusinessDetails(**{field: " " + "x" * limit + " "}), field) == "x" * limit
    )
    with pytest.raises(ValidationError):
        BusinessDetails(**{field: "x" * (limit + 1)})


def test_the_app_and_the_server_read_each_limit_from_one_shared_file():
    """A field the app lets a person fill is refused by the server one character later."""

    shared = Path(cuadrao_shared.__file__).parent
    limits = json.loads((shared / "business_details_limits.json").read_text("utf-8"))
    email = json.loads((shared / "email_address.json").read_text("utf-8"))
    limits["email"] = email["max_length"]
    assert set(limits) == set(BusinessDetails.model_fields)
    for field, limit in limits.items():
        with pytest.raises(ValidationError):
            BusinessDetails(**{field: "x" * (limit + 1)})
    tax_id = json.loads((shared / "filer_tax_id.json").read_text("utf-8"))
    assert FILER_TAX_ID_LENGTH == tax_id["digits"]
    for length in tax_id["digits"].values():
        zeros, number = "0" * length, "1" + "0" * (length - 1)
        assert re.fullmatch(tax_id["all_zeros"], zeros)
        assert not re.fullmatch(tax_id["all_zeros"], number)
        assert normalized_taxpayer_id(zeros) is None
        assert normalized_taxpayer_id(number) == number
        with pytest.raises(ValueError, match="tax_id_all_zero"):
            filer_tax_id(zeros)
    exports = json.loads((shared.parent / "package.json").read_text("utf-8"))["exports"]
    assert exports["./business-details-limits.json"].endswith(
        "business_details_limits.json"
    )
    assert exports["./email-address.json"].endswith("email_address.json")
    assert exports["./filer-tax-id.json"].endswith("filer_tax_id.json")


@pytest.mark.parametrize(
    "website",
    [
        "javascript:bad",
        "https://user@shop.example",
        "https://@shop.example",
        "https://user:pass@shop.example",
        "http://localhost",
        "https://bad .example",
        "https://shop.example:invalid",
    ],
)
def test_invalid_websites_are_refused(website):
    with pytest.raises(ValidationError) as refused:
        BusinessDetailsInput(website=website)
    assert [error["type"] for error in refused.value.errors()] == [
        "invalid_business_website"
    ]


@pytest.mark.parametrize(
    "email", ["name", "a@host", "a b@host.example", "a@@host.example"]
)
def test_invalid_emails_are_refused(email):
    with pytest.raises(ValidationError) as refused:
        BusinessDetailsInput(email=email)
    assert [error["type"] for error in refused.value.errors()] == [
        "invalid_business_email"
    ]


@pytest.mark.parametrize(
    "typed,saved",
    [
        ("8095550142", "+1 809 555 0142"),
        ("(809) 555-0142", "+1 809 555 0142"),
        ("+1 809-555-0142", "+1 809 555 0142"),
        ("(829) 555-0142", "+1 829 555 0142"),
        (" 849 555 0142 ", "+1 849 555 0142"),
        ("809.555.0142", "+1 809 555 0142"),
        ("1-809-555-0142", "+1 809 555 0142"),
        ("+1 212 555 0100", "+1 212 555 0100"),
        ("2125550100", "+1 212 555 0100"),
        ("", ""),
        ("   ", ""),
    ],
)
def test_dominican_and_united_states_phones_are_saved_in_one_form(typed, saved):
    assert BusinessDetailsInput(phone=typed).phone == saved


@pytest.mark.parametrize(
    "phone,reason",
    [
        ("abc", "empty"),
        ("809-555-014", "length"),
        ("+1 809 555 01420", "length"),
        ("809-155-0142", "format"),
        ("+44 20 7946 0958", "region"),
        ("+34 912 345 678", "region"),
        ("211-555-0142", "region"),
        ("416-555-0142", "region"),
    ],
)
def test_a_refused_phone_carries_its_reason(phone, reason):
    with pytest.raises(ValidationError) as refused:
        BusinessDetailsInput(phone=phone)
    assert [error["type"] for error in refused.value.errors()] == [
        f"invalid_business_phone_{reason}"
    ]


def test_a_phone_saved_before_the_rule_still_reads_and_leaves_other_saves_alone():
    store = InMemorySpaceStore()
    first, _ = store.create("owner", "First")
    store._details[first.id] = BusinessDetails(phone="abc 12")
    assert store.read_workspace("owner", first.id).details.phone == "abc 12"
    saved = store.save_workspace(
        "owner",
        first.id,
        SaveWorkspace(expected_revision=0, details={"website": "colmado.example"}),
        "website",
    )
    assert saved.details.phone == "abc 12"
    assert saved.details.website == "https://colmado.example"


@pytest.mark.parametrize("stored", ["809-555-0142", "8095550142", "+1 809 555 0142"])
def test_a_phone_saved_in_an_older_form_reads_in_the_one_display_form(stored):
    assert BusinessDetails.model_validate({"phone": stored}).phone == "+1 809 555 0142"


def test_memory_concurrent_commands_and_legacy_name_revision():
    access = InMemoryAccessStore()
    store = InMemorySpaceStore(access)
    actor = str(uuid4())
    first, _ = store.create(actor, "First")
    access.ensure_owner_grant(first.id, actor)
    with ThreadPoolExecutor(max_workers=3) as workers:
        results = list(
            workers.map(
                lambda _: store.create_additional(actor, "Second", "DO", "same"), range(6)
            )
        )
    assert sum(created for _, created in results) == 1
    assert len({space.id for space, _ in results}) == 1
    assert store.open_space(actor).id == first.id
    assert len(access.spaces_for(actor)) == 2
    store.rename(actor, "Renamed", first.id)
    assert store.read_workspace(actor, first.id).revision == 1
    with pytest.raises(WorkspaceError, match="business_workspace_stale"):
        store.save_workspace(
            actor, first.id, SaveWorkspace(expected_revision=0, name="Old"), "stale"
        )


def test_noop_save_does_not_advance_revision():
    store = InMemorySpaceStore()
    first, _ = store.create("owner", "First")
    assert (
        store.save_workspace(
            "owner", first.id, SaveWorkspace(expected_revision=0), "empty"
        ).revision
        == 0
    )


def test_identity_geometry_preserves_fit_fill_and_bounded_extreme_aspect():
    import hashlib
    from io import BytesIO

    from argus.domain.business.workspace_images import (
        RENDER_EDGE,
        Crop,
        WorkspaceAsset,
        normalized_source,
        render,
    )
    from argus.domain.profile_images.objects import InMemoryProfileImageObjects
    from PIL import Image

    objects = InMemoryProfileImageObjects()
    for dimensions in [(160, 80), (1, 1280)]:
        content = BytesIO()
        Image.new("RGB", dimensions, "red").save(content, format="PNG")
        source, width, height = normalized_source(content.getvalue(), "image/png")
        asset = WorkspaceAsset(
            str(uuid4()), str(uuid4()), hashlib.sha256(source).hexdigest(), width, height
        )
        objects.put(asset.source_path, source, "image/webp")
        fit, fill = Crop(mode="fit"), Crop(mode="fill")
        render(objects, asset, fit)
        first = objects.read(asset.render_path(fit))
        render(objects, asset, fill)
        assert objects.read(asset.render_path(fit)) == first
        with Image.open(BytesIO(first)) as image:
            assert image.size == (RENDER_EDGE, RENDER_EDGE)
            assert image.convert("RGBA").getpixel((0, 0))[3] == 0
        with Image.open(BytesIO(objects.read(asset.render_path(fill)))) as image:
            assert image.size == (RENDER_EDGE, RENDER_EDGE)
            center = RENDER_EDGE // 2
            assert image.convert("RGBA").getpixel((center, center))[3] == 255
        assert len(first) <= 1024 * 1024


@pytest.mark.parametrize(
    "crop", [{"zoom": 0}, {"zoom": 5}, {"x": 2}, {"y": float("nan")}, {"mode": "stretch"}]
)
def test_invalid_identity_crop_is_refused(crop):
    from argus.domain.business.workspace_images import Crop

    with pytest.raises(ValidationError):
        Crop(**crop)
