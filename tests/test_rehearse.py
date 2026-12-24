"""PRD-22393: mspbotsagent_rehearse_agent -- start once without retry, read never starts, bounded polling,
result text, platform refusals passed through."""

import json

import pytest
from mcp.server.fastmcp import FastMCP

from mspbots_agent_mcp.api_client import AgentError
from mspbots_agent_mcp.tools import rehearse
from mspbots_agent_mcp.tools.rehearse import NOT_OFFERED, TOOL, register

READ = "/api/agents/a1/rehearsals/runs/run-1"


class FakeClient:
    def __init__(self, start=None, reads=None, detail=None, post_error=None, get_error=None):
        self.start, self.reads, self.detail = start, list(reads or []), detail
        self.post_error, self.get_error = post_error, get_error
        self.posts, self.gets = [], []

    async def post(self, path, json_body=None, **kwargs):
        self.posts.append((path, json_body, kwargs))
        if self.post_error:
            raise self.post_error
        return self.start

    async def get(self, path, params=None, **kwargs):
        self.gets.append((path, params))
        if self.get_error:
            raise self.get_error
        if path.endswith("/runs/run-1") and "/rehearsals/" not in path:
            return {"success": True, "data": self.detail or {}}
        return self.reads.pop(0) if len(self.reads) > 1 else self.reads[0]

    def run_url(self, agent_id, run_id):
        return f"https://host/next/agent/{agent_id}?run={run_id}"

    def run_page_url(self, agent_id, run_id, thread_id=None):
        key = "~".join([agent_id, run_id] + ([thread_id] if thread_id else []))
        return f"https://host/next/run/{key}"


def _state(status, **extra):
    return {"success": True, "data": {"status": status, "runId": "run-1", "threadId": "th-1", "ticketId": "48102", "agentName": "Password reset", **extra}}


STARTED = {"success": True, "data": {"rehearsalId": "r1", "runId": "run-1", "threadId": "th-1", "status": "running", "ticketId": "48102", "psa": "HaloPSA"}}
HELD = [
    {"system": "HaloPSA", "action": "Tickets add action", "target": "ticket 48102", "summary": "note=Reset link sent"},
    {"system": "HaloPSA", "action": "Tickets update", "target": "ticket 48102", "summary": "status_id=9"},
]


@pytest.fixture(autouse=True)
def fake_clock(monkeypatch):
    clock = {"t": 0.0}

    async def sleep(seconds):
        clock["t"] += seconds

    monkeypatch.setattr(rehearse, "_sleep", sleep)
    monkeypatch.setattr(rehearse, "_now", lambda: clock["t"])
    return clock


async def call(client, args):
    mcp = FastMCP("test")
    register(mcp, lambda: client)
    out = await mcp.call_tool(TOOL, args)
    return out[0][0].text


@pytest.mark.asyncio
async def test_tool_is_a_declared_non_destructive_write():
    mcp = FastMCP("test")
    register(mcp, lambda: None)
    tool = next(t for t in await mcp.list_tools() if t.name == TOOL)
    assert tool.annotations.readOnlyHint is False
    assert tool.annotations.destructiveHint is False
    assert tool.description.startswith("Write tool: starts one rehearsal run")
    assert set(tool.inputSchema["required"]) == {"agent_id"}
    assert "token" not in json.dumps(tool.inputSchema).lower()


@pytest.mark.asyncio
async def test_read_by_run_id_never_starts_a_run():
    client = FakeClient(reads=[_state("success", heldWrites=HELD)], detail={"steps": [], "credits": 0.4})
    text = await call(client, {"agent_id": "a1", "run_id": "run-1"})
    assert client.posts == []
    assert client.gets[0][0] == READ
    assert "success" in text


@pytest.mark.asyncio
async def test_start_posts_once_without_retry():
    client = FakeClient(start=STARTED, reads=[_state("success", heldWrites=HELD)], detail={"credits": 1.25})
    await call(client, {"agent_id": "a1", "ticket_id": "48102"})
    assert len(client.posts) == 1
    path, body, kwargs = client.posts[0]
    assert (path, body, kwargs) == ("/api/agents/a1/rehearse", {"ticketId": "48102"}, {"retries": 0})


@pytest.mark.asyncio
async def test_polling_stops_at_wait_seconds_with_run_id_and_link(fake_clock):
    client = FakeClient(start=STARTED, reads=[_state("running")])
    text = await call(client, {"agent_id": "a1", "ticket_id": "48102", "wait_seconds": 10})
    assert fake_clock["t"] == 10
    reads = [p for p, _ in client.gets if p == READ]
    assert 3 <= len(reads) <= 6  # every 3 s up to the limit
    assert len(client.posts) == 1
    assert "still running" in text
    assert "Run: run-1 · Link: https://host/next/run/a1~run-1~th-1" in text
    assert "run_id=run-1" in text


@pytest.mark.asyncio
async def test_wait_seconds_zero_returns_at_once_and_the_default_limit_is_120(fake_clock):
    client = FakeClient(start=STARTED, reads=[_state("running")])
    text = await call(client, {"agent_id": "a1", "ticket_id": "48102", "wait_seconds": 0})
    assert fake_clock["t"] == 0 and "still running" in text
    client = FakeClient(start=STARTED, reads=[_state("running")])
    await call(client, {"agent_id": "a1", "ticket_id": "48102"})
    assert fake_clock["t"] == 120


@pytest.mark.asyncio
async def test_both_or_neither_ticket_and_run_id_is_invalid():
    for args in ({"agent_id": "a1"}, {"agent_id": "a1", "ticket_id": "1", "run_id": "r"}):
        client = FakeClient()
        out = json.loads(await call(client, args))
        assert out["error"]["code"] == "invalid_argument"
        assert client.posts == [] and client.gets == []


@pytest.mark.asyncio
async def test_ended_result_lists_steps_held_writes_credits_and_link():
    client = FakeClient(
        start=STARTED,
        reads=[_state("running"), _state("success", heldWrites=HELD, approvalsWaiting=0)],
        detail={"steps": [{"type": "tool", "name": "halopsa_tickets_get", "label": "Read ticket"}], "credits": 1.25},
    )
    text = await call(client, {"agent_id": "a1", "ticket_id": "48102"})
    assert text.startswith("Rehearsal of Password reset on ticket 48102 (HaloPSA): success")
    assert "Run: run-1 · Link: https://host/next/run/a1~run-1~th-1" in text
    assert "Steps:" in text
    assert "Writes held (nothing was changed): 2" in text
    assert "- HaloPSA · Tickets add action · ticket 48102 · note=Reset link sent" in text
    assert "- HaloPSA · Tickets update · ticket 48102 · status_id=9" in text
    assert "Credits: 1.25 credits" in text
    detail_get = [g for g in client.gets if g[0] == "/api/agents/a1/runs/run-1"]
    assert detail_get == [("/api/agents/a1/runs/run-1", {"threadId": "th-1"})]


@pytest.mark.asyncio
async def test_a_failed_run_is_never_shown_as_success():
    client = FakeClient(reads=[_state("failed", error="Run timed out", heldWrites=[])], detail={})
    text = await call(client, {"agent_id": "a1", "run_id": "run-1"})
    assert ": failed: Run timed out" in text
    assert "success" not in text
    assert "Writes held (nothing was changed): none" in text
    assert "Credits: cost unavailable" in text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "message", "code"),
    [
        (403, "You don't have permission to run this agent", "unauthorized"),
        (403, "A rehearsal needs a signed-in person: sign in to the MSPbots connector as yourself", "unauthorized"),
        (404, "Ticket 99999999 was not found in HaloPSA", "not_found"),
        (409, "A rehearsal of this agent is already running (run run-0)", "invalid_argument"),
        (400, "Tickets from ConnectWise Manage can't be rehearsed yet; rehearsal reads HaloPSA tickets today", "invalid_argument"),
        (400, "This tenant has no PSA connection, so there is no ticket to rehearse on", "invalid_argument"),
    ],
)
async def test_platform_refusals_are_passed_through(status, message, code):
    client = FakeClient(post_error=AgentError(status, message))
    out = json.loads(await call(client, {"agent_id": "a1", "ticket_id": "99999999"}))
    assert out["error"]["code"] == code
    assert out["error"]["message"] == message
    assert client.gets == []


@pytest.mark.asyncio
async def test_an_old_platform_without_the_route_says_not_offered():
    for err in (AgentError(404, "404 Not Found"), AgentError(405, "Method Not Allowed")):
        client = FakeClient(post_error=err)
        out = json.loads(await call(client, {"agent_id": "a1", "ticket_id": "48102"}))
        assert out["error"]["message"] == NOT_OFFERED
        assert len(client.posts) == 1


@pytest.mark.asyncio
async def test_a_lost_start_response_says_do_not_start_again():
    client = FakeClient(post_error=AgentError(0, "ReadTimeout"))
    out = json.loads(await call(client, {"agent_id": "a1", "ticket_id": "48102"}))
    assert "do not start it again" in out["error"]["message"]
    assert len(client.posts) == 1


@pytest.mark.asyncio
async def test_read_of_a_run_that_is_not_a_rehearsal_passes_the_platform_text():
    client = FakeClient(get_error=AgentError(404, "Run run-1 is not a rehearsal of this agent"))
    out = json.loads(await call(client, {"agent_id": "a1", "run_id": "run-1"}))
    assert out["error"]["message"] == "Run run-1 is not a rehearsal of this agent"
    assert client.posts == []


@pytest.mark.asyncio
async def test_secret_looking_values_in_held_writes_are_masked():
    held = [{"system": "HaloPSA", "action": "Tickets update", "target": "ticket 1", "summary": "api_key=sk-abcdefghijklmnopqrstuvwxyz123456"}]
    client = FakeClient(reads=[_state("success", heldWrites=held)], detail={})
    text = await call(client, {"agent_id": "a1", "run_id": "run-1"})
    assert "sk-abcdefghijklmnopqrstuvwxyz123456" not in text


@pytest.mark.asyncio
async def test_steps_one_line_per_tool_call_not_cut():
    """PRD-22393 TC-RHA-023: the tools of one agent turn are not joined and cut into one line."""
    tools = ["halopsa_tickets_get", "halopsa_lookups_get", "halopsa_add_action", "halopsa_tickets_update_status_with_long_name"]
    client = FakeClient(
        start=STARTED,
        reads=[_state("success", heldWrites=HELD)],
        detail={"steps": [{"tools": tools, "status": "success"}], "credits": 1},
    )
    text = await call(client, {"agent_id": "a1", "ticket_id": "48102"})
    lines = text.splitlines()
    numbered = [ln for ln in lines if ln[:1].isdigit()]
    assert len(numbered) == 4
    for i, name in enumerate(tools, 1):
        assert any(ln.startswith(f"{i}. {name}") for ln in numbered)
    assert "truncated" not in text


@pytest.mark.asyncio
async def test_link_is_run_page_url():
    """PRD-22393 TC-RHA-024: the ended result links the run page, not the agent page with ?run=."""
    ended = await call(FakeClient(start=STARTED, reads=[_state("success")], detail={}), {"agent_id": "a1", "ticket_id": "48102"})
    assert "Link: https://host/next/run/a1~run-1~th-1" in ended
    assert "?run=" not in ended


@pytest.mark.asyncio
async def test_still_running_link_is_run_page_url():
    running = await call(FakeClient(start=STARTED, reads=[_state("running")]), {"agent_id": "a1", "ticket_id": "48102", "wait_seconds": 0})
    assert "Link: https://host/next/run/a1~run-1~th-1" in running
    assert "?run=" not in running


# PRD-22395: the result now carries the agent's output, which ends with the comparison section. It is read
# like the run page's Result (last assistant text, the hidden compare instruction skipped), on start and on
# read by run id alike.
SECTION = (
    "I set the priority to High.\n\n## What I did vs what the technician did\n1 of 1 of my steps match what Dana Lee did\n"
    "| My step | What the technician did | Mark |\n|---|---|---|\n"
    "| 1. Set the priority to High (held) | Dana Lee · 12/18/2026 09:12:05 AM UTC · record 48211 | ✓ same |"
)
OUTPUT = {"messages": [
    {"type": "human", "content": "Rehearsal: this ticket has just arrived."},
    {"type": "ai", "content": "I set the priority to High."},
    {"type": "human", "content": "Your own work on this ticket is finished...", "additional_kwargs": {"lc_source": "rehearsal_compare"}},
    {"type": "ai", "content": "", "tool_calls": [{"name": "get_ticket_history", "id": "h1", "args": {}}]},
    {"type": "tool", "content": "{\"records\": []}", "name": "get_ticket_history"},
    {"type": "ai", "content": SECTION},
]}


@pytest.mark.asyncio
@pytest.mark.parametrize("args", [{"ticket_id": "48102"}, {"run_id": "run-1"}], ids=["start", "read by run id"])
async def test_start_and_read_both_print_the_output_with_the_section(args):
    client = FakeClient(start=STARTED, reads=[_state("success", heldWrites=HELD)], detail={"steps": [], "credits": 0.42, "output": OUTPUT})
    text = await call(client, {"agent_id": "a1", **args})
    assert "Credits: 0.42 credits" in text
    assert f"Final reply ({len(SECTION)} characters):\n{SECTION}\nend of reply" in text
    assert text.index("Credits:") < text.index("## What I did vs what the technician did")
    assert "Your own work on this ticket is finished" not in text
    assert len(client.posts) == (1 if "ticket_id" in args else 0)


@pytest.mark.asyncio
async def test_a_long_output_is_masked_and_cut():
    long = "x" * 9000 + " token=sk-live-abcdefghijklmnopqrstuvwxyz0123"
    client = FakeClient(reads=[_state("success", heldWrites=[])], detail={"output": {"messages": [{"type": "ai", "content": long}]}})
    text = await call(client, {"agent_id": "a1", "run_id": "run-1"})
    assert "Final reply (" in text and ", showing 0-8000):" in text
    assert "Call get_run again with reply_offset=8000" in text
    assert "sk-live-abcdefghijklmnopqrstuvwxyz0123" not in text


@pytest.mark.asyncio
@pytest.mark.parametrize("detail", [{}, {"output": {"messages": []}}, {"output": None}], ids=["no detail", "no messages", "no output"])
async def test_no_output_says_none(detail):
    client = FakeClient(reads=[_state("stopped", heldWrites=[])], detail=detail)
    text = await call(client, {"agent_id": "a1", "run_id": "run-1"})
    assert text.rstrip().endswith("Output: none")


@pytest.mark.asyncio
async def test_the_output_is_not_read_when_the_run_detail_fails():
    client = FakeClient(reads=[_state("success", heldWrites=[])], detail={})

    async def failing_get(path, params=None, **kwargs):
        client.gets.append((path, params))
        if "/rehearsals/" not in path:
            raise AgentError(500, "boom")
        return _state("success", heldWrites=[])

    client.get = failing_get
    text = await call(client, {"agent_id": "a1", "run_id": "run-1"})
    assert "Steps: unavailable (boom)" in text
    assert "Output: none" in text
