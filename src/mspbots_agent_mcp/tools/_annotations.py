"""Shared MCP tool annotation presets (PRD-22762).

Every tool declares one of these classes so the client can tell reads from
writes. Read tools keep a literal ``ToolAnnotations(readOnlyHint=True)``.
"""

from mcp.types import ToolAnnotations

# Creates something new or records a pending item; overwrites and removes nothing.
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False)
WRITE_IDEMPOTENT = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True)
# Overwrites, removes, or starts real runs.
WRITE_DESTRUCTIVE = ToolAnnotations(readOnlyHint=False, destructiveHint=True)
WRITE_DESTRUCTIVE_IDEMPOTENT = ToolAnnotations(
    readOnlyHint=False, destructiveHint=True, idempotentHint=True
)
