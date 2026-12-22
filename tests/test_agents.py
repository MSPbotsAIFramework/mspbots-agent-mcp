"""Agent inventory tool tests: list_agents / get_agent / upload_agent (PRD-22084).

No network calls: a stub client stands in for AgentClient and records what each
tool sent, same style as tests/test_sops.py. These three wrap GET /api/agents,
GET /api/agents/:id and POST /api/agents -- the platform side (tenant
isolation, draft-not-running, safe permission default) is unit-tested in
mb-platform-agent itself; this file only tests what this wrapper does with
the response it gets back: project the documented fields, reject bad input
before a request goes out, and surface the NO_TOKEN path.
"""

import json

import pytest
from _links import LinkMixin
from mcp.server.fastmcp import FastMCP

from mspbots_agent_mcp.tools import agents
from mspbots_agent_mcp.tools.agents import register


class _StubClient(LinkMixin):
    def __init__(self, get_response=None, post_response=None):
        self._get_response = get_response
        self._post_response = post_response
        self.gets: list[tuple[str, dict | None]] = []
        self.posts: list[tuple[str, dict]] = []

    async def get(self, path, params=None):
        self.gets.append((path, params))
        return self._get_response

    async def post(self, path, json_body=None, *, read_timeout=None, retries=None):
        self.posts.append((path, json_body))
        return self._post_response


def _mcp(client):
    mcp = FastMCP(name="test")
    register(mcp, lambda: client)
    return mcp


async def _call(client, tool, args):
    result = await _mcp(client).call_tool(tool, args)
    return json.loads(result[0][0].text)


def _agent_row(**overrides):
    row = {
        "id": "agt_01HX0001",
        "name": "Onboarding Agent",
        "status": "ready",
        "active": False,
        "owners": [],
        # UI-only fields a real GET /api/agents response also carries -- must
        # NOT leak into list_agents' projection.
        "running": 1,
        "canEdit": True,
        "canChat": True,
        "canConfigure": True,
    }
    row.update(overrides)
    return row


# PRD-22961 TC-TPL-015: template on list rows, nothing else from metadata
@pytest.mark.asyncio
async def test_list_agents_rows_carry_template_id_and_version_only():
    def origin(**o):
        return {"origin": {"kind": "marketplace", "templateId": "tpl_1", **o}, "other": "secret"}

    rows = [
        _agent_row(id="a1", metadata=origin(templateRev=4)),
        _agent_row(id="a2", metadata=origin()),
        _agent_row(id="a3", metadata={"note": "x"}),
        _agent_row(id="a4"),
    ]
    client = _StubClient(get_response={"success": True, "data": {"list": rows, "total": 4, "page": 1, "pageSize": 20}})
    payload = await _call(client, "mspbotsagent_list_agents", {})
    got = {r["id"]: r for r in payload["list"]}
    assert got["a1"]["template"] == {"id": "tpl_1", "version": 4}
    assert got["a2"]["template"] == {"id": "tpl_1", "version": None}
    assert got["a3"]["template"] is None and got["a4"]["template"] is None
    assert all("metadata" not in r and "other" not in json.dumps(r) for r in payload["list"])


# TC-AGTMCP-001 / AC1
@pytest.mark.asyncio
async def test_list_agents_projects_documented_fields_only():
    client = _StubClient(
        get_response={
            "success": True,
            "data": {
                "list": [_agent_row()],
                "total": 1,
                "running": 1,
                "page": 1,
                "pageSize": 20,
            },
        }
    )
    payload = await _call(client, "mspbotsagent_list_agents", {})

    assert payload["list"] == [
        {
            "id": "agt_01HX0001",
            "name": "Onboarding Agent",
            "status": "ready",
            "active": False,
            "owners": [],
            "template": None,
        }
    ]
    assert "running" not in payload["list"][0]
    assert "canEdit" not in payload["list"][0]
    assert payload["total"] == 1
    assert payload["page"] == 1
    assert payload["pageSize"] == 20
    # UI-only running/canEdit/canChat/canConfigure dropped at the top level too.
    assert set(payload) == {"list", "total", "page", "pageSize"}


@pytest.mark.asyncio
async def test_list_agents_clamps_page_size_to_100():
    client = _StubClient(get_response={"success": True, "data": {"list": [], "total": 0, "page": 1, "pageSize": 100}})
    await _call(client, "mspbotsagent_list_agents", {"page_size": 500})

    assert client.gets[0][1]["pageSize"] == 100


@pytest.mark.asyncio
async def test_list_agents_tolerates_a_missing_or_empty_list():
    client = _StubClient(get_response={"success": True, "data": {"total": 0, "page": 1, "pageSize": 20}})
    payload = await _call(client, "mspbotsagent_list_agents", {})
    assert payload["list"] == []


# TC-AGTMCP-003 / AC2
@pytest.mark.asyncio
async def test_get_agent_projects_full_definition():
    client = _StubClient(
        get_response={
            "success": True,
            "data": {
                "id": "agt_01HX0001",
                "name": "Onboarding Agent",
                "description": "Handles new client intake",
                "model": "azure/gpt-5.4",
                "prompt": "You are...",
                "status": "ready",
                "active": False,
                "archived": True,
                "archivedAt": "2026-12-01T06:00:00.000Z",
                "permission": {},
                "interruptOn": {},
                "review": None,
                "approval": [],
                "steps": None,
                "toolCallLimit": None,
                "recursionLimit": None,
                "owners": [],
                "createdBy": "user_lan",
                "createdByLabel": "Lan Tom",
                "policyError": False,
                # Fields that must NOT leak: channel config, BYO-gateway, UI bookkeeping.
                "msteams": {"app_id": "secret"},
                "twilio": {"enabled": True},
                "hasApiKey": True,
                "baseUrl": "https://byo.example.com",
                "canEdit": True,
                "canChat": True,
                "canConfigure": True,
                "autonomyAudit": {"level": "full"},
                "updatedByLabel": "Someone",
                "onDisk": True,
            },
        }
    )
    payload = await _call(client, "mspbotsagent_get_agent", {"agent_id": "agt_01HX0001"})

    assert payload == {
        "url": "https://int.example.test/apps/mb-platform-agent/next/agent/agt_01HX0001",
        "tenant": {"id": "t-test", "name": None},
        "id": "agt_01HX0001",
        "name": "Onboarding Agent",
        "description": "Handles new client intake",
        "model": "azure/gpt-5.4",
        "prompt": "You are...",
        "status": "ready",
        "active": False,
        "archived": True,
        "archivedAt": "2026-12-01T06:00:00.000Z",
        "permission": {},
        "interruptOn": {},
        "review": None,
        "approval": [],
        "steps": None,
        "toolCallLimit": None,
        "recursionLimit": None,
        "owners": [],
        "createdBy": "user_lan",
        "createdByLabel": "Lan Tom",
        "policyError": False,
        "template": None,  # PRD-22961: no metadata.origin
        # PRD-22561: this stub answers the config read with the agent row, which has no
        # connectors/triggers sections, so the read degrades to nulls.
        "connectors": None,
        "system_connectors": None,
        "triggers": None,
        "config_unavailable": True,
        # PRD-22474: the same stub answers the tool-approvers read without a list.
        "approver": {},
    }
    assert client.gets == [
        ("/api/agents/agt_01HX0001", None),
        ("/api/agents/agt_01HX0001/config", None),
        ("/api/agents/agt_01HX0001/tool-approvers", None),
    ]


# PRD-22961 TC-TPL-011: the template an agent came from, and nothing else of its metadata.
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("metadata", "expected"),
    [
        ({"origin": {"kind": "marketplace", "templateId": "tpl_x", "templateRev": 3}, "other": "x"}, {"id": "tpl_x", "version": 3}),
        ({"origin": {"kind": "marketplace", "templateId": "tpl_x"}}, {"id": "tpl_x", "version": None}),
        ({"origin": {"kind": "marketplace", "templateId": "tpl_x", "templateRev": True}}, {"id": "tpl_x", "version": None}),
        ({"origin": {"kind": "copy", "templateId": "tpl_x", "templateRev": 1}}, None),
        ({"origin": {"kind": "marketplace", "templateId": ""}}, None),
        ({"other": "x"}, None),
        (None, None),
    ],
)
async def test_get_agent_template_field(metadata, expected):
    client = _StubClient(get_response={"success": True, "data": {"id": "agt_1", "name": "A", "metadata": metadata}})
    payload = await _call(client, "mspbotsagent_get_agent", {"agent_id": "agt_1"})

    assert payload["template"] == expected
    assert "metadata" not in payload
    assert "other" not in json.dumps(payload)


# AC5: reject before any request is sent.
@pytest.mark.asyncio
async def test_upload_agent_rejects_missing_name_before_calling_api():
    client = _StubClient()
    payload = await _call(client, "mspbotsagent_upload_agent", {"name": "", "model": "azure/gpt-5.4"})

    assert payload["error"]["code"] == "invalid_argument"
    assert client.posts == []


# PRD-22962: model is optional; absent, null and blank all mean the Normal tier.
@pytest.mark.asyncio
@pytest.mark.parametrize("args", [{}, {"model": None}, {"model": ""}, {"model": "   "}])
async def test_upload_agent_model_omitted_is_sent_as_normal(args):  # TC-MDEF-003/020
    client = _StubClient()
    await _call(client, "mspbotsagent_upload_agent", {"name": "qa-agent", **args})

    assert client.posts[0][1]["model"] == "Normal"


@pytest.mark.asyncio
@pytest.mark.parametrize("model, sent", [("High", "High"), ("  azure/gpt-5.4 ", "azure/gpt-5.4")])
async def test_upload_agent_explicit_model_is_forwarded_trimmed(model, sent):  # TC-MDEF-005
    client = _StubClient()
    await _call(client, "mspbotsagent_upload_agent", {"name": "qa-agent", "model": model})

    assert client.posts[0][1]["model"] == sent


@pytest.mark.asyncio
async def test_upload_agent_non_string_model_is_refused_before_calling_api():  # TC-MDEF-021
    client = _StubClient()
    with pytest.raises(Exception):
        await _call(client, "mspbotsagent_upload_agent", {"name": "qa-agent", "model": 5})

    assert client.posts == []


@pytest.mark.asyncio
async def test_both_tools_advertise_the_same_optional_model_contract():  # TC-MDEF-018
    from mcp.server.fastmcp import FastMCP

    mcp = FastMCP("t")
    agents.register(mcp, lambda: None)
    tools = {t.name: t for t in await mcp.list_tools()}
    for name in ("mspbotsagent_upload_agent", "mspbotsagent_validate_agent"):
        schema = tools[name].inputSchema
        assert "model" not in schema.get("required", [])
        text = schema["properties"]["model"]["description"]
        assert all(tier in text for tier in ("Highest", "High", "Normal", "Low")) and "Leave it out" in text


# TC-AGTMCP-005 / AC3, AC4
@pytest.mark.asyncio
async def test_upload_agent_minimal_definition_succeeds_and_projects_response():
    client = _StubClient(
        post_response={
            "success": True,
            "data": {
                "id": "agt_new01",
                "name": "qa-PRD-22084-upload-1",
                "description": "",
                "model": "azure/gpt-5.4",
                "prompt": "",
                "status": "ready",
                "active": False,
                "steps": None,
                "toolCallLimit": None,
                "recursionLimit": None,
                # PRD-22560: the creator id is projected; graphId is not part of the projection.
                "graphId": "orchestrator",
                "createdBy": "user_lan",
            },
        }
    )
    payload = await _call(
        client, "mspbotsagent_upload_agent", {"name": "qa-PRD-22084-upload-1", "model": "azure/gpt-5.4"}
    )

    assert payload == {
        "url": "https://int.example.test/apps/mb-platform-agent/next/agent/agt_new01",
        "tenant": {"id": "t-test", "name": None},
        "id": "agt_new01",
        "name": "qa-PRD-22084-upload-1",
        "description": "",
        "model": "azure/gpt-5.4",
        "prompt": "",
        "status": "ready",
        "active": False,
        "createdBy": "user_lan",
        "steps": None,
        "toolCallLimit": None,
        "recursionLimit": None,
        "connectors": [],
        "system_connectors": [],
        "triggers": [],
    }
    assert client.posts == [("/api/agents", {"name": "qa-PRD-22084-upload-1", "model": "azure/gpt-5.4"})]


# AC6: validated client-side exactly like mspbotsagent_upsert_agent_permissions.
@pytest.mark.asyncio
async def test_upload_agent_rejects_unknown_bare_tool_id_in_permission():
    client = _StubClient()
    payload = await _call(
        client,
        "mspbotsagent_upload_agent",
        {"name": "qa-agent", "model": "azure/gpt-5.4", "permission": {"send_email": "deny"}},
    )

    assert payload["error"]["code"] == "invalid_argument"
    assert client.posts == []


@pytest.mark.asyncio
async def test_upload_agent_normalizes_legacy_tool_keys_before_sending():
    client = _StubClient(post_response={"success": True, "data": {"id": "agt_x", "name": "qa", "model": "m"}})
    await _call(
        client,
        "mspbotsagent_upload_agent",
        {"name": "qa-agent", "model": "azure/gpt-5.4", "permission": {"download": "ask"}},
    )

    assert client.posts[0][1]["permission"] == {"artifact": "ask"}


@pytest.mark.asyncio
async def test_upload_agent_rejects_review_rule_missing_rubric_before_sending():
    client = _StubClient()
    payload = await _call(
        client,
        "mspbotsagent_upload_agent",
        {"name": "qa-agent", "model": "azure/gpt-5.4", "review": {"rules": [{"name": "no rubric here"}]}},
    )

    assert payload["error"]["code"] == "invalid_argument"
    assert client.posts == []


@pytest.mark.asyncio
async def test_upload_agent_camel_cases_the_limit_fields():
    client = _StubClient(post_response={"success": True, "data": {"id": "agt_x", "name": "qa", "model": "m"}})
    await _call(
        client,
        "mspbotsagent_upload_agent",
        {
            "name": "qa-agent",
            "model": "azure/gpt-5.4",
            "tool_call_limit": 10,
            "recursion_limit": 5,
        },
    )

    body = client.posts[0][1]
    assert body["toolCallLimit"] == 10
    assert body["recursionLimit"] == 5
    assert "tool_call_limit" not in body
    assert "recursion_limit" not in body


@pytest.mark.asyncio
async def test_upload_agent_sends_owners_as_user_id_objects_only_when_given():
    client = _StubClient(post_response={"success": True, "data": {"id": "agt_x", "name": "qa", "model": "m"}})
    await _call(client, "mspbotsagent_upload_agent", {"name": "a", "model": "m", "owners": ["u1", "u2"]})
    await _call(client, "mspbotsagent_upload_agent", {"name": "b", "model": "m"})

    assert client.posts[0][1]["owners"] == [{"userId": "u1"}, {"userId": "u2"}]
    assert "owners" not in client.posts[1][1]


# The platform's fail() path: HTTP 200, {"success": false, "error": "..."} -- a duplicate
# name or similar rejection that AgentError's status-code mapping never sees.
@pytest.mark.asyncio
async def test_upload_agent_surfaces_a_200_success_false_rejection():
    client = _StubClient(post_response={"success": False, "error": 'Agent "qa-agent" already exists'})
    payload = await _call(client, "mspbotsagent_upload_agent", {"name": "qa-agent", "model": "azure/gpt-5.4"})

    assert payload["error"]["code"] == "invalid_argument"
    assert "already exists" in payload["error"]["message"]


# TC5-equivalent / AC4 (no-credentials path, same idiom as test_usage.py)
@pytest.mark.asyncio
async def test_missing_credentials_returns_not_configured_envelope_for_all_three_tools():
    mcp = FastMCP(name="test")
    register(mcp, lambda: None)
    for name, args in (
        ("mspbotsagent_list_agents", {}),
        ("mspbotsagent_get_agent", {"agent_id": "agt_1"}),
        ("mspbotsagent_upload_agent", {"name": "qa-agent", "model": "m"}),
    ):
        result = await mcp.call_tool(name, args)
        payload = json.loads(result[0][0].text)
        assert payload["error"]["code"] == "not_configured", name


def test_tenant_of_prefers_the_platform_and_falls_back_to_the_client():
    """PRD-22732 TC-FDEAG-008: get_agent / upload_agent results carry the tenant they ran in."""
    class C:
        tenant_id = "tA"

    assert agents._tenant_of({"tenant": {"id": "tB", "name": "B"}}, C()) == {"id": "tB", "name": "B"}
    assert agents._tenant_of({"tenant": {"name": "no id"}}, C()) == {"id": "tA", "name": None}
    assert agents._tenant_of({}, C()) == {"id": "tA", "name": None}
