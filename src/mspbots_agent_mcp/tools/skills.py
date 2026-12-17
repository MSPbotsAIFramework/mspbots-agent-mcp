"""An agent's own skills: list, create, read back, change files, delete (PRD-22774).

Writes follow the update_agent rule (PRD-22577): on a switched-on agent the first call changes
nothing and returns the change list with a one-time confirmation value; the platform keeps the
value (POST /api/agents/{id}/skill-changes), this server stays stateless. Organization and
platform skills are listed and readable but never written from here. Switching a skill on or off
is update_agent's `skills` field, which already asks first on a switched-on agent.
"""

from collections.abc import Callable
from typing import Annotated, Any

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from .._json import dump_json, error_envelope
from ..api_client import AgentClient, AgentError
from ._annotations import WRITE, WRITE_DESTRUCTIVE_IDEMPOTENT
from ._common import NO_TOKEN
from .agents import _platform_failure, _render_change_list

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
_REF = Annotated[
    str | None,
    Field(description="The skill's ref from mspbotsagent_list_agent_skills (an agent's own skill)."),
]


def _listed(skill: dict) -> dict:
    """One list entry as the person's Claude needs it: the ref and type update_agent accepts, and the state."""
    return {
        "ref": skill.get("ref"),
        "type": skill.get("type"),
        "name": skill.get("name"),
        "description": skill.get("description"),
        "on": skill.get("selected") is True,
        "scope": skill.get("scope"),
        "version": skill.get("version"),
        "updatedAt": skill.get("updatedAt"),
        "files": [f.get("path") for f in skill.get("fileList") or [] if isinstance(f, dict)],
    }


def _files(files: list[dict] | None) -> list[dict] | None:
    return [{"path": f.get("path"), "content": f.get("content", f.get("text"))} for f in files] if files else None


def register(mcp: FastMCP, client_factory: Callable[[], AgentClient | None]) -> None:
    async def change(
        client: AgentClient, agent_id: str, tool: str, fields: dict[str, Any], note: str | None,
        dry_run: bool, confirmation: str | None,
    ) -> str:
        """One POST to /skill-changes, shared by the three write tools."""
        value = (confirmation or "").strip()
        if dry_run and value:
            return error_envelope(
                "invalid_argument", "dry_run and confirmation cannot be combined: dry_run only previews.", False
            )
        body: dict[str, Any] = {k: v for k, v in fields.items() if v not in (None, [], "")}
        if note:
            body["note"] = note
        if value:
            body["confirmation"] = value
        elif not body.get("op"):
            return error_envelope("invalid_argument", "Provide what to change (or confirmation from an earlier call).", False)
        body["mode"] = "preview" if dry_run else "apply"
        try:
            reply = await client.post(f"/api/agents/{agent_id}/skill-changes", body)
        except AgentError as e:
            return e.to_envelope()
        failure = _platform_failure(reply)
        if failure:
            return failure
        data = (reply or {}).get("data") or {}
        if data.get("applied") is False:
            return f"{_render_change_list(data, agent_id, tool)}\nAgent page: {client.agent_url(agent_id)}"
        return dump_json(data)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    async def mspbotsagent_list_agent_skills(
        agent_id: Annotated[str, Field(description="Agent whose skills to list.")],
    ) -> str:
        """List an agent's skills: its own, org-shared and platform ones, e.g. "what skills does it have".

        Not what the agent is allowed to do (use mspbotsagent_get_agent_permissions). Each entry
        has ref and type (what mspbotsagent_update_agent's skills field takes to switch it on
        or off), name, description, on, scope, version and file paths. Only type "agent" skills
        can be changed; read one with mspbotsagent_get_agent_skill.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        try:
            result = await client.get(f"/api/agents/{agent_id}/skills")
        except AgentError as e:
            return e.to_envelope()
        failure = _platform_failure(result)
        if failure:
            return failure
        skills = ((result or {}).get("data") or {}).get("skills") or []
        return dump_json({"skills": [_listed(s) for s in skills if isinstance(s, dict)]})

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    async def mspbotsagent_get_agent_skill(
        agent_id: Annotated[str, Field(description="Agent the skill belongs to.")],
        ref: Annotated[str, Field(description="The skill's ref from mspbotsagent_list_agent_skills.")],
    ) -> str:
        """Read one skill back: SKILL.md and every other file, its version and last change.

        Use it to check what was saved, or to read a skill before changing it. Returns what
        was published, so a skill edited in the agent's chat shows here after it is published.
        Platform (mspbots) skills are listed but their files are not returned; "writable" is
        false for everything except the agent's own skills. Binary files come back by size only.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        try:
            result = await client.get(f"/api/agents/{agent_id}/skills/{ref}/files")
        except AgentError as e:
            return e.to_envelope()
        failure = _platform_failure(result)
        return failure or dump_json((result or {}).get("data") or {})

    @mcp.tool(annotations=WRITE)
    async def mspbotsagent_create_agent_skill(
        agent_id: Annotated[str, Field(description="Agent to create the skill for.")],
        name: Annotated[str | None, Field(description="Skill name (unique among the agent's own skills). Required on the first call.")] = None,
        description: Annotated[
            str | None,
            Field(description="One-line description the skill list shows and the agent reads to decide when to use it. Required on the first call."),
        ] = None,
        content: Annotated[
            str | None,
            Field(description="SKILL.md text. Front matter (name, description) is added when missing; leave out for a minimal SKILL.md."),
        ] = None,
        files: Annotated[
            list[dict] | None,
            Field(description='Other files as {"path", "content"} objects, e.g. "references/pricing.md". At most 40 files, 256 KB each.'),
        ] = None,
        dry_run: _DRY_RUN = False,
        confirmation: _CONFIRMATION = None,
    ) -> str:
        """Create a new skill of the agent's own, e.g. "give it a skill for drafting renewal emails".

        Name and description are required; SKILL.md text and other files are optional.
        Returns the skill's ref and type. If the agent is switched on, the first call
        changes nothing: it returns the list of changes and a one-time confirmation value.
        Show that list to the person and ask; only after they say yes, call again with
        agent_id and confirmation. A switched-off agent is changed at once. dry_run=true
        only previews. Switch the new skill on or off with mspbotsagent_update_agent.

        WRITE TOOL. Saved at once on a switched-off agent or once confirmed. Recorded in the agent's history as made through the MCP connector. A
        confirmation value works once, for this agent and this change only, for 10 minutes.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        fields = {"op": "create" if name or description or content or files else None,
                  "name": name, "description": description, "content": content, "files": _files(files)}
        return await change(client, agent_id, "mspbotsagent_create_agent_skill", fields, None, dry_run, confirmation)

    @mcp.tool(annotations=WRITE_DESTRUCTIVE_IDEMPOTENT)
    async def mspbotsagent_update_agent_skill_files(
        agent_id: Annotated[str, Field(description="Agent the skill belongs to.")],
        ref: _REF = None,
        files: Annotated[
            list[dict] | None,
            Field(description='Files to add or replace as {"path", "content"} objects, SKILL.md included. Other files stay as they are.'),
        ] = None,
        delete_paths: Annotated[
            list[str] | None,
            Field(description="Paths of files to remove. SKILL.md cannot be removed; delete the whole skill instead."),
        ] = None,
        note: Annotated[str | None, Field(description='Version note. Defaults to "Edit".')] = None,
        dry_run: _DRY_RUN = False,
        confirmation: _CONFIRMATION = None,
    ) -> str:
        """Add, change or remove files of one of the agent's own skills; publishes a new version.

        Only the files named in files and delete_paths change; everything else stays. Read the
        skill first with mspbotsagent_get_agent_skill. Organization and platform skills are
        refused with a plain reason. If the agent is switched on, the first call changes
        nothing: it returns the list of changes and a one-time confirmation value. Show that
        list to the person and ask; only after they say yes, call again with agent_id and
        confirmation. A switched-off agent is changed at once. dry_run=true only previews.

        WRITE TOOL. Saved at once on a switched-off agent or once confirmed. Recorded in the agent's history as made through the MCP connector. A
        confirmation value works once, for this agent and this change only, for 10 minutes.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        fields = {"op": "files" if ref or files or delete_paths else None,
                  "ref": ref, "files": _files(files), "delete": delete_paths}
        return await change(client, agent_id, "mspbotsagent_update_agent_skill_files", fields, note, dry_run, confirmation)

    @mcp.tool(annotations=WRITE_DESTRUCTIVE_IDEMPOTENT)
    async def mspbotsagent_delete_agent_skill(
        agent_id: Annotated[str, Field(description="Agent the skill belongs to.")],
        ref: _REF = None,
        dry_run: _DRY_RUN = False,
        confirmation: _CONFIRMATION = None,
    ) -> str:
        """Remove one of the agent's own skills, e.g. "delete its renewal-email skill".

        Removes the skill and uninstalls it from the agent. Organization and platform skills
        are refused with a plain reason. If the agent is switched on, the first call changes
        nothing: it returns the list of changes and a one-time confirmation value. Show that
        list to the person and ask; only after they say yes, call again with agent_id and
        confirmation. A switched-off agent is changed at once. dry_run=true only previews.

        WRITE TOOL. Saved at once on a switched-off agent or once confirmed. Recorded in the agent's history as made through the MCP connector. A
        confirmation value works once, for this agent and this change only, for 10 minutes.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        fields = {"op": "delete" if ref else None, "ref": ref}
        return await change(client, agent_id, "mspbotsagent_delete_agent_skill", fields, None, dry_run, confirmation)
