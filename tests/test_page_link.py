"""Agent and run replies carry the /next/agent page link (PRD-22710). No network."""

import json

import pytest
from _links import PAGE
from mcp.server.fastmcp import FastMCP

from mspbots_agent_mcp.api_client import AgentClient
from mspbots_agent_mcp.page_link import PAGE_LINK_SENTENCE
from mspbots_agent_mcp.server import create_mcp_server
from mspbots_agent_mcp.config import Settings
from mspbots_agent_mcp.tools import agents, runs
from test_runs import FakeClient as RunClient, _detail, _row
from test_update_agent import PREVIEW_ON, FakeClient as UpdateClient


async def _call(module, client, tool, **args):
    mcp = FastMCP("t")
    module.register(mcp, lambda: client)
    _, structured = await mcp.call_tool(tool, args)
    return structured["result"]


# TC-LINK-007 / AC6: the link follows the host of the call, never a fixed one
def test_links_use_the_calls_own_host_and_encode_ids():
    for host in ("https://int.mspbots.ai", "https://other.example.com/"):
        client = AgentClient("tok", host, "t1")
        base = host.rstrip("/") + "/apps/mb-platform-agent/next/agent"
        assert client.agent_url("a1") == f"{base}/a1"
        assert client.run_url("a1", "r 1") == f"{base}/a1?run=r%201"
    assert AgentClient("tok", "https://h", "t").agent_url("a/b") == "https://h/apps/mb-platform-agent/next/agent/a%2Fb"


# TC-LINK-004 / AC4
@pytest.mark.asyncio
async def test_get_run_has_run_page_line_after_header():
    client = RunClient(details={"r1": _detail()})
    out = await _call(runs, client, "mspbotsagent_get_run", agent_id="a1", run_id="r1", thread_id="t1")
    lines = out.splitlines()
    assert lines[0].startswith("Run r1 of agent a1:")
    assert lines[1] == f"Run page: {PAGE}/a1?run=r1"


# TC-LINK-005 / AC5
@pytest.mark.asyncio
async def test_list_runs_lines_end_with_run_link():
    client = RunClient({"list": [_row(1), _row(2)], "total": 2}, {"r1": _detail(), "r2": _detail()})
    out = await _call(runs, client, "mspbotsagent_list_runs")
    rows = out.splitlines()[1:3]
    assert rows[0].endswith(f"link: {PAGE}/a1?run=r1") and rows[1].endswith(f"link: {PAGE}/a1?run=r2")


# TC-LINK-003 / AC3: change list (not applied) ends with the agent page line
@pytest.mark.asyncio
async def test_update_agent_change_list_ends_with_agent_page_line():
    out = await _call(agents, UpdateClient(reply=PREVIEW_ON), "mspbotsagent_update_agent", agent_id="a1", name="N")
    assert out.splitlines()[-1] == f"Agent page: {PAGE}/a1"


@pytest.mark.asyncio
async def test_update_agent_applied_has_url():
    out = json.loads(await _call(agents, UpdateClient(), "mspbotsagent_update_agent", agent_id="a1", name="N"))
    assert out["url"] == f"{PAGE}/a1"


# TC-LINK-008 / AC8: errors carry no link
@pytest.mark.asyncio
async def test_error_reply_has_no_link():
    from mspbots_agent_mcp.api_client import AgentError

    out = await _call(agents, UpdateClient(error=AgentError(404, "not found")), "mspbotsagent_update_agent", agent_id="a1", name="N")
    assert "next/agent" not in out


# AC7: the five tools and list_runs tell the client to give the link; none sends it to /soplibrary/author
@pytest.mark.asyncio
async def test_descriptions_carry_the_link_sentence_and_no_old_hub_link():
    tools = {t.name: t for t in await create_mcp_server(Settings()).list_tools()}
    for name in ("upload_agent", "get_agent", "update_agent", "list_runs", "get_run"):
        assert PAGE_LINK_SENTENCE in tools[f"mspbotsagent_{name}"].description, name
    assert all("/soplibrary/author" not in t.description for t in tools.values())


# PRD-22393 TC-RHA-024: the rehearsal link is the run page, with or without the thread
def test_run_page_url_is_agent_run_thread_key():
    client = AgentClient("tok", "https://h", "t")
    base = "https://h/apps/mb-platform-agent/next/run"
    assert client.run_page_url("a1", "r1", "t1") == f"{base}/a1~r1~t1"
    assert client.run_page_url("a1", "r1") == f"{base}/a1~r1"
