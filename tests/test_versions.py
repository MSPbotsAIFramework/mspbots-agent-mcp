"""list_versions / rollback_agent against a fake platform client (PRD-22580)."""

import json

import pytest
from mcp.server.fastmcp import FastMCP

from mspbots_agent_mcp.api_client import AgentError
from mspbots_agent_mcp.tools import agents


class FakeClient:
    def __init__(self, get_reply=None, post_reply=None, post_error=None):
        self.get_reply, self.post_reply, self.post_error = get_reply, post_reply, post_error
        self.gets, self.posts = [], []

    async def get(self, path, params=None):
        self.gets.append(path)
        return self.get_reply

    async def post(self, path, json_body=None, **_):
        self.posts.append((path, json_body))
        if self.post_error:
            raise self.post_error
        return self.post_reply


def _v(n, where="connector", name="Tom Lan"):
    return {"id": f"id{n}", "kind": "version", "version": n, "category": "package",
            "note": f"Changed {n}", "actor": f"u{n}", "actorName": name, "where": where,
            "createdAt": f"2026-12-0{n}T09:00:00Z"}


def _timeline(*entries):
    return {"success": True, "data": {"entries": list(entries)}}


async def call(tool, client, **args):
    mcp = FastMCP("t")
    agents.register(mcp, lambda: client)
    _, structured = await mcp.call_tool(tool, args)
    return json.loads(structured["result"])


@pytest.mark.asyncio
async def test_list_versions_keeps_versions_newest_first():
    ms = {"id": "m", "kind": "milestone", "createdAt": "x"}
    client = FakeClient(get_reply=_timeline(_v(3), ms, _v(2), ms, _v(1)))
    out = await call("mspbotsagent_list_versions", client, agent_id="a1")
    assert client.gets == ["/api/agents/a1/timeline"]
    assert [v["version"] for v in out["versions"]] == [3, 2, 1]
    assert out["total"] == 3 and out["truncated"] is False
    top = out["versions"][0]
    assert (top["who"], top["when"], top["through"], top["summary"]) == (
        "Tom Lan", "2026-12-03T09:00:00Z", "MCP", "Changed 3")


@pytest.mark.asyncio
async def test_list_versions_through_labels():
    rows = [_v(i, w) for i, w in enumerate(["settings", "builder_chat", "connector", "api", "zzz"], 1)]
    out = await call("mspbotsagent_list_versions", FakeClient(get_reply=_timeline(*rows)), agent_id="a1")
    assert [v["through"] for v in out["versions"]] == [
        "Agent Hub", "Agent Hub builder chat", "MCP", "API", "unknown"]


@pytest.mark.asyncio
async def test_list_versions_limit_and_empty():
    five = FakeClient(get_reply=_timeline(*[_v(i) for i in range(5, 0, -1)]))
    out = await call("mspbotsagent_list_versions", five, agent_id="a1", limit=2)
    assert len(out["versions"]) == 2 and out["total"] == 5 and out["truncated"] is True
    out = await call("mspbotsagent_list_versions", FakeClient(get_reply=_timeline()), agent_id="a1")
    assert out == {"versions": [], "total": 0, "truncated": False}


@pytest.mark.asyncio
async def test_rollback_posts_restore_and_projects():
    reply = {"success": True, "data": {"changed": True, "version": 7,
             "previous": {"version": 6}, "from": {"version": 4}}}
    client = FakeClient(post_reply=reply)
    out = await call("mspbotsagent_rollback_agent", client, agent_id="a1", version=4)
    # PRD-22712: the tool now always asks the platform to confirm first on a switched-on agent.
    assert client.posts == [("/api/agents/a1/versions/4/restore", {"confirmFirst": True, "mode": "apply"})]
    assert (out["changed"], out["restored_version"], out["previous_version"], out["new_version"]) == (
        True, 4, 6, 7)


@pytest.mark.asyncio
async def test_rollback_unchanged():
    reply = {"success": True, "data": {"changed": False, "version": None, "previous": {"version": 4}}}
    out = await call("mspbotsagent_rollback_agent", FakeClient(post_reply=reply), agent_id="a1", version=4)
    assert out["changed"] is False and out["new_version"] is None
    assert "nothing was written" in out["message"]


@pytest.mark.asyncio
async def test_rollback_403_is_unauthorized_no_retry():
    err = AgentError(403, "You don't have permission to edit this agent")
    client = FakeClient(post_error=err)
    out = await call("mspbotsagent_rollback_agent", client, agent_id="a1", version=2)
    assert out["error"]["code"] == "unauthorized"
    assert "permission to edit" in out["error"]["message"]
    assert len(client.posts) == 1


@pytest.mark.asyncio
async def test_not_found_mapping():
    rows = FakeClient(get_reply={"success": False, "error": "Agent not found"},
                      post_error=AgentError(404, "Version not found"))
    out = await call("mspbotsagent_list_versions", rows, agent_id="x")
    assert out["error"]["code"] == "not_found" and "versions" not in out
    out = await call("mspbotsagent_rollback_agent", rows, agent_id="x", version=9)
    assert out["error"]["code"] == "not_found"


@pytest.mark.asyncio
async def test_annotations_and_version_validation():
    mcp = FastMCP("t")
    agents.register(mcp, lambda: FakeClient())
    tools = {t.name: t for t in await mcp.list_tools()}
    assert tools["mspbotsagent_list_versions"].annotations.readOnlyHint is True
    rb = tools["mspbotsagent_rollback_agent"].annotations
    assert rb.readOnlyHint is False and rb.destructiveHint is True
    for bad in (0, "abc"):
        with pytest.raises(Exception):
            await mcp.call_tool("mspbotsagent_rollback_agent", {"agent_id": "a", "version": bad})


@pytest.mark.asyncio
async def test_list_versions_marks_a_version_applied_with_a_confirmation_value():
    """PRD-22577 (AC2): the confirmed change is visible in the history from Claude."""
    confirmed = {**_v(2), "confirmedVia": "confirmation_value"}
    client = FakeClient(get_reply=_timeline(confirmed, _v(1)))
    out = await call("mspbotsagent_list_versions", client, agent_id="a1")
    assert [v["confirmed"] for v in out["versions"]] == [True, False]
