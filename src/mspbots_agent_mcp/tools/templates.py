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
    out = {k: row.get(k) for k in _SUMMARY}
    # PRD-23011: an entry published from a use-case package carries it; entries without one have no key.
    if row.get("package") is not None:
        out["package"] = row["package"]
    return out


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
        `publisher` (display name) and `connectors` (each `{id, name,
        integration}`; `integration` is null when unknown). Content is not
        returned; use mspbotsagent_get_template. Package entries add `package`
        (`{id, version}`). Read only.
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
        `connectors` (`{id, name, integration}` and allowed/denied tools),
        `onboarding_prompt`, `sop` and `missing_connectors`: connectors the
        platform does not offer to this tenant. This does not say whether the tenant has
        connected them. A package entry adds `package`.
        An unknown or unoffered id is a not-found error. Read only.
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
