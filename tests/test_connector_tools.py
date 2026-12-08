"""list_connector_tools: short default, opt-in schema (PRD-22705). No network."""

import json

import pytest
from mcp.server.fastmcp import FastMCP

from mspbots_agent_mcp.api_client import AgentError
from mspbots_agent_mcp.tools import connectors
from mspbots_agent_mcp.tools._common import NO_TOKEN


class FakeClient:
    def __init__(self, tools=None, error=None):
        self.tools, self.error = tools if tools is not None else [], error

    async def get(self, path, params=None):
        if self.error:
            raise self.error
        return {"success": True, "data": {"tools": self.tools}}


def _tools(n=31):
    out = []
    for i in range(n):
        t = {"name": f"halopsa_t{i}", "enabled": i % 5 != 0, "description": "d" * 200,
             "inputSchema": {"type": "object", "properties": {"x": {"description": "s" * 3000}}},
             "readOnlyHint": True}
        if i % 2:
            t["label"] = f"T{i}"
        if i == 3:
            t["buildOnly"] = True
        out.append(t)
    return out


async def _call(client, **args):
    mcp = FastMCP(name="test")
    connectors.register(mcp, lambda: client)
    args.setdefault("agent_id", "a1")
    args.setdefault("capability_id", "c1")
    res = await mcp.call_tool("mspbotsagent_list_connector_tools", args)
    return res[0][0].text if isinstance(res, tuple) else res[0].text


@pytest.mark.asyncio
async def test_default_is_short_and_complete():  # TC-LCT-002/003
    text = await _call(FakeClient(_tools()))
    data = json.loads(text)
    assert data["count"] == 31 and len(text) < 8000
    assert "inputSchema" not in text and "description" not in text
    assert [t["name"] for t in data["tools"]] == [f"halopsa_t{i}" for i in range(31)]
    assert data["tools"][0]["enabled"] is False and data["tools"][1]["enabled"] is True
    assert "label" not in data["tools"][0] and data["tools"][1]["label"] == "T1"
    assert data["tools"][3]["buildOnly"] is True and "buildOnly" not in data["tools"][1]


@pytest.mark.asyncio
async def test_include_schema():  # TC-LCT-005
    data = json.loads(await _call(FakeClient(_tools()), include_schema=True))
    assert data["count"] == 31
    assert all({"description", "inputSchema", "readOnlyHint"} <= set(t) for t in data["tools"])


@pytest.mark.asyncio
async def test_single_tool():  # TC-LCT-006
    data = json.loads(await _call(FakeClient(_tools()), tool="halopsa_t7"))
    assert data["count"] == 1 and data["tools"][0]["name"] == "halopsa_t7"
    assert "inputSchema" in data["tools"][0] and "description" in data["tools"][0]


@pytest.mark.asyncio
async def test_unknown_tool():  # TC-LCT-007
    err = json.loads(await _call(FakeClient(_tools()), tool="nope"))["error"]
    assert err["code"] == "not_found" and "'nope'" in err["message"] and err["retryable"] is False


@pytest.mark.asyncio
async def test_unchanged_paths():  # TC-LCT-008
    assert json.loads(await _call(FakeClient([])))["count"] == 0
    assert await _call(None) == NO_TOKEN
    err = await _call(FakeClient(error=AgentError(500, "boom")))
    assert json.loads(err)["error"]["message"] == "boom"
    miss = json.loads(await _call(FakeClient(_tools()), agent_id=""))
    assert miss["error"]["code"] == "invalid_argument"


@pytest.mark.asyncio
async def test_description_budget():  # TC-LCT-009
    mcp = FastMCP(name="test")
    connectors.register(mcp, lambda: None)
    t = next(t for t in await mcp.list_tools() if t.name == "mspbotsagent_list_connector_tools")
    assert len(t.description) <= 500 and "include_schema" in t.description and "tool=" in t.description
    assert t.inputSchema["required"] == ["agent_id", "capability_id"]
