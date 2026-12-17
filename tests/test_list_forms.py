"""PRD-22852: mspbotsagent_list_forms."""
import json

import pytest
from mcp.server.fastmcp import FastMCP

from mspbots_agent_mcp.api_client import AgentError
from mspbots_agent_mcp.tools.triggers import register


class FakeClient:
    def __init__(self, reply=None, error=None):
        self.reply, self.error, self.calls = reply, error, []

    async def get(self, path, params=None):
        self.calls.append((path, params))
        if self.error:
            raise self.error
        return self.reply


async def call(client):
    mcp = FastMCP("test")
    register(mcp, lambda: client)
    return (await mcp.call_tool("mspbotsagent_list_forms", {}))[0][0].text


@pytest.mark.asyncio
async def test_rows():
    c = FakeClient({"success": True, "data": {"list": [{"id": "f1", "title": "Onboarding", "status": "published"}]}})
    out = json.loads(await call(c))
    assert c.calls == [("/api/tasks/forms", None)]
    assert out == {"forms": [{"id": "f1", "name": "Onboarding", "status": "published"}]}


@pytest.mark.asyncio
async def test_empty():
    out = json.loads(await call(FakeClient({"success": True, "data": {"list": []}})))
    assert out == {"forms": []}


@pytest.mark.asyncio
async def test_error():
    out = await call(FakeClient(error=AgentError(502, "app-forms unavailable")))
    assert "app-forms unavailable" in out


@pytest.mark.asyncio
async def test_no_token():
    assert "No Agent Platform credentials" in await call(None)
