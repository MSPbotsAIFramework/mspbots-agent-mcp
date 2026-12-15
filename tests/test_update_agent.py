"""mspbotsagent_update_agent behaviour against a fake platform client (PRD-22150, PRD-22577).

PRD-22577: every call is one POST /api/agents/{id}/changes. The platform decides from the
agent's on/off state whether it writes now (switched off, or a valid confirmation value) or
answers with a change list and a one-time value (switched on). These tests pin what this
stateless server sends and how it renders the platform's answer for the person.
"""

import json

import pytest
from _links import LinkMixin
from mcp.server.fastmcp import FastMCP

from mspbots_agent_mcp.api_client import AgentError
from mspbots_agent_mcp.config import Settings
from mspbots_agent_mcp.server import create_mcp_server
from mspbots_agent_mcp.tools import agents

PREVIEW_ON = {
    "success": True,
    "data": {
        "applied": False,
        "agentId": "a1",
        "name": "VM-TEST MCP confirm on",
        "active": True,
        "parts": [
            {
                "part": "instructions",
                "before": "Route every ticket to the Service Desk board.",
                "after": "Route every ticket to the Service Desk board, except billing tickets.",
            },
            {"part": "setting", "key": "toolCallLimit", "before": 20, "after": 30},
            {"part": "skill", "key": "ticket-triage", "before": False, "after": True},
        ],
        "confirmation": {"value": "cfm_7QK2M9X4T1AB0000", "expiresAt": "2026-12-01T08:52:00.000Z"},
    },
}

APPLIED = {
    "success": True,
    "data": {
        "applied": True,
        "confirmed": True,
        "agent": {"id": "a1", "toolCallLimit": 30},
        "skills": [{"ref": "ticket-triage", "ok": True, "result": {"enabled": True}}],
        "version": 8,
    },
}


class FakeClient(LinkMixin):
    def __init__(self, reply=None, error=None):
        self.calls = []
        self.reply = reply if reply is not None else APPLIED
        self.error = error

    async def post(self, path, json_body=None, **_):
        self.calls.append((path, json_body))
        if self.error:
            raise self.error
        return self.reply

    async def put(self, path, body):  # pragma: no cover - must never be called
        self.calls.append(("PUT " + path, body))
        return {"success": True}


async def call(client, **args):
    mcp = FastMCP("t")
    agents.register(mcp, lambda: client)
    _, structured = await mcp.call_tool("mspbotsagent_update_agent", args)
    return structured["result"]


@pytest.mark.asyncio
async def test_sends_one_change_request_with_prompt_note_and_skills_and_never_active():
    client = FakeClient()
    await call(
        client,
        agent_id="a1",
        instructions="new sop",
        description="d",
        settings={"toolCallLimit": 30},
        skills=[{"ref": "s1", "enabled": True}],
        version_note="n",
        active=False,
    )
    assert client.calls == [
        (
            "/api/agents/a1/changes",
            {
                "mode": "apply",
                "change": {"prompt": "new sop", "description": "d", "toolCallLimit": 30, "versionNote": "n"},
                "skills": [{"ref": "s1", "enabled": True, "type": "org"}],
            },
        )
    ]


@pytest.mark.asyncio
async def test_rejects_forbidden_settings_before_any_call():
    client = FakeClient()
    out = json.loads(await call(client, agent_id="a1", settings={"toolCallLimit": 1, "active": False}))
    assert out["error"]["code"] == "invalid_argument"
    assert "platform" in out["error"]["message"]
    assert client.calls == []


@pytest.mark.asyncio
async def test_requires_a_change_or_a_confirmation():
    client = FakeClient()
    out = json.loads(await call(client, agent_id="a1"))
    assert out["error"]["code"] == "invalid_argument"
    assert client.calls == []


@pytest.mark.asyncio
async def test_confirmation_alone_is_a_valid_call():
    client = FakeClient()
    out = json.loads(await call(client, agent_id="a1", confirmation=" cfm_7QK2M9X4T1AB0000 "))
    assert client.calls == [("/api/agents/a1/changes", {"mode": "apply", "confirmation": "cfm_7QK2M9X4T1AB0000"})]
    assert out["confirmed"] is True
    assert out["agent"] == {"id": "a1", "toolCallLimit": 30}
    assert out["version"] == 8


@pytest.mark.asyncio
async def test_dry_run_sends_preview_mode_and_cannot_carry_a_confirmation():
    client = FakeClient(reply={"success": True, "data": {**PREVIEW_ON["data"], "confirmation": None, "dryRun": True}})
    text = await call(client, agent_id="a1", settings={"toolCallLimit": 30}, dry_run=True)
    assert client.calls[0][1]["mode"] == "preview"
    assert text.startswith("DRY RUN: nothing was changed.")
    assert "Confirmation value" not in text
    refused = json.loads(await call(FakeClient(), agent_id="a1", confirmation="cfm_x", dry_run=True))
    assert refused["error"]["code"] == "invalid_argument"


@pytest.mark.asyncio
async def test_tc_uac_015_switched_on_preview_renders_name_state_parts_and_value_and_writes_nothing():
    """TC-UAC-015 (AC1): the person must see what changes, on which agent, and the value."""
    client = FakeClient(reply=PREVIEW_ON)
    text = await call(client, agent_id="a1", instructions="x", settings={"toolCallLimit": 30})
    # The only call is the change request; no PUT (no write path of its own).
    assert [c[0] for c in client.calls] == ["/api/agents/a1/changes"]
    assert text.startswith('NOT CHANGED YET: "VM-TEST MCP confirm on" is switched on.')
    assert "Changes (3):" in text
    assert "   - Route every ticket to the Service Desk board." in text
    assert "   + Route every ticket to the Service Desk board, except billing tickets." in text
    assert "2. Setting toolCallLimit: 20 -> 30" in text
    assert "3. Skill ticket-triage: off -> on" in text
    assert "Confirmation value: cfm_7QK2M9X4T1AB0000 (one use, this agent and this change only, valid until 08:52 UTC)" in text
    assert 'call mspbotsagent_update_agent again with agent_id and confirmation="cfm_7QK2M9X4T1AB0000"' in text


@pytest.mark.asyncio
async def test_nothing_would_change_is_said_in_plain_words():
    data = {"applied": False, "agentId": "a1", "name": "N", "active": True, "parts": []}
    text = await call(FakeClient(reply={"success": True, "data": data}), agent_id="a1", name="N")
    assert "Nothing would change" in text
    assert "Confirmation value" not in text


def test_long_instruction_changes_are_capped_at_200_lines():
    before = "\n".join(f"old {i}" for i in range(400))
    after = "\n".join(f"new {i}" for i in range(400))
    lines = agents._instruction_lines(before, after)
    assert len(lines) == 201
    # 800 changed lines in all; the first 200 shown lines hold the hunk marker and 199 of them.
    assert lines[-1] == "   ... 601 more changed lines"


@pytest.mark.asyncio
async def test_switched_off_agent_is_written_in_the_one_call():
    reply = {"success": True, "data": {**APPLIED["data"], "confirmed": False, "skills": []}}
    out = json.loads(await call(FakeClient(reply=reply), agent_id="a1", settings={"toolCallLimit": 30}))
    assert out == {"url": "https://int.example.test/apps/mb-platform-agent/next/agent/a1", "confirmed": False, "tenant": {"id": "t-test", "name": None}, "agent": {"id": "a1", "toolCallLimit": 30}, "version": 8}


@pytest.mark.asyncio
async def test_a_refused_confirmation_is_relayed_verbatim():
    text = (
        "This confirmation value was already used. Nothing was changed. Call "
        "mspbotsagent_update_agent without confirmation to preview the change again."
    )
    out = json.loads(await call(FakeClient(error=AgentError(409, text)), agent_id="a1", confirmation="cfm_x"))
    assert out["error"]["message"] == text


@pytest.mark.asyncio
async def test_platform_refusal_in_a_200_body_is_an_error():
    out = json.loads(
        await call(FakeClient(reply={"success": False, "error": "Agent not found"}), agent_id="a1", description="x")
    )
    assert out["error"]["code"] == "not_found"


@pytest.mark.asyncio
async def test_tc_uac_013_description_and_server_instructions_say_it_asks_first():
    """TC-UAC-013 (AC7): every client reads, in plain words, that a switched-on agent changes
    only after the person saw the change list and confirmed, and that Claude must ask first."""
    server = create_mcp_server(Settings())
    tools = {t.name: t for t in await server.list_tools()}
    description = tools["mspbotsagent_update_agent"].description or ""
    flat = " ".join(description.split())
    assert "If the agent is switched on, the first call changes nothing" in flat
    assert "Show that list to the person and ask whether to apply it; only after they say yes, call again with agent_id and confirmation." in flat
    assert "A switched-off agent is changed at once." in flat
    instructions = " ".join((server.instructions or "").split())
    assert (
        "mspbotsagent_update_agent never changes a switched-on agent on the first call: it returns the "
        "change list and a confirmation value; show the list to the person, ask them, and call again "
        "with the value only after they confirm"
    ) in instructions
    props = tools["mspbotsagent_update_agent"].inputSchema["properties"]
    assert {"dry_run", "confirmation"} <= set(props)


# ----- PRD-22717: the reply never carries the builder prompt or a person's identity -----

_CONTRACT = (
    "<!-- BUILDER_CONTRACT_START (do not edit by hand) -->\n"
    "SYSTEM CORE\nartifacts rules\ncurrentUser: "
    '{"id":"u1","email":"tom@example.com","displayName":"Tom","timezoneId":"UTC","timezoneName":"UTC"}\n'
    "<!-- BUILDER_CONTRACT_END -->"
)


def _applied_with_prompt(prompt):
    return {"success": True, "data": {"applied": True, "confirmed": False, "agent": {"id": "a1", "prompt": prompt}}}


@pytest.mark.asyncio
async def test_prd_22717_builder_contract_and_identity_are_removed_from_the_reply():
    client = FakeClient(reply=_applied_with_prompt(_CONTRACT + "\n\nTriage every new ticket."))
    text = await call(client, agent_id="a1", description="d")
    out = json.loads(text)
    assert out["agent"]["prompt"] == "Triage every new ticket."
    for leaked in ("BUILDER_CONTRACT", "SYSTEM CORE", "currentUser", "tom@example.com"):
        assert leaked not in text


@pytest.mark.asyncio
async def test_prd_22717_prompt_key_dropped_when_only_the_contract_was_stored():
    client = FakeClient(reply=_applied_with_prompt(_CONTRACT))
    out = json.loads(await call(client, agent_id="a1", description="d"))
    assert out["agent"] == {"id": "a1"}


@pytest.mark.asyncio
async def test_prd_22717_unterminated_contract_is_cut_to_the_end_and_bare_identity_removed():
    raw = 'Own text {"id":"u","email":"a@b.c","displayName":"A","timezoneId":"x","timezoneName":"y"}\n' \
          "<!-- BUILDER_CONTRACT_START (do not edit by hand) -->\nSYSTEM CORE"
    out = json.loads(await call(FakeClient(reply=_applied_with_prompt(raw)), agent_id="a1", description="d"))
    assert out["agent"]["prompt"] == "Own text"


@pytest.mark.asyncio
async def test_prd_22717_plain_instructions_pass_through_unchanged():
    client = FakeClient(reply=_applied_with_prompt("Line one\n\nLine two\n"))
    out = json.loads(await call(client, agent_id="a1", instructions="Line one\n\nLine two\n"))
    assert out["agent"]["prompt"] == "Line one\n\nLine two\n"


@pytest.mark.asyncio
async def test_applied_result_names_the_tenant_from_the_platform_or_the_client():
    """PRD-22732 TC-FDEAG-008: the result says which tenant it ran in."""
    from_platform = {"success": True, "data": {**APPLIED["data"], "agent": {"id": "a1", "tenant": {"id": "tA", "name": "Tenant A"}}}}
    out = json.loads(await call(FakeClient(reply=from_platform), agent_id="a1", settings={"toolCallLimit": 30}))
    assert out["tenant"] == {"id": "tA", "name": "Tenant A"}
    out = json.loads(await call(FakeClient(), agent_id="a1", settings={"toolCallLimit": 30}))
    assert out["tenant"] == {"id": "t-test", "name": None}
