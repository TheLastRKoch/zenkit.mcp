"""Zenkit tools exposed to MCP clients and their registration."""

from __future__ import annotations

from fastmcp import FastMCP

from tools.zenkit_entries import (
    zenkit_find_duplicates,
    zenkit_get_entries,
    zenkit_get_entry,
    zenkit_search_entries,
    zenkit_sum_workload_by_day,
)
from tools.zenkit_lists import (
    _identity_result,
    zenkit_connection_status,
    zenkit_describe_list,
    zenkit_get_current_user,
    zenkit_get_list,
    zenkit_list_columns,
    zenkit_list_lists,
)
from tools.zenkit_writes import (
    zenkit_batch_create_entries,
    zenkit_batch_update_entries,
    zenkit_create_entry,
    zenkit_create_task,
    zenkit_update_entry,
)

__all__ = [
    "_identity_result",
    "register",
    "zenkit_batch_create_entries",
    "zenkit_batch_update_entries",
    "zenkit_connection_status",
    "zenkit_create_entry",
    "zenkit_create_task",
    "zenkit_describe_list",
    "zenkit_find_duplicates",
    "zenkit_get_current_user",
    "zenkit_get_entries",
    "zenkit_get_entry",
    "zenkit_get_list",
    "zenkit_list_columns",
    "zenkit_list_lists",
    "zenkit_search_entries",
    "zenkit_sum_workload_by_day",
    "zenkit_update_entry",
]

TOOLS = (
    zenkit_connection_status,
    zenkit_get_current_user,
    zenkit_list_lists,
    zenkit_get_list,
    zenkit_describe_list,
    zenkit_list_columns,
    zenkit_get_entries,
    zenkit_get_entry,
    zenkit_search_entries,
    zenkit_find_duplicates,
    zenkit_sum_workload_by_day,
    zenkit_create_task,
    zenkit_create_entry,
    zenkit_update_entry,
    zenkit_batch_create_entries,
    zenkit_batch_update_entries,
)


def register(mcp: FastMCP) -> None:
    """Register all Zenkit tools on ``mcp``."""
    for tool in TOOLS:
        mcp.add_tool(tool)
