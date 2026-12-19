"""PRD-22773: get_run trace (model calls, tool calls, totals, paging, masking); list_runs tokens."""
import pytest
from mcp.server.fastmcp import FastMCP

from mspbots_agent_mcp.api_client import AgentError
from mspbots_agent_mcp.tools import runs
from test_runs import FakeClient, _detail, _row  # noqa: F401


def _model(seq, i=100, o=10, t=110, ms=2300, **extra):
    return {"seq": seq, "kind": "model_call", "durationMs": ms, "usage": {"input_tokens": i, "output_tokens": o, "total_tokens": t, **extra}}


def _tool(seq, args=None, result="ok", **extra):
    return {"seq": seq, "kind": "tool_call", "toolName": "halopsa_get_ticket", "callKind": "read",
            "arguments": args if args is not None else {"id": 1}, "result": result, "error": None, "durationMs": 800, **extra}


def _detail_with_models(*names):
    d = _detail()
    d["output"] = {"messages": [{"type": "ai", "content": "x", "response_metadata": {"model_name": n}} for n in names]}
    return d


async def call(client, **args):
    mcp = FastMCP("t")
    runs.register(mcp, lambda: client)
    _, structured = await mcp.call_tool("mspbotsagent_get_run", {"agent_id": "a1", "run_id": "r1", "thread_id": "t1", **args})
    return structured["result"]


@pytest.mark.asyncio
async def test_model_and_tool_lines_totals_and_order():
    trace = {"available": True, "steps": [_model(0, 100, 10, 110, input_token_details={"cache_read": 40}), _tool(1), _model(2, 200, 20, 220)]}
    out = await call(FakeClient(details={"r1": _detail_with_models("gpt-x", "gpt-y")}, trace=trace))
    assert "1. model call  gpt-x  in 100 / cache_read 40 / out 10 / total 110  duration 2.3s" in out
    assert "2. tool call  halopsa_get_ticket  read  args {\"id\":1}  result ok  duration 800ms" in out
    assert "3. model call  gpt-y  in 200 / out 20 / total 220" in out
    assert "Totals: 2 model calls, 1 tool calls, tokens in 300 / out 30 / total 330, 0.42 credits" in out
    assert out.index("Steps:") < out.index("Trace (steps 1-3 of 3):")


@pytest.mark.asyncio
async def test_unknown_is_never_zero_and_model_pairing_needs_equal_counts():
    trace = {"available": True, "steps": [{"seq": 0, "kind": "model_call", "usage": None, "durationMs": None}, _model(1)]}
    out = await call(FakeClient(details={"r1": _detail_with_models("only-one")}, trace=trace))
    assert "1. model call  unknown  in unknown / out unknown / total unknown  duration unknown" in out
    assert "2. model call  unknown  in 100" in out
    assert "tokens total 110 (1 of 2 model calls have no usage recorded)" in out


@pytest.mark.asyncio
async def test_secret_masked_and_long_value_cut_with_step_no_paging():
    long = "A" * 700
    secret = {"api_key": "AKIA-FAKE-999", "note": "Bearer abcdefghijkl"}
    trace = {"available": True, "steps": [_tool(0, args=secret, result=long)]}
    client = FakeClient(details={"r1": _detail()}, trace=trace)
    out = await call(client)
    assert "AKIA-FAKE-999" not in out and "abcdefghijkl" not in out and "***" in out
    assert "truncated, 100 more characters" in out and "step_no=1" in out
    one = await call(client, step_no=1)
    assert long in one and "AKIA-FAKE-999" not in one
    big = FakeClient(details={"r1": _detail()}, trace={"available": True, "steps": [_tool(0, result="B" * 9000)]})
    part = await call(big, step_no=1)
    assert "truncated at 8000 characters of" in part and "value_offset=8000" in part
    rest = await call(big, step_no=1, value_offset=8000)
    assert "truncated at" not in rest


@pytest.mark.asyncio
async def test_paging_by_step_offset_and_bad_step_no():
    trace = {"available": True, "steps": [_tool(i) for i in range(30)]}
    client = FakeClient(details={"r1": _detail()}, trace=trace)
    first = await call(client)
    assert "Trace (steps 1-25 of 30):" in first and "step_offset=25" in first
    second = await call(client, step_offset=25)
    assert "Trace (steps 26-30 of 30):" in second and "step_offset" not in second
    assert "step_no must be from 1 to 30" in await call(client, step_no=31)


@pytest.mark.asyncio
async def test_no_trace_never_breaks_get_run():
    for client, text in (
        (FakeClient(details={"r1": _detail()}), "no calls are recorded"),
        (FakeClient(details={"r1": _detail()}, trace_error=AgentError(403, "API_KEY_REFUSED")), "trace read not available on this platform build"),
    ):
        out = await call(client)
        assert "Trace: not available" in out and text in out and "Final reply" in out


@pytest.mark.asyncio
async def test_list_runs_line_shows_tokens_or_unknown():
    rows = [_row(1), _row(2)]
    details = {"r1": {**_detail(), "tokens": 1234}, "r2": _detail()}
    client = FakeClient({"list": rows, "total": 2, "page": 1}, details)
    mcp = FastMCP("t")
    runs.register(mcp, lambda: client)
    _, structured = await mcp.call_tool("mspbotsagent_list_runs", {})
    out = structured["result"]
    assert "1234 tokens" in out and "tokens unknown" in out


@pytest.mark.asyncio
@pytest.mark.parametrize("message", ["You don't have permission to view this agent", "Agent not found"])
async def test_trace_refusal_prints_only_not_found(message):
    """PRD-22773 r2 (TC-RUN-013): a caller without access gets the plain not-found, no summary, no reply, no Trace line."""
    out = await call(FakeClient(details={"r1": _detail()}, trace_error=AgentError(403, message)))
    assert "Agent not found" in out
    assert "permission" not in out and "Final reply" not in out and "Trace:" not in out and "Steps:" not in out


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [403, 404, 405])
async def test_unknown_route_text_stays_not_deployed(status):
    """PRD-22773 review r1: a build without the trace route answers "404 Not Found"; get_run must still read."""
    out = await call(FakeClient(details={"r1": _detail()}, trace_error=AgentError(status, "404 Not Found")))
    assert "Trace: not available" in out and "Final reply" in out
    assert not out.startswith("{")


@pytest.mark.asyncio
async def test_run_not_found_refusal_is_plain():
    out = await call(FakeClient(details={"r1": _detail()}, trace_error=AgentError(404, "Run not found")))
    assert "Run not found" in out and "Trace:" not in out and "Final reply" not in out
