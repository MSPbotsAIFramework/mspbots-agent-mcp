"""archive_agent against a fake platform client (PRD-22581)."""

import json

import pytest
from mcp.server.fastmcp import FastMCP

from mspbots_agent_mcp.tools import agents


class FakeClient:
    def __init__(self, post_reply=None, agent=None):
        self.post_reply, self.posts, self.agent = post_reply, [], agent

    async def get(self, path, **_):
        return {"success": True, "data": self.agent or {}}

    async def post(self, path, json_body=None, **_):
        self.posts.append((path, json_body))
        return self.post_reply


async def call(tool, client, **args):
    mcp = FastMCP("t")
    agents.register(mcp, lambda: client)
    _, structured = await mcp.call_tool(tool, args)
    return json.loads(structured["result"])


@pytest.mark.asyncio
async def test_archive_posts_and_reports_changed():
    client = FakeClient(post_reply={"success": True, "data": {"id": "a1", "archived": True, "changed": True}})
    out = await call("mspbotsagent_archive_agent", client, agent_id="a1", confirm=True)
    assert client.posts == [("/api/agents/a1/archive", {})]
    assert out["archived"] is True and out["changed"] is True and out["agent_id"] == "a1"
    assert "no longer appears" in out["message"]


@pytest.mark.asyncio
async def test_archive_already_archived():
    client = FakeClient(post_reply={"success": True, "data": {"id": "a1", "archived": True, "changed": False}})
    out = await call("mspbotsagent_archive_agent", client, agent_id="a1", confirm=True)
    assert out["changed"] is False and "already archived" in out["message"]


@pytest.mark.asyncio
async def test_archive_switched_on_refusal_is_plain_text():
    reply = {"success": False, "error": "This agent is switched on. Switch it off in Agent Hub first, then archive it."}
    out = await call("mspbotsagent_archive_agent", FakeClient(post_reply=reply), agent_id="a1", confirm=True)
    assert "archived" not in out or out.get("archived") is not True
    assert "Switch it off in Agent Hub first" in json.dumps(out)


@pytest.mark.asyncio
async def test_archive_annotations():
    mcp = FastMCP("t")
    agents.register(mcp, lambda: FakeClient())
    tool = {t.name: t for t in await mcp.list_tools()}["mspbotsagent_archive_agent"]
    assert tool.annotations.readOnlyHint is False and tool.annotations.destructiveHint is True
    assert "no longer appears" in tool.description or "disappears" in tool.description


@pytest.mark.asyncio
async def test_archive_without_confirm_changes_nothing():  # TC-ARCH-017
    client = FakeClient(agent={"id": "a1", "name": "VM-TEST x", "active": False})
    out = await call("mspbotsagent_archive_agent", client, agent_id="a1")
    assert client.posts == []
    assert out["archived"] is False and out["needs_confirmation"] is True
    assert "VM-TEST x" in out["message"] and "confirm=true" in out["message"]


@pytest.mark.asyncio
async def test_archive_without_confirm_already_archived():
    client = FakeClient(agent={"id": "a1", "name": "n", "archived": True})
    out = await call("mspbotsagent_archive_agent", client, agent_id="a1")
    assert client.posts == [] and out["changed"] is False


@pytest.mark.asyncio
async def test_archive_preview_other_tenant_is_not_found():
    class Missing(FakeClient):
        async def get(self, path, **_):
            raise agents.AgentError(404, "Agent not found")

    client = Missing()
    out = await call("mspbotsagent_archive_agent", client, agent_id="zz")
    assert client.posts == [] and "not" in json.dumps(out).lower()


@pytest.mark.asyncio
async def test_archive_description_asks_first():  # TC-ARCH-018
    mcp = FastMCP("t")
    agents.register(mcp, lambda: FakeClient())
    tool = {t.name: t for t in await mcp.list_tools()}["mspbotsagent_archive_agent"]
    assert tool.description.startswith("Ask the person first") and len(tool.description) <= 500
    assert tool.inputSchema["properties"]["confirm"]["type"] == "boolean"
