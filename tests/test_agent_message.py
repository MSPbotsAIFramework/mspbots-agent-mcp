"""PRD-22770: mspbotsagent_send_agent_message -- request shape, timeout, no retry, reply mapping."""
import json

import pytest
from mcp.server.fastmcp import FastMCP

from mspbots_agent_mcp.api_client import AgentError
from mspbots_agent_mcp.tools._run_text import CHAT_READ_TIMEOUT
from mspbots_agent_mcp.tools.agent_message import register

TOOL = "mspbotsagent_send_agent_message"


class FakeClient:
    def __init__(self, reply=None, error=None):
        self.reply, self.error, self.calls = reply, error, []

    async def post(self, path, json_body=None, **kwargs):
        self.calls.append((path, json_body, kwargs))
        if self.error:
            raise self.error
        return self.reply

    def run_url(self, agent_id, run_id):
        return f"https://host/next/agent/{agent_id}?run={run_id}"


def _ai(text):
    return {"messages": [{"type": "human", "content": "hi"}, {"type": "ai", "content": text}]}


def _ok(result, run_id="r1"):
    return {"success": True, "data": {"agentId": "a1", "mode": "test", "threadId": "t1", "runId": run_id, "result": result}}


async def call(client, args):
    mcp = FastMCP("test")
    register(mcp, lambda: client)
    out = await mcp.call_tool(TOOL, args)
    return json.loads(out[0][0].text)


@pytest.mark.asyncio
async def test_tool_is_a_declared_write_and_says_so():
    mcp = FastMCP("test")
    register(mcp, lambda: None)
    tool = next(t for t in await mcp.list_tools() if t.name == TOOL)
    assert tool.annotations.readOnlyHint is False
    assert tool.annotations.destructiveHint is True
    assert tool.description.startswith("Write tool: starts a real run")
    assert len(tool.description) <= 500
    assert set(tool.inputSchema["required"]) == {"agent_id", "message", "mode"}
    assert "token" not in json.dumps(tool.inputSchema).lower()


@pytest.mark.asyncio
async def test_posts_to_message_route_with_long_timeout_and_no_retry():
    client = FakeClient(_ok(_ai("hello")))
    result = await call(client, {"agent_id": "a1", "message": "Say hello", "mode": "test"})
    path, body, kwargs = client.calls[0]
    assert path == "/api/agents/a1/message"
    assert body == {"message": "Say hello", "mode": "test"}
    assert kwargs == {"read_timeout": CHAT_READ_TIMEOUT, "retries": 0}
    assert CHAT_READ_TIMEOUT == 300
    assert (result["status"], result["reply"], result["runId"], result["threadId"]) == ("completed", "hello", "r1", "t1")
    assert result["url"].endswith("?run=r1")


@pytest.mark.asyncio
async def test_thread_id_is_sent_to_continue_a_thread():
    client = FakeClient(_ok(_ai("code word is pear")))
    await call(client, {"agent_id": "a1", "message": "again", "mode": "build", "thread_id": "t1"})
    assert client.calls[0][1] == {"message": "again", "mode": "build", "threadId": "t1"}


@pytest.mark.asyncio
async def test_held_write_is_interrupted():
    paused = {**_ai("asking"), "__interrupt__": [{"value": {"action_requests": [{"name": "write_file", "args": {"path": "x"}}]}}]}
    result = await call(FakeClient(_ok(paused)), {"agent_id": "a1", "message": "m", "mode": "test"})
    assert result["status"] == "interrupted"
    assert result["pausedActions"][0]["action"] == "write_file"


@pytest.mark.asyncio
async def test_no_reply_and_missing_run_id():
    result = await call(FakeClient(_ok({"messages": []}, run_id=None)), {"agent_id": "a1", "message": "m", "mode": "test"})
    assert result["status"] == "no_reply" and result["runId"] is None and "url" not in result and "note" in result


@pytest.mark.asyncio
async def test_failed_run_and_platform_errors_map_to_envelopes():
    failed = await call(FakeClient({"success": False, "error": "Agent run failed", "details": "500: boom"}), {"agent_id": "a1", "message": "m", "mode": "test"})
    assert "boom" in json.dumps(failed)
    errored = await call(FakeClient(_ok({"__error__": {"message": "model refused"}})), {"agent_id": "a1", "message": "m", "mode": "test"})
    assert "model refused" in json.dumps(errored)


@pytest.mark.asyncio
async def test_timeout_says_the_run_continues_and_not_to_resend():
    result = await call(FakeClient(error=AgentError(0, "read timeout")), {"agent_id": "a1", "message": "m", "mode": "test"})
    assert "never re-send" in json.dumps(result).lower() or "do not re-send" in json.dumps(result).lower()
