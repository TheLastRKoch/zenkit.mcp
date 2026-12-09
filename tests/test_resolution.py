"""Unit tests for list, column, category, stage, and filter resolution."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from dates import parse_zone
from resolution import (
    FilterPredicate,
    ListSchema,
    ResolutionError,
    resolve_list_reference,
)

TITLE_UUID = "11111111-1111-4111-8111-111111111111"
DUE_UUID = "22222222-2222-4222-8222-222222222222"
STAGE_UUID = "33333333-3333-4333-8333-333333333333"
TAGS_UUID = "44444444-4444-4444-8444-444444444444"


def element(
    uuid: str,
    name: str,
    data_type: str,
    *,
    role: str | None = None,
    categories: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    business: dict[str, Any] = {data_type: []}
    if categories is not None:
        business["categories"] = categories
    return {
        "id": hash(uuid) % 10000,
        "uuid": uuid,
        "name": name,
        "dataType": data_type,
        "resourceRole": role,
        "businessData": business,
    }


def schema(*, duplicate_text: bool = False) -> ListSchema:
    elements = [
        element(TITLE_UUID, "Title", "text", role="title"),
        element(DUE_UUID, "Due", "date"),
        element(
            STAGE_UUID,
            "Stage",
            "categories",
            categories=[
                {"id": 1, "name": "Todo"},
                {"id": 2, "name": "Doing"},
                {"id": 3, "name": "Done"},
            ],
        ),
        element(
            TAGS_UUID,
            "Tags",
            "categories",
            categories=[
                {"id": 10, "name": "Security & Compliance"},
                {"id": 11, "name": "Backend"},
            ],
        ),
    ]
    if duplicate_text:
        elements.append(element("55555555-5555-4555-8555-555555555555", "Title", "text"))
    return ListSchema.from_payload({"id": 42, "name": "Sprint"}, elements)


LISTS = [
    {"id": 42, "name": "Sprint", "shortId": "sprint-1", "workspace_name": "Work"},
    {"id": 43, "name": "Sprint", "shortId": "sprint-2", "workspace_name": "Home"},
    {"id": 44, "name": "Backlog", "shortId": "backlog-1", "workspace_name": "Work"},
]


def test_list_resolves_by_name_short_id_and_id() -> None:
    assert resolve_list_reference("Backlog", LISTS).id == 44
    assert resolve_list_reference("backlog-1", LISTS).id == 44
    assert resolve_list_reference(44, LISTS).id == 44
    assert resolve_list_reference("44", LISTS).id == 44


def test_duplicate_list_name_lists_each_candidate() -> None:
    with pytest.raises(ResolutionError) as excinfo:
        resolve_list_reference("Sprint", LISTS)

    message = str(excinfo.value)
    assert "sprint-1" in message
    assert "sprint-2" in message
    assert "Work" in message and "Home" in message


def test_unknown_list_lists_available_names() -> None:
    with pytest.raises(ResolutionError, match="Backlog") as excinfo:
        resolve_list_reference("Missing", LISTS)

    assert "Backlog" in str(excinfo.value)


def test_column_resolves_by_name_and_raw_key() -> None:
    current = schema()
    assert current.resolve_column("due").field_key == f"{DUE_UUID}_date"
    assert current.resolve_column(f"{DUE_UUID}_date").name == "Due"
    assert current.resolve_column("  Title  ").field_key == f"{TITLE_UUID}_text"


def test_duplicate_column_name_names_both_uuids() -> None:
    current = schema(duplicate_text=True)
    with pytest.raises(ResolutionError) as excinfo:
        current.resolve_column("Title")

    message = str(excinfo.value)
    assert TITLE_UUID in message
    assert TITLE_UUID.replace("1", "5") in message


def test_unknown_column_lists_valid_names() -> None:
    with pytest.raises(ResolutionError) as excinfo:
        schema().resolve_column("Tiitle")

    message = str(excinfo.value)
    assert 'fields["Tiitle"]' in message
    assert "Due" in message and "Stage" in message
    assert "Traceback" not in message


def test_categories_resolve_single_and_multiple_names() -> None:
    current = schema()
    tags = current.resolve_column("Tags")
    assert current.resolve_categories(tags, "Security & Compliance") == [10]
    assert current.resolve_categories(tags, ["Backend", "Security & Compliance"]) == [11, 10]
    assert current.resolve_categories(tags, [11, "Backend"]) == [11, 11]


def test_unknown_category_lists_valid_names() -> None:
    current = schema()
    tags = current.resolve_column("Tags")
    with pytest.raises(ResolutionError, match="Backend") as excinfo:
        current.resolve_categories(tags, "Security")

    assert "Security & Compliance" in str(excinfo.value)


def test_category_names_rejected_on_non_category_column() -> None:
    current = schema()
    due = current.resolve_column("Due")
    with pytest.raises(ResolutionError, match="categories") as excinfo:
        current.resolve_categories(due, "Anything")

    assert "Tags" in str(excinfo.value)


def test_stage_resolves_and_can_target_an_explicit_column() -> None:
    current = schema()
    column, value = current.resolve_stage("Doing")
    assert column.name == "Stage"
    assert value == [2]
    column, value = current.resolve_stage("Backend", column_name="Tags")
    assert column.name == "Tags"
    assert value == [11]


def test_unknown_stage_lists_valid_stages() -> None:
    with pytest.raises(ResolutionError, match="Todo") as excinfo:
        schema().resolve_stage("Blocked")

    message = str(excinfo.value)
    assert "Doing" in message and "Done" in message


def test_omitted_stage_resolves_to_nothing() -> None:
    assert schema().resolve_stage(None) == (None, None)


def test_credentials_in_error_paths_are_redacted() -> None:
    secret = "super-secret-value"
    error = ResolutionError("fields.api_key", secret, ["a", "b"])
    assert secret not in str(error)
    assert "[redacted]" in str(error)


def test_filter_validates_and_matches_text_and_dates() -> None:
    current = schema()
    zone = parse_zone("UTC")
    predicate = FilterPredicate.parse(
        current,
        {"Title": {"contains": "api"}, "Due": {"on": "2026-12-09"}},
        zone=zone,
    )

    assert predicate.matches(
        {
            f"{TITLE_UUID}_text": "Testing API",
            f"{DUE_UUID}_date": int(datetime(2026, 12, 9, tzinfo=UTC).timestamp()),
        }
    )
    assert not predicate.matches({f"{TITLE_UUID}_text": "Unrelated"})
    assert [term["text"] for term in predicate.upstream_terms()] == ["api"]


def test_filter_rejects_unknown_column_operator_and_value_shape() -> None:
    current = schema()
    zone = parse_zone("UTC")

    with pytest.raises(ResolutionError, match="Tiitle"):
        FilterPredicate.parse(current, {"Tiitle": {"contains": "x"}}, zone=zone)

    with pytest.raises(ResolutionError, match="greater"):
        FilterPredicate.parse(current, {"Title": {"greater_than": "x"}}, zone=zone)

    with pytest.raises(ResolutionError, match="between"):
        FilterPredicate.parse(current, {"Due": {"between": ["today"]}}, zone=zone)


def test_filter_translates_supported_text_condition() -> None:
    current = schema()
    predicate = FilterPredicate.parse(
        current, {"Title": {"contains": "Hello"}}, zone=parse_zone("UTC")
    )

    upstream = predicate.to_upstream()
    assert upstream == {
        "AND": {
            "TERMS": [
                {
                    "elementId": current.resolve_column("Title").id,
                    "modus": "contains",
                    "text": "Hello",
                }
            ]
        }
    }


def test_equality_filter_stays_client_side_for_case_insensitivity() -> None:
    predicate = FilterPredicate.parse(
        schema(), {"Title": {"equals": "Hello"}}, zone=parse_zone("UTC")
    )

    assert predicate.upstream_terms() == []
    assert predicate.to_upstream() is None


def test_filter_matches_categories_numbers_and_checked() -> None:
    current = schema()
    zone = parse_zone("UTC")
    condition = FilterPredicate.parse(current, {"Tags": {"has_any": ["Backend"]}}, zone=zone)
    assert condition.matches({f"{TAGS_UUID}_categories": [11, 12]})
    assert not condition.matches({f"{TAGS_UUID}_categories": [10]})


def _category_element(**overrides: Any) -> dict[str, Any]:
    element = {
        "id": 9001,
        "uuid": "99999999-9999-4999-8999-999999999999",
        "name": "Tags",
        "dataType": None,
        "resourceRole": "tags",
        "elementData": {"predefinedCategories": []},
        "businessData": {"categories": [], "categories_sort": []},
    }
    element.update(overrides)
    return element


def test_element_data_predefined_categories_take_precedence() -> None:
    element = _category_element(
        elementData={
            "predefinedCategories": [
                {"id": 3, "name": "Third", "sortOrder": 2},
                {"id": 1, "name": "First", "sortOrder": 0},
            ]
        },
        businessData={
            "categories_sort": [{"id": 99, "name": "Other", "sortOrder": 0}],
            "categories": [99],
        },
    )
    current = ListSchema.from_payload({"id": 1, "name": "Sprint"}, [element])

    assert [category.name for category in current.categories_columns[0].categories] == [
        "First",
        "Third",
    ]


def test_categories_sort_is_used_when_element_data_is_missing() -> None:
    element = _category_element(
        elementData={},
        businessData={
            "categories_sort": [
                {"id": 2, "name": "Second", "sortOrder": 1},
                {"id": 1, "name": "First", "sortOrder": 0},
            ],
            "categories": [1, 2],
        },
    )
    current = ListSchema.from_payload({"id": 1, "name": "Sprint"}, [element])

    assert [category.name for category in current.categories_columns[0].categories] == [
        "First",
        "Second",
    ]


def test_category_ids_fall_back_when_only_categories_are_present() -> None:
    element = _category_element(
        elementData={}, businessData={"categories": [10, 11], "categories_sort": []}
    )
    current = ListSchema.from_payload({"id": 1, "name": "Sprint"}, [element])

    assert [category.id for category in current.categories_columns[0].categories] == [10, 11]


def test_archived_and_deprecated_categories_are_excluded_from_names() -> None:
    element = _category_element(
        elementData={
            "predefinedCategories": [
                {"id": 1, "name": "Active", "sortOrder": 0},
                {"id": 2, "name": "Archived", "sortOrder": 1, "isArchived": True},
                {"id": 3, "name": "Deprecated", "sortOrder": 2, "deprecated_at": "2026-01-01"},
            ]
        }
    )
    current = ListSchema.from_payload({"id": 1, "name": "Sprint"}, [element])
    tags = current.categories_columns[0]

    assert tags.category_names() == ["Active"]
    assert current.resolve_categories(tags, "Active") == [1]
    with pytest.raises(ResolutionError, match="Active"):
        current.resolve_categories(tags, "Archived")
    assert current.resolve_categories(tags, 2) == [2]


def test_duplicate_category_ids_are_collapsed() -> None:
    element = _category_element(
        elementData={
            "predefinedCategories": [
                {"id": 1, "name": "First", "sortOrder": 0},
                {"id": 1, "name": "Duplicate", "sortOrder": 1},
            ]
        }
    )
    current = ListSchema.from_payload({"id": 1, "name": "Sprint"}, [element])

    assert len(current.categories_columns[0].categories) == 1
    assert current.categories_columns[0].categories[0].name == "First"


def test_recorded_work_element_category_counts() -> None:
    from tests.test_tools import work_category_elements

    current = ListSchema.from_payload(
        {"id": 3931055, "name": "Work"},
        work_category_elements(),
    )
    counts = {
        column.name: len([item for item in column.categories if not item.is_archived])
        for column in current.categories_columns
    }

    assert counts == {"Stage": 2, "Tags": 14, "Project": 7, "Priority": 4}
    assert all(
        category.name != "Archived Tag"
        for column in current.categories_columns
        for category in column.categories
        if not category.is_archived
    )
