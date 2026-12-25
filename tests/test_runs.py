"""list_runs / get_run against a fake platform client (PRD-22578). No network."""

import json

import pytest
from _links import LinkMixin
from mcp.server.fastmcp import FastMCP

from mspbots_agent_mcp.api_client import AgentError
from mspbots_agent_mcp.tools import runs
from mspbots_agent_mcp.tools._run_text import mask_text, mask_value


class FakeClient(LinkMixin):
    def __init__(self, listing=None, details=None, decision=None, decision_error=None, error=None, trace=None, trace_error=None):
        self.listing, self.details, self.decision = listing, details or {}, decision
        self.decision_error, self.error = decision_error, error
        self.trace, self.trace_error = trace, trace_error
        self.gets, self.writes = [], []

    async def get(self, path, params=None):
        self.gets.append((path, params))
        if self.error:
            raise self.error
        if path == "/api/agents/runs":
            return {"success": True, "data": self.listing}
        if path.endswith("/decision"):
            if self.decision_error:
                raise self.decision_error
            return {"success": True, "data": self.decision or {"interrupts": [], "decidable": True}}
        if path.endswith("/trace"):
            if self.trace_error:
                raise self.trace_error
            return {"success": True, "data": self.trace or {"available": False, "steps": []}}
        run_id = path.rsplit("/", 1)[1]
        return {"success": True, "data": self.details[run_id]}

    async def post(self, *a, **k):  # must never be called
        self.writes.append(a)

    put = patch = delete = post


def _row(i, status="success", origin="chat", approval=None):
    return {"runId": f"r{i}", "threadId": f"t{i}", "agentId": "a1", "agentName": "A", "status": status,
            "origin": origin, "approval": approval, "createdAt": f"2026-12-01T09:0{i}:00.000Z"}


def _detail(credits=0.42, unavailable=False, status="success", error=None, steps=None):
    return {"status": status, "credits": credits, "creditsUnavailable": unavailable, "error": error,
            "createdAt": "2026-12-01T09:00:00Z", "origin": "chat",
            "steps": steps or [{"status": "success", "tools": ["look_up_ticket"], "paused": [], "output": {"text": "done"}}]}


async def call(tool, client, **args):
    mcp = FastMCP("t")
    runs.register(mcp, lambda: client)
    _, structured = await mcp.call_tool(tool, args)
    return structured["result"]


@pytest.mark.asyncio
async def test_list_runs_lines_cost_kind_and_paging_cap():
    rows = [_row(1, "error"), _row(2, origin="rehearsal"), _row(3, "interrupted", approval={"count": 1})]
    client = FakeClient({"list": rows, "total": 3, "page": 1},
                        {"r1": _detail(0.42), "r2": _detail(0.31), "r3": _detail(0.05)})
    out = await call("mspbotsagent_list_runs", client, agent_id="a1", page_size=500)
    assert client.gets[0][1]["pageSize"] == 20 and client.gets[0][1]["agentId"] == "a1"
    lines = out.splitlines()
    assert "3 shown of 3" in lines[0]
    assert "failed" in lines[1] and "0.42 credits" in lines[1] and "live" in lines[1] and "approvals waiting: no" in lines[1]
    assert "rehearsal" in lines[2] and "0.31 credits" in lines[2]
    assert "waiting for approval" in lines[3] and "approvals waiting: yes" in lines[3]
    assert "2026-12-01 09:01 UTC" in lines[1] and "run r1" in lines[1] and "thread t1" in lines[1]
    assert "get_run" in lines[-1]
    assert client.writes == []


@pytest.mark.asyncio
async def test_list_runs_cost_unavailable_never_zero():
    client = FakeClient({"list": [_row(1), _row(2)], "total": 2},
                        {"r1": _detail(None), "r2": _detail(0, unavailable=True)})
    out = await call("mspbotsagent_list_runs", client)
    assert out.count("cost unavailable") == 2 and "0.00" not in out


@pytest.mark.asyncio
async def test_list_runs_filters_pass_through_and_validation():
    client = FakeClient({"list": [], "total": 0})
    out = await call("mspbotsagent_list_runs", client, status="failed", since="2026-12-01", until="2026-12-02T00:00:00Z")
    assert out.startswith("No runs found")
    params = client.gets[0][1]
    assert (params["filter"], params["since"], params["scope"]) == ("failed", "2026-12-01", "all")
    bad = json.loads(await call("mspbotsagent_list_runs", client, status="nope"))
    assert bad["error"]["code"] == "invalid_argument" and "waiting_approval" in bad["error"]["message"]
    bad = json.loads(await call("mspbotsagent_list_runs", client, since="yesterday"))
    assert bad["error"]["code"] == "invalid_argument"


@pytest.mark.asyncio
async def test_list_runs_stopped_empty_page_says_page_only():
    # PRD-22578 r3 (TC16): the stopped filter is applied after the page, so an empty result must say so
    rows = [_row(i) for i in range(1, 10)]
    client = FakeClient({"list": rows, "total": 28, "page": 1})
    out = await call("mspbotsagent_list_runs", client, status="stopped", agent_id="a1")
    assert out.startswith("No runs found")
    assert "matched within this page only" in out and "28" in out and "page" in out and "since" in out
    assert len(client.gets) == 1 and client.writes == []


@pytest.mark.asyncio
async def test_list_runs_waiting_approval_maps_to_attention():
    client = FakeClient({"list": [], "total": 0})
    await call("mspbotsagent_list_runs", client, status="waiting_approval")
    assert client.gets[0][1]["filter"] == "attention"


@pytest.mark.asyncio
async def test_get_run_steps_order_approvals_cost_and_error():
    steps = [{"status": "success", "tools": ["look_up"], "paused": []},
             {"status": "error", "tools": ["update_ticket"], "paused": []}]
    client = FakeClient(details={"r1": _detail(0.42, status="error", error="connector returned 401", steps=steps)},
                        decision={"interrupts": [{"action": "send_email", "args": {"to": "x@y.z"}}], "decidable": True})
    out = await call("mspbotsagent_get_run", client, agent_id="a1", run_id="r1", thread_id="t1")
    assert out.index("look_up") < out.index("update_ticket")
    assert "failed" in out and "0.42 credits" in out and "Error: connector returned 401" in out
    assert "Approvals waiting: 1" in out and "send_email" in out and "cannot decide" in out
    assert client.writes == []


@pytest.mark.asyncio
async def test_get_run_decision_failure_does_not_fail_the_tool():
    client = FakeClient(details={"r1": _detail()}, decision_error=AgentError(500, "boom"))
    out = await call("mspbotsagent_get_run", client, agent_id="a1", run_id="r1", thread_id="t1")
    assert "Approvals waiting: unavailable" in out and "0.42 credits" in out


@pytest.mark.asyncio
async def test_not_found_returns_envelope_and_no_data():
    client = FakeClient(error=AgentError(404, "Run not found"))
    for tool, args in (("mspbotsagent_get_run", dict(agent_id="a", run_id="r", thread_id="t")),
                       ("mspbotsagent_list_runs", dict(agent_id="a"))):
        out = json.loads(await call(tool, client, **args))
        assert out["error"]["code"] == "not_found"


@pytest.mark.asyncio
async def test_get_run_masks_secrets_everywhere():
    secret_args = {"api_key": "AKIA-SECRET-123", "note": "use Bearer abcdef123456789 now",
                   "nested": {"password": "hunter2", "k": "mbk_1234567890abcdef"}}
    steps = [{"status": "success", "tools": ["call"], "paused": [], "output": {"text": "token=abc123secret and eyJhbGciOi.eyJzdWIiOjF9.sig_nature_x"}}]
    client = FakeClient(details={"r1": _detail(error="failed with Authorization: Bearer zzzzzzzzzz1 sk-abcdefghijk", steps=steps)},
                        decision={"interrupts": [{"action": "call", "args": secret_args}], "decidable": True})
    out = await call("mspbotsagent_get_run", client, agent_id="a1", run_id="r1", thread_id="t1")
    for leak in ("AKIA-SECRET-123", "abcdef123456789", "hunter2", "mbk_1234567890abcdef", "abc123secret",
                 "eyJhbGciOi", "zzzzzzzzzz1", "sk-abcdefghijk"):
        assert leak not in out, leak
    assert "***" in out


@pytest.mark.asyncio
async def test_get_run_trigger_kind_uses_test_mode_like_list_runs():
    # TC14: the detail has testMode and no origin; the list row has origin chat but the same run is a test run.
    detail = {**_detail(), "testMode": True}
    detail.pop("origin")
    client = FakeClient(listing={"list": [_row(1, origin="test")], "total": 1}, details={"r1": detail})
    listed = await call("mspbotsagent_list_runs", client, agent_id="a1")
    got = await call("mspbotsagent_get_run", client, agent_id="a1", run_id="r1", thread_id="t1")
    assert "  test  " in listed and "trigger test," in got
    live = FakeClient(details={"r1": {**_detail(), "testMode": False}})
    assert "trigger live," in await call("mspbotsagent_get_run", live, agent_id="a1", run_id="r1", thread_id="t1")


@pytest.mark.asyncio
async def test_get_run_approvals_read_action_requests_of_platform_decision():
    # TC15: shape of the INT decision read (secrets replaced by fake values).
    decision = {"decidable": True, "interrupts": [{"id": "i1", "value": {"action_requests": [
        {"name": "send_email", "args": {"to": "x@y.z", "api_key": "AKIA-FAKE-999"}, "description": "Send the reply"},
        {"name": "ask_user", "args": {"questions": [{"question": "Which queue?"}]}}]}}]}
    client = FakeClient(details={"r1": _detail()}, decision=decision)
    out = await call("mspbotsagent_get_run", client, agent_id="a1", run_id="r1", thread_id="t1")
    assert "1. send_email with" in out and "Send the reply" in out and "2. ask_user asks" in out and "Which queue?" in out
    assert "tool call" not in out and "AKIA-FAKE-999" not in out


def test_mask_helpers():
    assert mask_value({"X-API-Key": "k", "ok": "fine"}) == {"X-API-Key": "***", "ok": "fine"}
    assert mask_text("plain text stays") == "plain text stays"
    assert mask_value([{"client_secret": "s"}]) == [{"client_secret": "***"}]


@pytest.mark.asyncio
async def test_both_tools_are_read_only():
    mcp = FastMCP("t")
    runs.register(mcp, lambda: None)
    tools = {t.name: t for t in await mcp.list_tools()}
    for name in ("mspbotsagent_list_runs", "mspbotsagent_get_run"):
        assert tools[name].annotations.readOnlyHint is True
        assert len(tools[name].description) <= 500
    assert "No Agent Platform credentials" in await call("mspbotsagent_get_run", None, agent_id="a", run_id="r", thread_id="t")


# ---- PRD-22709: Final reply section, size limit and paging ----

import re  # noqa: E402

from mspbots_agent_mcp.tools._run_text import MAX_REPLY_CHARS  # noqa: E402


def _reply_detail(reply, step_text="x", truncated=False, with_messages=True, content=None):
    d = _detail(steps=[{"status": "success", "tools": [], "paused": [],
                        "output": {"text": step_text, "truncated": truncated}}])
    if with_messages:
        d["output"] = {"messages": [
            {"type": "human", "content": "go"},
            {"type": "ai", "content": content if content is not None else reply},
        ]}
    return d


async def _get_run(detail, **extra):
    client = FakeClient(details={"r1": detail})
    return await call("mspbotsagent_get_run", client, agent_id="a1", run_id="r1", thread_id="t1", **extra)


def _table():
    rows = ["| Ticket | Subject | Priority | Owner | Status | Opened | Client |", "|---|---|---|---|---|---|---|"]
    rows += [f"| T-{i} | Printer down at the front desk {i} | High | Ann | Open | 2026-12-0{i} | Acme |" for i in range(1, 6)]
    return "Triaged 5 tickets.\n\n" + "\n".join(rows)


@pytest.mark.asyncio
async def test_get_run_final_reply_table_kept_whole():
    table = _table()
    out = await _get_run(_reply_detail(table))
    assert table in out
    assert "truncated" not in out
    assert "see Final reply below" in out
    assert "Final reply (" in out and "characters)" in out


def _read_all(detail):
    async def go():
        parts, offset = [], 0
        while True:
            out = await _get_run(detail, reply_offset=offset)
            body = out.split("Final reply (", 1)[1].split("):\n", 1)[1].split("\nApprovals waiting", 1)[0]
            m = re.search(r"\noutput truncated at (\d+) characters of (\d+)\. Call get_run again with reply_offset=(\d+)", body)
            if not m:
                assert body.endswith("end of reply")
                parts.append(body[: -len("\nend of reply")])
                return parts
            assert m.group(1) == m.group(3)
            parts.append(body[: m.start()])
            offset = int(m.group(1))
    return go()


@pytest.mark.asyncio
async def test_get_run_reply_pages_reassemble():
    lines = [f"{i:04d} " + "x" * 70 for i in range(1, 300)]
    reply = "\n".join(lines)
    assert len(reply) > 21000
    parts = await _read_all(_reply_detail(reply))
    assert len(parts) >= 3
    assert all(len(p) <= MAX_REPLY_CHARS for p in parts)
    # parts split on line breaks (the break stays at the end of the part, trimmed for display)
    assert "\n".join(p.rstrip("\n") for p in parts) == reply


@pytest.mark.asyncio
async def test_get_run_reply_limit_boundary():
    out = await _get_run(_reply_detail("a" * MAX_REPLY_CHARS))
    assert "end of reply" in out and "output truncated" not in out
    out = await _get_run(_reply_detail("a" * (MAX_REPLY_CHARS + 1)))
    assert f"output truncated at {MAX_REPLY_CHARS} characters of {MAX_REPLY_CHARS + 1}" in out


@pytest.mark.asyncio
async def test_get_run_reply_offset_bounds():
    out = await _get_run(_reply_detail("b" * 100), reply_offset=99999)
    assert "nothing after character 99999 (reply has 100 characters)" in out
    client = FakeClient(details={"r1": _reply_detail("x")})
    with pytest.raises(Exception):
        await call("mspbotsagent_get_run", client, agent_id="a1", run_id="r1", thread_id="t1", reply_offset=-1)
    assert client.gets == []


@pytest.mark.asyncio
async def test_get_run_reply_masks_secrets_including_across_the_cut():
    secret = "sk-" + "A" * 30
    reply = "y" * (MAX_REPLY_CHARS - 10) + " " + secret + "\n" + "tail " * 20
    out1 = await _get_run(_reply_detail(reply))
    out2 = await _get_run(_reply_detail(reply), reply_offset=MAX_REPLY_CHARS - 10)
    for out in (out1, out2):
        assert "AAAA" not in out
    assert "***" in out1 + out2
    out = await _get_run(_reply_detail("Authorization: Bearer abcdefghijkl1234 and password=hunter2xyz"))
    assert "abcdefghijkl1234" not in out and "hunter2xyz" not in out


@pytest.mark.asyncio
async def test_get_run_reply_falls_back_to_step_text_and_names_platform_cut():
    out = await _get_run(_reply_detail("", step_text="line1\nline2", truncated=True, with_messages=False))
    assert "line1\nline2" in out
    assert "output truncated by the platform at 4000 characters" in out
    out = await _get_run(_reply_detail("", step_text="whole", with_messages=False))
    assert "whole" in out and "end of reply" in out


@pytest.mark.asyncio
async def test_get_run_reply_uses_last_turn_non_tool_text_blocks():
    d = _reply_detail("")
    d["output"] = {"messages": [
        {"type": "human", "content": "earlier"}, {"type": "ai", "content": "OLD ANSWER"},
        {"type": "human", "content": "now"}, {"type": "tool", "content": "TOOL DUMP"},
        {"type": "ai", "content": [{"type": "text", "text": "part A"}, {"type": "text", "text": "part B"}]},
    ]}
    out = await _get_run(d)
    assert "part A\npart B" in out
    assert "OLD ANSWER" not in out and "TOOL DUMP" not in out


@pytest.mark.asyncio
async def test_get_run_without_reply_has_no_section():
    d = _detail(steps=[{"status": "success", "tools": ["t"], "paused": [], "output": {}}])
    out = await _get_run(d)
    assert "Final reply" not in out
    assert "1. t - success" in out and "Approvals waiting: none" in out


@pytest.mark.asyncio
async def test_get_run_description_states_limit_and_offset():
    mcp = FastMCP("t")
    runs.register(mcp, lambda: None)
    tool = next(t for t in await mcp.list_tools() if t.name == "mspbotsagent_get_run")
    assert str(MAX_REPLY_CHARS) in tool.description and "reply_offset" in tool.description
    readme = open("README.md", encoding="utf-8").read()
    row = next(line for line in readme.splitlines() if "`mspbotsagent_get_run` |" in line)
    assert "8000" in row and "reply_offset" in row


@pytest.mark.asyncio
async def test_list_runs_since_after_until_and_bad_date_are_refused_without_a_call():
    # PRD-23054 TC-RUNS-004: a clear message, never an unfiltered list
    client = FakeClient({"list": [], "total": 0})
    bad = json.loads(await call("mspbotsagent_list_runs", client, since="2026-12-02", until="2026-12-01"))
    assert bad["error"]["code"] == "invalid_argument" and "must be before until" in bad["error"]["message"]
    same = json.loads(await call("mspbotsagent_list_runs", client, since="2026-12-01", until="2026-12-01T00:00:00Z"))
    assert "must be before until" in same["error"]["message"]
    assert client.gets == []


@pytest.mark.asyncio
async def test_list_runs_old_range_is_passed_and_printed_and_no_runs_says_the_range():
    # PRD-23054 TC-RUNS-011: no runs -> "No runs found" with the range the platform used
    client = FakeClient({"list": [], "total": 0, "range": {"since": "2026-10-01T00:00:00.000Z", "until": "2026-10-05T00:00:00.000Z"}})
    out = await call("mspbotsagent_list_runs", client, agent_id="a1", since="2026-10-01", until="2026-10-05")
    assert client.gets[0][1]["since"] == "2026-10-01" and client.gets[0][1]["until"] == "2026-10-05"
    assert out.startswith("No runs found for agent a1 (since 2026-10-01T00:00:00.000Z, until 2026-10-05T00:00:00.000Z)")


@pytest.mark.asyncio
async def test_list_runs_until_alone_is_passed_through():
    client = FakeClient({"list": [], "total": 0})
    await call("mspbotsagent_list_runs", client, until="2026-11-12")
    assert client.gets[0][1]["until"] == "2026-11-12" and client.gets[0][1]["since"] is None


@pytest.mark.asyncio
async def test_list_runs_unreadable_range_says_so_and_lists_no_runs():
    # PRD-23054 TC-RUNS-007: the platform cannot read the range in full
    client = FakeClient(error=AgentError(502, "Run range cannot be read in full"))
    out = await call("mspbotsagent_list_runs", client, since="2026-01-01")
    assert "cannot be read in full" in out and "narrow it" in out and "r1" not in out


@pytest.mark.asyncio
async def test_list_runs_header_has_not_counted_line_and_approximate_total():
    # PRD-23054 TC-RUNS-003/010
    client = FakeClient({"list": [_row(1)], "total": 40, "page": 1, "totalApproximate": True}, {"r1": _detail()})
    out = await call("mspbotsagent_list_runs", client)
    lines = out.splitlines()
    assert "1 shown of about 40 (total is approximate)" in lines[0]
    assert "Not counted as runs: chats" in lines[0] and "resumed after an approval" in lines[0]
    exact = await call("mspbotsagent_list_runs", FakeClient({"list": [_row(1)], "total": 1}, {"r1": _detail()}))
    assert "1 shown of 1, page" in exact and "approximate" not in exact
