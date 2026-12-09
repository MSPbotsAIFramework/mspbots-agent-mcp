"""PRD-22433 (R-W1): the agent-facing wrappers for Watches.

A watch lets a run that must wait say what it is waiting for -- an event, a
read-only connector query, or a time -- and end, instead of a technician
finishing the ticket or a schedule re-running the whole agent every few
minutes. The platform checks the watch without the model and starts the agent
again when it is answered, times out, no longer applies, or cannot be checked.

These three tools are thin wrappers over the platform REST routes
(POST / GET / DELETE /api/watches), the same thin-wrapper shape as
`mspbotsagent_upsert_trigger`. They call the routes with the tenant api key.
The platform owns all validation; a refusal (422/429) is relayed verbatim so
the model sees the reason and code.
"""

from collections.abc import Callable
from typing import Annotated

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from .._json import dump_json
from ..api_client import AgentClient, AgentError
from ._common import NO_TOKEN


def watch_body(**fields) -> dict:
    """Keep only the fields the caller set (drop None).

    The platform's POST /api/watches body is already snake_case (see the ticket's
    Data & API contract), so the tool's parameter names pass straight through.
    """
    return {k: v for k, v in fields.items() if v is not None}


def register(mcp: FastMCP, client_factory: Callable[[], AgentClient | None]) -> None:

    @mcp.tool()
    async def mspbotsagent_push_watch(
        agent_id: Annotated[
            str, Field(description="Agent that will be woken when the watch is answered.")
        ],
        key: Annotated[
            str,
            Field(
                description="Stable id for this wait (e.g. 'client-reply-halo-4711'). "
                "Pushing again with the same agent and key REPLACES the existing watch, "
                "so a run can refresh its own wait without piling up duplicates."
            ),
        ],
        instructions: Annotated[
            dict,
            Field(
                description="What the next run should do, per outcome. Keys: 'answered', "
                "'timeout', 'no_longer_applies', 'check_failed' (at least one required). "
                "Values are plain-text instructions. A watch with no instructions is refused."
            ),
        ],
        sources: Annotated[
            dict,
            Field(
                description="What can answer the watch; at least one of three kinds. "
                "'events': list of {integration, event, conditions?} (conditions use the same "
                "shape triggers use, e.g. {\"all\": [{\"field\": \"actor.kind\", \"op\": \"equals\", "
                "\"value\": \"client_contact\"}]}). "
                "'queries': list of {connector, tool, args, condition:{path,op,value}, every_minutes} "
                "-- a READ-ONLY tool the agent has; refused at creation if the tool is unknown, "
                "not read-only, not enabled for the agent, or polled too often. "
                "'at': {after_hours: N} or {datetime: ISO-8601}. "
                "An event and a query can name the same fact: the event answers when it arrives, "
                "the query catches what the webhook missed."
            ),
        ],
        subject: Annotated[
            dict | None,
            Field(
                description="What the wait is about: {integration, id}, e.g. "
                "{\"integration\": \"halopsa\", \"id\": \"4711\"}. Omit for a wait with no record."
            ),
        ] = None,
        no_longer_applies: Annotated[
            dict | None,
            Field(
                description="When the wait stops mattering (same kinds as sources), e.g. "
                "{\"events\": [{\"integration\": \"halopsa\", \"event\": \"ticket.closed\"}]}. "
                "The agent is then woken with the 'no_longer_applies' instruction."
            ),
        ] = None,
        max_length_hours: Annotated[
            int | None,
            Field(description="Hard cap on how long the watch may live (hours). Platform default applies if omitted."),
        ] = None,
        context: Annotated[
            dict | None,
            Field(description="Free-form data the next run needs (ids, values, what was asked), e.g. {\"ticket\": \"4711\", \"asked\": \"MFA phone\", \"step\": 3}."),
        ] = None,
        wake_mode: Annotated[
            str | None,
            Field(description="'new_run' (default) starts a fresh run of the same agent on the same subject; 'resume' continues the same run (short waits only, needs thread_id)."),
        ] = None,
        thread_id: Annotated[
            str | None,
            Field(description="The current run's thread. Needed for wake_mode 'resume'; also sets who the woken run belongs to."),
        ] = None,
    ) -> str:
        """Wait for something, without the agent polling with the model.

        Use when a run has done what it can and must now wait -- for a client's
        reply on a ticket, a licence order to be fulfilled, an M365 user to
        exist, a directory sync, or simply a deadline -- and should hand control
        back only when that thing happens. Push a watch and let the run end; the
        platform wakes the agent (a new run by default) when the watch is
        answered, times out, no longer applies, or cannot be checked.

        A watch is answered by any of three source kinds (pass at least one in
        `sources`): an event, a read-only connector query, or a time. It also
        carries `instructions` per outcome and the `context` the next run needs.

        Pushing again with the same `agent_id` + `key` replaces the earlier
        watch, so a run can keep one live wait up to date.

        Returns the created watch as JSON: 201 with id/status/waits_for/expires_at,
        or status 'already_answered' with what was found when the condition is
        already true. Refusals come back with a code (no_instructions,
        unknown_tool, tool_not_enabled, tool_changes_data, interval_too_short,
        resume_too_long, max_length_exceeded, or a limit_* code).
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        body = watch_body(
            agent_id=agent_id,
            key=key,
            instructions=instructions,
            sources=sources,
            subject=subject,
            no_longer_applies=no_longer_applies,
            max_length_hours=max_length_hours,
            context=context,
            wake_mode=wake_mode,
            thread_id=thread_id,
        )
        try:
            result = await client.post("/api/watches", body)
            return dump_json(result)
        except AgentError as e:
            return e.to_envelope()

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    async def mspbotsagent_list_watches(
        agent_id: Annotated[str, Field(description="Agent whose watches to list.")],
        subject: Annotated[
            str | None,
            Field(description="Filter to one subject, as 'integration:id' (e.g. 'halopsa:4711')."),
        ] = None,
        status: Annotated[
            str | None,
            Field(description="'open' for still-waiting watches, 'finished' for ended ones; omit for all."),
        ] = None,
    ) -> str:
        """Check what an agent is currently waiting for.

        Use for "what is this agent waiting on", "does it have an open watch on
        ticket 4711", "did that wait end yet". Returns the agent's watches with
        waits_for, expires_at, last_checked_at, status and the run that pushed
        each one, plus an open count.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        try:
            result = await client.get(
                "/api/watches",
                params={"agent_id": agent_id, "subject": subject, "status": status},
            )
            return dump_json(result)
        except AgentError as e:
            return e.to_envelope()

    @mcp.tool(annotations=ToolAnnotations(destructiveHint=True))
    async def mspbotsagent_cancel_watch(
        watch_id: Annotated[str, Field(description="The watch to cancel (its id from mspbotsagent_list_watches or push).")],
    ) -> str:
        """Stop a watch so it will not wake the agent -- e.g. "the client already
        replied, drop that wait" or "cancel the watch on ticket 4711".

        Cancels by watch id. Refused (403) if the caller may see but not cancel
        the watch, and reports a conflict if it has already woken the agent.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        try:
            result = await client.delete(f"/api/watches/{watch_id}")
            return dump_json(result)
        except AgentError as e:
            return e.to_envelope()
