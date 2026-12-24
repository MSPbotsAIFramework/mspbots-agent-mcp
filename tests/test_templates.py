"""list_templates / get_template against a fake client (PRD-22961). GET only."""

import json

import pytest
from mcp.server.fastmcp import FastMCP

from mspbots_agent_mcp.api_client import AgentError
from mspbots_agent_mcp.tools import templates

ROW = {
    "id": "tpl_x", "name": "Phone Intake", "purpose": "Answers the phone", "version": 3, "kind": "agent",
    "updated": "2026-12-10T09:30:00", "publisher": "MSPbots", "connectors": [{"id": "c1", "name": "HaloPSA", "integration": "halopsa"}],
}
DETAIL = {
    **ROW,
    "agent": {"model": "m", "prompt": "p", "permission": {"Bash": "ask"}, "interruptOn": {"x": True}, "steps": 5,
              "toolCallLimit": 7, "recursionLimit": 9, "review": {"rules": [], "max_iterations": 3}},
    "skills": [{"ref": "s1", "name": "S"}],
    "connectors": [{"id": "c1", "name": "HaloPSA", "integration": "halopsa", "tools": {"allow": None, "deny": ["del"]}}],
    "onboardingPrompt": "Welcome", "sop": None, "missingConnectors": ["Twilio"],
}


class FakeClient:
    def __init__(self, reply=None, fail=None):
        self.reply, self.fail, self.gets = reply, fail, []

    async def get(self, path, params=None):
        self.gets.append((path, params))
        if self.fail:
            raise self.fail
        return self.reply

    async def post(self, *a, **k):
        raise AssertionError("write call")

    put = patch = delete = post


async def call(client, tool, **args):
    mcp = FastMCP("t")
    templates.register(mcp, lambda: client)
    _, structured = await mcp.call_tool(tool, args)
    return json.loads(structured["result"])


@pytest.mark.asyncio
async def test_list_maps_summary_and_passes_kind():  # TC-TPL-002 / 008
    client = FakeClient({"success": True, "data": [{**ROW, "tenants": ["A"], "extra": 1}]})
    out = await call(client, "mspbotsagent_list_templates", kind="sop")
    assert out == {"count": 1, "templates": [ROW]}
    assert client.gets == [("/api/marketplace/templates", {"kind": "sop"})]


@pytest.mark.asyncio
async def test_list_without_kind_sends_no_params():
    client = FakeClient({"data": []})
    assert await call(client, "mspbotsagent_list_templates") == {"count": 0, "templates": []}
    assert client.gets == [("/api/marketplace/templates", None)]


@pytest.mark.asyncio
async def test_get_maps_detail_to_snake_case_and_quotes_id():  # TC-TPL-003
    client = FakeClient({"data": DETAIL})
    out = await call(client, "mspbotsagent_get_template", template_id="a/b")
    assert client.gets == [("/api/marketplace/templates/a%2Fb", None)]
    assert out["agent"]["interrupt_on"] == {"x": True}
    assert out["agent"]["tool_call_limit"] == 7 and out["agent"]["recursion_limit"] == 9
    assert out["onboarding_prompt"] == "Welcome"
    assert out["missing_connectors"] == ["Twilio"]
    assert out["sop"] is None and out["version"] == 3
    assert out["connectors"] == DETAIL["connectors"]


@pytest.mark.asyncio
async def test_get_not_found_is_structured_error():  # TC-TPL-004
    err = AgentError(404, "Template not found")
    out = await call(FakeClient(fail=err), "mspbotsagent_get_template", template_id="nope")
    assert out["error"]["code"] == "not_found"
    assert "Template not found" in json.dumps(out)


@pytest.mark.asyncio
async def test_tools_are_read_only():
    mcp = FastMCP("t")
    templates.register(mcp, lambda: None)
    tools = {t.name: t for t in await mcp.list_tools()}
    for name in ("mspbotsagent_list_templates", "mspbotsagent_get_template"):
        assert tools[name].annotations.readOnlyHint is True


@pytest.mark.asyncio
async def test_get_description_says_missing_means_not_offered():  # TC-TPL-016
    mcp = FastMCP("t")
    templates.register(mcp, lambda: None)
    tool = next(t for t in await mcp.list_tools() if t.name == "mspbotsagent_get_template")
    text = " ".join(tool.description.split())
    assert "does not offer to this tenant" in text
    assert "does not say whether the tenant has connected them" in text


PACKAGE = {
    "id": "pkg-1", "version": "1.0.0", "setupFiles": [{"name": "checklist.md", "text": "x"}],
    "triggers": [{"name": "t", "filter": {"board": "S"}, "conditions": [{"field": "priority"}]}],
    "forms": [{"name": "intake", "definition": {"fields": []}}],
}


@pytest.mark.asyncio
async def test_package_passes_through_when_present():  # TC-PKG-003
    client = FakeClient({"data": [{**ROW, "package": {"id": "pkg-1", "version": "1.0.0"}}]})
    out = await call(client, "mspbotsagent_list_templates")
    assert out["templates"][0]["package"] == {"id": "pkg-1", "version": "1.0.0"}
    client = FakeClient({"data": {**DETAIL, "package": PACKAGE}})
    assert (await call(client, "mspbotsagent_get_template", template_id="tpl_x"))["package"] == PACKAGE


@pytest.mark.asyncio
async def test_no_package_key_without_a_package():  # TC-PKG-020
    out = await call(FakeClient({"data": [ROW]}), "mspbotsagent_list_templates")
    assert "package" not in out["templates"][0]
    detail = await call(FakeClient({"data": DETAIL}), "mspbotsagent_get_template", template_id="tpl_x")
    assert "package" not in detail
