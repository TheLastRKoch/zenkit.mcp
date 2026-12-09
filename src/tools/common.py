"""Helpers shared by the Zenkit tool modules."""

from __future__ import annotations

import re
from typing import Any

from fastmcp.exceptions import ToolError

ENTRY_FIELD_KEY = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}_\w+$"
)


def expect(payload: Any, expected: type, description: str) -> Any:
    """Return ``payload`` when it has the expected shape, else raise a tool error."""
    if not isinstance(payload, expected):
        raise ToolError(f"Zenkit returned an unexpected payload for {description}.")
    return payload
