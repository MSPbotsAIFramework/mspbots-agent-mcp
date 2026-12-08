"""Read-only run tools: list_runs and get_run (PRD-22578).

Both join existing Agent Hub reads and return plain text for a builder. Cost per run comes from
the run detail endpoint (the same one get_run and the Agent Hub run drawer use), so the numbers
agree with Agent Hub by construction. Nothing here writes: only GET calls are made.
"""

import asyncio
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Any

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from .._json import error_envelope
from ..api_client import AgentClient, AgentError
from ..final_reply_rule import append_to_doc
from ..page_link import PAGE_LINK_SENTENCE
from ._common import NO_TOKEN
from ._run_text import MAX_REPLY_CHARS, STATUS_FILTERS, run_line, run_text, short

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


_GET_RUN_DOC = (
    "One run as text: steps, final reply, approvals waiting, cost and error.\n"
    f"The final reply comes in full, up to {MAX_REPLY_CHARS} characters per call; a longer reply ends with an\n"
    "'output truncated' note naming the reply_offset to call again with. Take agent_id, run_id and\n"
    "thread_id from list_runs. Secrets are shown masked. Read only. A run of another tenant answers not_found.\n"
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
        """Recent runs of one agent (or the whole tenant), newest first, as text.

        Each line: status, start time, trigger kind (live, rehearsal, test), cost in credits,
        approvals waiting, plus the run and thread ids get_run needs. Filters: agent_id, status
        (running, success, failed, waiting_approval, stopped), since / until (ISO time). Paged:
        page_size 10, max 20. Read only. "cost unavailable" means not known, not 0.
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
            return e.to_envelope()

        scope = f"agent {short(agent_id, 60)}" if agent_id else "the tenant"
        filters = ", ".join(f"{k} {v}" for k, v in (("status", status), ("since", since), ("until", until)) if v)
        label = f" ({filters})" if filters else ""
        total = listing.get("total", len(rows))
        # PRD-22578: no server filter for stopped, so say it is matched within the page, in every outcome
        note = " Status 'stopped' is matched within this page only." if status == "stopped" else ""
        if not rows:
            if status == "stopped" and page_rows:
                note += (f" {page_rows} runs on this page of {total} total were not stopped."
                         " Try another page, or narrow the time range with since / until.")
            return f"No runs found for {scope}{label}.{note}"
        lines = [f"Runs of {scope}{label}: {len(rows)} shown of {total}, page {listing.get('page', page or 1)}.{note}"]
        lines += [run_line(i, r, d, client.run_url(r.get("agentId"), r.get("runId"))) for i, (r, d) in enumerate(zip(rows, details), 1)]
        lines.append("Next: call get_run with agent_id, run_id and thread_id from a line above.")
        return "\n".join(lines)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True), description=_GET_RUN_DOC)
    async def mspbotsagent_get_run(
        agent_id: str, run_id: str, thread_id: str, reply_offset: Annotated[int, Field(ge=0)] = 0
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

        try:
            detail, pending = await asyncio.gather(
                client.get(f"/api/agents/{agent_id}/runs/{run_id}", params=params), decision()
            )
            detail = _data(detail)
        except AgentError as e:
            return e.to_envelope()
        return run_text(run_id, agent_id, detail, pending, reply_offset, client.run_url(agent_id, run_id))
