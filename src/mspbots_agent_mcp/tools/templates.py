"""Marketplace templates (PRD-22961): the templates offered to the caller's tenant, and one in full.
Read-only: GET calls only. The platform routes already project on the server (no list of tenants a
template is offered to, no publisher ids); the tools here only rename fields to the tool style."""

from collections.abc import Callable
from typing import Annotated, Any
from urllib.parse import quote

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from .._json import dump_json
from ..api_client import AgentClient, AgentError
from ._common import NO_TOKEN

_PATH = "/api/marketplace/templates"
_SUMMARY = ("id", "name", "purpose", "version", "kind", "updated", "publisher", "connectors")


def _summary(row: dict[str, Any]) -> dict[str, Any]:
    return {k: row.get(k) for k in _SUMMARY}


def _detail(row: dict[str, Any]) -> dict[str, Any]:
    agent = row.get("agent") or {}
    return {
        **_summary(row),
        "agent": {
            "model": agent.get("model"),
            "prompt": agent.get("prompt"),
            "permission": agent.get("permission"),
            "interrupt_on": agent.get("interruptOn"),
            "steps": agent.get("steps"),
            "tool_call_limit": agent.get("toolCallLimit"),
            "recursion_limit": agent.get("recursionLimit"),
            "review": agent.get("review"),
        },
        "skills": row.get("skills") or [],
        # The detail route answers connectors as objects (ref, name, tools), not the summary's names.
        "connectors": row.get("connectors") or [],
        "onboarding_prompt": row.get("onboardingPrompt"),
        "sop": row.get("sop"),
        "missing_connectors": row.get("missingConnectors") or [],
    }


def register(mcp: FastMCP, client_factory: Callable[[], AgentClient | None]) -> None:

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    async def mspbotsagent_list_templates(
        kind: Annotated[
            str | None,
            Field(description="Only `agent` or only `sop` templates. Leave empty for both."),
        ] = None,
    ) -> str:
        """The marketplace templates offered to this tenant, newest first: the
        same list the Create Agent page shows. One summary row each: `id`,
        `name`, `purpose`, `version`, `kind` (agent or sop), `updated`,
        `publisher` (display name) and `connectors` (names). Content is not
        returned; use mspbotsagent_get_template. Read only.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        try:
            reply = await client.get(_PATH, params={"kind": kind} if kind else None)
        except AgentError as e:
            return e.to_envelope()
        data = (reply or {}).get("data") if isinstance(reply, dict) else None
        rows = [_summary(r) for r in data or [] if isinstance(r, dict)]
        return dump_json({"count": len(rows), "templates": rows})

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    async def mspbotsagent_get_template(
        template_id: Annotated[str, Field(description="Template id from mspbotsagent_list_templates.")],
    ) -> str:
        """One marketplace template in full: the summary fields plus `agent`
        (model, prompt, permission, interrupt_on, limits, review), `skills`,
        `connectors` with the tools each allows or denies, `onboarding_prompt`,
        `sop` (null for an agent template) and `missing_connectors` (the
        connectors this tenant lacks, as on the Create Agent page). An id that
        does not exist, or is not offered to this tenant, returns a structured
        not-found error. Read only.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        try:
            reply = await client.get(f"{_PATH}/{quote(template_id, safe='')}")
        except AgentError as e:
            return e.to_envelope()
        data = (reply or {}).get("data") if isinstance(reply, dict) else None
        return dump_json(_detail(data if isinstance(data, dict) else {}))
