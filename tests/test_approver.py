"""PRD-22474: the builder names the approver; upsert sets it, get_agent reads it back."""

import json

import pytest
from _links import LinkMixin
from mcp.server.fastmcp import FastMCP

from mspbots_agent_mcp.api_client import AgentError
from mspbots_agent_mcp.approver_guidance import (
    APPROVER_DESCRIPTION_SENTENCE,
    APPROVER_PARAGRAPH,
)
from mspbots_agent_mcp.config import Settings
from mspbots_agent_mcp.final_reply_rule import BUILDER_PARAGRAPH
from mspbots_agent_mcp.server import create_mcp_server
from mspbots_agent_mcp.tools import agents

UPSERT = "mspbotsagent_upsert_agent_permissions"
AGENT = {
    "data": {
        "id": "a1",
        "permission": {"write_file": "ask", "edit_file": "allow"},
        "interruptOn": {"execute": True},
        "owners": [{"userId": "u_own", "name": "Olive Owner", "email": "Olive@x.com"}],
    }
}
DIRECTORY = {
    "success": True,
    "data": [
        {"userId": "u_own", "name": "Olive Owner", "email": "olive@x.com"},
        {"userId": "u_shel", "name": "Shelley Zhang", "email": "Shelley.Zhang@x.com"},
    ],
}
ACK = {"success": True, "id": "a1", "updatedAt": "T"}


class _Stub(LinkMixin):
    def __init__(self, approvers=None, approver_exc=None, put_exc=None, directory_exc=None):
        self.puts, self.approvers, self.gets = [], approvers or [], []
        self.approver_exc, self.put_exc, self.directory_exc = approver_exc, put_exc, directory_exc

    async def get(self, path, params=None):
        self.gets.append(path)
        if path == "/api/agents/directory":
            if self.directory_exc:
                raise self.directory_exc
            return DIRECTORY
        if path.endswith("/tool-approvers"):
            if self.approver_exc:
                raise self.approver_exc
            return {"success": True, "data": {"approvers": self.approvers}}  # INT shape
        if path.endswith("/config"):
            return {"data": {"tools": {"connectors": []}, "triggers": []}}
        return AGENT

    async def put(self, path, json_body):
        if self.put_exc and "tool-approvers" in path:
            raise self.put_exc
        self.puts.append((path, json_body))
        return {"success": True, "data": {"id": "a1", "updatedAt": "T"}}


async def _call(name, args, stub):
    mcp = FastMCP(name="test")
    agents.register(mcp, lambda: stub)
    return (await mcp.call_tool(name, args))[0][0].text


# TC1
@pytest.mark.asyncio
async def test_instructions_carry_paragraph_before_output_rule():
    text = create_mcp_server(Settings()).instructions
    assert APPROVER_PARAGRAPH in text
    assert text.endswith(BUILDER_PARAGRAPH)
    assert text.index(APPROVER_PARAGRAPH) < text.index(BUILDER_PARAGRAPH)
    for name in (
        '"Set by the agent at run time"',
        '"A specific user"',
        '"Owner"',
        '"Approver"',
        "pass the person's email as approver",
        "owner, then creator, then tenant admins",
        "approver field is ignored",
    ):
        assert name in APPROVER_PARAGRAPH, name


# TC2
@pytest.mark.asyncio
async def test_description_sentence_is_short_and_last():
    assert len(APPROVER_DESCRIPTION_SENTENCE) <= 200
    tools = {t.name: t for t in await create_mcp_server(Settings()).list_tools()}
    assert tools[UPSERT].description.endswith(APPROVER_DESCRIPTION_SENTENCE)
    assert "approver" in tools[UPSERT].inputSchema["properties"]
    others = [
        t for n, t in tools.items() if APPROVER_DESCRIPTION_SENTENCE in (t.description or "")
    ]
    assert [t.name for t in others] == [UPSERT]


# TC3
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "choice,body",
    [
        ({"mode": "owner"}, {"mode": "owner"}),
        ({"mode": "user", "user": "u_9"}, {"mode": "user", "userId": "u_9"}),
        ({"mode": "agent"}, {"mode": "agent"}),
        ({"mode": "user", "user": "olive@X.com"}, {"mode": "user", "userId": "u_own"}),
    ],
)
async def test_three_modes_put_the_platform_route(choice, body):
    stub = _Stub()
    text = await _call(UPSERT, {"agent_id": "a1", "approver": {"write_file": choice}}, stub)
    assert stub.puts == [("/api/agents/a1/tool-approvers/write_file", body)]
    assert json.loads(text)["success"] is True


@pytest.mark.asyncio
async def test_approver_with_permission_writes_record_first():
    stub = _Stub()
    args = {
        "agent_id": "a1",
        "permission": {"edit_file": "ask"},
        "approver": {"edit_file": {"mode": "agent"}},
    }
    assert json.loads(await _call(UPSERT, args, stub)) == ACK
    assert [p for p, _ in stub.puts] == ["/api/agents/a1", "/api/agents/a1/tool-approvers/edit_file"]


@pytest.mark.asyncio
async def test_interrupt_on_counts_as_asking():
    stub = _Stub()
    await _call(UPSERT, {"agent_id": "a1", "approver": {"execute": {"mode": "agent"}}}, stub)
    assert len(stub.puts) == 1


# TC4
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "extra",
    [{}, {"permission": {"edit_file": "allow"}}, {"owners": []}],
)
async def test_tool_that_does_not_ask_is_refused_and_nothing_written(extra):
    stub = _Stub()
    args = {"agent_id": "a1", "approver": {"edit_file": {"mode": "agent"}}, **extra}
    text = await _call(UPSERT, args, stub)
    assert text.startswith("Error:") and "Nothing was changed" in text
    assert stub.puts == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "approver",
    [
        {"write_file": {"mode": "user"}},
        {"write_file": {"mode": "user", "user": "nobody@x.com"}},
        {"write_file": {"mode": "boss"}},
        {"send_email": {"mode": "agent"}},
        {"qbo.createInvoice": {"mode": "agent"}},
    ],
)
async def test_bad_choices_refused_before_writing(approver):
    stub = _Stub()
    text = await _call(UPSERT, {"agent_id": "a1", "approver": approver}, stub)
    assert text.startswith("Error:")
    assert stub.puts == []


@pytest.mark.asyncio
async def test_partial_failure_and_missing_route_text():
    stub = _Stub(put_exc=AgentError(404, "Not found"))
    text = await _call(UPSERT, {"agent_id": "a1", "approver": {"write_file": {"mode": "agent"}}}, stub)
    assert "not available on this platform" in text
    stub = _Stub(put_exc=AgentError(500, "boom"))
    args = {"agent_id": "a1", "permission": {"write_file": "ask"}, "approver": {"write_file": {"mode": "agent"}}}
    text = await _call(UPSERT, args, stub)
    assert "agent record was saved" in text and "not saved: write_file" in text


@pytest.mark.asyncio
async def test_old_calls_unchanged():
    stub = _Stub()
    await _call(UPSERT, {"agent_id": "a1", "permission": {"execute": "ask"}}, stub)
    assert stub.puts == [("/api/agents/a1", {"permission": {"execute": "ask"}})]
    text = await _call(UPSERT, {"agent_id": "a1"}, _Stub())
    assert "'approver'" in text


# TC5
@pytest.mark.asyncio
async def test_get_agent_returns_approver_map():
    rows = [{"tool": "write_file", "mode": "user", "userId": "u_9", "name": "Tom"}]
    detail = json.loads(await _call("mspbotsagent_get_agent", {"agent_id": "a1"}, _Stub(rows)))
    assert detail["approver"] == {
        "execute": {"mode": "owner"},
        "write_file": {"mode": "user", "userId": "u_9", "name": "Tom"},
    }
    assert "approver_unavailable" not in detail


@pytest.mark.asyncio
async def test_get_agent_degrades_to_null():
    stub = _Stub(approver_exc=AgentError(404, "Not found"))
    detail = json.loads(await _call("mspbotsagent_get_agent", {"agent_id": "a1"}, stub))
    assert detail["approver"] is None and detail["approver_unavailable"] is True
    assert detail["id"] == "a1"


# TC6
@pytest.mark.asyncio
async def test_upload_stores_prompt_exactly_as_sent():
    class Post(_Stub):
        posts = []

        async def post(self, path, json_body=None, **kw):
            self.posts.append(json_body)
            return {"success": True, "data": {"id": "n1"}}

    stub = Post()
    await _call(
        "mspbotsagent_upload_agent", {"name": "n", "model": "m", "prompt": "Only this."}, stub
    )
    assert stub.posts and stub.posts[0]["prompt"] == "Only this."
    assert "approver" not in json.dumps(stub.posts[0])


# TC14
@pytest.mark.asyncio
async def test_email_of_non_owner_resolves_through_directory():
    stub = _Stub()
    choice = {"mode": "user", "user": "shelley.zhang@X.com"}
    await _call(UPSERT, {"agent_id": "a1", "approver": {"write_file": choice}}, stub)
    assert stub.puts == [
        ("/api/agents/a1/tool-approvers/write_file", {"mode": "user", "userId": "u_shel"})
    ]


@pytest.mark.asyncio
async def test_directory_read_only_when_an_email_is_sent():
    stub = _Stub()
    await _call(UPSERT, {"agent_id": "a1", "approver": {"write_file": {"mode": "user", "user": "u_9"}}}, stub)
    assert "/api/agents/directory" not in stub.gets


# TC15
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "stub,email,expect",
    [
        (_Stub(), "nobody@x.com", "is not a user of this tenant"),
        (_Stub(directory_exc=AgentError(500, "boom")), "olive@x.com", "could not load the tenant's users"),
    ],
)
async def test_unknown_email_or_unreadable_directory_is_refused(stub, email, expect):
    args = {"agent_id": "a1", "approver": {"write_file": {"mode": "user", "user": email}}}
    text = await _call(UPSERT, args, stub)
    assert text.startswith("Error:") and expect in text and "Nothing was changed" in text
    assert stub.puts == []
