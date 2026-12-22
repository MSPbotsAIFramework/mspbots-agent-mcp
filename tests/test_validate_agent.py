"""validate_agent gives upload_agent's errors and never writes (PRD-22579)."""

import json

import pytest
from mcp.server.fastmcp import FastMCP

from mspbots_agent_mcp.tools import agents


class FakeClient:
    def __init__(self, catalog=None, existing=()):
        self.catalog = catalog or []
        self.existing = list(existing)
        self.writes = []

    async def get(self, path, params=None):
        if path.endswith("/connectors/catalog"):
            return {"data": self.catalog}
        if path == "/api/agents":
            return {"data": {"list": [{"name": n} for n in self.existing]}}
        return {"data": {"list": []}}

    async def post(self, path, body=None):
        self.writes.append(("post", path))
        return {"success": False, "error": 'Agent "dup" already exists'} if body and body.get("name") == "dup" else {"success": True, "data": {"id": "a1"}}

    async def put(self, path, body=None):
        self.writes.append(("put", path))
        return {"success": True}


async def call(client, tool, **args):
    mcp = FastMCP("t")
    agents.register(mcp, lambda: client)
    _, structured = await mcp.call_tool(tool, args)
    return structured["result"]


CAT = [
    {"id": "c1", "integration": "connectwise", "name": "CW", "enabled": True},
    {"id": "c2", "integration": "halo", "name": "Halo", "enabled": False},
    {"id": "c3", "integration": "dup", "name": "A", "enabled": True},
    {"id": "c4", "integration": "dup", "name": "B", "enabled": True},
]
BAD = [
    {"connectors": ["Contoso PSA"]},
    {"connectors": ["halo"]},
    {"connectors": ["dup"]},
    {"triggers": [{"name": "t", "prompt": "p", "type": "recurring"}]},
    {"name": " "},
    {"permission": {"nonsense": "allow"}},
    {"review": {"rules": [{"name": "r"}]}},
]


@pytest.mark.asyncio
@pytest.mark.parametrize("extra", BAD)
async def test_same_error_text_as_upload(extra):  # TC-VAL-002
    args = {"name": "ok", "model": "m", **extra}
    v = await call(FakeClient(CAT), "mspbotsagent_validate_agent", **args)
    u = await call(FakeClient(CAT), "mspbotsagent_upload_agent", **args)
    assert v == u and json.loads(v).get("error")


@pytest.mark.asyncio
async def test_unknown_connector_named():
    out = await call(FakeClient(CAT), "mspbotsagent_validate_agent", name="a", model="m", connectors=["Contoso PSA"])
    assert "Contoso PSA" in out


@pytest.mark.asyncio
async def test_valid_package_writes_nothing():  # TC-VAL-004
    c = FakeClient(CAT)
    out = json.loads(await call(c, "mspbotsagent_validate_agent", name="a", model="m", connectors=["connectwise"]))
    assert out["valid"] is True and c.writes == []


@pytest.mark.asyncio
async def test_duplicate_name_same_text_as_upload():  # TC-VAL-006
    v = json.loads(await call(FakeClient(CAT, ["dup"]), "mspbotsagent_validate_agent", name="dup", model="m"))
    u = json.loads(await call(FakeClient(CAT), "mspbotsagent_upload_agent", name="dup", model="m"))
    assert v == u


@pytest.mark.asyncio
@pytest.mark.parametrize("key", ["active", "run"])
async def test_extra_argument_refused(key):  # TC-VAL-007
    mcp = FastMCP("t")
    agents.register(mcp, lambda: FakeClient())
    with pytest.raises(Exception, match=key):
        await mcp.call_tool("mspbotsagent_validate_agent", {"name": "a", "model": "m", key: True})


@pytest.mark.asyncio
@pytest.mark.parametrize("args", [{}, {"model": None}, {"model": " "}])
async def test_model_omitted_is_valid_and_writes_nothing(args):  # TC-MDEF-019
    client = FakeClient()
    out = json.loads(await call(client, "mspbotsagent_validate_agent", name="ok", **args))

    assert out["valid"] is True
    assert client.writes == []
