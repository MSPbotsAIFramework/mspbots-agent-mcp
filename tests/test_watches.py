"""PRD-22433 (R-W1): the agent-facing watch tools are thin wrappers over
POST / GET / DELETE /api/watches that pass the body/params straight through and
relay the platform's reply (and its refusal codes) verbatim."""
import json

import pytest
from mcp.server.fastmcp import FastMCP

from mspbots_agent_mcp.tools.watches import register


class FakeClient:
    def __init__(self, reply):
        self.reply = reply
        self.posts = []
        self.gets = []
        self.deletes = []

    async def post(self, path, json_body=None):
        self.posts.append((path, json_body))
        return self.reply

    async def get(self, path, params=None):
        self.gets.append((path, params))
        return self.reply

    async def delete(self, path):
        self.deletes.append(path)
        return self.reply


async def call(client, tool, args):
    mcp = FastMCP("test")
    register(mcp, lambda: client)
    result = await mcp.call_tool(tool, args)
    return json.loads(result[0][0].text)


@pytest.mark.asyncio
async def test_tools_are_registered_with_the_right_hints():
    mcp = FastMCP("test")
    register(mcp, lambda: None)
    tools = {t.name: t for t in await mcp.list_tools()}
    assert set(tools) == {
        "mspbotsagent_push_watch",
        "mspbotsagent_list_watches",
        "mspbotsagent_cancel_watch",
        "mspbotsagent_send_standard_event",
    }
    assert tools["mspbotsagent_list_watches"].annotations.readOnlyHint is True
    assert tools["mspbotsagent_cancel_watch"].annotations.destructiveHint is True


@pytest.mark.asyncio
async def test_push_sends_snake_case_body_and_drops_none():
    client = FakeClient({"success": True, "data": {"id": "wt_1", "status": "pending"}})
    args = {
        "agent_id": "ag_1",
        "key": "client-reply-halo-4711",
        "instructions": {"answered": "continue", "timeout": "remind"},
        "sources": {"events": [{"integration": "halopsa", "event": "ticket.note_added"}], "at": {"after_hours": 24}},
        "subject": {"integration": "halopsa", "id": "4711"},
        "max_length_hours": 48,
    }
    result = await call(client, "mspbotsagent_push_watch", args)
    assert result == {"success": True, "data": {"id": "wt_1", "status": "pending"}}
    assert len(client.posts) == 1
    path, body = client.posts[0]
    assert path == "/api/watches"
    # every set field passed through, nothing renamed; unset optionals dropped
    assert body == args
    assert "no_longer_applies" not in body
    assert "wake_mode" not in body


@pytest.mark.asyncio
async def test_push_relays_refusal_verbatim():
    reply = {"success": False, "error": "A watch must carry instructions", "code": "no_instructions"}
    client = FakeClient(reply)
    args = {"agent_id": "ag_1", "key": "k", "instructions": {}, "sources": {"at": {"after_hours": 1}}}
    assert await call(client, "mspbotsagent_push_watch", args) == reply


@pytest.mark.asyncio
async def test_list_passes_filters_as_params():
    client = FakeClient({"success": True, "data": {"count": 1, "watches": []}})
    await call(
        client,
        "mspbotsagent_list_watches",
        {"agent_id": "ag_1", "subject": "halopsa:4711", "status": "open"},
    )
    assert client.gets == [
        ("/api/watches", {"agent_id": "ag_1", "subject": "halopsa:4711", "status": "open"})
    ]


@pytest.mark.asyncio
async def test_list_omitted_filters_are_none():
    client = FakeClient({"success": True, "data": {"count": 0, "watches": []}})
    await call(client, "mspbotsagent_list_watches", {"agent_id": "ag_1"})
    assert client.gets == [("/api/watches", {"agent_id": "ag_1", "subject": None, "status": None})]


@pytest.mark.asyncio
async def test_cancel_deletes_by_id():
    reply = {"success": True, "data": {"status": "cancelled"}}
    client = FakeClient(reply)
    assert await call(client, "mspbotsagent_cancel_watch", {"watch_id": "wt_1"}) == reply
    assert client.deletes == ["/api/watches/wt_1"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tool,args",
    [
        ("mspbotsagent_push_watch", {"agent_id": "a", "key": "k", "instructions": {"answered": "x"}, "sources": {"at": {"after_hours": 1}}}),
        ("mspbotsagent_list_watches", {"agent_id": "a"}),
        ("mspbotsagent_cancel_watch", {"watch_id": "wt_1"}),
    ],
)
async def test_no_token_envelope_when_unconfigured(tool, args):
    result = await call(None, tool, args)
    assert result["error"]["code"] == "not_configured"


async def call_with_ids(client, tool, args, ids):
    mcp = FastMCP("test")
    register(mcp, lambda: client, lambda: ids)
    result = await mcp.call_tool(tool, args)
    return json.loads(result[0][0].text)


PUSH_ARGS = {"agent_id": "a", "key": "k", "instructions": {"answered": "x"}, "sources": {"at": {"after_hours": 1}}}


@pytest.mark.asyncio
async def test_push_passes_waiting_for():
    client = FakeClient({"success": True})
    await call(client, "mspbotsagent_push_watch", {**PUSH_ARGS, "waiting_for": "the client's reply"})
    assert client.posts[0][1]["waiting_for"] == "the client's reply"
    client2 = FakeClient({"success": True})
    await call(client2, "mspbotsagent_push_watch", PUSH_ARGS)
    assert "waiting_for" not in client2.posts[0][1]


@pytest.mark.asyncio
async def test_run_ids_from_headers_win_over_model_value():
    client = FakeClient({"success": True})
    await call_with_ids(client, "mspbotsagent_push_watch", {**PUSH_ARGS, "thread_id": "other"}, ("th_run", "run_1"))
    body = client.posts[0][1]
    assert body["thread_id"] == "th_run"
    assert body["run_id"] == "run_1"


@pytest.mark.asyncio
async def test_no_run_headers_adds_nothing_and_keeps_model_thread():
    client = FakeClient({"success": True})
    await call_with_ids(client, "mspbotsagent_push_watch", {**PUSH_ARGS, "thread_id": "mine"}, None)
    body = client.posts[0][1]
    assert body["thread_id"] == "mine"
    assert "run_id" not in body
    client2 = FakeClient({"success": True})
    await call_with_ids(client2, "mspbotsagent_push_watch", PUSH_ARGS, (None, "run_2"))
    assert client2.posts[0][1]["run_id"] == "run_2"
    assert "thread_id" not in client2.posts[0][1]


@pytest.mark.asyncio
async def test_send_standard_event_posts_body_and_relays_reply():
    reply = {"success": True, "data": {"event_id": "e1"}}
    client = FakeClient(reply)
    args = {"integration": "rewst", "event": "order.fulfilled", "data": {"a": 1}, "id": "e1", "external_id": "x", "occurred_at": "2026-12-10T00:00:00Z"}
    assert await call(client, "mspbotsagent_send_standard_event", args) == reply
    assert client.posts == [("/api/events/standard", args)]
    client2 = FakeClient({"success": False, "error": "not approved"})
    await call(client2, "mspbotsagent_send_standard_event", {"integration": "rewst", "event": "e"})
    assert client2.posts == [("/api/events/standard", {"integration": "rewst", "event": "e"})]


def test_run_id_header_reaches_context_and_absence_is_not_401():
    import asyncio

    from mspbots_agent_mcp.config import Settings
    from mspbots_agent_mcp.server import GatewayTokenMiddleware, get_run_ids_from_context

    def run(extra):
        seen, sent = {}, []

        async def app(scope, receive, send):
            seen["ids"] = get_run_ids_from_context()
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        async def go():
            scope = {"type": "http", "path": "/mcp", "headers": [
                (b"x-api-key", b"tok"), (b"x-msp-tenant-id", b"ten"),
                (b"x-msp-host", b"https://agent.mspbots.ai"), *extra]}

            async def receive():
                return {"type": "http.request", "body": b"", "more_body": False}

            async def send(m):
                sent.append(m)

            await GatewayTokenMiddleware(app, Settings())(scope, receive, send)

        asyncio.run(go())
        return seen["ids"], sent[0]["status"]

    assert run([(b"x-channel-thread-id", b"t1"), (b"x-channel-run-id", b"r1")]) == (("t1", "r1"), 200)
    assert run([]) == (None, 200)
    assert get_run_ids_from_context() is None
