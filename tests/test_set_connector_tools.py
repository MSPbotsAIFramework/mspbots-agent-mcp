"""set_connector_tools against a fake platform client (PRD-22706)."""

import json

import pytest
from mcp.server.fastmcp import FastMCP

from mspbots_agent_mcp.tools import connectors


class FakeClient:
    def __init__(self, put_reply):
        self.put_reply, self.puts = put_reply, []

    async def put(self, path, json_body=None, **_):
        self.puts.append((path, json_body))
        return self.put_reply


async def call(client, **args):
    mcp = FastMCP("t")
    connectors.register(mcp, lambda: client)
    _, structured = await mcp.call_tool("mspbotsagent_set_connector_tools", args)
    return json.loads(structured["result"])


ARGS = {"agent_id": "a1", "capability_id": "c1", "tools": ["upsert_trigger"], "enabled": False}


@pytest.mark.asyncio
async def test_connector_fixed_refusal_is_an_error_with_mcp_guidance():
    client = FakeClient({"success": False, "code": "connector-fixed", "error": "Fixed by the platform."})
    out = await call(client, **ARGS)
    assert "data" not in out and out["error"]["code"] == "invalid_argument"
    msg = out["error"]["message"]
    assert msg.startswith("Fixed by the platform.")
    assert "mspbotsagent_set_sop_procedure" in msg and "mspbotsagent_upsert_agent_approval" in msg


@pytest.mark.asyncio
async def test_other_business_failure_has_no_guidance():
    out = await call(FakeClient({"success": False, "code": "x", "error": "Nope."}), **ARGS)
    assert out["error"]["message"] == "Nope."


@pytest.mark.asyncio
async def test_success_payload_is_unchanged():
    reply = {"success": True, "data": {"agentId": "a1", "tools": [{"name": "t", "enabled": True}]}}
    out = await call(FakeClient(reply), **ARGS)
    assert out == reply["data"]
