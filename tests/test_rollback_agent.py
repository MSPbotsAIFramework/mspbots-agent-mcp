"""rollback_agent asks first on a switched-on agent (PRD-22712), against a fake platform client.

The platform (POST /api/agents/{id}/versions/{version}/restore with confirmFirst) keeps the
confirmation; this server only sends the request and renders the answer."""

import json

import pytest
from _links import LinkMixin
from mcp.server.fastmcp import FastMCP

from mspbots_agent_mcp.config import Settings
from mspbots_agent_mcp.server import create_mcp_server
from mspbots_agent_mcp.tools import agents

PREVIEW_ON = {
    "success": True,
    "data": {
        "applied": False,
        "agentId": "a1",
        "name": "VM-TEST MCP rollback confirm on",
        "active": True,
        "targetVersion": 2,
        "parts": [
            {"part": "setting", "key": "toolCallLimit", "before": 30, "after": 20},
            {"part": "instructions", "before": "Route to Service Desk.", "after": "Route to Tier 1."},
            {"part": "file", "key": "clients/acme.md", "before": "old note", "after": "new note"},
        ],
        "confirmation": {"value": "cfm_7QK2M9X4T1AB0000", "expiresAt": "2026-12-09T08:52:00.000Z"},
    },
}

APPLIED = {
    "success": True,
    "data": {"changed": True, "applied": True, "confirmed": True, "action": "restore",
             "from": {"version": 2}, "previous": {"version": 5}, "version": 6},
}


class FakeClient(LinkMixin):
    def __init__(self, reply=None):
        self.calls = []
        self.reply = reply if reply is not None else APPLIED

    async def post(self, path, json_body=None, **_):
        self.calls.append((path, json_body))
        return self.reply


async def call(client, **args):
    mcp = FastMCP("t")
    agents.register(mcp, lambda: client)
    _, structured = await mcp.call_tool("mspbotsagent_rollback_agent", args)
    return structured["result"]


@pytest.mark.asyncio
async def test_tc_rbc_001_first_call_on_a_switched_on_agent_shows_the_change_list_and_a_value():
    client = FakeClient(PREVIEW_ON)
    text = await call(client, agent_id="a1", version=2)
    assert client.calls == [("/api/agents/a1/versions/2/restore", {"confirmFirst": True, "mode": "apply"})]
    assert 'NOT CHANGED YET: "VM-TEST MCP rollback confirm on" is switched on.' in text
    assert "This rollback waits for the person's confirmation." in text
    assert "Rollback to version 2." in text
    assert "1. Setting toolCallLimit: 30 -> 20" in text
    assert "2. Instructions" in text and "   - Route to Service Desk." in text and "   + Route to Tier 1." in text
    assert "3. File clients/acme.md" in text
    assert "Confirmation value: cfm_7QK2M9X4T1AB0000 (one use, this agent and this rollback only, valid until 08:52 UTC)" in text
    assert 'call mspbotsagent_rollback_agent again with agent_id and confirmation="cfm_7QK2M9X4T1AB0000".' in text


@pytest.mark.asyncio
async def test_tc_rbc_002_second_call_with_the_value_alone_applies_the_previewed_target():
    client = FakeClient(APPLIED)
    out = json.loads(await call(client, agent_id="a1", confirmation=" cfm_7QK2M9X4T1AB0000 "))
    assert client.calls == [("/api/agents/a1/versions/confirmed/restore",
                             {"confirmFirst": True, "mode": "apply", "confirmation": "cfm_7QK2M9X4T1AB0000"})]
    assert (out["changed"], out["confirmed"], out["restored_version"], out["previous_version"], out["new_version"]) == (
        True, True, 2, 5, 6)


@pytest.mark.asyncio
async def test_second_call_with_version_sends_it_for_the_platform_to_check():
    client = FakeClient(APPLIED)
    await call(client, agent_id="a1", version=2, confirmation="cfm_X")
    assert client.calls[0][0] == "/api/agents/a1/versions/2/restore"


@pytest.mark.asyncio
async def test_tc_rbc_003_a_refused_value_comes_back_as_the_platform_plain_text():
    reason = ("This confirmation value was already used. Nothing was changed. Call "
              "mspbotsagent_rollback_agent without confirmation to preview the rollback again.")
    out = json.loads(await call(FakeClient({"success": False, "code": "confirmation_used", "error": reason}),
                                agent_id="a1", confirmation="cfm_X"))
    assert out["error"]["message"] == reason


@pytest.mark.asyncio
async def test_tc_rbc_007_dry_run_shows_the_list_without_a_value():
    preview = {"success": True, "data": {**PREVIEW_ON["data"], "active": False, "dryRun": True}}
    del preview["data"]["confirmation"]
    client = FakeClient(preview)
    text = await call(client, agent_id="a1", version=2, dry_run=True)
    assert client.calls[0][1] == {"confirmFirst": True, "mode": "preview"}
    assert text.startswith("DRY RUN: nothing was changed.")
    assert "Confirmation value" not in text


@pytest.mark.asyncio
async def test_tc_rbc_008_switched_off_agent_is_applied_in_one_call_not_marked_confirmed():
    reply = {"success": True, "data": {**APPLIED["data"], "confirmed": False}}
    out = json.loads(await call(FakeClient(reply), agent_id="a1", version=2))
    assert out["changed"] is True and out["confirmed"] is False and out["new_version"] == 6


@pytest.mark.asyncio
async def test_invalid_combinations_are_refused_without_a_call():
    client = FakeClient()
    out = json.loads(await call(client, agent_id="a1"))
    assert out["error"]["code"] == "invalid_argument"
    out = json.loads(await call(client, agent_id="a1", version=2, dry_run=True, confirmation="cfm_X"))
    assert out["error"]["code"] == "invalid_argument"
    assert client.calls == []


@pytest.mark.asyncio
async def test_rollback_agent_texts_state_confirm_first():
    """TC-RBC-009 (AC6): the description and the server instructions state, in plain words, that a
    switched-on agent is rolled back only after the person saw the change list and confirmed."""
    server = create_mcp_server(Settings())
    tools = {t.name: t for t in await server.list_tools()}
    flat = " ".join((tools["mspbotsagent_rollback_agent"].description or "").split())
    assert "If the agent is switched on, the first call changes nothing" in flat
    assert ("Show that list to the person and ask whether to roll back; only after they say yes, "
            "call again with agent_id and confirmation.") in flat
    assert "A switched-off agent is rolled back at once." in flat
    instructions = " ".join((server.instructions or "").split())
    assert ("mspbotsagent_rollback_agent likewise never rolls back a switched-on agent on the first call: "
            "it returns the change list and a confirmation value; the agent is rolled back only after the "
            "person has seen the list and confirmed") in instructions
    props = tools["mspbotsagent_rollback_agent"].inputSchema["properties"]
    assert {"version", "dry_run", "confirmation"} <= set(props)
