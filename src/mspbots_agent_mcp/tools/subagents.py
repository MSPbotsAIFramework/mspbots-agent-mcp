"""An agent's subagents: list, add, remove (PRD-22855).

A subagent is another agent of the same tenant that the main agent can hand work to. Adds and
removes follow the update_agent rule (PRD-22577): on a switched-on agent the first call changes
nothing and returns the change list with a one-time confirmation value; the platform keeps the
value (POST /api/agents/{id}/subagent-changes), this server stays stateless. The platform's
refusals (delegate not found, in another tenant, without assistant, not allowed to change the agent)
reach Claude as plain text.
"""

from collections.abc import Callable
from typing import Annotated

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from .._json import dump_json
from ..api_client import AgentClient, AgentError
from ._annotations import WRITE, WRITE_DESTRUCTIVE_IDEMPOTENT
from ._common import NO_TOKEN
from .agents import _platform_failure, confirmed_change

_CONFIRMATION = Annotated[
    str | None,
    Field(
        description=(
            "The one-time confirmation value from the first call on a switched-on agent. "
            "Send it only after the person has seen the change list and said yes; "
            "agent_id and confirmation alone are enough."
        )
    ),
]
_DRY_RUN = Annotated[
    bool,
    Field(description="True: only return the list of changes, for any agent; nothing is written."),
]


def _listed(subagent: dict) -> dict:
    """One list entry: the file name remove_subagent takes, the agent it delegates to, and its description."""
    return {
        "file": subagent.get("file"),
        "delegate": {"id": subagent.get("agentRef") or None, "name": subagent.get("delegate") or None},
        "description": subagent.get("description"),
    }


def register(mcp: FastMCP, client_factory: Callable[[], AgentClient | None]) -> None:
    async def change(
        client: AgentClient, agent_id: str, tool: str, fields: dict, dry_run: bool, confirmation: str | None
    ) -> str:
        return await confirmed_change(client, agent_id, "subagent-changes", tool, fields, dry_run, confirmation)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    async def mspbotsagent_list_subagents(
        agent_id: Annotated[str, Field(description="Agent whose subagents to list.")],
    ) -> str:
        """List an agent's subagents, e.g. "which agents does triage hand work to".

        A subagent is another agent of the same tenant that this agent can hand work to. Each
        entry has file (the name mspbotsagent_remove_subagent takes), delegate (the agent's id
        and name) and description. An agent with none returns an empty list.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        try:
            result = await client.get(f"/api/agents/{agent_id}/subagents")
        except AgentError as e:
            return e.to_envelope()
        failure = _platform_failure(result)
        if failure:
            return failure
        found = ((result or {}).get("data") or {}).get("subagents") or []
        return dump_json({"subagents": [_listed(s) for s in found if isinstance(s, dict)]})

    @mcp.tool(annotations=WRITE)
    async def mspbotsagent_add_subagent(
        agent_id: Annotated[str, Field(description="Agent that gets the subagent. Required on the first call.")],
        delegate_agent_id: Annotated[
            str | None,
            Field(description="Agent of the same tenant to add as a subagent (an id from mspbotsagent_list_agents). It must have an assistant. Required on the first call."),
        ] = None,
        dry_run: _DRY_RUN = False,
        confirmation: _CONFIRMATION = None,
    ) -> str:
        """Add another agent of the tenant as a subagent, e.g. "let triage use dispatch".

        The delegate must be an agent of this tenant with an assistant.
        On a switched-on agent the first call changes nothing: it returns the changes and a one-time
        confirmation value; show them to the person and, only if they say yes, call again with
        agent_id and confirmation. A switched-off agent changes at once. dry_run=true only previews.

        WRITE TOOL. Recorded in the agent's history; rollback_agent can undo it.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        fields = {"op": "add" if delegate_agent_id else None, "delegateAgentId": delegate_agent_id}
        return await change(client, agent_id, "mspbotsagent_add_subagent", fields, dry_run, confirmation)

    @mcp.tool(annotations=WRITE_DESTRUCTIVE_IDEMPOTENT)
    async def mspbotsagent_remove_subagent(
        agent_id: Annotated[str, Field(description="Agent that loses the subagent. Required on the first call.")],
        name: Annotated[
            str | None,
            Field(description="The subagent's file name from mspbotsagent_list_subagents, e.g. agent-<delegate id>. Required on the first call."),
        ] = None,
        dry_run: _DRY_RUN = False,
        confirmation: _CONFIRMATION = None,
    ) -> str:
        """Remove one subagent from an agent, e.g. "stop triage handing tickets to dispatch".

        The delegate agent is not touched. On a switched-on agent the first call changes nothing:
        it returns the changes and a one-time confirmation value; show them to the person and, only
        if they say yes, call again with agent_id and confirmation. A switched-off agent changes at
        once. dry_run=true only previews.

        WRITE TOOL. Recorded in the agent's history; rollback_agent can undo it.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        fields = {"op": "remove" if name else None, "name": name}
        return await change(client, agent_id, "mspbotsagent_remove_subagent", fields, dry_run, confirmation)
