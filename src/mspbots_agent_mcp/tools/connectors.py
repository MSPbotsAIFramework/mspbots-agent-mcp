from collections.abc import Callable
from typing import Annotated

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from .._json import dump_json, error_envelope
from ..api_client import AgentClient, AgentError
from ..final_reply_rule import append_to_doc
from ._annotations import WRITE_DESTRUCTIVE_IDEMPOTENT
from ._common import CONNECTOR_TOOLS_DEFAULT_SENTENCE, NO_TOKEN

# PRD-22706: appended to the platform's `connector-fixed` refusal with the MCP tools that apply.
_FIXED_CONNECTOR_MCP_HINT = (
    " Through this MCP: describe the limit in the agent's instructions "
    "(mspbotsagent_set_sop_purpose / mspbotsagent_set_sop_procedure) or add an "
    "approval rule (mspbotsagent_upsert_agent_approval)."
)


# PRD-22705: the platform returns every tool with its full JSON Schema; a connector
# with ~30 tools makes that reply too big for the client, which cuts it off.
# The default reply keeps only what a switch needs; schemas are opt-in.
_BRIEF_KEYS = ("name", "enabled", "label", "buildOnly")
_SCHEMA_KEYS = ("description", "inputSchema", "readOnlyHint")


def _tool_view(tool: dict, with_schema: bool) -> dict:
    keys = _BRIEF_KEYS + _SCHEMA_KEYS if with_schema else _BRIEF_KEYS
    return {k: tool[k] for k in keys if k in tool}


def register(mcp: FastMCP, client_factory: Callable[[], AgentClient | None]) -> None:

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    async def mspbotsagent_get_connectors() -> str:
        """TENANT-WIDE connector inventory. No agent_id — same for every agent.

        Use for tenant-level questions ("what integrations do we have", "is
        ConnectWise connected") or to look up a real `integration` key. For
        what ONE agent uses, call mspbotsagent_get_sop_data_sources.

        One row per connector: id/name/integration/scope/managed, org (false =
        platform, true = org-built), status (not_installed / connected /
        installed_disconnected). Discovery only — no credentials, not a way
        to connect to that server.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        try:
            result = await client.get("/api/capabilities/connectors/catalog")
        except AgentError as e:
            return e.to_envelope()

        items = (result or {}).get("data", []) or []
        rows = []
        for c in items:
            enabled = bool(c.get("enabled"))
            raw_connected = c.get("connected")
            if not enabled:
                status = "not_installed"
            elif raw_connected is False:
                status = "installed_disconnected"
            else:
                # True, or not-applicable (undefined, e.g. a non-gateway
                # platform connector with no per-tenant credential to
                # track) — both mean "ready".
                status = "connected"
            rows.append(
                {
                    "id": c.get("id"),
                    "org": c.get("org"),
                    "name": c.get("name"),
                    "integration": c.get("integration"),
                    "scope": c.get("scope"),
                    "managed": c.get("managed"),
                    "installed": enabled,
                    "connected": bool(raw_connected),
                    "status": status,
                }
            )
        return dump_json({"count": len(rows), "connectors": rows})

    # ----- per-connector tool switches -----------------------------------
    #
    # Each tool of a connector has an on/off switch per agent. The default
    # depends on how the connector was attached (CONNECTOR_TOOLS_DEFAULT_SENTENCE,
    # PRD-22711): on at upload_agent, off when added later to an existing agent.
    # Reading the switch state and flipping it
    # are the two tools below; the connector's `capabilityId` comes from
    # mspbotsagent_get_connectors' `id` (tenant-wide) or a
    # mspbotsagent_get_sop_data_sources entry's `id` (this agent's sources).

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    @append_to_doc(CONNECTOR_TOOLS_DEFAULT_SENTENCE)
    async def mspbotsagent_list_connector_tools(
        agent_id: Annotated[str, Field(description="Agent whose switches to read.")],
        capability_id: Annotated[
            str,
            Field(
                description=(
                    "Connector id (capabilityId): the `id` from "
                    "mspbotsagent_get_connectors, or from a "
                    "mspbotsagent_get_sop_data_sources entry."
                )
            ),
        ],
        include_schema: Annotated[
            bool,
            Field(description="true = add description and inputSchema to every tool (large)."),
        ] = False,
        tool: Annotated[
            str | None,
            Field(description="One tool name: return only that tool, with its schema."),
        ] = None,
    ) -> str:
        """Per-tool ON/OFF switch state of one connector for THIS agent.

        Short by default: each tool's name and `enabled`. For a schema pass
        tool=<name> or include_schema=true (all, large). Flip switches with
        mspbotsagent_set_connector_tools. Empty list = not connected or tools
        unreadable.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        if not agent_id or not capability_id:
            return error_envelope(
                "invalid_argument", "agent_id and capability_id are required", False
            )
        try:
            result = await client.get(
                f"/api/agents/{agent_id}/connectors/{capability_id}/tools"
            )
        except AgentError as e:
            return e.to_envelope()
        tools = ((result or {}).get("data") or {}).get("tools", []) or []
        if tool:
            tools = [t for t in tools if t.get("name") == tool]
            if not tools:
                return error_envelope(
                    "not_found",
                    f"tool {tool!r} is not in this connector's tool list; "
                    "call without `tool` to list names",
                    False,
                )
        views = [_tool_view(t, include_schema or bool(tool)) for t in tools]
        return dump_json({"count": len(views), "tools": views})

    @mcp.tool(annotations=WRITE_DESTRUCTIVE_IDEMPOTENT)
    @append_to_doc(CONNECTOR_TOOLS_DEFAULT_SENTENCE)
    async def mspbotsagent_set_connector_tools(
        agent_id: Annotated[str, Field(description="Agent to update.")],
        capability_id: Annotated[
            str,
            Field(
                description=(
                    "Connector id (capabilityId): the `id` from "
                    "mspbotsagent_get_connectors, or from a "
                    "mspbotsagent_get_sop_data_sources entry."
                )
            ),
        ],
        tools: Annotated[
            list[str],
            Field(
                description=(
                    "Non-empty list of tool `name`s to switch, from "
                    "mspbotsagent_list_connector_tools."
                )
            ),
        ],
        enabled: Annotated[
            bool, Field(description="true = switch the listed tools on, false = off.")
        ],
    ) -> str:
        """Turn a connector's tools on or off for one agent (one or a batch).

        enabled=false hides the tools, true restores them, from the agent's NEXT
        chat. For all on/off send all names in ONE call. The "MSPbots
        Agent Platform" system connector is fixed (calls refused): use
        instructions or approvals.
        Write tool: turns connector tools on or off for the agent; takes effect at once.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        if not agent_id or not capability_id:
            return error_envelope(
                "invalid_argument", "agent_id and capability_id are required", False
            )
        if not tools:
            return error_envelope("invalid_argument", "tools is required", False)
        if not isinstance(enabled, bool):
            return error_envelope("invalid_argument", "enabled must be a boolean", False)
        try:
            result = await client.put(
                f"/api/agents/{agent_id}/connectors/{capability_id}/tools",
                {"tools": tools, "enabled": enabled},
            )
        except AgentError as e:
            return e.to_envelope()
        # This endpoint answers 200 with success=false for business failures
        # (agent not found, empty tools) rather than an HTTP error, so those
        # never reach AgentError above — surface them explicitly.
        if isinstance(result, dict) and result.get("success") is False:
            message = result.get("error") or "Update failed"
            if result.get("code") == "connector-fixed":
                # PRD-22706: the platform's own connection can't be switched per tool.
                message += _FIXED_CONNECTOR_MCP_HINT
            return error_envelope("invalid_argument", message, False)
        return dump_json((result or {}).get("data") or result)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    async def mspbotsagent_try_connector_tool(
        agent_id: Annotated[str, Field(description="Agent whose connector to use (may be switched off).")],
        capability_id: Annotated[
            str,
            Field(description="Connector id (capabilityId) from mspbotsagent_get_sop_data_sources."),
        ],
        tool: Annotated[
            str,
            Field(description="ONE read-only tool name, from mspbotsagent_list_connector_tools."),
        ],
        arguments: Annotated[
            dict | None,
            Field(description="Arguments for that tool, per its inputSchema. Omit for none."),
        ] = None,
    ) -> str:
        """Try ONE read-only connector tool of an agent, before it runs.

        Uses the agent's own credentials and tool switches; the result is cut
        at 20000 characters (`truncated` says so). Starts no run, uses no run
        credits, works on a switched-off agent. Refuses tools that change
        data, switched-off tools and connectors the agent does not use.
        Names and schemas: mspbotsagent_list_connector_tools.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        if not agent_id or not capability_id or not tool:
            return error_envelope(
                "invalid_argument", "agent_id, capability_id and tool are required", False
            )
        try:
            result = await client.post(
                f"/api/agents/{agent_id}/connectors/{capability_id}/try-tool",
                {"tool": tool, "arguments": arguments or {}},
            )
        except AgentError as e:
            return e.to_envelope()
        # PRD-22718: refusals arrive as 200 with success=false and a `code`.
        if isinstance(result, dict) and result.get("success") is False:
            return error_envelope(
                str(result.get("code") or "invalid_argument"),
                result.get("error") or "Try failed",
                bool(result.get("retryable")),
            )
        return dump_json((result or {}).get("data") or result)
