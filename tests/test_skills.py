"""The agent-skill tools (PRD-22774) against a fake platform client.

The platform (POST /api/agents/{id}/skill-changes, GET /api/agents/{id}/skills/{ref}/files) keeps the
confirmation; this server only sends the request and renders the answer."""

import json
import re

import pytest
from _links import LinkMixin
from mcp.server.fastmcp import FastMCP

from mspbots_agent_mcp.api_client import AgentError
from mspbots_agent_mcp.config import Settings
from mspbots_agent_mcp.server import create_mcp_server
from mspbots_agent_mcp.tools import skills

PREVIEW_ON = {
    "success": True,
    "data": {
        "applied": False, "agentId": "a1", "name": "VM-TEST plugin skills on", "active": True,
        "parts": [
            {"part": "skill", "action": "change", "skill": "s", "detail": "Change SKILL.md: 212 B -> 340 B"},
            {"part": "skill", "action": "change", "skill": "s", "detail": "Delete file refs/a.md"},
        ],
        "confirmation": {"value": "cfm_7QK2M9X4T1AB0000", "expiresAt": "2026-12-17T08:52:00.000Z"},
    },
}
APPLIED = {"success": True, "data": {"applied": True, "confirmed": True, "ref": "r1", "type": "agent", "pending": False}}
LIST = {"success": True, "data": {"selectedIds": ["r1"], "skills": [
    {"id": "r1", "ref": "r1", "type": "agent", "scope": "agent", "name": "s", "skillName": "S", "description": "d",
     "selected": True, "enabled": True, "version": "v1", "updatedAt": "2026-12-17T00:00:00Z",
     "excerpt": "SECRET", "fileList": [{"path": "SKILL.md", "size": 3}]},
    {"id": "org1", "ref": "org1", "type": "org", "scope": "org", "name": "o", "description": "od", "selected": False},
]}}


class FakeClient(LinkMixin):
    def __init__(self, reply=None, error=None):
        self.calls = []
        self.reply = reply if reply is not None else APPLIED
        self.error = error

    async def _answer(self, method, path, body=None):
        self.calls.append((method, path, body))
        if self.error:
            raise self.error
        return self.reply

    async def get(self, path, params=None):
        return await self._answer("GET", path)

    async def post(self, path, json_body=None, **_):
        return await self._answer("POST", path, json_body)


async def call(client, tool, **args):
    mcp = FastMCP("t")
    skills.register(mcp, lambda: client)
    _, structured = await mcp.call_tool(f"mspbotsagent_{tool}", args)
    return structured["result"]


@pytest.mark.asyncio
async def test_list_returns_ref_and_type_that_update_agent_takes_and_drops_the_excerpt():
    out = json.loads(await call(FakeClient(LIST), "list_agent_skills", agent_id="a1"))
    first = out["skills"][0]
    assert (first["ref"], first["type"], first["name"], first["description"], first["on"]) == ("r1", "agent", "s", "d", True)
    assert first["files"] == ["SKILL.md"] and "SECRET" not in json.dumps(out)
    assert out["skills"][1]["on"] is False and out["skills"][1]["type"] == "org"


@pytest.mark.asyncio
async def test_get_reads_the_skill_back_through_the_new_route():
    reply = {"success": True, "data": {"ref": "r1", "files": [{"path": "SKILL.md", "text": "hi"}], "version": "v1"}}
    client = FakeClient(reply)
    out = json.loads(await call(client, "get_agent_skill", agent_id="a1", ref="r1"))
    assert client.calls == [("GET", "/api/agents/a1/skills/r1/files", None)]
    assert out["files"][0]["text"] == "hi"
    gone = await call(FakeClient(error=AgentError(404, "Skill not found")), "get_agent_skill", agent_id="a1", ref="x")
    assert json.loads(gone)["error"]["code"] == "not_found"


@pytest.mark.asyncio
async def test_create_sends_name_description_content_and_maps_files():
    client = FakeClient()
    out = json.loads(await call(client, "create_agent_skill", agent_id="a1", name="s", description="d",
                                content="# hi", files=[{"path": "refs/a.md", "content": "A"}]))
    assert client.calls == [("POST", "/api/agents/a1/skill-changes", {
        "op": "create", "name": "s", "description": "d", "content": "# hi",
        "files": [{"path": "refs/a.md", "content": "A"}], "mode": "apply"})]
    assert (out["ref"], out["type"]) == ("r1", "agent")


@pytest.mark.asyncio
async def test_first_call_on_a_switched_on_agent_shows_the_list_and_the_value():
    client = FakeClient(PREVIEW_ON)
    text = await call(client, "update_agent_skill_files", agent_id="a1", ref="r1",
                      files=[{"path": "SKILL.md", "content": "new"}], delete_paths=["refs/a.md"], note="n")
    assert client.calls[0][2] == {"op": "files", "ref": "r1", "files": [{"path": "SKILL.md", "content": "new"}],
                                  "delete": ["refs/a.md"], "note": "n", "mode": "apply"}
    assert 'NOT CHANGED YET: "VM-TEST plugin skills on" is switched on.' in text
    assert "1. Change SKILL.md: 212 B -> 340 B" in text and "2. Delete file refs/a.md" in text
    assert "Confirmation value: cfm_7QK2M9X4T1AB0000 (one use, this agent and this change only, valid until 08:52 UTC)" in text
    assert 'call mspbotsagent_update_agent_skill_files again with agent_id and confirmation="cfm_7QK2M9X4T1AB0000".' in text


@pytest.mark.asyncio
async def test_second_call_with_the_value_alone_sends_only_the_value():
    for tool in ("create_agent_skill", "update_agent_skill_files", "delete_agent_skill"):
        client = FakeClient()
        await call(client, tool, agent_id="a1", confirmation=" cfm_7QK2M9X4T1AB0000 ")
        assert client.calls == [("POST", "/api/agents/a1/skill-changes", {"confirmation": "cfm_7QK2M9X4T1AB0000", "mode": "apply"})]


@pytest.mark.asyncio
async def test_delete_and_dry_run_and_bad_combinations():
    client = FakeClient(PREVIEW_ON)
    await call(client, "delete_agent_skill", agent_id="a1", ref="r1", dry_run=True)
    assert client.calls[0][2] == {"op": "delete", "ref": "r1", "mode": "preview"}
    bad = json.loads(await call(FakeClient(), "delete_agent_skill", agent_id="a1", ref="r1", dry_run=True, confirmation="cfm_X"))
    assert bad["error"]["code"] == "invalid_argument"
    none = json.loads(await call(FakeClient(), "update_agent_skill_files", agent_id="a1"))
    assert none["error"]["code"] == "invalid_argument"


@pytest.mark.asyncio
async def test_org_scope_refusal_and_confirmation_refusal_are_relayed_as_plain_text():
    text = 'Algo is an organization skill shared by all agents; only an agent\'s own skills can be changed from the MCP.'
    out = json.loads(await call(FakeClient(error=AgentError(400, text)), "update_agent_skill_files",
                                agent_id="a1", ref="org1", files=[{"path": "SKILL.md", "content": "x"}]))
    assert out["error"]["message"] == text and out["error"]["code"] == "invalid_argument"


@pytest.mark.asyncio
async def test_tc_skl_ed_014_no_description_or_instruction_names_a_tool_the_server_does_not_list():
    mcp = create_mcp_server(Settings())
    tools = await mcp.list_tools()
    names = {t.name for t in tools}
    texts = [mcp.instructions or ""] + [t.description or "" for t in tools]
    for t in tools:
        texts += [str(p.get("description", "")) for p in t.inputSchema.get("properties", {}).values()]
    named = {m for text in texts for m in re.findall(r"mspbotsagent_[a-z_]+(?![\w*/])", text)}
    assert named - names == set()
    assert "mspbotsagent_set_agent_skill_enabled" not in names
