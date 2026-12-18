"""PRD-22852: form filter on upsert_trigger."""
import pytest
from mcp.server.fastmcp import FastMCP

from mspbots_agent_mcp.api_client import AgentError
from mspbots_agent_mcp.tools.triggers import register


class FakeClient:
    def __init__(self, error=None):
        self.calls, self.error = [], error

    async def post(self, path, json_body=None):
        self.calls.append(("POST", path, json_body))
        if self.error:
            raise self.error
        return {"success": True, "data": {}}

    async def put(self, path, json_body=None):
        self.calls.append(("PUT", path, json_body))
        if self.error:
            raise self.error
        return {"success": True, "data": {}}


async def call(client, args):
    mcp = FastMCP("test")
    register(mcp, lambda: client)
    return (await mcp.call_tool("mspbotsagent_upsert_trigger", args))[0][0].text


FORMS = {
    "agent_id": "a1", "name": "n", "prompt": "p", "type": "event",
    "trigger_integration": "mspbots-forms", "trigger_events": ["response.submitted"],
}


@pytest.mark.asyncio
async def test_create_sends_filter():
    c = FakeClient()
    await call(c, {**FORMS, "form_ids": ["f1"]})
    body = c.calls[0][2]
    assert body["triggerFilter"] == {"formIds": ["f1"]}
    assert body["triggerIntegration"] == "mspbots-forms" and "enabled" not in body


@pytest.mark.asyncio
async def test_client_required():
    c = FakeClient()
    await call(c, {**FORMS, "form_ids": ["f1"], "client_required": True})
    assert c.calls[0][2]["triggerFilter"] == {"formIds": ["f1"], "clientRequired": True}


@pytest.mark.asyncio
async def test_client_required_needs_forms():
    c = FakeClient()
    assert await call(c, {**FORMS, "client_required": True}) == "Error: client_required needs form_ids"
    assert await call(c, {"task_id": "t1", "client_required": True}) == "Error: client_required needs form_ids"
    assert c.calls == []


@pytest.mark.asyncio
async def test_update_sends_filter_only():
    c = FakeClient()
    await call(c, {"task_id": "t1", "form_ids": ["f2"]})
    assert c.calls == [("PUT", "/api/tasks/t1", {"triggerFilter": {"formIds": ["f2"]}})]


@pytest.mark.asyncio
async def test_no_form_refusal_passthrough():
    msg = "Select at least one form for a MSPbots Forms trigger"
    out = await call(FakeClient(error=AgentError(400, msg)), FORMS)
    assert msg in out


@pytest.mark.asyncio
async def test_filter_with_conditions_refusal_passthrough():
    # trigger_conditions (PRD-22773) is not on main yet: this checks the pass-through of the
    # platform's refusal on a form-filter call; the conditions-together case runs on INT.
    msg = "A trigger cannot have both triggerConditions and a Forms triggerFilter set"
    out = await call(FakeClient(error=AgentError(400, msg)), {**FORMS, "form_ids": ["f1"]})
    assert msg in out


@pytest.mark.asyncio
async def test_description_names_submitted_event():
    # PRD-22852 r2: a plain submission emits response.submitted, not response.executed
    mcp = FastMCP("test")
    register(mcp, lambda: FakeClient())
    tool = next(t for t in await mcp.list_tools() if t.name == "mspbotsagent_upsert_trigger")
    assert "response.submitted" in tool.description
    assert "response.executed" not in tool.description
