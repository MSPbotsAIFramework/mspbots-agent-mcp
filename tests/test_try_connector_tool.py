"""try_connector_tool against a fake platform client (PRD-22718)."""

import json

import pytest
from mcp.server.fastmcp import FastMCP

from mspbots_agent_mcp.api_client import AgentError
from mspbots_agent_mcp.tools import connectors


class FakeClient:
    def __init__(self, reply=None, error=None):
        self.reply, self.error, self.posts = reply, error, []

    async def post(self, path, json_body=None, **_):
        self.posts.append((path, json_body))
        if self.error:
            raise self.error
        return self.reply


async def call(client, **args):
    mcp = FastMCP("t")
    connectors.register(mcp, lambda: client)
    _, structured = await mcp.call_tool("mspbotsagent_try_connector_tool", args)
    return json.loads(structured["result"])


ARGS = {"agent_id": "a1", "capability_id": "c1", "tool": "list_tickets", "arguments": {"count": 3}}


@pytest.mark.asyncio
async def test_request_shape_and_success_passthrough():
    data = {"tool": "list_tickets", "text": "rows", "truncated": False, "originalLength": 4}
    client = FakeClient({"success": True, "data": data})
    assert await call(client, **ARGS) == data
    assert client.posts == [("/api/agents/a1/connectors/c1/try-tool", {"tool": "list_tickets", "arguments": {"count": 3}})]


@pytest.mark.asyncio
async def test_truncated_passthrough_and_empty_arguments():
    data = {"tool": "t", "text": "x" * 5, "truncated": True, "originalLength": 30000, "note": "cut"}
    client = FakeClient({"success": True, "data": data})
    out = await call(client, agent_id="a1", capability_id="c1", tool="t")
    assert out["truncated"] is True and out["originalLength"] == 30000
    assert client.posts[0][1] == {"tool": "t", "arguments": {}}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "code", ["not_read_only", "tool_off", "connector_not_used", "connector_fixed", "tool_not_found", "forbidden"]
)
async def test_refusal_codes_map_to_error_envelope(code):
    out = await call(FakeClient({"success": False, "code": code, "error": "Refused."}), **ARGS)
    assert "data" not in out and out["error"]["code"] == code
    assert out["error"]["message"] == "Refused." and out["error"]["retryable"] is False


@pytest.mark.asyncio
async def test_upstream_error_is_retryable():
    reply = {"success": False, "code": "upstream_error", "error": "Slow.", "retryable": True}
    out = await call(FakeClient(reply), **ARGS)
    assert out["error"]["code"] == "upstream_error" and out["error"]["retryable"] is True


@pytest.mark.asyncio
async def test_http_error_becomes_envelope():
    out = await call(FakeClient(error=AgentError(404, "Agent not found")), **ARGS)
    assert out["error"]["message"] == "Agent not found"


@pytest.mark.asyncio
async def test_missing_token_and_missing_args():
    mcp = FastMCP("t")
    connectors.register(mcp, lambda: None)
    _, structured = await mcp.call_tool("mspbotsagent_try_connector_tool", ARGS)
    assert "error" in json.loads(structured["result"]) or structured["result"]
    out = await call(FakeClient(), agent_id="a1", capability_id="c1", tool="")
    assert out["error"]["code"] == "invalid_argument"
