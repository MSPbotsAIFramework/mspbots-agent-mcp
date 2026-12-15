"""Connector and trigger setup for upload_agent (PRD-22561).

Pure helpers: match requested connectors against the tenant catalog, validate trigger entries
before anything is created, and project platform rows for the tool responses. No parameter or
field handled here can switch an agent on or start a run: `active`, `enabled` and `run` are not
in the allowed trigger keys.
"""

from typing import Any

from .triggers import expiry_days_error

MAX_CONNECTORS = 20
MAX_TRIGGERS = 10
TRIGGER_TYPES = ("recurring", "event", "manual")
# Same field names as mspbotsagent_upsert_trigger, minus `enabled` and `run`, which would let the
# builder switch a trigger on or start a run at upload.
TRIGGER_KEYS = frozenset(
    {
        "name",
        "prompt",
        "type",
        "schedule",
        "timezone",
        "trigger_integration",
        "trigger_events",
        "expires_in_days",
    }
)


def _unavailable(entry: str) -> str:
    return (
        f'Connector "{entry}" is not available to this tenant. Call '
        "mspbotsagent_get_connectors for the ids and integration keys that are installed."
    )


def resolve_connectors(rows: list[dict], requested: list[str]) -> tuple[list[dict], str | None]:
    """Match each requested entry to one installed catalog row by `id` or `integration`.

    Case-insensitive, duplicates collapse to one selection. Returns (rows, None) or
    ([], error naming the offending entry).
    """
    if len(requested) > MAX_CONNECTORS:
        return [], f"connectors: at most {MAX_CONNECTORS} per upload, got {len(requested)}."
    resolved: dict[str, dict] = {}
    for entry in requested:
        key = entry.strip().lower() if isinstance(entry, str) else ""
        if not key:
            return [], "connectors: every entry must be a non-empty connector id or integration key."
        matches = [
            r
            for r in rows
            if key in (str(r.get("id") or "").lower(), str(r.get("integration") or "").lower())
        ]
        if not matches:
            return [], _unavailable(entry)
        installed = [r for r in matches if r.get("enabled")]
        if not installed:
            return [], (
                f'Connector "{entry}" is in the catalog but not installed for this tenant. '
                "Ask an admin to install it, or pick one from mspbotsagent_get_connectors."
            )
        ids = sorted({str(r.get("id")) for r in installed})
        if len(ids) > 1:
            return [], (
                f'Connector "{entry}" is ambiguous: it matches {", ".join(ids)}. '
                "Pass the connector id instead."
            )
        resolved.setdefault(ids[0], installed[0])
    return list(resolved.values()), None


def validate_triggers(triggers: list[Any], catalog: list[dict] | None) -> str | None:
    """Return an error naming the problem, or None. `catalog` is the trigger-catalog `list`
    (needed only when an event trigger is present)."""
    if len(triggers) > MAX_TRIGGERS:
        return f"triggers: at most {MAX_TRIGGERS} per upload, got {len(triggers)}."
    for i, t in enumerate(triggers):
        where = f"triggers[{i}]"
        if not isinstance(t, dict):
            return f"{where} must be an object."
        extra = sorted(set(t) - TRIGGER_KEYS)
        if extra:
            return (
                f"{where}: {', '.join(extra)} not allowed. A trigger entry takes only "
                f"{', '.join(sorted(TRIGGER_KEYS))}; an uploaded agent and its triggers are "
                "switched on by a person in the platform UI."
            )
        for field in ("name", "prompt"):
            if not isinstance(t.get(field), str) or not t[field].strip():
                return f"{where}: {field} is required."
        if t.get("expires_in_days") is not None and (err := expiry_days_error(t["expires_in_days"])):
            return f"{where}: {err}."
        ttype = t.get("type")
        if ttype not in TRIGGER_TYPES:
            return f"{where}: type must be 'recurring', 'event' or 'manual'."
        if ttype == "recurring" and not t.get("schedule"):
            return f"{where}: recurring triggers require a cron 'schedule' (min 1h interval)."
        if ttype == "event":
            integration, events = t.get("trigger_integration"), t.get("trigger_events")
            if not integration or not isinstance(events, list) or not events:
                return f"{where}: event triggers require 'trigger_integration' and 'trigger_events'."
            known = {
                e.get("value")
                for entry in catalog or []
                if entry.get("integration") == integration
                for e in entry.get("events") or []
            }
            unknown = [e for e in events if e not in known]
            if unknown:
                return (
                    f"{where}: {integration}/{', '.join(map(str, unknown))} is not in the trigger "
                    "catalog. Call mspbotsagent_get_trigger_catalog for valid combinations."
                )
    return None


# PRD-22561 r3: platform connectors injected into every agent, always on, never a user choice.
# Mirrors SYSTEM_INJECTED_INTEGRATIONS in mb-platform-agent shared/system-connectors.ts; a lifeline
# added there shows under `connectors` until it is added here too (no runtime harm).
PLATFORM_LIFELINES = frozenset({"mspbots-agent", "agent-tenant-user"})


def split_lifelines(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """Split connector rows into (chosen, platform lifelines) by `integration`, case-insensitive."""
    chosen: list[dict] = []
    lifelines: list[dict] = []
    for row in rows:
        is_lifeline = str(row.get("integration") or "").lower() in PLATFORM_LIFELINES
        (lifelines if is_lifeline else chosen).append(row)
    return chosen, lifelines


def project_connector(row: dict) -> dict:
    return {
        "id": row.get("id"),
        "integration": row.get("integration"),
        "name": row.get("name"),
        "connected": row.get("connected") is not False,
    }


def project_trigger(row: dict) -> dict:
    out = {k: row.get(k) for k in ("id", "name", "type", "status", "enabled", "schedule")}
    if row.get("type") == "event":
        out["trigger_integration"] = row.get("triggerIntegration")
        out["trigger_events"] = row.get("triggerEvents")
    return {k: v for k, v in out.items() if v is not None or k in ("id", "name", "type")}
