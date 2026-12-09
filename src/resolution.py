"""Resolve human-readable Zenkit references and validate filter expressions."""

from __future__ import annotations

import difflib
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from dates import DateResolutionError, epoch_seconds, resolve_date
from tools.common import ENTRY_FIELD_KEY

_CREDENTIAL_NAMES = frozenset({"key", "apikey", "api_key", "token", "secret", "password"})
_CATEGORIES_TYPE = "categories"
_TEXT_OPERATORS = frozenset({"equals", "contains", "starts_with"})
_CATEGORY_OPERATORS = frozenset({"in", "has_any"})
_DATE_OPERATORS = frozenset({"on", "after", "before", "between", "with_time"})
_NUMBER_OPERATORS = frozenset({"eq", "gt", "gte", "lt", "lte"})
_CHECKED_OPERATORS = frozenset({"is"})

FILTER_OPERATORS: dict[str, frozenset[str]] = {
    "text": _TEXT_OPERATORS,
    _CATEGORIES_TYPE: _CATEGORY_OPERATORS,
    "date": _DATE_OPERATORS,
    "number": _NUMBER_OPERATORS,
    "checked": _CHECKED_OPERATORS,
}

FILTER_DOCUMENTATION = (
    "filter maps a column name to one operator object, for example "
    '{"Due": {"on": "today"}, "Title": {"contains": "API"}}.'
)


def _norm(name: Any) -> str:
    return " ".join(str(name).split()).casefold()


def _is_credential_path(path: str) -> bool:
    normalized = re.sub(r"[^a-z0-9]", "", path.lower())
    return any(name in normalized for name in _CREDENTIAL_NAMES)


class ResolutionError(Exception):
    """An unknown or ambiguous reference that must fail before a write."""

    def __init__(
        self,
        path: str,
        value: Any,
        alternatives: Iterable[Any] = (),
        *,
        hint: str | None = None,
    ) -> None:
        self.path = path
        self.value = value
        self.alternatives = [str(item) for item in alternatives]
        self.hint = hint
        super().__init__(self.render())

    def render(self) -> str:
        """Render a client-safe message naming the input and its alternatives."""
        shown = "[redacted]" if _is_credential_path(self.path) else repr(self.value)
        message = f"{self.path} = {shown} is not valid."
        if self.alternatives:
            close = difflib.get_close_matches(str(self.value), self.alternatives, n=3, cutoff=0.5)
            if close:
                message += f" Did you mean {', '.join(repr(item) for item in close)}?"
            message += f" Valid values: {', '.join(repr(item) for item in self.alternatives)}."
        if self.hint:
            message += f" {self.hint}"
        return message


@dataclass(frozen=True)
class Category:
    """A category value declared by a categories column."""

    id: Any
    name: str
    is_archived: bool = False
    sort_order: int = 0


@dataclass(frozen=True)
class Column:
    """A list column and the key Zenkit stores its values under."""

    id: Any
    uuid: str
    name: str
    data_type: str | None
    resource_role: str | None = None
    categories: tuple[Category, ...] = ()

    @property
    def field_key(self) -> str | None:
        """Return the `<uuid>_<dataType>` key, or ``None`` for value-less columns."""
        if not self.data_type:
            return None
        return f"{self.uuid}_{self.data_type}"

    @property
    def is_stage(self) -> bool:
        """Whether the column is the conventional Stage column."""
        return self.data_type == _CATEGORIES_TYPE and _norm(self.name) == "stage"

    def category_names(self) -> list[str]:
        """Return the visible category names in declaration order."""
        return [category.name for category in self.categories if not category.is_archived]


@dataclass(frozen=True)
class ListSchema:
    """The columns, categories, and identity of one Zenkit list."""

    id: Any
    name: str
    short_id: str | None = None
    workspace_id: Any = None
    workspace_name: str | None = None
    columns: tuple[Column, ...] = ()
    cache_meta: dict[str, Any] | None = None

    @classmethod
    def from_payload(cls, list_payload: Mapping[str, Any], elements: Sequence[Any]) -> ListSchema:
        """Build a schema from a list payload and its element definitions."""
        columns = tuple(
            _column_from_element(element)
            for element in elements
            if isinstance(element, Mapping) and element.get("uuid")
        )
        return cls(
            id=list_payload.get("id"),
            name=str(list_payload.get("name") or ""),
            short_id=list_payload.get("shortId") or list_payload.get("short_id"),
            workspace_id=list_payload.get("workspaceId"),
            workspace_name=list_payload.get("workspaceName"),
            columns=columns,
        )

    @property
    def categories_columns(self) -> list[Column]:
        """Return the columns that accept category values."""
        return [column for column in self.columns if column.data_type == _CATEGORIES_TYPE]

    @property
    def date_columns(self) -> list[Column]:
        """Return the columns that store date values."""
        return [column for column in self.columns if column.data_type == "date"]

    def columns_for(self, data_type: str) -> list[Column]:
        """Return columns of a data type."""
        return [column for column in self.columns if column.data_type == data_type]

    def title_column(self) -> Column:
        """Return the column that stores the entry title."""
        for column in self.columns:
            if column.resource_role == "title":
                return column
        for column in self.columns:
            if column.data_type == "text" and _norm(column.name) in {"title", "name"}:
                return column
        texts = self.columns_for("text")
        if len(texts) == 1:
            return texts[0]
        raise ResolutionError(
            "list",
            self.name or self.id,
            [column.name for column in texts],
            hint="The list has no unambiguous title column.",
        )

    def resolve_column(self, reference: str, *, path: str = "fields") -> Column:
        """Resolve a column name or raw field key to its column."""
        if not isinstance(reference, str) or not reference.strip():
            raise ResolutionError(
                f"{path}[{reference!r}]",
                reference,
                [column.name for column in self.columns],
            )
        text = reference.strip()

        exact = [column for column in self.columns if column.field_key == text]
        if len(exact) == 1:
            return exact[0]

        named = [column for column in self.columns if _norm(column.name) == _norm(text)]
        if len(named) == 1:
            return named[0]
        if len(named) > 1:
            raise ResolutionError(
                f'{path}["{reference}"]',
                reference,
                [f"column '{column.name}' (uuid {column.uuid})" for column in named],
                hint="Use the full <element-uuid>_<dataType> key to disambiguate.",
            )

        raise ResolutionError(
            f'{path}["{reference}"]',
            reference,
            [column.name for column in self.columns]
            + [column.field_key for column in self.columns if column.field_key],
        )

    def resolve_categories(self, column: Column, values: Any, *, path: str = "fields") -> Any:
        """Resolve one category name/id or a list of them against ``column``."""
        if values is None:
            return None
        if column.data_type != _CATEGORIES_TYPE:
            raise ResolutionError(
                path,
                column.name,
                [candidate.name for candidate in self.categories_columns],
                hint=(
                    f"Column '{column.name}' is {column.data_type!r}; category names are only "
                    "valid on categories columns."
                ),
            )

        items = values if isinstance(values, (list, tuple)) else [values]
        resolved: list[Any] = []
        for item in items:
            if isinstance(item, Mapping):
                if "id" in item:
                    resolved.append(item["id"])
                    continue
                raise ResolutionError(
                    path, item, column.category_names(), hint="Supply a category name or id."
                )
            if isinstance(item, bool) or not isinstance(item, (str, int)):
                raise ResolutionError(
                    path, item, column.category_names(), hint="Supply a category name or id."
                )

            by_id = [category for category in column.categories if str(category.id) == str(item)]
            if by_id:
                resolved.append(by_id[0].id)
                continue

            named = [
                category
                for category in column.categories
                if not category.is_archived and _norm(category.name) == _norm(item)
            ]
            if len(named) == 1:
                resolved.append(named[0].id)
                continue
            if len(named) > 1:
                raise ResolutionError(
                    f'{path}["{item}"]',
                    item,
                    [f"category '{category.name}' (id {category.id})" for category in named],
                    hint="Use the category id to disambiguate.",
                )
            if isinstance(item, int):
                resolved.append(item)
                continue
            raise ResolutionError(
                f'{path}["{item}"]',
                item,
                column.category_names(),
            )
        return resolved

    def resolve_stage(
        self,
        value: Any,
        *,
        column_name: str | None = None,
        path: str = "stage",
    ) -> tuple[Column | None, Any]:
        """Resolve a stage name for the Stage column or an explicitly named column."""
        if value is None:
            return None, None
        if column_name is not None:
            column = self.resolve_column(column_name, path=path)
        else:
            stages = [column for column in self.columns if column.is_stage]
            if not stages:
                raise ResolutionError(
                    path,
                    value,
                    [column.name for column in self.categories_columns],
                    hint="The list has no column named 'Stage'; name one with stage_column.",
                )
            column = stages[0]
        return column, self.resolve_categories(column, [value], path=path)

    def example_fields(self) -> dict[str, Any]:
        """Return a small example payload using this list's real keys."""
        example: dict[str, Any] = {}
        for column in self.columns:
            if not column.field_key:
                continue
            if column.data_type == "text":
                example[column.field_key] = f"{column.name} example"
            elif column.data_type == _CATEGORIES_TYPE:
                visible = [category for category in column.categories if not category.is_archived]
                example[column.field_key] = [category.name for category in visible[:1]]
            elif column.data_type == "date":
                example[column.field_key] = "today"
        return example


@dataclass(frozen=True)
class ListRef:
    """An accessible list located by id, shortId, or unique name."""

    id: Any
    name: str | None = None
    short_id: str | None = None
    workspace_id: Any = None
    workspace_name: str | None = None


def resolve_list_reference(reference: Any, lists: Sequence[Mapping[str, Any]]) -> ListRef:
    """Resolve a list id, shortId, or unique name to a concrete list."""
    if isinstance(reference, bool) or not isinstance(reference, (int, str)):
        raise ResolutionError(
            "list",
            reference,
            [str(item.get("name")) for item in lists if item.get("name")],
        )
    text = str(reference).strip()
    if not text:
        raise ResolutionError(
            "list", reference, [str(item.get("name")) for item in lists if item.get("name")]
        )

    if isinstance(reference, int) or text.isdigit():
        return ListRef(id=int(text) if isinstance(reference, str) else reference)

    short_matches = [
        item for item in lists if str(item.get("shortId") or item.get("short_id") or "") == text
    ]
    if len(short_matches) == 1:
        return _list_ref(short_matches[0])
    if len(short_matches) > 1:
        raise ResolutionError("list", reference, [_candidate(item) for item in short_matches])

    name_matches = [item for item in lists if _norm(item.get("name")) == _norm(text)]
    if len(name_matches) == 1:
        return _list_ref(name_matches[0])
    if len(name_matches) > 1:
        raise ResolutionError("list", reference, [_candidate(item) for item in name_matches])

    raise ResolutionError(
        "list",
        reference,
        [str(item.get("name")) for item in lists if item.get("name")],
        hint="Supply the list id or shortId if the name is ambiguous.",
    )


def _list_ref(item: Mapping[str, Any]) -> ListRef:
    return ListRef(
        id=item.get("id"),
        name=item.get("name"),
        short_id=item.get("shortId") or item.get("short_id"),
        workspace_id=item.get("workspace_id") or item.get("workspaceId"),
        workspace_name=item.get("workspace_name") or item.get("workspaceName"),
    )


def _candidate(item: Mapping[str, Any]) -> str:
    return (
        f"id={item.get('id')}, shortId={item.get('shortId') or item.get('short_id')}, "
        f"workspace={item.get('workspace_name') or item.get('workspaceName')}"
    )


def _column_from_element(element: Mapping[str, Any]) -> Column:
    data_type = _element_data_type(element)
    return Column(
        id=element.get("id"),
        uuid=str(element.get("uuid")),
        name=str(element.get("name") or ""),
        data_type=data_type,
        resource_role=element.get("resourceRole"),
        categories=_element_categories(element) if data_type == _CATEGORIES_TYPE else (),
    )


def _element_data_type(element: Mapping[str, Any]) -> str | None:
    data_type = element.get("dataType")
    if isinstance(data_type, str) and data_type.strip():
        return data_type.strip()

    business_data = element.get("businessData")
    if isinstance(business_data, Mapping):
        for candidate in (
            "text",
            "date",
            _CATEGORIES_TYPE,
            "persons",
            "files",
            "number",
            "references",
            "link",
            "checked",
        ):
            if candidate in business_data:
                return candidate
    return None


def _element_categories(element: Mapping[str, Any]) -> tuple[Category, ...]:
    element_data = element.get("elementData")
    business_data = element.get("businessData")
    sources: list[Any] = []
    if isinstance(element_data, Mapping):
        sources.append(element_data.get("predefinedCategories"))
    if isinstance(business_data, Mapping):
        sources.append(business_data.get("categories_sort"))
        sources.append(business_data.get("categories"))
    sources.append(element.get(_CATEGORIES_TYPE))

    parsed: list[Category] = []
    for raw in sources:
        candidates = _parse_category_source(raw)
        if candidates:
            parsed = candidates
            break

    deduped: dict[str, Category] = {}
    for category in parsed:
        deduped.setdefault(str(category.id), category)
    return tuple(sorted(deduped.values(), key=lambda item: (item.sort_order, item.name.casefold())))


def _parse_category_source(raw: Any) -> list[Category]:
    if isinstance(raw, Mapping):
        parsed = []
        for index, (key, item) in enumerate(raw.items()):
            category = _category(item, fallback_id=key, index=index)
            if category is not None:
                parsed.append(category)
        return parsed
    if isinstance(raw, list):
        parsed = []
        for index, item in enumerate(raw):
            category = _category(item, index=index)
            if category is not None:
                parsed.append(category)
        return parsed
    return []


def _category(item: Any, fallback_id: Any = None, index: int = 0) -> Category | None:
    if isinstance(item, Mapping):
        identifier = item.get("id", fallback_id)
        name = item.get("name") or (str(identifier) if identifier is not None else None)
        if not name:
            return None
        deprecated = item.get("deprecated_at") or item.get("origin_deprecated_at")
        archived = bool(item.get("isArchived") or item.get("archived") or deprecated)
        sort_order = item.get("sortOrder")
        return Category(
            id=identifier,
            name=str(name),
            is_archived=archived,
            sort_order=int(sort_order) if isinstance(sort_order, (int, float)) else index,
        )
    if isinstance(item, str):
        identifier = fallback_id if fallback_id is not None else item
        return Category(id=identifier, name=item, sort_order=index)
    if isinstance(item, int) and not isinstance(item, bool):
        return Category(id=item, name=str(item), sort_order=index)
    return None


@dataclass(frozen=True)
class Condition:
    """One validated filter condition."""

    column: Column
    operator: str
    value: Any
    range_aware: bool = False

    def matches(self, fields: Mapping[str, Any], zone: Any) -> bool:
        """Evaluate the condition against an entry's raw field values."""
        if self.operator == "with_time":
            raw = fields.get(f"{self.column.uuid}_hasTime")
            return bool(raw) is bool(self.value)

        raw = fields.get(self.column.field_key) if self.column.field_key else None
        if self.column.data_type == "text":
            text = "" if raw is None else str(raw)
            expected = str(self.value)
            if self.operator == "equals":
                return _norm(text) == _norm(expected)
            if self.operator == "contains":
                return _norm(expected) in _norm(text)
            return _norm(text).startswith(_norm(expected))

        if self.column.data_type == _CATEGORIES_TYPE:
            actual = {str(item) for item in _category_ids(raw)}
            expected = {str(item) for item in self.value}
            return bool(actual & expected)

        if self.column.data_type == "date":
            return self._matches_date(raw, fields, zone)

        if self.column.data_type == "number":
            actual = _number(raw)
            if actual is None:
                return False
            expected = float(self.value)
            comparisons = {
                "eq": actual == expected,
                "gt": actual > expected,
                "gte": actual >= expected,
                "lt": actual < expected,
                "lte": actual <= expected,
            }
            return comparisons[self.operator]

        if self.column.data_type == "checked":
            return bool(raw) is bool(self.value)

        return False

    def _matches_date(self, raw: Any, fields: Mapping[str, Any], zone: Any) -> bool:
        if self.operator == "with_time":
            return bool(fields.get(f"{self.column.uuid}_hasTime")) is bool(self.value)
        epoch = epoch_seconds(raw)
        if epoch is None:
            return False
        actual = datetime.fromtimestamp(epoch, tz=UTC).astimezone(zone).date()
        if self.operator == "on":
            return actual == self.value
        if self.operator == "after":
            return actual > self.value
        if self.operator == "before":
            return actual < self.value
        start, end = self.value
        return start <= actual <= end

    def to_upstream(self) -> dict[str, Any] | None:
        """Translate a text condition into Zenkit's confirmed AND.TERMS shape."""
        if self.column.id is None or self.column.data_type != "text":
            return None
        if self.operator != "contains":
            return None
        modus = "contains"
        return {"elementId": self.column.id, "modus": modus, "text": str(self.value)}

    def describe(self) -> dict[str, Any]:
        """Return a JSON-friendly description of the condition."""
        return {
            "column": self.column.name,
            "field_key": self.column.field_key,
            "operator": self.operator,
            "value": self.value,
        }


@dataclass(frozen=True)
class FilterPredicate:
    """A validated set of conditions plus its upstream translation when possible."""

    conditions: tuple[Condition, ...] = ()
    zone: Any = None

    @classmethod
    def parse(
        cls,
        schema: ListSchema,
        filter_object: Mapping[str, Any] | None,
        *,
        zone: Any,
    ) -> FilterPredicate:
        """Validate and resolve a column-keyed filter object."""
        if not filter_object:
            return cls(zone=zone)
        if not isinstance(filter_object, Mapping):
            raise ResolutionError("filter", filter_object, hint=FILTER_DOCUMENTATION)

        conditions: list[Condition] = []
        for reference, expression in filter_object.items():
            column = schema.resolve_column(str(reference), path="filter")
            path = f'filter["{reference}"]'
            if not isinstance(expression, Mapping) or len(expression) != 1:
                raise ResolutionError(
                    path,
                    expression,
                    hint="Supply exactly one operator object, " + FILTER_DOCUMENTATION,
                )
            operator, raw_value = next(iter(expression.items()))
            operator = str(operator)
            supported = FILTER_OPERATORS.get(column.data_type or "", frozenset())
            if operator not in supported:
                raise ResolutionError(
                    f"{path}.{operator}",
                    operator,
                    sorted(supported),
                    hint=f"Operator '{operator}' is not supported for {column.data_type!r}.",
                )
            conditions.append(_build_condition(schema, column, operator, raw_value, path, zone))
        return cls(conditions=tuple(conditions), zone=zone)

    def matches(self, fields: Mapping[str, Any]) -> bool:
        """Whether every condition matches the entry."""
        return all(condition.matches(fields, self.zone) for condition in self.conditions)

    def upstream_terms(self) -> list[dict[str, Any]]:
        """Return the terms Zenkit can filter server-side (text conditions only)."""
        return [term for term in (condition.to_upstream() for condition in self.conditions) if term]

    def to_upstream(self) -> dict[str, Any] | None:
        """Return the confirmed server filter when at least one text term exists."""
        terms = self.upstream_terms()
        if not terms:
            return None
        return {"AND": {"TERMS": terms}}

    def describe(self) -> list[dict[str, Any]]:
        """Return a JSON-friendly description of every condition."""
        return [condition.describe() for condition in self.conditions]


def _build_condition(
    schema: ListSchema,
    column: Column,
    operator: str,
    value: Any,
    path: str,
    zone: Any,
) -> Condition:
    if column.data_type == "text":
        if not isinstance(value, str):
            raise ResolutionError(path, value, hint="Text operators require a string value.")
        return Condition(column=column, operator=operator, value=value)
    if column.data_type == _CATEGORIES_TYPE:
        values = value if isinstance(value, (list, tuple)) else [value]
        if not values:
            raise ResolutionError(path, value, hint="Supply at least one category.")
        resolved = schema.resolve_categories(column, list(values), path=path)
        return Condition(column=column, operator=operator, value=resolved)
    if column.data_type == "date":
        if operator == "with_time":
            if not isinstance(value, bool):
                raise ResolutionError(path, value, hint="with_time requires true or false.")
            return Condition(column=column, operator=operator, value=value)
        try:
            if operator == "between":
                if not isinstance(value, (list, tuple)) or len(value) != 2:
                    raise ResolutionError(
                        path, value, hint="between requires a two-element [from, to] list."
                    )
                first, second = (resolve_date(item, zone).local_start for item in value)
                start, end = (
                    date.fromisoformat(first[:10]),
                    date.fromisoformat(second[:10]),
                )
                if start > end:
                    raise ResolutionError(path, value, hint="The range start is after its end.")
                return Condition(column=column, operator=operator, value=(start, end))
            resolved = date.fromisoformat(resolve_date(value, zone).local_start[:10])
        except DateResolutionError as exc:
            raise ResolutionError(path, value, hint=str(exc)) from exc
        return Condition(column=column, operator=operator, value=resolved)
    if column.data_type == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ResolutionError(path, value, hint="Number operators require a number.")
        return Condition(column=column, operator=operator, value=value)
    if column.data_type == "checked":
        if not isinstance(value, bool):
            raise ResolutionError(path, value, hint="Checked operators require true or false.")
        return Condition(column=column, operator=operator, value=value)
    raise ResolutionError(path, value, hint="This column type does not support filters.")


def _category_ids(raw: Any) -> list[Any]:
    if raw is None:
        return []
    items = raw if isinstance(raw, (list, tuple)) else [raw]
    ids: list[Any] = []
    for item in items:
        if isinstance(item, Mapping):
            if "id" in item:
                ids.append(item["id"])
        elif isinstance(item, (str, int)) and not isinstance(item, bool):
            ids.append(item)
    return ids


def _number(raw: Any) -> float | None:
    if isinstance(raw, bool) or raw is None:
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    if isinstance(raw, str):
        try:
            return float(raw)
        except ValueError:
            return None
    if isinstance(raw, Mapping):
        return _number(raw.get("number"))
    return None


def enrich_entry_dates(fields: Mapping[str, Any], schema: ListSchema, zone: Any) -> dict[str, Any]:
    """Describe every date field in local and UTC form while preserving raw values."""
    from dates import enrich_date_field

    dates: dict[str, Any] = {}
    for column in schema.date_columns:
        key = column.field_key
        if not key or key not in fields:
            continue
        dates[key] = enrich_date_field(
            fields.get(key),
            zone=zone,
            has_time=fields.get(f"{column.uuid}_hasTime"),
            end_raw=fields.get(f"{column.uuid}_endDate"),
            duration_raw=fields.get(f"{column.uuid}_duration"),
        )
    return dates


__all__ = [
    "Category",
    "Column",
    "Condition",
    "FILTER_DOCUMENTATION",
    "FILTER_OPERATORS",
    "ENTRY_FIELD_KEY",
    "FilterPredicate",
    "ListRef",
    "ListSchema",
    "ResolutionError",
    "enrich_entry_dates",
    "resolve_list_reference",
]
