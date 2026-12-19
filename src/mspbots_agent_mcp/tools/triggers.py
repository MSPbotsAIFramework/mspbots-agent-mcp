import re
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone as _tz
from typing import Annotated

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from .._json import dump_json
from ..api_client import AgentClient, AgentError
from ._annotations import WRITE_DESTRUCTIVE
from ._common import NO_TOKEN

_MAX_PAGE_SIZE = 200
_MAX_EXPIRY_DAYS = 3650
EXPIRY_DAYS_ERROR = f"expires_in_days must be a whole number of days from 1 to {_MAX_EXPIRY_DAYS}"


def expiry_days_error(days) -> str | None:
    """Error text for an invalid expires_in_days, or None (bool is an int in Python: refused)."""
    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= _MAX_EXPIRY_DAYS:
        return EXPIRY_DAYS_ERROR
    return None


def expires_at_from_days(days: int, today: date | None = None) -> str:
    """PRD-22816: platform expiresAt (YYYY-MM-DD, end of that UTC day) for N days from the save."""
    if (err := expiry_days_error(days)) is not None:
        raise ValueError(err)
    return ((today or datetime.now(_tz.utc).date()) + timedelta(days=days)).isoformat()


_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
EXPIRES_AT_ERROR = "expires_at must be a date such as 2026-12-31, or the word never"
BOTH_EXPIRY_ERROR = "expires_in_days and expires_at cannot be used together"


def expires_at_error(value: str, today: date | None = None) -> str | None:
    """PRD-22773: error text for an invalid expires_at (YYYY-MM-DD in the future, or 'never'), else None."""
    if value == "never":
        return None
    if not isinstance(value, str) or not _DATE_RE.match(value):
        return EXPIRES_AT_ERROR
    try:
        day = date.fromisoformat(value)
    except ValueError:
        return EXPIRES_AT_ERROR
    return "expires_at must not be in the past" if day < (today or datetime.now(_tz.utc).date()) else None


def trigger_body(**fields) -> dict:
    """Map tool-style trigger fields (snake_case) to the platform's POST/PUT /api/tasks body.

    None values are dropped. Shared by upsert_trigger and upload_agent (PRD-22561) so both
    speak one trigger shape. expires_in_days becomes the platform's absolute expiresAt date
    (PRD-22816); the platform no longer reads a days value.
    """
    keys = {
        "agent_id": "agentId",
        "name": "name",
        "prompt": "prompt",
        "type": "type",
        "enabled": "enabled",
        "schedule": "schedule",
        "timezone": "timezone",
        "run": "run",
        "trigger_integration": "triggerIntegration",
        "trigger_events": "triggerEvents",
    }
    days = fields.pop("expires_in_days", None)
    expires_at = fields.pop("expires_at", None)
    conditions = fields.pop("trigger_conditions", None)
    form_ids = fields.pop("form_ids", None)
    client_required = fields.pop("client_required", None)
    body = {keys[k]: v for k, v in fields.items() if v is not None}
    if days is not None:
        body["expiresAt"] = expires_at_from_days(days)
    if expires_at is not None:  # PRD-22773: exact end date; 'never' is the platform's null
        body["expiresAt"] = None if expires_at == "never" else expires_at
    if conditions is not None:  # PRD-22773: the platform validates fields, operators and nesting
        body["triggerConditions"] = conditions
    if form_ids is not None:  # PRD-22852: MSPbots Forms filter, replaced as a whole on update
        body["triggerFilter"] = {"formIds": form_ids, **({"clientRequired": True} if client_required else {})}
    return body


def register(mcp: FastMCP, client_factory: Callable[[], AgentClient | None]) -> None:

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    async def mspbotsagent_list_triggers(
        agent_id: Annotated[str, Field(description="Agent whose triggers to list.")],
        page: Annotated[int, Field(description="1-based page number.")] = 1,
        page_size: Annotated[
            int, Field(description="Rows per page (max 200).")
        ] = 50,
    ) -> str:
        """Check what's already configured to run this agent automatically.

        Use for "when does this agent run", "does it run on a schedule",
        "what's currently triggering it" — the triggers that exist today.
        For which integration events COULD trigger it (not yet set up),
        use mspbotsagent_get_trigger_catalog instead.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        page_size = min(page_size, _MAX_PAGE_SIZE)
        try:
            result = await client.get(
                "/api/tasks",
                params={"agentId": agent_id, "page": page, "pageSize": page_size},
            )
            return dump_json(result)
        except AgentError as e:
            return e.to_envelope()

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    async def mspbotsagent_list_forms() -> str:
        """List the forms of this tenant, to pick one for a Forms trigger.

        Use before mspbotsagent_upsert_trigger for a MSPbots Forms trigger:
        each row has `id` (pass it in form_ids), `name` and `status`.
        Read only; returns an empty list when the tenant has no forms.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        try:
            result = await client.get("/api/tasks/forms")
        except AgentError as e:
            return e.to_envelope()
        data = result.get("data") if isinstance(result, dict) else None
        rows = data.get("list") if isinstance(data, dict) else None
        return dump_json({
            "forms": [
                {"id": r.get("id"), "name": r.get("title"), "status": r.get("status")}
                for r in rows or []
                if isinstance(r, dict)
            ]
        })

    @mcp.tool(annotations=WRITE_DESTRUCTIVE)
    async def mspbotsagent_upsert_trigger(
        agent_id: Annotated[
            str | None, Field(description="Owning agent. Required on create.")
        ] = None,
        task_id: Annotated[
            str | None,
            Field(description="Set to update that trigger; omit to create a new one."),
        ] = None,
        name: Annotated[str | None, Field(description="Trigger name.")] = None,
        prompt: Annotated[
            str | None, Field(description="Instruction the agent runs when triggered.")
        ] = None,
        type: Annotated[
            str | None, Field(description='"recurring", "event" or "manual".')
        ] = None,
        enabled: Annotated[
            bool | None, Field(description="Whether the trigger is active.")
        ] = None,
        expires_in_days: Annotated[
            int | None, Field(
                    description=(
                        "Auto-expire N days after this save (whole days, 1-3650; expires at the end "
                        "of that UTC day). Omit: a new trigger gets the platform default (60 days); "
                        "an update leaves the expiry unchanged."
                    )
                )
        ] = None,
        expires_at: Annotated[
            str | None, Field(description='Exact end date YYYY-MM-DD (end of that UTC day), or "never" for no end. Not with expires_in_days.')
        ] = None,
        trigger_conditions: Annotated[
            list[dict] | dict | None,
            Field(description=(
                'Event triggers: a list of {"field","operator","value"} (all must match) or one group '
                '{"op":"AND"|"OR","conditions":[...]}. Fields per event: mspbotsagent_get_trigger_catalog. '
                "On update replaces all conditions."
            )),
        ] = None,
        schedule: Annotated[
            str | None,
            Field(description="Cron expression. recurring only; minimum 1h interval."),
        ] = None,
        timezone: Annotated[
            str | None, Field(description="IANA timezone. recurring only.")
        ] = None,
        run: Annotated[
            bool | None, Field(description="Request one run on create (recurring only). API-made triggers are created paused, so no run starts; the reply says so.")
        ] = None,
        trigger_integration: Annotated[
            str | None, Field(description="Integration key. event only.")
        ] = None,
        trigger_events: Annotated[
            list[str] | None, Field(description="Event names. event only.")
        ] = None,
        form_ids: Annotated[
            list[str] | None,
            Field(description="Form ids from mspbotsagent_list_forms. MSPbots Forms triggers only."),
        ] = None,
        client_required: Annotated[
            bool | None, Field(description="Only runs when the submission has a client. Needs form_ids.")
        ] = None,
    ) -> str:
        """Set up or change when an agent runs automatically, or turn that off.

        Use for requests like "run this agent every morning at 9am", "fire
        this agent when a ConnectWise ticket is created", "stop this
        schedule", "pause this trigger". Pass task_id to UPDATE an existing
        trigger (send only the fields you want to change — partial patch).
        Omit task_id to CREATE a new one.

        Trigger types:
          - "recurring": runs on a cron schedule. Requires `schedule` (cron, e.g.
            "0 * * * *"). Minimum interval is 1 hour. `timezone` optional (e.g.
            "America/New_York"). `run=true` requests one run on create; API-made triggers stay paused and do not run.
          - "event": runs when an integration emits an event. Requires
            `trigger_integration` (e.g. "connectwise") and `trigger_events`
            (e.g. ["ticket.created"]). The combination must be valid — check
            mspbotsagent_get_trigger_catalog first.
          - "manual": runs only when someone starts it. Needs nothing beyond the
            common fields — no schedule, no integration, no events.

        MSPbots Forms trigger: type "event", trigger_integration "mspbots-forms",
        trigger_events ["response.submitted"] (runs when the form is submitted) and `form_ids`
        (call mspbotsagent_list_forms first). On update `form_ids` replaces the whole filter, so pass `client_required`
        again to keep it. A form filter cannot be combined with trigger conditions.

        Expiry: `expires_in_days=N` makes the trigger expire at the end of the UTC day N days
        after this call. Omit it: a new trigger gets the platform default (60 days), an update
        leaves the expiry as it was. `expires_at` sets an exact date (YYYY-MM-DD) or "never"
        (no end); it cannot be combined with `expires_in_days`.

        Conditions: `trigger_conditions` narrows an event trigger, e.g. [{"field": "status_id",
        "operator": "is", "value": 1}]. A ticket-event trigger needs at least one. An unknown
        field or operator is refused with the platform's reason and nothing is saved.

        All optional on update; on create agent_id/name/prompt/type are required.

        Returns the created/updated trigger as JSON.
        Write tool: creates or changes the agent's trigger; takes effect at once.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN

        if expires_in_days is not None and (err := expiry_days_error(expires_in_days)):
            return f"Error: {err}"

        if expires_at is not None:
            if expires_in_days is not None:
                return f"Error: {BOTH_EXPIRY_ERROR}"
            if err := expires_at_error(expires_at):
                return f"Error: {err}"

        if client_required is not None and form_ids is None:
            return "Error: client_required needs form_ids"

        creating = task_id is None

        if creating:
            missing = [
                label
                for label, value in (
                    ("agent_id", agent_id),
                    ("name", name),
                    ("prompt", prompt),
                    ("type", type),
                )
                if not value
            ]
            if missing:
                return f"Error: creating a trigger requires: {', '.join(missing)}"
            if type not in ("recurring", "event", "manual"):
                return "Error: type must be 'recurring', 'event' or 'manual'"
            if type == "recurring" and not schedule:
                return "Error: recurring triggers require a cron 'schedule' (min 1h interval)"
            if type == "event" and (not trigger_integration or not trigger_events):
                return (
                    "Error: event triggers require 'trigger_integration' and 'trigger_events' "
                    "(must be a valid combination — see mspbotsagent_get_trigger_catalog)"
                )

        body = trigger_body(
            agent_id=agent_id,
            name=name,
            prompt=prompt,
            type=type,
            enabled=enabled,
            expires_in_days=expires_in_days,
            expires_at=expires_at,
            trigger_conditions=trigger_conditions,
            schedule=schedule,
            timezone=timezone,
            run=run,
            trigger_integration=trigger_integration,
            trigger_events=trigger_events,
            form_ids=form_ids,
            client_required=client_required,
        )

        if not body:
            return "Error: nothing to update — provide at least one field to change"

        try:
            if creating:
                result = await client.post("/api/tasks", body)
            else:
                result = await client.put(f"/api/tasks/{task_id}", body)
            # PRD-22707: tolerate platforms that only report paused_reason.
            data = result.get("data")
            if creating and run is True and result.get("success") is True and isinstance(data, dict):
                skipped = data.get("run_started") is False or (
                    "run_started" not in data and data.get("paused_reason")
                )
                if skipped:
                    note = (
                        "Created paused (created by API); the run you asked for did not start. "
                        "A person turns it on in Agent Hub."
                        if data.get("paused_reason") == "created_by_api"
                        else "The run you asked for did not start. Check the trigger and agent state in Agent Hub."
                    )
                    result = {**result, "note": note}
            return dump_json(result)
        except AgentError as e:
            return e.to_envelope()

    @mcp.tool(annotations=WRITE_DESTRUCTIVE)
    async def mspbotsagent_delete_trigger(
        task_id: Annotated[str, Field(description="Trigger to delete.")],
    ) -> str:
        """Stop and remove a trigger for good — e.g. "delete this schedule".

        Deletes by task ID. This cannot be undone.
        Write tool: deletes the trigger; takes effect at once.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        try:
            result = await client.delete(f"/api/tasks/{task_id}")
            return dump_json(result)
        except AgentError as e:
            return e.to_envelope()

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    async def mspbotsagent_get_trigger_catalog() -> str:
        """Check which integration events CAN trigger an agent — not what's already set up.

        Use for "which ConnectWise events can fire this agent", "what
        events are available for triggers" — the catalog of valid
        combinations. For what's currently configured, use
        mspbotsagent_list_triggers instead. Call this before creating an
        "event" trigger — a combination not in this catalog will be rejected.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        try:
            result = await client.get("/api/tasks/trigger-catalog")
            return dump_json(result)
        except AgentError as e:
            return e.to_envelope()

    @mcp.tool(annotations=WRITE_DESTRUCTIVE)
    async def mspbotsagent_run_trigger(
        task_id: Annotated[str, Field(description="Trigger to run now.")],
    ) -> str:
        """Start one run now. The agent must be switched on in Agent Hub first.

        Turns on a paused manual trigger if needed. Refuses a paused schedule
        or event trigger; a person must turn those on in Agent Hub.
        Each call starts another run, subject to the agent's run limits.
        Write tool: starts a real run; takes effect at once.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        try:
            result = await client.post(f"/api/tasks/{task_id}/run")
            return dump_json(result)
        except AgentError as e:
            return e.to_envelope()
