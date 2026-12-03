"""What the tenant has, before building (PRD-22579): connected apps with their tool names and
health, and the tenant's skills. Read-only: GET calls only."""

from collections.abc import Callable
from typing import Annotated

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from .._json import dump_json
from ..api_client import AgentClient, AgentError
from ._catalog_view import project_connection, project_skill
from ._common import NO_TOKEN

_CATALOG = "/api/capabilities/connectors/catalog"


def _rows(reply: object) -> list[dict]:
    data = (reply or {}).get("data") if isinstance(reply, dict) else None
    return [r for r in data or [] if isinstance(r, dict)]


def register(mcp: FastMCP, client_factory: Callable[[], AgentClient | None]) -> None:

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    async def mspbotsagent_list_connections(
        connector: Annotated[
            str | None,
            Field(
                description=(
                    "Narrow the answer to apps whose id, integration key or name matches; "
                    "a comma list is allowed. Leave empty for every installed app."
                )
            ),
        ] = None,
    ) -> str:
        """The apps this tenant has connected, to name in an agent package.

        One row per installed app: `name`, `package_name` (the key to use in
        `connectors`), `id`, `scope`, `system` (true = mounted in every agent,
        not a choice), `health` and `tools` (status, count, `names`; null when
        the tools could not be listed). Not-installed apps are not listed. No
        credentials or URLs. Use before mspbotsagent_validate_agent.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        wanted = [w.strip().lower() for w in (connector or "").split(",") if w.strip()]
        try:
            catalog = _rows(await client.get(_CATALOG))
            installed = [
                r
                for r in catalog
                if r.get("enabled")
                and (
                    not wanted
                    or any(
                        w in (str(r.get("id") or "").lower(), str(r.get("integration") or "").lower(), str(r.get("name") or "").lower())
                        for w in wanted
                    )
                )
            ]
            if not installed:
                return dump_json({"count": 0, "connections": []})
            ids = ",".join(str(r.get("id")) for r in installed)
            probed = _rows(await client.get(_CATALOG, params={"include": "tools,health", "connector": ids}))
        except AgentError as e:
            return e.to_envelope()
        by_id = {str(r.get("id")): r for r in probed}
        rows = [project_connection(r, by_id.get(str(r.get("id")))) for r in installed]
        return dump_json({"count": len(rows), "connections": rows})

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    async def mspbotsagent_list_skills() -> str:
        """The skills available to agents in this tenant (MSPbots and the
        tenant's own): `name`, `scope`, a one-line `description`, `enabled`.
        Instructions and files are not returned.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        skills: list[dict] = []
        try:
            for path in ("/api/capabilities/skills", "/api/capabilities/org-skills"):
                reply = await client.get(path)
                data = (reply or {}).get("data") if isinstance(reply, dict) else None
                rows = data.get("list") if isinstance(data, dict) else None
                skills += [project_skill(r) for r in rows or [] if isinstance(r, dict)]
        except AgentError as e:
            return e.to_envelope()
        return dump_json({"count": len(skills), "skills": skills})
