"""Read-only run tools: list_runs and get_run (PRD-22578).

Both join existing Agent Hub reads and return plain text for a builder. Cost per run comes from
the run detail endpoint (the same one get_run and the Agent Hub run drawer use), so the numbers
agree with Agent Hub by construction. Nothing here writes: only GET calls are made.
"""

import asyncio
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Annotated, Any

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from .._json import error_envelope
from ..api_client import AgentClient, AgentError
from ..final_reply_rule import append_to_doc
from ..page_link import PAGE_LINK_SENTENCE
from ._common import NO_TOKEN
from ._run_text import MAX_REPLY_CHARS, STATUS_FILTERS, cost_text, run_line, run_text, short
from ._trace import NOT_DEPLOYED, model_names, step_detail, trace_block

_DEFAULT_PAGE_SIZE = 10
_MAX_PAGE_SIZE = 20
_DETAIL_CONCURRENCY = 4


def _invalid(message: str) -> str:
    return error_envelope("invalid_argument", message, False)


def _data(reply: Any) -> dict:
    """Unwrap the platform envelope; an {success: false} body becomes an AgentError."""
    if isinstance(reply, dict) and reply.get("success") is False:
        text = str(reply.get("error") or "unknown error")
        raise AgentError(404 if "not found" in text.lower() else 502, text)
    data = reply.get("data") if isinstance(reply, dict) and "data" in reply else reply
    return data if isinstance(data, dict) else {}


def _check_time(name: str, value: str | None) -> str | None:
    if value is None:
        return None
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return f"{name} must be an ISO 8601 time such as 2026-12-01 or 2026-12-01T09:00:00Z, got {short(value, 40)!r}"
    return None


def _parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)  # no offset = UTC, as the platform reads it


def _check_range(since: str | None, until: str | None) -> str | None:
    """PRD-23054: both bounds given and since is not before until (each is valid on its own at this point)."""
    if since is not None and until is not None and _parse_time(since) >= _parse_time(until):
        return f"since ({short(since, 40)}) must be before until ({short(until, 40)})"
    return None


# PRD-23054: the platform's refusal for a since / until range too big to read in full, and the answer for it
_RANGE_TOO_LARGE = "run range cannot be read in full"
_RANGE_TOO_LARGE_REPLY = (
    "This range cannot be read in full (too many runs in the window). No runs are listed; "
    "narrow it with since / until."
)
_NOT_RUNS_LINE = "Not counted as runs: chats, builder chats, subagent wake-ups and steps resumed after an approval."


def _range_text(listing: dict, since: str | None, until: str | None) -> str:
    """The range the platform used (UTC instants), else what the caller sent."""
    used = listing.get("range") if isinstance(listing.get("range"), dict) else {}
    parts = [f"{k} {used.get(k) or v}" for k, v in (("since", since), ("until", until)) if used.get(k) or v]
    return ", ".join(parts)


# PRD-22773 r2: the platform trace route's own refusal texts (lower case) -> the one plain answer get_run gives
_TRACE_REFUSALS = {
    "you don't have permission to view this agent": "Agent not found",
    "agent not found": "Agent not found",
    "run not found": "Run not found",
}

_GET_RUN_DOC = (
    "One run as text: steps, trace, final reply, approvals, cost, error. Trace: each model call (model,\n"
    "tokens, time) and tool call (args, result, time) + totals, 25 per call (step_offset); step_no=N reads\n"
    f"one step in full (value_offset pages it). Reply: {MAX_REPLY_CHARS} chars per call (reply_offset).\n"
    "Ids from list_runs. Secrets masked. Read only.\n"
    + PAGE_LINK_SENTENCE
)


def register(mcp: FastMCP, client_factory: Callable[[], AgentClient | None]) -> None:

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    @append_to_doc(PAGE_LINK_SENTENCE)
    async def mspbotsagent_list_runs(
        agent_id: str | None = None,
        status: str | None = None,
        since: str | None = None,
        until: str | None = None,
        page: int | None = None,
        page_size: int | None = None,
    ) -> str:
        """Runs of one agent (or the whole tenant), newest first, as text.

        Each line: status, start time, trigger kind (live, rehearsal, test), cost in credits,
        approvals waiting, run and thread ids for get_run. Filters: agent_id, status (running,
        success, failed, waiting_approval, stopped), since / until (ISO time, alone or both, any
        age). Paged: page_size 10, max 20. Read only. "cost unavailable" = not known, not 0.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        if status is not None and status not in STATUS_FILTERS:
            return _invalid(f"status must be one of {', '.join(STATUS_FILTERS)}, got {short(status, 40)!r}")
        for name, value in (("since", since), ("until", until)):
            problem = _check_time(name, value)
            if problem:
                return _invalid(problem)
        problem = _check_range(since, until)
        if problem:
            return _invalid(problem)
        size = max(1, min(page_size or _DEFAULT_PAGE_SIZE, _MAX_PAGE_SIZE))
        try:
            listing = _data(
                await client.get(
                    "/api/agents/runs",
                    params={
                        "scope": "all",
                        "agentId": agent_id,
                        "filter": STATUS_FILTERS.get(status) if status else None,
                        "since": since,
                        "until": until,
                        "page": page,
                        "pageSize": size,
                    },
                )
            )
            rows = [r for r in (listing.get("list") or []) if isinstance(r, dict)]
            page_rows = len(rows)
            if status == "stopped":
                rows = [r for r in rows if str(r.get("status")).lower() == "stopped"]
            gate = asyncio.Semaphore(_DETAIL_CONCURRENCY)

            async def detail_of(row: dict) -> dict | None:
                async with gate:
                    try:
                        return _data(
                            await client.get(
                                f"/api/agents/{row.get('agentId')}/runs/{row.get('runId')}",
                                params={"threadId": row.get("threadId")},
                            )
                        )
                    except AgentError:
                        return None  # the line then says "cost unavailable"

            details = await asyncio.gather(*(detail_of(r) for r in rows))
        except AgentError as e:
            if e.message.strip().lower() == _RANGE_TOO_LARGE:
                return _RANGE_TOO_LARGE_REPLY
            return e.to_envelope()

        scope = f"agent {short(agent_id, 60)}" if agent_id else "the tenant"
        filters = ", ".join(x for x in (f"status {status}" if status else "", _range_text(listing, since, until)) if x)
        label = f" ({filters})" if filters else ""
        total = listing.get("total", len(rows))
        # PRD-23054: the platform says when the total is not the number of runs got by paging to the end
        total_text = f"about {total} (total is approximate)" if listing.get("totalApproximate") else str(total)
        # PRD-22578: no server filter for stopped, so say it is matched within the page, in every outcome
        note = " Status 'stopped' is matched within this page only." if status == "stopped" else ""
        if not rows:
            if status == "stopped" and page_rows:
                note += (f" {page_rows} runs on this page of {total_text} total were not stopped."
                         " Try another page, or narrow the time range with since / until.")
            return f"No runs found for {scope}{label}.{note}"
        lines = [f"Runs of {scope}{label}: {len(rows)} shown of {total_text}, page {listing.get('page', page or 1)}.{note} {_NOT_RUNS_LINE}"]
        lines += [run_line(i, r, d, client.run_url(r.get("agentId"), r.get("runId"))) for i, (r, d) in enumerate(zip(rows, details), 1)]
        lines.append("Next: call get_run with agent_id, run_id and thread_id from a line above.")
        return "\n".join(lines)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True), description=_GET_RUN_DOC)
    async def mspbotsagent_get_run(
        agent_id: str,
        run_id: str,
        thread_id: str,
        reply_offset: Annotated[int, Field(ge=0)] = 0,
        step_offset: Annotated[int, Field(ge=0)] = 0,
        step_no: Annotated[int | None, Field(ge=1)] = None,
        value_offset: Annotated[int, Field(ge=0)] = 0,
    ) -> str:
        client = client_factory()
        if client is None:
            return NO_TOKEN
        params = {"threadId": thread_id}

        async def decision() -> dict | None:
            try:
                return _data(await client.get(f"/api/agents/runs/{run_id}/decision", params=params))
            except AgentError:
                return None  # the approvals line says "unavailable"; the run itself still reads

        async def trace() -> tuple[dict | None, str | None]:
            try:
                return _data(await client.get(f"/api/agents/{agent_id}/runs/{run_id}/trace", params=params)), None
            except AgentError as e:
                # PRD-22773 r2: the platform says the agent or run is not visible to this caller: answer only
                # the plain not-found, no summary (raised to the handler below). Same text for all three cases.
                # Match only the platform's exact refusal texts: an unknown-route 404 ("404 Not Found") from a
                # build without the trace route must stay on the not-deployed line below.
                refused = e.message.strip().lower()
                if refused in _TRACE_REFUSALS:
                    raise AgentError(404, _TRACE_REFUSALS[refused]) from e
                # an older platform has no route: the rest of get_run reads as before
                return None, NOT_DEPLOYED if e.status_code in (403, 404, 405) else short(e.message, 120)

        try:
            detail, pending, (steps, why) = await asyncio.gather(
                client.get(f"/api/agents/{agent_id}/runs/{run_id}", params=params), decision(), trace()
            )
            detail = _data(detail)
        except AgentError as e:
            return e.to_envelope()
        if step_no is not None:
            return _one_step(run_id, detail, steps, why, step_no, value_offset)
        lines = trace_block(steps, detail, cost_text(detail), step_offset, why)
        return run_text(run_id, agent_id, detail, pending, reply_offset, client.run_url(agent_id, run_id), lines)


def _one_step(run_id: str, detail: dict, trace: dict | None, why: str | None, step_no: int, value_offset: int) -> str:
    """get_run with step_no: that one step with its full values, up to MAX_STEP_VALUE_CHARS per call."""
    steps = [s for s in (trace or {}).get("steps") or [] if isinstance(s, dict)]
    if trace is None or not steps:
        return _invalid(f"no trace is available for run {run_id} ({why or 'no model or tool calls recorded'})")
    if step_no > len(steps):
        return _invalid(f"step_no must be from 1 to {len(steps)}, got {step_no}")
    names = iter(model_names(detail, sum(1 for s in steps if s.get("kind") == "model_call")))
    named = [next(names) if s.get("kind") == "model_call" else None for s in steps]
    return "\n".join(step_detail(step_no, steps[step_no - 1], named[step_no - 1], value_offset))
