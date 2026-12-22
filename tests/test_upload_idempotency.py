"""upload_agent / validate_agent idempotency key (PRD-22963)."""

import json

import pytest
from mcp.server.fastmcp import FastMCP

from mspbots_agent_mcp.tools import agents

CAT = [{"id": "c1", "integration": "connectwise", "name": "CW", "enabled": True}]


class FakeClient:
    """Platform double: `existing` makes POST /api/agents answer an already-created agent."""

    tenant_id = "t1"

    def __init__(self, existing=False, config=None, by_key=None, taken=()):
        self.existing = existing
        self.config = config if config is not None else {"tools": {"connectors": []}, "triggers": []}
        self.by_key = by_key
        self.taken = list(taken)
        self.calls = []

    def agent_url(self, agent_id):
        return f"https://x/next/agent/{agent_id}"

    async def get(self, path, params=None):
        self.calls.append(("get", path, params))
        if path.endswith("/connectors/catalog"):
            return {"data": CAT}
        if path.endswith("/config"):
            return {"data": self.config}
        if path == "/api/agents":
            if params and "idempotencyKey" in params:
                return {"data": {"list": [self.by_key] if self.by_key else []}}
            return {"data": {"list": [{"name": n} for n in self.taken]}}
        return {"data": {}}

    async def post(self, path, body=None):
        self.calls.append(("post", path, body))
        out = {"success": True, "data": {"id": "a1", "name": body.get("name")}}
        if self.existing:
            out["existing"] = True
        return out

    async def put(self, path, body=None):
        self.calls.append(("put", path, body))
        return {"success": True}


async def call(client, tool, **args):
    mcp = FastMCP("t")
    agents.register(mcp, lambda: client)
    _, structured = await mcp.call_tool(tool, args)
    return structured["result"]


def writes(client):
    return [c for c in client.calls if c[0] in ("put",) or (c[0] == "post")]


@pytest.mark.asyncio
async def test_existing_answer_is_already_created_and_applies_nothing():  # TC-UPL-007
    client = FakeClient(existing=True, config={"tools": {"connectors": [{"id": "c1", "name": "CW", "integration": "connectwise"}]}, "triggers": []})
    out = json.loads(
        await call(client, "mspbotsagent_upload_agent", name="n", model="m", connectors=["connectwise"], idempotency_key="K1")
    )
    assert out["already_created"] is True
    assert out["url"] == "https://x/next/agent/a1"
    assert "nothing new was created" in out["note"]
    assert "partial" not in out
    assert [c for c in client.calls if c[0] == "put"] == []
    assert [c for c in client.calls if c[0] == "post" and c[1] == "/api/tasks"] == []
    assert client.calls[[c[0] for c in client.calls].index("post")][2]["idempotencyKey"] == "K1"


@pytest.mark.asyncio
async def test_existing_agent_missing_items_is_partial():  # TC-UPL-007
    client = FakeClient(existing=True)
    out = json.loads(
        await call(
            client,
            "mspbotsagent_upload_agent",
            name="n",
            model="m",
            connectors=["connectwise"],
            triggers=[{"name": "t1", "prompt": "p", "type": "recurring", "schedule": "0 9 * * *"}],
            idempotency_key="K1",
        )
    )
    assert out["already_created"] is True and out["partial"] is True
    assert out["missing"] == ["connector:connectwise", "trigger:t1"]
    assert "do not upload again" in out["note"]


@pytest.mark.asyncio
async def test_new_create_has_no_already_created_and_no_key_sends_none():  # TC-UPL-002 / TC-UPL-013
    client = FakeClient(existing=False)
    out = json.loads(await call(client, "mspbotsagent_upload_agent", name="n", model="m"))
    assert "already_created" not in out
    post = next(c for c in client.calls if c[0] == "post")
    assert "idempotencyKey" not in post[2]
    client2 = FakeClient(existing=False)
    out2 = json.loads(await call(client2, "mspbotsagent_upload_agent", name="n", model="m", idempotency_key="K2"))
    assert "already_created" not in out2
    assert next(c for c in client2.calls if c[0] == "post")[2]["idempotencyKey"] == "K2"


@pytest.mark.asyncio
async def test_validate_with_key_found_is_already_created():  # TC-UPL-008
    client = FakeClient(by_key={"id": "a1", "name": "first"}, taken=["first"])
    out = json.loads(await call(client, "mspbotsagent_validate_agent", name="changed", model="m", idempotency_key="K1"))
    assert out["valid"] is False and out["already_created"] is True
    assert out["agent"] == {"id": "a1", "name": "first", "url": "https://x/next/agent/a1"}
    assert writes(client) == []


@pytest.mark.asyncio
async def test_validate_with_unknown_key_is_valid():  # TC-UPL-008
    client = FakeClient(by_key=None)
    out = json.loads(await call(client, "mspbotsagent_validate_agent", name="n", model="m", idempotency_key="nope"))
    assert out["valid"] is True and "already_created" not in out


@pytest.mark.asyncio
async def test_key_does_not_turn_a_taken_name_into_an_error_for_upload():  # TC-UPL-009
    # upload pre-checks never read the name list; the platform decides by key first.
    client = FakeClient(existing=True, taken=["n"])
    out = json.loads(await call(client, "mspbotsagent_upload_agent", name="n", model="m", idempotency_key="K1"))
    assert out["already_created"] is True


@pytest.mark.asyncio
async def test_bad_key_shape_is_refused_by_the_schema():
    client = FakeClient()
    with pytest.raises(Exception):
        await call(client, "mspbotsagent_upload_agent", name="n", model="m", idempotency_key="x" * 65)
    assert writes(client) == []
