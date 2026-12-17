"""The subagent tools (PRD-22855) against a fake platform client.

The platform (POST /api/agents/{id}/subagent-changes, GET /api/agents/{id}/subagents) keeps the
confirmation; this server only sends the request and renders the answer."""

import json

import pytest
from _links import LinkMixin
from mcp.server.fastmcp import FastMCP

from mspbots_agent_mcp.api_client import AgentError
from mspbots_agent_mcp.tools import subagents

PART_ADD = {"part": "subagent", "key": "agent-b1", "before": None,
            "after": {"name": "vm-test-subagent-b", "delegate": "VM-TEST subagent B", "agentRef": "b1"}}
PART_REMOVE = {"part": "subagent", "key": "agent-b1", "after": None,
               "before": {"name": "vm-test-subagent-b", "delegate": "VM-TEST subagent B", "agentRef": "b1"}}
PREVIEW_ON = {"success": True, "data": {
    "applied": False, "agentId": "a1", "name": "VM-TEST subagent A", "active": True, "parts": [PART_ADD],
    "confirmation": {"value": "cfm_7QK2M9X4T1AB0000", "expiresAt": "2026-12-17T08:52:00.000Z"}}}
PREVIEW_OFF = {"success": True, "data": {
    "applied": False, "agentId": "a1", "name": "VM-TEST subagent A", "active": False, "parts": [PART_REMOVE], "dryRun": True}}
APPLIED = {"success": True, "data": {"applied": True, "confirmed": False, "subagent": {"file": "agent-b1"}, "version": 7}}
LIST = {"success": True, "data": {"subagents": [
    {"file": "agent-b1", "name": "vm-test-subagent-b", "description": "Reads B", "assistantId": "as-b",
     "agentRef": "b1", "delegate": "VM-TEST subagent B", "body": "SECRET"}]}}


class FakeClient(LinkMixin):
    def __init__(self, reply=None, error=None):
        self.calls = []
        self.reply = reply if reply is not None else APPLIED
        self.error = error

    async def _answer(self, method, path, body=None):
        self.calls.append((method, path, body))
        if self.error:
            raise self.error
        return self.reply

    async def get(self, path, params=None):
        return await self._answer("GET", path)

    async def post(self, path, json_body=None, **_):
        return await self._answer("POST", path, json_body)


async def call(client, tool, **args):
    mcp = FastMCP("t")
    subagents.register(mcp, lambda: client)
    _, structured = await mcp.call_tool(f"mspbotsagent_{tool}", args)
    return structured["result"]


@pytest.mark.asyncio
async def test_list_flattens_to_file_delegate_and_description():
    client = FakeClient(LIST)
    out = json.loads(await call(client, "list_subagents", agent_id="a1"))
    assert client.calls == [("GET", "/api/agents/a1/subagents", None)]
    assert out == {"subagents": [{"file": "agent-b1", "delegate": {"id": "b1", "name": "VM-TEST subagent B"}, "description": "Reads B"}]}
    empty = json.loads(await call(FakeClient({"success": True, "data": {"subagents": []}}), "list_subagents", agent_id="a1"))
    assert empty == {"subagents": []}


@pytest.mark.asyncio
async def test_add_posts_op_and_delegate_and_returns_the_applied_answer():
    client = FakeClient()
    out = json.loads(await call(client, "add_subagent", agent_id="a1", delegate_agent_id="b1"))
    assert client.calls == [("POST", "/api/agents/a1/subagent-changes", {"op": "add", "delegateAgentId": "b1", "mode": "apply"})]
    assert out["applied"] is True and out["version"] == 7


@pytest.mark.asyncio
async def test_first_call_on_a_switched_on_agent_shows_the_list_and_the_value():
    text = await call(FakeClient(PREVIEW_ON), "add_subagent", agent_id="a1", delegate_agent_id="b1")
    assert 'NOT CHANGED YET: "VM-TEST subagent A" is switched on.' in text
    assert '1. Add subagent vm-test-subagent-b -> delegates to agent "VM-TEST subagent B" (b1)' in text
    assert "Confirmation value: cfm_7QK2M9X4T1AB0000 (one use, this agent and this change only, valid until 08:52 UTC)" in text
    assert 'call mspbotsagent_add_subagent again with agent_id and confirmation="cfm_7QK2M9X4T1AB0000".' in text


@pytest.mark.asyncio
async def test_remove_dry_run_and_confirmation_alone():
    client = FakeClient(PREVIEW_OFF)
    text = await call(client, "remove_subagent", agent_id="a1", name="agent-b1", dry_run=True)
    assert client.calls[0][2] == {"op": "remove", "name": "agent-b1", "mode": "preview"}
    assert text.startswith("DRY RUN: nothing was changed.")
    assert '1. Remove subagent vm-test-subagent-b (delegates to agent "VM-TEST subagent B")' in text
    for tool in ("add_subagent", "remove_subagent"):
        client = FakeClient()
        await call(client, tool, agent_id="a1", confirmation=" cfm_7QK2M9X4T1AB0000 ")
        assert client.calls == [("POST", "/api/agents/a1/subagent-changes", {"confirmation": "cfm_7QK2M9X4T1AB0000", "mode": "apply"})]


@pytest.mark.asyncio
async def test_bad_combinations_are_invalid_arguments():
    both = json.loads(await call(FakeClient(), "add_subagent", agent_id="a1", delegate_agent_id="b1", dry_run=True, confirmation="cfm_X"))
    assert both["error"]["code"] == "invalid_argument"
    none = json.loads(await call(FakeClient(), "remove_subagent", agent_id="a1"))
    assert none["error"]["code"] == "invalid_argument"


@pytest.mark.asyncio
async def test_platform_refusals_are_relayed_as_plain_text():
    for status, text in ((404, "Agent not found"), (400, "An agent cannot be its own subagent"),
                         (403, "Only the owners can change this agent")):
        out = json.loads(await call(FakeClient(error=AgentError(status, text)), "add_subagent", agent_id="a1", delegate_agent_id="x"))
        assert out["error"]["message"] == text
    refused = {"success": False, "error": "This confirmation value was already used. Nothing was changed."}
    out = await call(FakeClient(refused), "add_subagent", agent_id="a1", confirmation="cfm_X")
    assert "already used" in out
