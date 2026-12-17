"""PRD-22854: is one agent reachable? Teams bot, phone number and connections, with the Agent Hub
link that finishes each item that is not ready. A thin read over the platform's setup-state route:
the platform decides what is set up and who may finish it; this only builds the links. No secret
comes back from the platform and the tool takes no credential (its only input is the agent id).
"""

from collections.abc import Callable
from typing import Annotated
from urllib.parse import quote, urlencode

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from .._json import dump_json, error_envelope
from ..api_client import AgentClient, AgentError
from ._common import NO_TOKEN

_PATH = "/api/agents/{}/setup-state"
# Where an agent's Teams channel and phone number are finished (Agent settings, one page for both).
_AGENT_SETTINGS = "/agent-settings"
# PRD-22854 Open question 2: the New UI Connections page and its connect / re-authorise step.
# Assumed path; DW2(a) on INT confirms it. These constants are the only place to change.
_CONNECTIONS = "/next/connections"
_STEP = {"connect": "connect", "reauthorise": "reauthorise"}

_NOTE_AGENT_SETTINGS = "An admin of your tenant finishes this in Agent settings."
_NOTE_CONNECTIONS = "An admin of your tenant finishes this on the Connections page."
_STATE = {"needs_reauth": "needs_reauthorising"}


def _agent_settings_link(client: AgentClient, agent_id: str) -> str:
    return f"{client.host_url}{_AGENT_SETTINGS}?{urlencode({'agentId': agent_id}, quote_via=quote)}"


def _connection_link(client: AgentClient, integration: str, step: str) -> str:
    query = urlencode({"connector": integration, "step": _STEP[step]}, quote_via=quote)
    return f"{client.host_url}{_CONNECTIONS}?{query}"


def _action(link: str, note: str | None) -> dict:
    # The link is always given; for a person who may not open the page the note replaces any "click".
    return {"link": link, **({"note": note} if note else {})}


def _build(client: AgentClient, agent_id: str, data: dict) -> dict:
    is_admin = bool((data.get("viewer") or {}).get("is_admin"))
    settings_note = None if is_admin else _NOTE_AGENT_SETTINGS
    settings_link = _agent_settings_link(client, agent_id)

    teams = {"set_up": bool((data.get("teams") or {}).get("set_up"))}
    if not teams["set_up"]:
        teams["action"] = _action(settings_link, settings_note)

    raw_phone = data.get("phone") or {}
    bound = bool(raw_phone.get("bound"))
    phone: dict = {"bound": bound}
    if bound and raw_phone.get("number"):
        phone["number"] = str(raw_phone["number"])
    if not bound:
        phone["action"] = _action(settings_link, settings_note)

    connections = []
    for row in data.get("connections") or []:
        if not isinstance(row, dict):
            continue
        state = str(row.get("state") or "unavailable")
        item = {"name": str(row.get("name") or ""), "state": _STATE.get(state, state)}
        integration = str(row.get("integration") or "")
        step = {"not_connected": "connect", "needs_reauth": "reauthorise"}.get(state)
        # "unavailable" = could not be read right now: no action, and never shown as "not connected".
        if step and integration:
            note = None if row.get("can_connect") else _NOTE_CONNECTIONS
            item["action"] = _action(_connection_link(client, integration, step), note)
        connections.append(item)

    return {"agent_id": agent_id, "teams": teams, "phone": phone, "connections": connections}


def register(mcp: FastMCP, client_factory: Callable[[], AgentClient | None]) -> None:

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, idempotentHint=True))
    async def mspbotsagent_get_agent_setup(
        agent_id: Annotated[str, Field(description="Agent to check.")],
    ) -> str:
        """Check whether an agent is set up: Teams bot, phone number, connections.

        Call after upload_agent / update_agent. Returns `teams`, `phone`, `connections`;
        each item not ready has `action.link` (Agent Hub page that finishes it) and, when
        this person may not open it, a `note`: pass the note on. Give the person the
        links; never ask for credentials. Read-only.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        try:
            reply = await client.get(_PATH.format(quote(str(agent_id), safe="")))
        except AgentError as e:
            # A bare 404 "Not found" is a platform without the route yet (either repo may release first).
            if e.status_code == 404 and e.message.strip().rstrip(".").lower() == "not found":
                return error_envelope(
                    "not_available", "Agent setup state is not available on this platform yet.", False
                )
            return e.to_envelope()
        data = reply.get("data") if isinstance(reply, dict) else None
        return dump_json(_build(client, str(agent_id), data if isinstance(data, dict) else {}))
