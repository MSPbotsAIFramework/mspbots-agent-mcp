"""PRD-22773: upsert_trigger passes trigger_conditions and an exact expires_at / never."""
import pytest
from mcp.server.fastmcp import FastMCP

from mspbots_agent_mcp.api_client import AgentError
from mspbots_agent_mcp.tools.triggers import register, trigger_body

COND = [{"field": "status_id", "operator": "is", "value": 1}]
CREATE = {"agent_id": "a1", "name": "n", "prompt": "p", "type": "event",
          "trigger_integration": "halopsa", "trigger_events": ["ticket.created"]}


class FakeClient:
    def __init__(self, error=None):
        self.calls, self.error = [], error

    async def post(self, path, json_body=None):
        if self.error:
            raise self.error
        self.calls.append(("POST", path, json_body))
        return {"success": True, "data": {}}

    async def put(self, path, json_body=None):
        self.calls.append(("PUT", path, json_body))
        return {"success": True, "data": {}}


async def call(client, args):
    mcp = FastMCP("t")
    register(mcp, lambda: client)
    return (await mcp.call_tool("mspbotsagent_upsert_trigger", args))[0][0].text


def test_body_maps_conditions_and_dates():
    assert trigger_body(trigger_conditions=COND)["triggerConditions"] == COND
    assert trigger_body(expires_at="never")["expiresAt"] is None
    assert trigger_body(expires_at="2099-01-31")["expiresAt"] == "2099-01-31"
    assert "triggerConditions" not in trigger_body(name="x") and "expiresAt" not in trigger_body(name="x")


@pytest.mark.asyncio
async def test_create_and_update_send_conditions_and_expiry():
    client = FakeClient()
    await call(client, {**CREATE, "trigger_conditions": COND, "expires_at": "never"})
    group = {"op": "OR", "conditions": COND}
    await call(client, {"task_id": "t1", "trigger_conditions": group, "expires_at": "2099-01-31"})
    assert client.calls[0][2]["triggerConditions"] == COND and client.calls[0][2]["expiresAt"] is None
    assert client.calls[1][:2] == ("PUT", "/api/tasks/t1") and client.calls[1][2] == {"triggerConditions": group, "expiresAt": "2099-01-31"}


@pytest.mark.asyncio
@pytest.mark.parametrize("extra,text", [
    ({"expires_at": "2099-01-31", "expires_in_days": 5}, "cannot be used together"),
    ({"expires_at": "31/01/2099"}, "must be a date"),
    ({"expires_at": "2099-02-30"}, "must be a date"),
    ({"expires_at": "2000-01-01"}, "must not be in the past"),
])
async def test_refused_before_any_call(extra, text):
    client = FakeClient()
    out = await call(client, {**CREATE, **extra})
    assert out.startswith("Error:") and text in out and client.calls == []


@pytest.mark.asyncio
async def test_platform_refusal_text_is_passed_through():
    client = FakeClient(AgentError(400, "A ticket-event trigger saved through an API key needs at least one condition"))
    out = await call(client, CREATE)
    assert "needs at least one condition" in out and client.calls == []


@pytest.mark.asyncio
async def test_expires_in_days_alone_still_works():
    client = FakeClient()
    await call(client, {**CREATE, "expires_in_days": 5})
    assert "expiresAt" in client.calls[0][2] and "triggerConditions" not in client.calls[0][2]
