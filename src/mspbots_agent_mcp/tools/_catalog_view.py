"""Projections for list_connections and list_skills (PRD-22579).

Pure, no I/O. Every field is copied by name (a whitelist): a connector's URL, headers, config,
probe `detail`, input schemas and a skill's instructions / files never reach the answer.
"""

from typing import Any

from ._agent_setup import PLATFORM_LIFELINES

_SKILL_DESCRIPTION_MAX = 200


def project_connection(row: dict, probed: dict | None = None) -> dict:
    """One installed app. `row` is the plain catalog entry, `probed` the same entry read with
    include=tools,health (None when the probe read did not return it)."""
    probed = probed if isinstance(probed, dict) else {}
    tools = probed.get("tools") if isinstance(probed.get("tools"), dict) else {}
    health = probed.get("health") if isinstance(probed.get("health"), dict) else {}
    status = tools.get("status") if tools else "unavailable"
    items = tools.get("items") if isinstance(tools.get("items"), list) else []
    names = [i["name"] for i in items if isinstance(i, dict) and isinstance(i.get("name"), str)]
    listed = status == "listed"
    integration = row.get("integration")
    return {
        "name": row.get("name"),
        "package_name": integration,
        "id": row.get("id"),
        "scope": row.get("scope"),
        "system": str(integration or "").lower() in PLATFORM_LIFELINES,
        "health": {
            "connected": health.get("connected"),
            "runnable": health.get("runnable"),
            "status": health.get("outcome"),
            "checked_at": health.get("probedAt"),
        },
        "tools": {
            "status": status,
            "count": len(names) if listed else None,
            "names": names if listed else None,
        },
    }


def project_skill(row: dict[str, Any]) -> dict:
    text = row.get("description")
    first = next((ln.strip() for ln in str(text or "").splitlines() if ln.strip()), "")
    return {
        "name": row.get("name") or row.get("skillName"),
        "scope": row.get("scope"),
        "description": first[:_SKILL_DESCRIPTION_MAX],
        "enabled": row.get("enabled") is not False,
    }
