import contextvars
import inspect
from collections.abc import Callable
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from .api_client import AgentClient
from .config import Settings
from .approver_guidance import APPROVER_PARAGRAPH
from .final_reply_rule import BUILDER_PARAGRAPH

# Per-request credential isolation via contextvars.
# GatewayTokenMiddleware sets this before the MCP handler runs.
# Python asyncio copies context per task, so concurrent SSE connections are isolated.
# Value is (access_token, host, tenant_id, run_origin). tenant_id is forwarded to the
# downstream Agent API as an X_Tenant_ID header. run_origin (PRD-21389) is forwarded as
# X-Run-Origin -- empty string when the caller sent no X-Channel-Run-Origin header, which
# mb-platform-agent's self-configuration gate treats as non-exempt (fail-closed), not as
# "no opinion".
_gateway_creds_var: contextvars.ContextVar[tuple[str, str, str, str] | None] = contextvars.ContextVar(
    "mspbots_agent_gateway_creds", default=None
)

# PRD-22270: (thread_id, agent_id) of the calling run, from X-Channel-Thread-Id /
# X-Channel-Agent-Id (set by mb-platform-agentos on every MCP tool call). Both optional;
# None when the caller sent neither. Only run-scoped tools (schedule_resume) need them.
_caller_var: contextvars.ContextVar[tuple[str, str] | None] = contextvars.ContextVar(
    "mspbots_agent_caller", default=None
)


# PRD-22433: (thread_id, run_id) of the calling run, from X-Channel-Thread-Id / X-Channel-Run-Id
# (set by mb-platform-agentos). Either may be None; a caller with neither is never refused. Only
# mspbotsagent_push_watch reads it, to link a watch to the run that pushed it from a trusted source.
_run_ids_var: contextvars.ContextVar[tuple[str | None, str | None] | None] = contextvars.ContextVar(
    "mspbots_agent_run_ids", default=None
)


# PRD-22560: the person the Connector signed in, from the hub's x-user-id header. Optional --
# absent means "no person" (the tenant key acts as before), never a 401. Forwarded to the Agent
# API as X-Acting-User-Id, which honours it only on the tenant key and runs the call as that person.
_acting_user_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "mspbots_agent_acting_user", default=None
)


def get_caller_from_context() -> tuple[str, str] | None:
    """(thread_id, agent_id) of the calling run, or None when either header is missing."""
    return _caller_var.get()


def get_run_ids_from_context() -> tuple[str | None, str | None] | None:
    """(thread_id, run_id) of the calling run (either may be None), or None when neither header came."""
    return _run_ids_var.get()


def get_client_from_context(settings: Settings) -> AgentClient | None:
    """Resolve the active AgentClient for the current request context."""
    creds = _gateway_creds_var.get()
    if not creds:
        return None
    token, host, tenant_id, run_origin = creds
    return AgentClient(token, host, tenant_id, run_origin, _acting_user_var.get() or "")


class GatewayTokenMiddleware:
    """ASGI middleware.

    Reads X-API-Key, X-MSP-Tenant-Id, and X-MSP-Host (all required) from
    request headers and stores them in the contextvar. Returns 401 if any is
    missing on /mcp requests.
    """

    def __init__(self, app: ASGIApp, settings: Settings):
        self.app = app
        self.settings = settings

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        if not path.startswith("/mcp"):
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        token = request.headers.get("x-api-key")
        if not token:
            # NOTE(transition, 2026-09-23): X-API-Key replaced X-MSP-Token as the
            # credential header name. Credential rows written before the rename
            # still hold the old key and the gateway injects whatever is stored,
            # so keep honouring it until every tenant's credential has been
            # re-saved under X-API-Key. Remove this fallback — and
            # test_legacy_token_header_is_still_accepted — once that is done.
            token = request.headers.get("x-msp-token")
        tenant_id = request.headers.get("x-msp-tenant-id")
        host = request.headers.get("x-msp-host")
        # PRD-21389: optional -- absent simply forwards as "", which the receiving gate in
        # mb-platform-agent treats as non-exempt. Unlike the three headers above, a caller that
        # predates this change (or an MCP client that is not mspbots-agentos) must not be 401'd.
        run_origin = request.headers.get("x-channel-run-origin") or ""
        # PRD-22270: optional too -- a caller without them is never 401'd.
        thread_id = request.headers.get("x-channel-thread-id")
        agent_id = request.headers.get("x-channel-agent-id")
        run_id = request.headers.get("x-channel-run-id")
        acting_user_id = (request.headers.get("x-user-id") or "").strip()
        if not token or not tenant_id or not host:
            response = JSONResponse(
                {
                    "error": "Missing credentials",
                    "message": (
                        "This server requires the X-API-Key header (Agent Platform "
                        "bearer access credential), the X-MSP-Tenant-Id header, and "
                        "the X-MSP-Host header (Agent API host)"
                    ),
                    "required_headers": ["X-API-Key", "X-MSP-Tenant-Id", "X-MSP-Host"],
                    "optional_headers": [],
                },
                status_code=401,
            )
            await response(scope, receive, send)
            return

        ctx_token = _gateway_creds_var.set((token, host, tenant_id, run_origin))
        caller_token = _caller_var.set((thread_id, agent_id) if thread_id and agent_id else None)
        run_ids_token = _run_ids_var.set((thread_id, run_id) if thread_id or run_id else None)
        acting_token = _acting_user_var.set(acting_user_id or None)
        try:
            await self.app(scope, receive, send)
        finally:
            _run_ids_var.reset(run_ids_token)
            _acting_user_var.reset(acting_token)
            _caller_var.reset(caller_token)
            _gateway_creds_var.reset(ctx_token)


class _DedentedDocs:
    """Thin registration proxy that dedents a tool's docstring.

    FastMCP ships ``fn.__doc__`` to clients verbatim (``func_doc = description
    or fn.__doc__`` in mcp/server/fastmcp/tools/base.py), so every line of an
    indented docstring carries its eight leading spaces into ``tools/list``.
    That is roughly a tenth of this server's description bytes, paid by every
    client on every handshake, and it also made the vendor-MCP SOP's 500-char
    description budget impossible to hold: the budget is about the text an
    author writes, not about where Python happens to put it in the file.

    Dedenting once, here, means the client and tests/test_tools.py both see
    the description as written. Only ``mcp.tool`` is intercepted; every other
    attribute is the real server's.
    """

    def __init__(self, mcp: FastMCP) -> None:
        self._mcp = mcp

    def __getattr__(self, name: str) -> Any:
        return getattr(self._mcp, name)

    def tool(self, *args: Any, **kwargs: Any) -> Any:
        register_tool = self._mcp.tool(*args, **kwargs)

        def decorator(fn: Any) -> Any:
            if fn.__doc__:
                fn.__doc__ = inspect.cleandoc(fn.__doc__)
            return register_tool(fn)

        return decorator


def create_mcp_server(settings: Settings) -> FastMCP:
    """Build the FastMCP server instance and register all Agent tools."""
    # DNS-rebinding protection is a browser-oriented safeguard that rejects
    # non-localhost Host headers with 421. Disable it so the server works
    # correctly behind a reverse proxy or docker network.
    mcp = FastMCP(
        name="mspbots-agent-mcp",
        instructions=(
            "MSPbots Agent Platform lets tenants build and operate AI agents — this server "
            "exposes that platform's own config API (internal, not a third-party integration). "
            "Concepts: an agent is an LLM worker with tool permissions and an optional SOP; "
            "connectors are integrations (e.g. ConnectWise) an agent can call; triggers fire an "
            "agent automatically, on a schedule or an event. Tool groups: mspbotsagent_get_connectors "
            "lists the tenant-wide connector inventory, mspbotsagent_get_sop_data_sources the "
            "connectors one agent uses, and mspbotsagent_list/set_connector_tools read/flip a "
            "connector's per-tool on/off switches for one agent; mspbotsagent_*_trigger* manage "
            "scheduled/event triggers; "
            "mspbotsagent_*_agent_permissions/evaluation/approval manage an agent's runtime "
            "policy (allowed tools, self-review, approval gates); mspbotsagent_*_sop_* manage an "
            "agent's SOP draft (name/source/purpose/data sources/visibility); "
            "mspbotsagent_clear_sop_section destructively deletes a module's data; "
            "mspbotsagent_list_sops browses the tenant's SOP library; "
            "mspbotsagent_list_agents/get_agent/upload_agent list/read/upload agents — upload "
            "creates an off draft only; "
            # PRD-22577 (AC7): the confirmation step of update_agent, said where every client reads it.
            "mspbotsagent_update_agent never changes a switched-on agent on the first call: it "
            "returns the change list and a confirmation value; show the list to the person, ask "
            "them, and call again with the value only after they confirm; "
            # PRD-22712 (AC6): rollback_agent follows the same confirm-first rule.
            "mspbotsagent_rollback_agent likewise never rolls back a switched-on agent on the "
            "first call: it returns the change list and a confirmation value; the agent is "
            "rolled back only after the person has seen the list and confirmed; "
            "mspbotsagent_list_connections/list_skills show what the tenant has connected and "
            "which skills exist, and mspbotsagent_validate_agent checks a package before upload "
            "without creating anything; "
            "mspbotsagent_*_agent_twilio_tenant_config manage the tenant-editable slice of an "
            "agent's Twilio phone channel, not system settings. Typical flow: check connectors, then policy or SOP, "
            "then triggers. schedule_resume pauses the current run until a time. "
            "Credentials come only from request headers, never tool arguments.\n\n"
            + APPROVER_PARAGRAPH
            + "\n\n"
            + BUILDER_PARAGRAPH
            # NOTE: the agent-skill tool group (mspbotsagent_*_agent_skill) is temporarily
            # disabled — see the commented-out skills.register() call below. Restore the
            # sentence "mspbotsagent_*_agent_skill manage an agent's private skills." here
            # when re-enabling.
            # NOTE: mspbotsagent_chat_with_sop is temporarily hidden (see
            # tools/sops.py) — restore the sentence "mspbotsagent_chat_with_sop
            # holds one blocking turn with a SOP's own agent;" after
            # "...browses the tenant's SOP library" above when re-enabling.
            # mspbotsagent_run_trigger is also temporarily hidden (see
            # tools/triggers.py); the wildcard "mspbotsagent_*_trigger*" mention
            # needs no change either way.
        ),
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        stateless_http=True,
        json_response=True,
    )

    client_factory: Callable[[], AgentClient | None] = lambda: get_client_from_context(settings)
    # Every register() call below goes through the proxy so the descriptions
    # that reach clients are dedented -- see _DedentedDocs.
    registrar = _DedentedDocs(mcp)

    from .tools import (
        agent_message,
        agents,
        catalog,
        connectors,
        notification_recipients,
        # skills,  # temporarily not exposed externally
        sop_author,
        runs,
        schedule,
        sops,
        teams_channel,
        triggers,
        twilio_tenant_config,
        usage,
        watches,
    )

    connectors.register(registrar, client_factory)
    catalog.register(registrar, client_factory)
    triggers.register(registrar, client_factory)
    agents.register(registrar, client_factory)
    sop_author.register(registrar, client_factory)
    sops.register(registrar, client_factory)
    twilio_tenant_config.register(registrar, client_factory)
    notification_recipients.register(registrar, client_factory)
    # Agent-skill tools (mspbotsagent_list/create/update/delete/set_agent_skill*) are
    # temporarily hidden from external clients. The implementation stays in
    # tools/skills.py; uncomment this line and the `skills` import above to re-expose it.
    # skills.register(registrar, client_factory)
    usage.register(registrar, client_factory)
    watches.register(registrar, client_factory, get_run_ids_from_context)
    runs.register(registrar, client_factory)
    agent_message.register(registrar, client_factory)
    schedule.register(registrar, client_factory, get_caller_from_context)
    teams_channel.register(registrar, client_factory, get_caller_from_context)

    return mcp
