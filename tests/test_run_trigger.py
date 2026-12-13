"""PRD-22707: explicit write semantics and honest run-on-create feedback."""
import json
import pytest
from mcp.server.fastmcp import FastMCP
from mspbots_agent_mcp.tools.triggers import register

class FakeClient:
    def __init__(self, reply):
        self.reply = reply
        self.calls = []

    async def post(self, path, json_body=None):
        self.calls.append((path, json_body))
        return self.reply

async def call(client, tool, args):
    mcp = FastMCP("test")
    register(mcp, lambda: client)
    result = await mcp.call_tool(tool, args)
    return json.loads(result[0][0].text)

@pytest.mark.asyncio
async def test_run_is_non_idempotent_write():
    mcp = FastMCP("test")
    register(mcp, lambda: None)
    tool = next(t for t in await mcp.list_tools() if t.name == "mspbotsagent_run_trigger")
    assert tool.annotations.readOnlyHint is False
    assert tool.annotations.destructiveHint is True  # PRD-22762: starts a real run
    assert not tool.annotations.idempotentHint

@pytest.mark.asyncio
@pytest.mark.parametrize("reply", [
    {"success": True, "data": {"runId": "r1", "threadId": "t1"}},
    {"success": False, "error": "Agent is offline; switch it on in Agent Hub first.", "code": "AGENT_OFFLINE"},
    {"success": False, "error": "Task not found"},
])
async def test_run_relays_platform_reply(reply):
    client = FakeClient(reply)
    assert await call(client, "mspbotsagent_run_trigger", {"task_id": "task1"}) == reply
    assert client.calls == [("/api/tasks/task1/run", None)]

@pytest.mark.asyncio
@pytest.mark.parametrize("data,run,wants_note", [
    ({"run_started": False, "paused_reason": "created_by_api"}, True, True),
    ({"paused_reason": "created_by_api"}, True, True),
    ({"run_started": True}, True, False),
    ({"run_started": False}, None, False),
])
async def test_create_run_note(data, run, wants_note):
    client = FakeClient({"success": True, "data": data})
    args = {"agent_id": "a1", "name": "daily", "prompt": "hello", "type": "recurring", "schedule": "0 5 * * *"}
    if run is not None:
        args["run"] = run
    result = await call(client, "mspbotsagent_upsert_trigger", args)
    assert ("note" in result) == wants_note
    if wants_note:
        assert "did not start" in result["note"]
        assert "Agent Hub" in result["note"]
