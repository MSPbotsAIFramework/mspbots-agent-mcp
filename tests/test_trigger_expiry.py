"""PRD-22816: expires_in_days becomes the platform's expiresAt date."""
import json
from datetime import date

import pytest
from mcp.server.fastmcp import FastMCP

from mspbots_agent_mcp.tools import triggers
from mspbots_agent_mcp.tools._agent_setup import validate_triggers
from mspbots_agent_mcp.tools.triggers import expires_at_from_days, register, trigger_body

ERR = "Error: expires_in_days must be a whole number of days from 1 to 3650"


class FakeClient:
    def __init__(self):
        self.calls = []

    async def post(self, path, json_body=None):
        self.calls.append(("POST", path, json_body))
        return {"success": True, "data": {}}

    async def put(self, path, json_body=None):
        self.calls.append(("PUT", path, json_body))
        return {"success": True, "data": {}}



@pytest.fixture
def frozen_today(monkeypatch):
    class _DT:
        @staticmethod
        def now(tz=None):
            from datetime import datetime
            return datetime(2026, 12, 15, 10, 0, tzinfo=tz)
    monkeypatch.setattr(triggers, "datetime", _DT)


async def call(client, args):
    mcp = FastMCP("test")
    register(mcp, lambda: client)
    result = await mcp.call_tool("mspbotsagent_upsert_trigger", args)
    return result[0][0].text


CREATE = {"agent_id": "a1", "name": "n", "prompt": "p", "type": "manual"}


@pytest.mark.asyncio
async def test_create_sends_expires_at(frozen_today):
    c = FakeClient()
    await call(c, {**CREATE, "expires_in_days": 7})
    body = c.calls[0][2]
    assert body["expiresAt"] == "2026-12-22" and "expiresInDays" not in body


@pytest.mark.asyncio
async def test_update_sends_expires_at(frozen_today):
    c = FakeClient()
    await call(c, {"task_id": "t1", "expires_in_days": 30})
    assert c.calls == [("PUT", "/api/tasks/t1", {"expiresAt": "2027-01-14"})]


@pytest.mark.asyncio
async def test_omitted_sends_nothing():
    c = FakeClient()
    await call(c, CREATE)
    await call(c, {"task_id": "t1", "name": "x"})
    for _, _, body in c.calls:
        assert "expiresAt" not in body and "expiresInDays" not in body


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [0, -3, 3651])
async def test_invalid_days_refused(bad):
    c = FakeClient()
    assert await call(c, {**CREATE, "expires_in_days": bad}) == ERR
    assert c.calls == []


def test_year_rollover():
    assert expires_at_from_days(1, today=date(2026, 12, 31)) == "2027-01-01"


def test_upload_validation_and_body(frozen_today):
    t = {"name": "n", "prompt": "p", "type": "manual", "expires_in_days": 0}
    err = validate_triggers([t], None)
    assert err and err.startswith("triggers[0]:") and "expires_in_days" in err
    assert validate_triggers([{**t, "expires_in_days": 7}], None) is None
    assert trigger_body(**{**t, "expires_in_days": 7})["expiresAt"] == "2026-12-22"


def test_bool_refused_by_helper():
    # pydantic coerces True to 1 at the tool boundary; the helper still refuses it (upload path).
    with pytest.raises(ValueError):
        expires_at_from_days(True)
    assert validate_triggers([{"name": "n", "prompt": "p", "type": "manual", "expires_in_days": True}], None)
