"""Gateway credential middleware tests: missing-header 401, and header
values correctly reaching the per-request contextvar (no global-state
leakage across requests).
"""

from starlette.testclient import TestClient

from mspbots_agent_mcp.__main__ import _build_http_app
from mspbots_agent_mcp.api_client import AgentClient
from mspbots_agent_mcp.config import Settings
from mspbots_agent_mcp.server import create_mcp_server, get_client_from_context


def _make_app():
    settings = Settings()
    mcp = create_mcp_server(settings)
    return _build_http_app(mcp, settings), settings


def test_health_is_local_and_does_not_require_credentials():
    app, _ = _make_app()
    with TestClient(app) as client:
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok"}


def test_missing_header_returns_401_with_required_headers_listed():
    app, _ = _make_app()
    with TestClient(app) as client:
        resp = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            headers={"Accept": "application/json, text/event-stream"},
        )
        assert resp.status_code == 401
        body = resp.json()
        assert body["required_headers"] == ["X-API-Key", "X-MSP-Tenant-Id", "X-MSP-Host"]


def test_missing_single_header_still_returns_401():
    app, _ = _make_app()
    with TestClient(app) as client:
        resp = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            headers={
                "Accept": "application/json, text/event-stream",
                "X-API-Key": "dummy-token",
                "X-MSP-Tenant-Id": "dummy-tenant",
                # X-MSP-Host intentionally omitted
            },
        )
        assert resp.status_code == 401


def test_header_present_reaches_request_context(monkeypatch):
    # Directly exercises the middleware's contextvar plumbing without a full
    # MCP protocol round-trip: confirms the header values that arrive on the
    # request are exactly what get_client_from_context sees, and that they
    # are reset afterward (no leakage to the next request).
    import asyncio

    from mspbots_agent_mcp.server import GatewayTokenMiddleware, _gateway_creds_var

    settings = Settings()
    seen = {}

    async def fake_app(scope, receive, send):
        seen["creds"] = _gateway_creds_var.get()
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    middleware = GatewayTokenMiddleware(fake_app, settings)

    async def run():
        scope = {
            "type": "http",
            "path": "/mcp",
            "headers": [
                (b"x-api-key", b"test-token-123"),
                (b"x-msp-tenant-id", b"tenant-abc"),
                (b"x-msp-host", b"https://agent.mspbots.ai"),
            ],
        }

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        sent = []

        async def send(message):
            sent.append(message)

        await middleware(scope, receive, send)

    asyncio.run(run())
    # PRD-21389: the 4th element is run_origin, forwarded from X-Channel-Run-Origin -- "" here
    # since this request didn't send one (see test_run_origin_header_reaches_request_context
    # below for the header actually arriving).
    assert seen["creds"] == ("test-token-123", "https://agent.mspbots.ai", "tenant-abc", "")
    # After the request completes, the contextvar must be reset — a fresh
    # get() outside any request context sees no leftover credential.
    assert _gateway_creds_var.get() is None


def test_client_factory_returns_none_without_context():
    settings = Settings()
    assert get_client_from_context(settings) is None


def test_legacy_token_header_is_still_accepted():
    # NOTE(transition, 2026-09-23): credential rows written before the
    # X-MSP-Token -> X-API-Key rename still inject the old name. Delete this
    # test together with the fallback in GatewayTokenMiddleware once every
    # tenant credential has been re-saved.
    app, _ = _make_app()
    with TestClient(app) as client:
        resp = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            headers={
                "Accept": "application/json, text/event-stream",
                "X-MSP-Token": "legacy-token",
                "X-MSP-Tenant-Id": "tenant-abc",
                "X-MSP-Host": "https://agent.mspbots.ai",
            },
        )
        assert resp.status_code == 200


def _run_middleware_with(headers):
    """Drive GatewayTokenMiddleware once and return what reached the contextvar."""
    import asyncio

    from mspbots_agent_mcp.server import GatewayTokenMiddleware, _gateway_creds_var

    seen = {}

    async def fake_app(scope, receive, send):
        seen["creds"] = _gateway_creds_var.get()
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    middleware = GatewayTokenMiddleware(fake_app, Settings())

    async def run():
        scope = {"type": "http", "path": "/mcp", "headers": headers}

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            pass

        await middleware(scope, receive, send)

    asyncio.run(run())
    return seen["creds"]


def test_x_api_key_wins_when_both_names_are_present():
    # A tenant mid-migration can briefly have both stored; the new name is
    # the one that counts, so re-saving a credential takes effect immediately.
    creds = _run_middleware_with(
        [
            (b"x-api-key", b"new-key"),
            (b"x-msp-token", b"legacy-key"),
            (b"x-msp-tenant-id", b"tenant-abc"),
            (b"x-msp-host", b"https://agent.mspbots.ai"),
        ]
    )
    assert creds == ("new-key", "https://agent.mspbots.ai", "tenant-abc", "")


def test_garbage_x_api_key_does_not_fall_back_to_legacy_token():
    # The fallback condition is "primary absent", not "primary invalid". A
    # present-but-wrong X-API-Key must be the one that reaches the downstream,
    # otherwise a tenant who re-saved a bad credential would silently keep
    # working on the old one and never find out it was broken.
    creds = _run_middleware_with(
        [
            (b"x-api-key", b"garbage"),
            (b"x-msp-token", b"good-legacy-token"),
            (b"x-msp-tenant-id", b"tenant-abc"),
            (b"x-msp-host", b"https://agent.mspbots.ai"),
        ]
    )
    assert creds[0] == "garbage"


def test_run_origin_header_reaches_request_context_and_forwards_as_x_run_origin(monkeypatch):
    # PRD-21389: X-Channel-Run-Origin (set by mb-platform-agentos) is optional -- its absence must
    # not 401 the request (unlike the three gateway credential headers) -- and when present it
    # reaches get_client_from_context()'s AgentClient, which forwards it as X-Run-Origin.
    import asyncio

    from mspbots_agent_mcp.server import GatewayTokenMiddleware, _gateway_creds_var

    settings = Settings()
    seen = {}

    async def fake_app(scope, receive, send):
        seen["creds"] = _gateway_creds_var.get()
        seen["client_headers"] = get_client_from_context(settings)._headers()
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    middleware = GatewayTokenMiddleware(fake_app, settings)

    async def run():
        scope = {
            "type": "http",
            "path": "/mcp",
            "headers": [
                (b"x-api-key", b"test-token-123"),
                (b"x-msp-tenant-id", b"tenant-abc"),
                (b"x-msp-host", b"https://agent.mspbots.ai"),
                (b"x-channel-run-origin", b"cron"),
            ],
        }

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        sent = []

        async def send(message):
            sent.append(message)

        await middleware(scope, receive, send)

    asyncio.run(run())
    assert seen["creds"] == ("test-token-123", "https://agent.mspbots.ai", "tenant-abc", "cron")
    assert seen["client_headers"]["X-Run-Origin"] == "cron"


def test_absent_run_origin_header_does_not_401_and_omits_x_run_origin(monkeypatch):
    # No X-Channel-Run-Origin at all is a normal, allowed request (e.g. a caller that predates
    # this change) -- it must still succeed, and the outgoing client must not send a bare/empty
    # X-Run-Origin header (mb-platform-agent's guard treats "missing" and "empty" identically,
    # but sending nothing is the honest signal here).
    app, _ = _make_app()
    with TestClient(app) as client:
        resp = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            headers={
                "Accept": "application/json, text/event-stream",
                "X-API-Key": "dummy-token",
                "X-MSP-Tenant-Id": "dummy-tenant",
                "X-MSP-Host": "https://agent.mspbots.ai",
            },
        )
        assert resp.status_code != 401

    client_obj = AgentClient("dummy-token", "https://agent.mspbots.ai", "dummy-tenant", "")
    assert "X-Run-Origin" not in client_obj._headers()


def _run_through_middleware(extra_headers):
    # Drives GatewayTokenMiddleware once and returns the headers the outgoing AgentClient would send.
    import asyncio

    from mspbots_agent_mcp.server import GatewayTokenMiddleware

    settings = Settings()
    seen = {}

    async def fake_app(scope, receive, send):
        seen["headers"] = get_client_from_context(settings)._headers()
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    middleware = GatewayTokenMiddleware(fake_app, settings)

    async def run():
        scope = {
            "type": "http",
            "path": "/mcp",
            "headers": [
                (b"x-api-key", b"test-token-123"),
                (b"x-msp-tenant-id", b"tenant-abc"),
                (b"x-msp-host", b"https://agent.mspbots.ai"),
                *extra_headers,
            ],
        }

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            pass

        await middleware(scope, receive, send)

    asyncio.run(run())
    return seen["headers"]


def test_user_id_header_is_forwarded_as_x_acting_user_id():
    # PRD-22560: the Connector's signed-in person (x-user-id from the hub) reaches the Agent API.
    headers = _run_through_middleware([(b"x-user-id", b" user-lan ")])
    assert headers["X-Acting-User-Id"] == "user-lan"
    assert headers["X-API-Key"] == "test-token-123"


def test_absent_user_id_header_is_not_a_401_and_sends_no_acting_user():
    # A caller with no person (scripts, CLI, tenant key alone) behaves exactly as before.
    headers = _run_through_middleware([])
    assert "X-Acting-User-Id" not in headers


def test_acting_user_does_not_leak_into_the_next_request():
    _run_through_middleware([(b"x-user-id", b"user-lan")])
    assert "X-Acting-User-Id" not in _run_through_middleware([])
