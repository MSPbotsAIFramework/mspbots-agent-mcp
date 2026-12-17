"""PRD-22853: per-client setup tools -- stub client, no network."""

import asyncio
import json

import pytest
from mcp.server.fastmcp import FastMCP

from mspbots_agent_mcp.api_client import AgentError
from mspbots_agent_mcp.config import Settings
from mspbots_agent_mcp.server import _DedentedDocs, create_mcp_server
from mspbots_agent_mcp.tools import client_setup

NAMES = [
    "list_client_setting_definitions",
    "get_required_client_settings",
    "set_required_client_settings",
    "get_client_rules",
    "set_client_rules",
    "list_client_test_items",
    "start_client_test",
    "get_client_test",
    "get_client_rollout",
]
# The platform wraps the definitions as {success, data}: the stubs use the real shape.
DEFS = {"success": True, "data": {"definitions": [{"key": "routing_queue", "label": "Routing queue"}, {"key": "tz", "label": "Time zone"}]}}


class StubClient:
    def __init__(self, result=None, error=None):
        self.result, self.error, self.calls = result, error, []

    def _go(self, call):
        self.calls.append(call)
        if self.error:
            raise self.error
        return self.result

    async def get(self, path, params=None, read_timeout=None, retries=None):
        self.opts = (read_timeout, retries)
        return self._go(("GET", path, params, None, None))

    async def put(self, path, body, retries=None):
        return self._go(("PUT", path, None, body, retries))

    async def post(self, path, body, read_timeout=None, retries=None):
        self.opts = (read_timeout, retries)
        return self._go(("POST", path, None, body, retries))


def _tools(client):
    mcp = FastMCP("t")
    client_setup.register(_DedentedDocs(mcp), lambda: client)
    return {n: mcp._tool_manager._tools[f"mspbotsagent_{n}"].fn for n in NAMES}


def run(coro):
    return asyncio.run(coro)


def test_reads_call_the_platform_routes():
    c = StubClient({"success": True})
    t = _tools(c)
    for name, args in [
        ("list_client_setting_definitions", {}),
        ("get_required_client_settings", {}),
        ("list_client_test_items", {}),
        ("get_client_rollout", {}),
    ]:
        run(t[name](agent_id="a1", **args))
    run(t["get_client_rules"](agent_id="a1", client_id="123"))
    run(t["get_client_test"](agent_id="a1", client_id="123"))
    assert [(m, p, q) for m, p, q, _, _ in c.calls] == [
        ("GET", "/api/agents/a1/client-settings/definitions", None),
        ("GET", "/api/agents/a1/client-settings", None),
        ("GET", "/api/agents/a1/clients/test-items", None),
        ("GET", "/api/agents/a1/client-rollout", None),
        ("GET", "/api/agents/a1/client-rules", {"clientId": "123"}),
        ("GET", "/api/agents/a1/clients/123/test", None),
    ]


def test_set_required_looks_labels_up_from_the_definitions():
    class C(StubClient):
        async def get(self, path, params=None, read_timeout=None, retries=None):
            self.calls.append(("GET", path, params, None, None))
            return DEFS

    c = C({"success": True, "required": []})
    out = run(_tools(c)["set_required_client_settings"](agent_id="a1", keys=["tz", "routing_queue", "tz"]))
    put = [x for x in c.calls if x[0] == "PUT"][0]
    assert put[1] == "/api/agents/a1/client-settings"
    assert put[3] == {"required": [{"key": "tz", "label": "Time zone"}, {"key": "routing_queue", "label": "Routing queue"}]}
    assert json.loads(out)["success"] is True


def test_set_required_unknown_key_is_refused_before_any_put():
    class C(StubClient):
        async def get(self, path, params=None, read_timeout=None, retries=None):
            self.calls.append(("GET", path, params, None, None))
            return DEFS

    c = C()
    out = json.loads(run(_tools(c)["set_required_client_settings"](agent_id="a1", keys=["nope"])))
    assert out["error"]["code"] == "invalid_argument"
    assert "nope" in out["error"]["message"] and "routing_queue" in out["error"]["message"]
    assert not [x for x in c.calls if x[0] == "PUT"]


def test_set_required_empty_list_removes_all():
    class C(StubClient):
        async def get(self, path, params=None, read_timeout=None, retries=None):
            return DEFS

    c = C({"success": True, "required": []})
    run(_tools(c)["set_required_client_settings"](agent_id="a1", keys=[]))
    assert c.calls == [("PUT", "/api/agents/a1/client-settings", None, {"required": []}, None)]


def test_set_rules_puts_the_whole_file_and_never_retries():
    c = StubClient({"version": 3, "hash": "sha256:x"})
    sections = [{"heading": "Never", "body": "Delete accounts"}]
    run(_tools(c)["set_client_rules"](agent_id="a1", client_id="123", base_hash="sha256:old", sections=sections))
    method, path, _, body, retries = c.calls[0]
    assert (method, path, retries) == ("PUT", "/api/agents/a1/client-rules", 0)
    assert body == {"clientId": "123", "baseHash": "sha256:old", "preamble": "", "sections": sections, "overwrite": False}


def test_stale_rules_write_says_who_changed_it_and_gives_the_current_text():
    body = {"error": "conflict", "conflict": {"by": "August Gao", "at": "2026-12-17T10:00:00.000Z", "text": "## Never\n\nx"}}
    c = StubClient(error=AgentError(409, "conflict", body))
    out = json.loads(run(_tools(c)["set_client_rules"](agent_id="a1", client_id="1", base_hash="h", sections=[])))
    assert out["error"]["code"] == "conflict"
    msg = out["error"]["message"]
    assert "August Gao" in msg and "2026-12-17T10:00:00.000Z" in msg and "Nothing was saved" in msg and "## Never" in msg


def test_rules_refusals_have_plain_reasons():
    for status, code, fragment in [(400, "never_required", "'Never' section"), (404, "client_not_found", "No client"), (413, "too_large", "too large")]:
        c = StubClient(error=AgentError(status, code, {"error": code}))
        out = json.loads(run(_tools(c)["set_client_rules"](agent_id="a1", client_id="1", base_hash="h", sections=[])))
        assert fragment in out["error"]["message"], code


def test_start_test_posts_the_item_and_never_retries():
    c = StubClient({"success": True, "data": {"id": "t1"}})
    t = _tools(c)
    run(t["start_client_test"](agent_id="a1", client_id="123", item_id="T-9"))
    run(t["start_client_test"](agent_id="a1", client_id="123"))
    assert c.calls[0] == ("POST", "/api/agents/a1/clients/123/test", None, {"itemId": "T-9"}, 0)
    assert c.calls[1] == ("POST", "/api/agents/a1/clients/123/test", None, {}, 0)


def test_start_test_refusal_keeps_the_platforms_code_and_reason():
    c = StubClient(error=AgentError(409, "A test is already running (t1)", {"success": False, "code": "already_running", "error": "A test is already running (t1)"}))
    out = json.loads(run(_tools(c)["start_client_test"](agent_id="a1", client_id="1")))
    assert out["error"]["code"] == "already_running" and "t1" in out["error"]["message"]


@pytest.mark.parametrize("name", NAMES)
def test_403_404_and_not_available_pass_through(name):
    args = {
        "set_required_client_settings": {"keys": []},
        "set_client_rules": {"client_id": "1", "base_hash": "h", "sections": []},
        "start_client_test": {"client_id": "1"},
        "get_client_rules": {"client_id": "1"},
        "get_client_test": {"client_id": "1"},
    }.get(name, {})
    for err, code in [
        (AgentError(403, "You don't have permission to view this agent"), "unauthorized"),
        (AgentError(404, "Agent not found"), "not_found"),
        (AgentError(403, "This endpoint does not accept API key authentication"), "not_available"),
        (AgentError(404, "Not found"), "not_available"),
    ]:
        out = json.loads(run(_tools(StubClient(error=err))[name](agent_id="a1", **args)))
        assert out["error"]["code"] == code, (name, err)


def test_no_token_gives_the_standard_answer():
    out = run(_tools(None)["get_client_rollout"](agent_id="a1"))
    assert "not_configured" in out


@pytest.mark.asyncio
async def test_descriptions_name_their_step_and_no_rollout_write_exists():
    tools = {t.name: t for t in await create_mcp_server(Settings()).list_tools()}
    steps = {
        "list_client_setting_definitions": "Step 1 of 4",
        "get_required_client_settings": "Step 2 of 4",
        "set_required_client_settings": "Step 2 of 4",
        "get_client_rules": "Step 3 of 4",
        "set_client_rules": "Step 3 of 4",
        "list_client_test_items": "Step 4 of 4",
        "start_client_test": "Step 4 of 4",
        "get_client_test": "Step 4 of 4",
    }
    for name, step in steps.items():
        d = tools[f"mspbotsagent_{name}"].description
        assert d.startswith(step) and len(d) <= 500, name
    assert len(tools["mspbotsagent_get_client_rollout"].description) <= 500
    for n in tools:
        assert not any(w in n for w in ("rollout_confirm", "go_live", "pause_client", "resume_client", "set_client_rollout")), n


def test_unknown_key_lists_the_valid_keys_from_wrapped_definitions():
    class C(StubClient):
        async def get(self, path, params=None, read_timeout=None, retries=None):
            return DEFS

    out = json.loads(run(_tools(C())["set_required_client_settings"](agent_id="a1", keys=["nope"])))
    assert "routing_queue, tz" in out["error"]["message"]


def test_rules_read_403_gives_the_webs_reason():
    body = {"error": "forbidden", "message": "You don't have permission to view this agent"}
    c = StubClient(error=AgentError(403, "forbidden", body))
    out = json.loads(run(_tools(c)["get_client_rules"](agent_id="a1", client_id="1")))
    assert out["error"]["code"] == "unauthorized"
    assert out["error"]["message"] == "You don't have permission to view this agent"


def test_second_start_names_the_running_test_id():
    body = {"code": "already_running", "testId": "abc123", "error": "A test is already running for this client"}
    c = StubClient(error=AgentError(409, "A test is already running for this client", body))
    out = json.loads(run(_tools(c)["start_client_test"](agent_id="a1", client_id="1")))
    assert out["error"]["code"] == "already_running"
    assert out["error"]["test_id"] == "abc123" and "abc123" in out["error"]["message"]


def test_items_read_has_a_long_timeout_and_no_retry():
    c = StubClient({"items": {}})
    run(_tools(c)["list_client_test_items"](agent_id="a1"))
    assert c.opts == (45, 0)
