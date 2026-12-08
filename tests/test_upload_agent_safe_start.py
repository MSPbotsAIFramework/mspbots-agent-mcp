"""upload_agent safe start: connectors, triggers, refusals, get_agent read-back (PRD-22561).

A recording fake client stands in for the platform; nothing here touches the network.
"""

import json

import pytest
from _links import LinkMixin
from mcp.server.fastmcp import FastMCP

from mspbots_agent_mcp.api_client import AgentError
from mspbots_agent_mcp.tools.agents import register

CATALOG = [
    {"id": "cap-cw", "name": "ConnectWise", "integration": "connectwise", "enabled": True, "connected": True},
    {"id": "cap-halo", "name": "Halo", "integration": "halo", "enabled": True, "connected": False},
    {"id": "cap-off", "name": "Off One", "integration": "offone", "enabled": False},
    {"id": "cap-a1", "name": "A1", "integration": "dup", "enabled": True},
    {"id": "cap-a2", "name": "A2", "integration": "dup", "enabled": True},
]
TRIGGER_CATALOG = [{"integration": "connectwise", "events": [{"value": "ticket.created", "label": "x"}]}]


class FakeClient(LinkMixin):
    def __init__(self, fail_on=None, config=None, agent=None):
        self.calls: list[tuple[str, str, object]] = []
        self.fail_on = fail_on or (lambda method, path, body: False)
        self.config = config
        self.agent = agent or {"id": "a1", "name": "n", "active": False}

    async def get(self, path, params=None):
        self.calls.append(("GET", path, params))
        if path.endswith("/connectors/catalog"):
            return {"success": True, "data": CATALOG}
        if path == "/api/tasks/trigger-catalog":
            return {"success": True, "data": {"list": TRIGGER_CATALOG}}
        if path.endswith("/config"):
            if self.config is None:
                raise AgentError(500, "boom")
            return {"success": True, "data": self.config}
        return {"success": True, "data": self.agent}

    async def post(self, path, json_body=None, **_):
        self.calls.append(("POST", path, json_body))
        if self.fail_on("POST", path, json_body):
            return {"success": False, "error": "duplicate trigger"}
        if path == "/api/agents":
            return {"success": True, "data": {"id": "a1", "name": json_body["name"], "active": False, "status": "ready"}}
        return {"success": True, "data": {"id": f"t{len(self.calls)}", "status": "draft", "enabled": True}}

    async def put(self, path, json_body):
        self.calls.append(("PUT", path, json_body))
        if self.fail_on("PUT", path, json_body):
            raise AgentError(500, "sync failed")
        return {"success": True, "data": {"pending": False}}


async def call(client, tool, args):
    mcp = FastMCP("t")
    register(mcp, lambda: client)
    result = await mcp.call_tool(tool, args)
    return json.loads(result[0][0].text)


def writes(client):
    return [c for c in client.calls if c[0] in ("POST", "PUT")]


RECURRING = {"name": "Weekly", "prompt": "p", "type": "recurring", "schedule": "0 9 * * 1"}


@pytest.mark.asyncio
async def test_upload_ships_no_switch_fields():
    client = FakeClient()
    await call(client, "mspbotsagent_upload_agent", {"name": "n", "model": "m", "connectors": ["connectwise"], "triggers": [RECURRING]})
    for _, _, body in writes(client):
        assert not {"active", "run"} & set(body)
        assert "enabled" not in body or body.get("enabled") is True and "id" in body  # connector select only


@pytest.mark.asyncio
async def test_upload_refuses_bad_connectors_before_create():
    for entry, needle in (("no-such-xyz", "no-such-xyz"), ("offone", "offone"), ("dup", "dup")):
        client = FakeClient()
        out = await call(client, "mspbotsagent_upload_agent", {"name": "n", "model": "m", "connectors": [entry]})
        assert out["error"]["code"] == "invalid_argument" and needle in out["error"]["message"]
        assert writes(client) == []


@pytest.mark.asyncio
async def test_upload_refuses_bad_triggers_before_create():
    bad = [
        {**RECURRING, "enabled": True},
        {**RECURRING, "run": True},
        {"name": "x", "prompt": "p", "type": "recurring"},
        {"name": "x", "prompt": "p", "type": "weird"},
        {"name": "x", "prompt": "p", "type": "event", "trigger_integration": "connectwise", "trigger_events": ["nope"]},
    ]
    for trig in bad:
        client = FakeClient()
        out = await call(client, "mspbotsagent_upload_agent", {"name": "n", "model": "m", "triggers": [trig]})
        assert out["error"]["code"] == "invalid_argument"
        assert writes(client) == []


@pytest.mark.asyncio
async def test_upload_applies_connectors_and_triggers_in_order():
    client = FakeClient()
    out = await call(
        client,
        "mspbotsagent_upload_agent",
        {"name": "n", "model": "m", "connectors": ["CONNECTWISE", "cap-cw"], "triggers": [RECURRING]},
    )
    assert [(m, p) for m, p, _ in writes(client)] == [
        ("POST", "/api/agents"),
        ("PUT", "/api/agents/a1/connectors"),
        ("POST", "/api/tasks"),
    ]
    # PRD-22711: the attach asks for the new connector's tools on.
    assert writes(client)[1][2] == {"id": "cap-cw", "enabled": True, "initialTools": "on"}
    assert out["active"] is False and "partial" not in out
    assert [c["id"] for c in out["connectors"]] == ["cap-cw"]
    assert out["triggers"][0]["name"] == "Weekly" and out["triggers"][0]["status"] == "draft"


@pytest.mark.asyncio
async def test_upload_reports_partial_failure():
    client = FakeClient(fail_on=lambda m, p, b: m == "POST" and p == "/api/tasks" and b["name"] == "Dup")
    triggers = [RECURRING, {**RECURRING, "name": "Dup"}]
    out = await call(client, "mspbotsagent_upload_agent", {"name": "n", "model": "m", "triggers": triggers})
    assert out["partial"] is True and out["id"] == "a1" and out["active"] is False
    assert out["applied"] == ["trigger:Weekly"]
    assert out["failed"] == [{"item": "trigger:Dup", "error": "duplicate trigger"}]
    assert [p for m, p, _ in writes(client) if p == "/api/agents"] == ["/api/agents"]


@pytest.mark.asyncio
async def test_get_agent_adds_connectors_and_triggers():
    config = {
        "tools": {"connectors": [{"id": "cap-cw", "name": "ConnectWise", "integration": "connectwise", "slug": "s"}]},
        "triggers": [{"id": "t1", "name": "Weekly", "type": "recurring", "enabled": True, "status": "enabled", "schedule": "0 9 * * 1"}],
    }
    out = await call(FakeClient(config=config), "mspbotsagent_get_agent", {"agent_id": "a1"})
    assert out["connectors"] == [{"id": "cap-cw", "name": "ConnectWise", "integration": "connectwise"}]
    assert out["triggers"][0]["id"] == "t1" and out["triggers"][0]["schedule"] == "0 9 * * 1"
    assert out["active"] is False
    down = await call(FakeClient(config=None), "mspbotsagent_get_agent", {"agent_id": "a1"})
    assert down["connectors"] is None and down["triggers"] is None and down["config_unavailable"] is True
    assert down["name"] == "n"


@pytest.mark.asyncio
async def test_get_agent_keeps_platform_lifelines_out_of_connectors():
    """PRD-22561 TC-AGTOFF-024: platform lifelines are listed apart from the chosen connectors."""
    config = {
        "tools": {
            "connectors": [
                {"id": "cap-mspa", "name": "MSPbots Agent Platform", "integration": "mspbots-agent"},
                {"id": "cap-cw", "name": "ConnectWise", "integration": "connectwise"},
                {"id": "cap-tu", "name": "MSPbots Agent Tenant/User", "integration": "Agent-Tenant-User"},
            ]
        },
        "triggers": [],
    }
    out = await call(FakeClient(config=config), "mspbotsagent_get_agent", {"agent_id": "a1"})
    assert out["connectors"] == [{"id": "cap-cw", "name": "ConnectWise", "integration": "connectwise"}]
    assert [c["id"] for c in out["system_connectors"]] == ["cap-mspa", "cap-tu"]
    assert out["system_connectors"][0] == {
        "id": "cap-mspa",
        "name": "MSPbots Agent Platform",
        "integration": "mspbots-agent",
    }
    only_lifelines = {"tools": {"connectors": config["tools"]["connectors"][:1]}, "triggers": []}
    bare = await call(FakeClient(config=only_lifelines), "mspbotsagent_get_agent", {"agent_id": "a1"})
    assert bare["connectors"] == [] and len(bare["system_connectors"]) == 1
    down = await call(FakeClient(config=None), "mspbotsagent_get_agent", {"agent_id": "a1"})
    assert down["system_connectors"] is None and down["config_unavailable"] is True

    # The upload response splits the same way (AC4: same connectors as get_agent).
    up = await call(FakeClient(), "mspbotsagent_upload_agent", {"name": "n", "model": "m", "connectors": ["connectwise"]})
    assert [c["id"] for c in up["connectors"]] == ["cap-cw"] and up["system_connectors"] == []


@pytest.mark.asyncio
async def test_safe_start_schema_and_update_refusal():
    mcp = FastMCP("t")
    register(mcp, lambda: FakeClient())
    tools = {t.name: t for t in await mcp.list_tools()}
    props = set(tools["mspbotsagent_upload_agent"].inputSchema["properties"])
    assert not {"active", "enabled", "run"} & props
    client = FakeClient()
    out = await call(client, "mspbotsagent_update_agent", {"agent_id": "a1", "settings": {"active": True}})
    assert "error" in out and writes(client) == []


@pytest.mark.asyncio
async def test_upload_minimal_unchanged():
    client = FakeClient()
    out = await call(client, "mspbotsagent_upload_agent", {"name": " n ", "model": "m"})
    assert client.calls == [("POST", "/api/agents", {"name": "n", "model": "m"})]
    assert out["active"] is False and out["connectors"] == [] and out["triggers"] == []
    assert "partial" not in out


@pytest.mark.asyncio
async def test_upload_refuses_undeclared_active_argument():
    """PRD-22561 TC-AGTOFF-004: a top-level `active` is refused, not silently dropped."""
    client = FakeClient()
    mcp = FastMCP("t")
    register(mcp, lambda: client)
    with pytest.raises(Exception, match="active"):
        await mcp.call_tool("mspbotsagent_upload_agent", {"name": "n", "model": "m", "active": True})
    assert writes(client) == []


@pytest.mark.asyncio
async def test_prd22711_upload_attach_asks_for_tools_on():
    """PRD-22711 AC1: every connector attach of upload_agent carries initialTools "on"."""
    client = FakeClient()
    await call(client, "mspbotsagent_upload_agent", {"name": "n", "model": "m", "connectors": ["connectwise"]})
    puts = [body for m, p, body in writes(client) if m == "PUT" and p.endswith("/connectors")]
    assert puts and all(b.get("initialTools") == "on" and b.get("enabled") is True for b in puts)
