"""list_connections / list_skills against a fake client (PRD-22579). GET only."""

import json

import pytest
from mcp.server.fastmcp import FastMCP

from mspbots_agent_mcp.api_client import AgentError
from mspbots_agent_mcp.tools import catalog
from mspbots_agent_mcp.tools._catalog_view import project_connection, project_skill

SECRETS = ("sk-SECRET", "Bearer abc", "hunter2", "probe-detail-text", "https://x.test/mcp?key=")


class FakeClient:
    def __init__(self, catalog_rows=None, probed_rows=None, skills=None, org_skills=None, fail=None):
        self.catalog_rows = catalog_rows or []
        self.probed_rows = probed_rows or []
        self.skills, self.org_skills, self.fail = skills or [], org_skills or [], fail
        self.gets = []

    async def get(self, path, params=None):
        self.gets.append((path, params))
        if self.fail and path.endswith(self.fail[0]):
            raise self.fail[1]
        if path.endswith("/catalog"):
            return {"data": self.probed_rows if params else self.catalog_rows}
        key = self.skills if path.endswith("/skills") else self.org_skills
        return {"success": True, "data": {"list": key, "count": len(key)}}

    async def post(self, *a, **k):
        raise AssertionError("write call")

    put = delete = post


async def call(client, tool, **args):
    mcp = FastMCP("t")
    catalog.register(mcp, lambda: client)
    _, structured = await mcp.call_tool(tool, args)
    return json.loads(structured["result"])


def row(i, enabled=True, integration=None):
    return {"id": i, "name": f"App {i}", "integration": integration or f"int-{i}", "scope": "mspbots",
            "enabled": enabled, "url": "https://x.test/mcp?key=sk-SECRET", "headers": {"Authorization": "Bearer abc"},
            "config": {"password": "hunter2"}}


def probed(i, status="listed", names=("a", "b")):
    return {"id": i, "url": "https://x.test/mcp?key=sk-SECRET",
            "health": {"connected": True, "runnable": True, "outcome": "ok", "detail": "probe-detail-text", "probedAt": "t"},
            "tools": {"status": status, "count": len(names),
                      "items": [{"name": n, "inputSchema": {"password": "hunter2"}} for n in names]}}


def test_projection_drops_every_secret():  # TC-CAT-002
    out = json.dumps(project_connection(row("1"), probed("1")))
    assert not [s for s in SECRETS if s in out]
    assert '"names": ["a", "b"]' in out


@pytest.mark.asyncio
async def test_only_installed_and_second_read_asks_for_them():  # TC-CAT-003
    c = FakeClient([row("1"), row("2", enabled=False), row("3")], [probed("1"), probed("3")])
    out = await call(c, "mspbotsagent_list_connections")
    assert [r["id"] for r in out["connections"]] == ["1", "3"] and out["count"] == 2
    assert c.gets[1][1] == {"include": "tools,health", "connector": "1,3"}
    assert not [s for s in SECRETS if s in json.dumps(out)]


@pytest.mark.asyncio
async def test_unavailable_tools_give_null_names():  # TC-CAT-004
    c = FakeClient([row("1"), row("2")], [probed("1", status="unavailable", names=()), probed("2")])
    out = (await call(c, "mspbotsagent_list_connections"))["connections"]
    assert out[0]["tools"] == {"status": "unavailable", "count": None, "names": None}
    assert out[1]["tools"]["names"] == ["a", "b"]


@pytest.mark.asyncio
async def test_filter_without_match_skips_second_read():  # TC-CAT-005
    c = FakeClient([row("1")])
    out = await call(c, "mspbotsagent_list_connections", connector="nope")
    assert out == {"count": 0, "connections": []} and len(c.gets) == 1


@pytest.mark.asyncio
async def test_system_connector_flagged():
    c = FakeClient([row("1", integration="mspbots-agent")], [probed("1")])
    assert (await call(c, "mspbotsagent_list_connections"))["connections"][0]["system"] is True


def test_skill_projection():  # TC-SKL-002
    out = project_skill({"name": "triage", "scope": "org", "description": "\nLine one\nline two", "enabled": True,
                         "instructions": "SECRET", "fileList": ["x"], "updatedBy": "u"})
    assert out == {"name": "triage", "scope": "org", "description": "Line one", "enabled": True}
    assert len(project_skill({"name": "n", "description": "x" * 500})["description"]) == 200


@pytest.mark.asyncio
async def test_list_skills_merges_both_feeds():
    c = FakeClient(skills=[{"name": "a", "scope": "mspbots"}], org_skills=[{"name": "b", "scope": "org"}])
    out = await call(c, "mspbotsagent_list_skills")
    assert [s["name"] for s in out["skills"]] == ["a", "b"] and out["count"] == 2


@pytest.mark.asyncio
async def test_list_skills_error_is_not_partial():  # TC-SKL-003
    c = FakeClient(skills=[{"name": "a"}], fail=("org-skills", AgentError(403, "forbidden")))
    out = await call(c, "mspbotsagent_list_skills")
    assert "skills" not in out and "count" not in out
    assert out["error"]["code"] == "unauthorized"
