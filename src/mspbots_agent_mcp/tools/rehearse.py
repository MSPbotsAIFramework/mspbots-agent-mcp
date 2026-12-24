"""Rehearse an agent on one past PSA ticket (PRD-22393).

Start: POST /api/agents/{id}/rehearse with one ticket id (never retried: a lost response must not start a
second run). Read: GET /api/agents/{id}/rehearsals/runs/{run_id} (never starts anything). The tool polls the
read route up to the wait limit; once the run ended it reads the run detail for the steps, the credits and
the agent's output (PRD-22395: it ends with "What I did vs what the technician did"; the same text the run
page shows under Result).
Every refusal (rights, PSA, ticket, already running) is the platform's own text. No PSA-specific code here:
which PSAs can be rehearsed is decided by the platform.
"""

import asyncio
import time
from collections.abc import Callable
from typing import Annotated, Any

from mcp.server.fastmcp import FastMCP
from pydantic import Field

from .._json import error_envelope
from ..api_client import AgentClient, AgentError
from ._annotations import WRITE
from ._common import NO_TOKEN
from ._run_text import MAX_STEPS, cost_text, last_assistant_text, mask_text, reply_block, short, status_label

TOOL = "mspbotsagent_rehearse_agent"
WAIT_LIMIT = 120  # seconds; below send_agent_message's 300 s turn so a client never times out first
POLL_SECONDS = 3.0
NOT_OFFERED = "This platform does not offer rehearsals yet"
# 404 texts the platform itself answers on these routes; any other 404/405 is a platform build without them.
_PLATFORM_404 = ("agent not found", "ticket ", "run ")

# Injectable for tests (no real waiting).
_sleep = asyncio.sleep
_now = time.monotonic


def _data(res: Any) -> dict:
    return (res or {}).get("data") or {} if isinstance(res, dict) else {}


def _route_missing(e: AgentError) -> bool:
    if e.status_code == 405:
        return True
    return e.status_code == 404 and not e.message.strip().lower().startswith(_PLATFORM_404)


def _still_running(agent_id: str, run_id: str, url: str, head: str) -> str:
    return "\n".join([
        f"{head}: still running",
        f"Run: {run_id} · Link: {url}",
        f"Still running at the wait limit. Call {TOOL} again with agent_id={agent_id} and run_id={run_id} "
        "for the result; do not start another rehearsal.",
    ])


def _tool_steps(steps: Any) -> list[str]:
    """PRD-22393: one complete numbered line per tool call. A rehearsal is one agent turn with several tool
    calls, so the shared steps_block (one line per step, tool names cut at 120) would show one cut line."""
    rows: list[tuple[str, dict]] = []
    for step in steps if isinstance(steps, list) else []:
        if isinstance(step, dict):
            rows += [(str(t), step) for t in step.get("tools") or []] or [("agent turn", step)]
    if not rows:
        return ["Steps: none recorded"]
    lines = ["Steps:"]
    for i, (name, step) in enumerate(rows[:MAX_STEPS], 1):
        line = f"{i}. {name} - {status_label(step.get('status'))}"
        out = step.get("output")
        text = (out.get("text") or out.get("summary") or "") if isinstance(out, dict) else (out or "")
        if text and len(step.get("tools") or []) <= 1:
            line += f": {short(text, 160)}"
        lines.append(line)
    if len(rows) > MAX_STEPS:
        lines.append(f"... truncated, {len(rows) - MAX_STEPS} more steps")
    return lines


async def _result_text(client: AgentClient, agent_id: str, state: dict, head: str) -> str:
    run_id = str(state.get("runId") or "")
    status = state.get("status")
    outcome = "success" if status == "success" else (f"failed: {state.get('error') or 'run failed'}" if status == "failed" else "stopped")
    link = client.run_page_url(agent_id, run_id, state.get("threadId"))
    lines = [f"{head}: {outcome}", f"Run: {run_id} · Link: {link}"]
    detail: dict | None = None
    try:
        detail = _data(await client.get(f"/api/agents/{agent_id}/runs/{run_id}", params={"threadId": state.get("threadId")}))
        lines += _tool_steps(detail.get("steps"))
    except AgentError as e:
        lines.append(f"Steps: unavailable ({e.message})")
    held = [h for h in state.get("heldWrites") or [] if isinstance(h, dict)]
    lines.append(f"Writes held (nothing was changed): {len(held)}" if held else "Writes held (nothing was changed): none")
    lines += [
        "- " + " · ".join(mask_text(str(h.get(k) or "—")) for k in ("system", "action", "target", "summary"))
        for h in held
    ]
    if state.get("approvalsWaiting"):
        lines.append("The run is waiting for an answer in the Agent Platform.")
    lines.append(f"Credits: {cost_text(detail)}")
    # PRD-22395: the agent's output, read like the run page's Result (last assistant text, hidden messages
    # skipped); masked and cut by the shared reply block. Start and read by run id share this path.
    output = last_assistant_text(detail.get("output")) if detail else ""
    lines += reply_block(output) or ["Output: none"]
    return "\n".join(lines)


def register(mcp: FastMCP, client_factory: Callable[[], AgentClient | None]) -> None:

    @mcp.tool(annotations=WRITE)
    async def mspbotsagent_rehearse_agent(
        agent_id: Annotated[str, Field(description="The agent to rehearse (from list_agents). Any ready agent, On or Off.")],
        ticket_id: Annotated[
            str | None,
            Field(description="One ticket id of the tenant's connected PSA, to start a rehearsal. Omit when reading with run_id."),
        ] = None,
        run_id: Annotated[
            str | None,
            Field(description="runId from an earlier call, to read that rehearsal's result. Never starts a run."),
        ] = None,
        wait_seconds: Annotated[
            int, Field(ge=0, le=WAIT_LIMIT, description=f"How long to wait for the result (0-{WAIT_LIMIT} s).")
        ] = WAIT_LIMIT,
    ) -> str:
        """Write tool: starts one rehearsal run (charged as a run); takes effect at once.

        The agent works one past PSA ticket as it was created; every write is held,
        nothing changes in the PSA or other systems. Give ticket_id to start or run_id
        to read the result, not both. Returns steps, held writes, credits, the run
        link and the agent's output, which ends with what it did vs what the
        technician did; if still running, call again with run_id (never start
        again). Only agents of the connector's own tenant.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        if bool(ticket_id) == bool(run_id):
            return error_envelope(
                "invalid_argument", "Give either ticket_id (to start) or run_id (to read the result), not both", False
            )

        head_ticket = ""
        psa = ""
        if ticket_id:
            try:
                started = _data(await client.post(f"/api/agents/{agent_id}/rehearse", {"ticketId": ticket_id}, retries=0))
            except AgentError as e:
                if e.status_code == 0:
                    return error_envelope(
                        "upstream_error",
                        f"No reply from the platform ({e.message}). The rehearsal may have started: do not start it "
                        f"again; find it with mspbotsagent_list_runs and read it with {TOOL} and run_id.",
                        False,
                    )
                if _route_missing(e):
                    return error_envelope("not_found", NOT_OFFERED, False)
                return e.to_envelope()
            run_id = started.get("runId")
            head_ticket, psa = str(started.get("ticketId") or ticket_id), str(started.get("psa") or "")
            if not run_id:
                if started.get("status") == "failed":
                    return error_envelope("upstream_error", f"The rehearsal could not start: {started.get('error') or 'unknown error'}", False)
                return error_envelope(
                    "upstream_error",
                    f"The rehearsal {started.get('rehearsalId')} was accepted but its run has not started yet. "
                    "Do not start it again; find it with mspbotsagent_list_runs in a minute.",
                    True,
                )

        run_id = str(run_id)
        deadline = _now() + wait_seconds
        while True:
            try:
                state = _data(await client.get(f"/api/agents/{agent_id}/rehearsals/runs/{run_id}"))
            except AgentError as e:
                if _route_missing(e):
                    return error_envelope("not_found", NOT_OFFERED, False)
                return e.to_envelope()
            name = state.get("agentName") or agent_id
            ticket = head_ticket or str(state.get("ticketId") or "")
            head = f"Rehearsal of {name} on ticket {ticket}" + (f" ({psa})" if psa else "")
            if state.get("status") != "running":
                return await _result_text(client, agent_id, state, head)
            if _now() >= deadline:
                return _still_running(agent_id, run_id, client.run_page_url(agent_id, run_id, state.get("threadId")), head)
            await _sleep(min(POLL_SECONDS, max(0.0, deadline - _now())))
