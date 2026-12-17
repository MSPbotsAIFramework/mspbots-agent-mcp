"""get_agent_setup against a fake client (PRD-22854). GET only; no credential in or out."""

import json

import pytest
from mcp.server.fastmcp import FastMCP

from mspbots_agent_mcp.api_client import AgentError
from mspbots_agent_mcp.tools import agent_setup

HOST = "https://int.example.test"
SETTINGS = f"{HOST}/apps/mb-platform-agent/agent-settings?agentId=ag_1"
CONNECTIONS = f"{HOST}/apps/mb-platform-agent/next/connections"
ADMIN_LINE = "An admin of your tenant finishes this in Agent settings."


class FakeClient:
    def app_url(self, path):
        return f"{HOST}/apps/mb-platform-agent{path}"

    def __init__(self, data=None, fail=None):
        self.data, self.fail, self.gets = data, fail, []

    async def get(self, path, params=None):
        self.gets.append((path, params))
        if self.fail:
            raise self.fail
        return {"success": True, "data": self.data}

    async def post(self, *a, **k):
        raise AssertionError("write call")

    put = delete = post


def state(is_admin=True, teams=False, phone=None, connections=()):
    return {
        "agent_id": "ag_1",
        "teams": {"set_up": teams},
        "phone": {"bound": True, "number": phone} if phone else {"bound": False},
        "connections": list(connections),
        "viewer": {"is_admin": is_admin},
    }


def conn(st="not_connected", can=False, name="ConnectWise", integration="connectwise"):
    return {"id": "c1", "name": name, "integration": integration, "state": st, "can_connect": can}


async def call(client, **args):
    mcp = FastMCP("t")
    agent_setup.register(mcp, lambda: client)
    _, structured = await mcp.call_tool("mspbotsagent_get_agent_setup", args or {"agent_id": "ag_1"})
    return json.loads(structured["result"])


@pytest.mark.asyncio
async def test_admin_gets_links_without_notes():  # TC-SETUP-001/002/003
    out = await call(FakeClient(state(connections=[conn(can=True)])))
    assert out["teams"] == {"set_up": False, "action": {"link": SETTINGS}}
    assert out["phone"] == {"bound": False, "action": {"link": SETTINGS}}
    assert out["connections"] == [
        {"name": "ConnectWise", "state": "not_connected",
         "action": {"link": CONNECTIONS}}
    ]


@pytest.mark.asyncio
async def test_non_admin_gets_the_admin_line_instead_of_a_click():  # TC-SETUP-004/005/012
    out = await call(FakeClient(state(is_admin=False, connections=[conn(can=False), conn(can=True, name="B", integration="b")])))
    assert out["teams"]["action"] == {"link": SETTINGS, "note": ADMIN_LINE}
    assert out["phone"]["action"]["note"] == ADMIN_LINE
    first, second = out["connections"]
    assert first["action"]["note"] == "An admin of your tenant finishes this on the Connections page."
    assert "note" not in second["action"]


@pytest.mark.asyncio
async def test_set_up_items_have_no_action_and_phone_returns_number():  # TC-SETUP-006/011
    out = await call(FakeClient(state(teams=True, phone="+15551230000", connections=[conn("connected")])))
    assert out["teams"] == {"set_up": True}
    assert out["phone"] == {"bound": True, "number": "+15551230000"}
    assert out["connections"] == [{"name": "ConnectWise", "state": "connected"}]


@pytest.mark.asyncio
async def test_reauth_and_unavailable():  # TC-SETUP-007/012
    out = await call(FakeClient(state(connections=[conn("needs_reauth", can=True), conn("unavailable", integration="x")])))
    reauth, unavailable = out["connections"]
    assert reauth["state"] == "needs_reauthorising"
    assert reauth["action"] == {"link": CONNECTIONS}  # TC-SETUP-015
    assert unavailable == {"name": "ConnectWise", "state": "unavailable"}


@pytest.mark.asyncio
async def test_no_secret_in_output_even_if_platform_sent_one():  # TC-SETUP-008/009
    data = state(connections=[conn()])
    data["teams"].update(app_password="SECRET-PW", app_id="APPID")
    data["connections"][0].update(headers={"Authorization": "SECRET-HDR"}, url="https://x?key=SECRET-URL")
    data["connections"][0]["integration_headers"] = {"X-Api-Key": "MARKER-HDR-7731"}  # TC-SETUP-016
    text = json.dumps(await call(FakeClient(data)))
    assert not [s for s in ("SECRET", "APPID", "MARKER", "headers", "url=") if s in text]


@pytest.mark.asyncio
async def test_input_schema_is_only_agent_id():  # TC-SETUP-010
    mcp = FastMCP("t")
    agent_setup.register(mcp, lambda: None)
    tool = {t.name: t for t in await mcp.list_tools()}["mspbotsagent_get_agent_setup"]
    assert list(tool.inputSchema["properties"]) == ["agent_id"]
    assert len(tool.description or "") <= 500
    assert tool.annotations.readOnlyHint is True


@pytest.mark.asyncio
async def test_missing_route_and_other_tenant():  # TC-SETUP-013
    missing = await call(FakeClient(fail=AgentError(404, "Not found")))
    assert missing["error"]["code"] == "not_available"
    other = await call(FakeClient(fail=AgentError(404, "Agent not found")))
    assert other["error"]["code"] == "not_found"
    assert "teams" not in other
