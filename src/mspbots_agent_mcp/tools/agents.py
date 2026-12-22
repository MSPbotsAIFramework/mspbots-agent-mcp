import difflib
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from .._json import dump_json, error_envelope
from ..api_client import AgentClient, AgentError
from ..approver_guidance import APPROVER_DESCRIPTION_SENTENCE
from ..page_link import PAGE_LINK_SENTENCE
from ..prompt_guard import public_agent
from ..final_reply_rule import (
    INSTRUCTIONS_PARAM_SENTENCE,
    PROMPT_PARAM_SENTENCE,
    UPDATE_DESCRIPTION_SENTENCE,
    UPLOAD_DESCRIPTION_SENTENCE,
    append_to_doc,
)
from ._annotations import WRITE, WRITE_DESTRUCTIVE_IDEMPOTENT
from ._agent_setup import (
    project_connector,
    project_trigger,
    resolve_connectors,
    split_lifelines,
    validate_triggers,
)
from ._common import CONNECTOR_TOOLS_DEFAULT_SENTENCE, NO_TOKEN
from .triggers import trigger_body

# Permissions, evaluation, and human-in-loop approval all live on the SAME
# agent record. Reads share one GET /api/agents/:id; writes share one partial
# PUT /api/agents/:id. Because writes are partial patches, two concurrent
# PUTs to the same agent can clobber each other — callers must not update the
# same agent in parallel.
#
# These settings govern the agent's actual runtime behavior (what it is
# allowed to do, when it must pause, when a human must approve). That's
# distinct from the SOP-author tools (sop_author.py), which manage a
# documentation/planning artifact rather than enforced runtime policy.
#
# PRD-22238: the platform's PUT answers with the whole agent (incl. the system
# prompt). The three save tools return an acknowledgement only; see _save_ack.


_KNOWN_BUILTIN_TOOL_IDS = {
    "execute",
    "read_file",
    "write_file",
    "edit_file",
    "artifact",
    "show",
    "task",
    "start_async_task",
}

# PRD-21381: `download` was the pre-2026-09-09 name for the delivery tool, now
# `artifact`; `upload_artifact` was a short-lived, already-retired intermediate
# name (the platform's own catalog split delivery into `artifact`/`show` without
# ever updating this validator). Mirrors mb-platform-agent's withCurrentToolKeys().
_LEGACY_BARE_TOOL_ALIASES = {"download": "artifact", "upload_artifact": "artifact"}

# PRD-22084: GET /api/agents' client clamp, same ceiling mspbotsagent_list_sops already uses —
# keeps a model from being handed thousands of rows in one call.
_MAX_PAGE_SIZE = 100

# PRD-22084: list_agents' row projection. `running`/`canEdit`/`canChat`/`canConfigure` are
# UI-only and meaningless for an api-key caller that already passes every owner check
# (shared/agent-access.ts's ownersAllow: me.isApiKey always returns true) — dropped, not leaked.
_AGENT_LIST_FIELDS = ("id", "name", "status", "active", "owners")

# PRD-22084: get_agent / upload_agent's response projection — the fields AC2 asks for. Channel
# config (msteams/twilio), the BYO-gateway fields (baseUrl/hasApiKey), and UI-only bookkeeping
# (canEdit/canChat/canConfigure/autonomyAudit/updatedByLabel/onDisk/askMemory/webhook urls) are
# deliberately excluded: out of scope for "SOP / skills / settings", and partly sensitive.
_AGENT_DETAIL_FIELDS = (
    "id",
    "name",
    "description",
    "model",
    "prompt",
    "status",
    "active",
    "archived",
    "archivedAt",
    "permission",
    "interruptOn",
    "review",
    "approval",
    "steps",
    "toolCallLimit",
    "recursionLimit",
    "owners",
    "createdBy",
    "createdByLabel",
    "policyError",
)

# PRD-22084: upload_agent's response is the raw POST /api/agents result, which — unlike
# GET /api/agents/:id — never merges in the assistant-policy fields (permission/interruptOn/
# review/approval/owners/policyError come from a separate getAssistantPolicy() call getAgent
# makes and createAgent does not; mb-platform-agent/service/agent/route.ts:586-591). Only project
# what createAgent's response actually carries; a caller that wants permission/review read back
# calls mspbotsagent_get_agent with the returned id (AC6, TC-AGTMCP-011).
_AGENT_UPLOAD_RESPONSE_FIELDS = (
    "id",
    "name",
    "description",
    "model",
    "prompt",
    "status",
    "active",
    "createdBy",
    "steps",
    "toolCallLimit",
    "recursionLimit",
)


def _tenant_of(data: Any, client: Any) -> dict:
    """PRD-22732: the tenant a result ran in. The platform's own `tenant` (id + name) wins; an older
    platform that sends none falls back to the tenant id this client already holds, name unknown."""
    tenant = data.get("tenant") if isinstance(data, dict) else None
    if isinstance(tenant, dict) and tenant.get("id"):
        return {"id": tenant["id"], "name": tenant.get("name")}
    return {"id": client.tenant_id, "name": None}


def _normalize_legacy_tool_keys(keys: Any) -> Any:
    """Rename legacy bare tool ids (download, upload_artifact) to the current
    `artifact`, mirroring mb-platform-agent's withCurrentToolKeys(). A key
    already on the current name wins if both are present.
    """
    if not isinstance(keys, dict):
        return keys
    out = dict(keys)
    for legacy, current in _LEGACY_BARE_TOOL_ALIASES.items():
        if legacy not in out:
            continue
        if current not in out:
            out[current] = out[legacy]
        del out[legacy]
    return out


def _invalid_bare_tool_ids(keys: Any) -> list[str]:
    """Flag permission/interrupt_on keys that look like a built-in tool id
    (no "." — connector tool ids are always "vendor.action") but aren't one
    of the real built-ins. Catches a real failure mode: a model guessing a
    plausible-sounding id (e.g. "send_email") that doesn't exist, which
    otherwise gets forwarded to the backend silently rather than rejected.
    """
    if not isinstance(keys, dict):
        return []
    return [k for k in keys if isinstance(k, str) and "." not in k and k not in _KNOWN_BUILTIN_TOOL_IDS]


def _rules_missing_rubric(rules: Any) -> list[int]:
    """Indexes of evaluation rules with no usable `rubric`.

    The platform silently drops the whole `review` when a rule has no
    rubric, yet still answers the PUT with success — so the write looked
    fine and the read-back came back `review: null` (PRD-20168). Reject
    here instead, before anything is sent.
    """
    return [
        i
        for i, rule in enumerate(rules or [])
        if not isinstance(rule, dict)
        or not isinstance(rule.get("rubric"), str)
        or not rule["rubric"].strip()
    ]


def _template_of(metadata: Any) -> dict[str, Any] | None:
    """PRD-22961: the template an agent was installed from (id and version only), else None.

    Reads `metadata.origin`; the rest of the metadata is never passed on. `version` is None for an
    agent installed before the platform recorded it.
    """
    origin = metadata.get("origin") if isinstance(metadata, dict) else None
    if not isinstance(origin, dict) or origin.get("kind") != "marketplace":
        return None
    tid, rev = origin.get("templateId"), origin.get("templateRev")
    if not isinstance(tid, str) or not tid:
        return None
    ok = isinstance(rev, int) and not isinstance(rev, bool)
    return {"id": tid, "version": rev if ok else None}


async def _fetch_agent_data(client: AgentClient, agent_id: str) -> Any:
    result = await client.get(f"/api/agents/{agent_id}")
    return (result or {}).get("data", {}) or {}


async def _guard_policy(client: AgentClient, agent_id: str) -> str | None:
    """Return an error envelope if the agent must not be written back, else None.

    When data.policyError=true the stored policy is in a bad state; writing
    on top of it would persist a broken config, so we refuse.
    """
    try:
        data = await _fetch_agent_data(client, agent_id)
    except AgentError as e:
        return e.to_envelope()
    if data.get("policyError") is True:
        return error_envelope(
            "invalid_argument",
            "Agent has policyError=true — refusing to write back to avoid persisting "
            "a broken policy. Resolve the policy error first.",
            False,
        )
    return None



_APPROVER_MODES = {"owner", "user", "agent"}
_APPROVER_UNAVAILABLE = "Approver settings are not available on this platform yet."


def _asks_first(tool: str, permission: Any, interrupt_on: Any) -> bool:
    """A tool asks first when its permission is "ask" or it is in interrupt_on."""
    return (isinstance(permission, dict) and permission.get(tool) == "ask") or (
        isinstance(interrupt_on, dict) and bool(interrupt_on.get(tool))
    )


def _needs_directory(approver: Any) -> bool:
    """True when some "A specific user" choice is an email (needs the tenant directory)."""
    return isinstance(approver, dict) and any(
        isinstance(c, dict)
        and c.get("mode") == "user"
        and isinstance(c.get("user"), str)
        and "@" in c["user"]
        for c in approver.values()
    )


def _approver_problem(
    approver: Any, permission: Any, interrupt_on: Any, directory: Any
) -> tuple[str | None, dict]:
    """PRD-22474: why `approver` cannot be written, or None, plus the per-tool PUT bodies.

    The platform does not check that a tool asks first, so it is checked here,
    before anything is written. `permission` / `interrupt_on` are the effective
    values after this call. An email for "A specific user" is replaced by that
    tenant user's id through `directory` (the tenant's `/api/agents/directory`
    rows, or None when it could not be read); the platform's route takes ids only.
    """
    if not isinstance(approver, dict) or not approver:
        return "Error: approver must be a map of tool -> {\"mode\": ..., \"user\": ...}", {}
    approver = _normalize_legacy_tool_keys(approver)
    bad = _invalid_bare_tool_ids(approver)
    if bad or any("." in str(k) for k in approver):
        return (
            "Error: approver keys must be built-in tool ids ("
            f"{', '.join(sorted(_KNOWN_BUILTIN_TOOL_IDS))}); connector tools have no Approver here.",
            {},
        )
    no_ask = sorted(t for t in approver if not _asks_first(t, permission, interrupt_on))
    if no_ask:
        return (
            f"Error: approver can only be set on tools that ask first: {', '.join(no_ask)}. "
            "Nothing was changed.",
            {},
        )
    by_email = {
        str(o.get("email")).lower(): o.get("userId")
        for o in directory or []
        if isinstance(o, dict) and o.get("email") and o.get("userId")
    }
    bodies: dict = {}
    for tool, choice in approver.items():
        mode = choice.get("mode") if isinstance(choice, dict) else None
        if mode not in _APPROVER_MODES:
            return (
                f'Error: approver for {tool} needs "mode": "owner" (Owner), "user" '
                '(A specific user) or "agent" (Set by the agent at run time). Nothing was changed.',
                {},
            )
        if mode != "user":
            bodies[tool] = {"mode": mode}
            continue
        user = choice.get("user")
        if not isinstance(user, str) or not user.strip():
            return (
                f'Error: approver for {tool} with mode "user" needs "user" (the MSPbots user id or email). '
                "Nothing was changed.",
                {},
            )
        user = user.strip()
        if "@" in user:
            if directory is None:
                return (
                    f"Error: could not load the tenant's users to look up {user}; send the "
                    "MSPbots user id or try again. Nothing was changed.",
                    {},
                )
            user_id = by_email.get(user.lower())
            if not user_id:
                return (
                    f"Error: approver for {tool}: {user} is not a user of this tenant. "
                    "Nothing was changed.",
                    {},
                )
            user = user_id
        bodies[tool] = {"mode": "user", "userId": user}
    return None, bodies


def _approver_view(rows: Any, permission: Any, interrupt_on: Any) -> dict:
    """get_agent's `approver`: a tool -> choice map for every tool that asks first
    (Owner when the platform stores nothing) plus any stored non-owner choice."""
    stored = {r["tool"]: r for r in rows or [] if isinstance(r, dict) and r.get("tool")}
    tools = {t for t in _KNOWN_BUILTIN_TOOL_IDS if _asks_first(t, permission, interrupt_on)}
    tools |= {t for t, r in stored.items() if r.get("mode") in ("user", "agent")}
    view = {}
    for tool in sorted(tools):
        row = stored.get(tool) or {}
        entry = {"mode": row.get("mode") or "owner"}
        for key in ("userId", "name"):
            if row.get(key):
                entry[key] = row[key]
        view[tool] = entry
    return view


def _save_ack(result: Any, agent_id: str) -> Any:
    """PRD-22238: shrink a successful PUT answer to {success, id, updatedAt}.

    Anything else (success:false bodies, unexpected shapes) passes through
    unchanged so refusals keep their text.
    """
    data = result.get("data") if isinstance(result, dict) else None
    if not isinstance(data, dict) or result.get("success") is not True:
        return result
    return {
        "success": True,
        "id": data.get("id") or agent_id,
        "updatedAt": data.get("updatedAt"),
    }


# PRD-22150: the agent settings update_agent may change in one call. Everything
# else the shared PUT accepts has a tool of its own (permissions, evaluation,
# approval, triggers, Twilio config) or is deliberately out of reach from here
# (`active` -- the on/off switch stays in the platform UI -- credentials, owners).
_UPDATE_AGENT_SETTINGS = {
    "model",
    "toolCallLimit",
    "recursionLimit",
    "maxRunTimeSeconds",
    "creditBudgetPerRun",
    "circuitBreakerMaxRuns",
    "circuitBreakerWindowMinutes",
    "allowReply",
    "askMemory",
}
_SKILL_TYPES = {"mspbots", "org", "agent"}
_SETTING_OWNERS = {
    "permission": "mspbotsagent_upsert_agent_permissions",
    "interruptOn": "mspbotsagent_upsert_agent_permissions",
    "owners": "mspbotsagent_upsert_agent_permissions",
    "review": "mspbotsagent_upsert_agent_evaluation",
    "approval": "mspbotsagent_upsert_agent_approval",
    "twilio": "mspbotsagent_set_agent_twilio_tenant_config",
}


def _update_agent_problem(settings: Any, skills: Any) -> str | None:
    """Why `settings` / `skills` cannot be sent, or None. Checked before any write
    so a rejected call changes nothing."""
    if settings is not None:
        bad = sorted(k for k in settings if k not in _UPDATE_AGENT_SETTINGS)
        if bad:
            hints = [f"{k} -> {_SETTING_OWNERS[k]}" for k in bad if k in _SETTING_OWNERS]
            if any(k in ("active", "enabled") for k in bad):
                hints.append("on/off (active) -> only in the MSPbots platform")
            return (
                f"settings cannot change: {', '.join(bad)}. Allowed: "
                f"{', '.join(sorted(_UPDATE_AGENT_SETTINGS))}."
                + (f" Use instead: {'; '.join(hints)}." if hints else "")
            )
    for entry in skills or []:
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("ref"), str)
            or not entry["ref"]
            or not isinstance(entry.get("enabled"), bool)
            or entry.get("type", "org") not in _SKILL_TYPES
        ):
            return (
                'each skills entry must be {"ref": str, "enabled": bool, '
                '"type": "mspbots" | "org" | "agent" (default "org")}'
            )
    return None


async def _agent_config_lists(client: AgentClient, agent_id: str) -> tuple[list | None, list | None]:
    """The agent's selected connector rows and triggers from the config read; (None, None) when it fails."""
    try:
        config = ((await client.get(f"/api/agents/{agent_id}/config")) or {}).get("data") or {}
    except AgentError:
        return None, None
    selected = (config.get("tools") or {}).get("connectors")
    triggers = config.get("triggers")
    if isinstance(selected, list) and isinstance(triggers, list):
        return selected, triggers
    return None, None


def _connector_ref(row: dict) -> dict:
    """get_agent's projection of one selected connector row."""
    return {k: row.get(k) for k in ("id", "name", "integration")}


_ALREADY_CREATED_NOTE = (
    "This agent was already created by an earlier attempt of the same request; nothing new was created."
)


async def _already_created(
    client: AgentClient, out: dict, agent_id: str | None, wanted_connectors: list[dict], wanted_triggers: list[dict] | None
) -> str:
    """upload_agent's answer when the idempotency key hit an existing agent (PRD-22963)."""
    out.update(already_created=True, note=_ALREADY_CREATED_NOTE)
    if agent_id:
        out["url"] = client.agent_url(agent_id)
        selected, triggers = await _agent_config_lists(client, agent_id)
    else:
        selected = triggers = None
    if selected is None or triggers is None:
        out.update(connectors=None, system_connectors=None, triggers=None, config_unavailable=True)
        return dump_json(out)
    chosen, lifelines = split_lifelines([c for c in selected if isinstance(c, dict)])
    out["connectors"] = [_connector_ref(c) for c in chosen]
    out["system_connectors"] = [_connector_ref(c) for c in lifelines]
    out["triggers"] = [project_trigger(t) for t in triggers if isinstance(t, dict)]
    have = {str(c.get(k)) for c in chosen for k in ("id", "integration")}
    missing = [
        f"connector:{r.get('integration') or r.get('id')}"
        for r in wanted_connectors
        if str(r.get("id")) not in have and str(r.get("integration")) not in have
    ]
    have_triggers = {t.get("name") for t in triggers if isinstance(t, dict)}
    missing += [f"trigger:{t['name']}" for t in wanted_triggers or [] if t["name"] not in have_triggers]
    if missing:
        out.update(
            partial=True,
            missing=missing,
            note=f"{_ALREADY_CREATED_NOTE} The agent does not have every connector and trigger asked for yet: "
            "add the items under `missing` with mspbotsagent_set_connector_tools or mspbotsagent_upsert_trigger; "
            "do not upload again.",
        )
    return dump_json(out)


# PRD-22580: the platform's `where` label of a version row -> what the tool shows.
_THROUGH = {
    "settings": "Agent Hub",
    "builder_chat": "Agent Hub builder chat",
    "connector": "MCP",
    "api": "API",
}


def _version_entries(entries: list, limit: int) -> tuple[list[dict], int]:
    """Keep the version rows of the platform timeline (newest first), drop milestones."""
    versions = [
        e
        for e in entries
        if isinstance(e, dict) and e.get("kind") == "version" and e.get("version") is not None
    ]
    shown = [
        {
            "version": e["version"],
            "id": e.get("id"),
            "when": e.get("createdAt"),
            "who": e.get("actorName") or e.get("actor"),
            "through": _THROUGH.get(e.get("where"), "unknown"),
            "summary": e.get("note"),
            "category": e.get("category"),
            # PRD-22577: applied with an update_agent confirmation value.
            "confirmed": bool(e.get("confirmedVia")),
        }
        for e in versions[:limit]
    ]
    return shown, len(versions)


def _platform_failure(reply: Any) -> str | None:
    """Error envelope for an HTTP 200 reply with success=false, else None."""
    if not (isinstance(reply, dict) and reply.get("success") is False):
        return None
    text = str(reply.get("error") or "request refused")
    code = "not_found" if "not found" in text.lower() else "invalid_argument"
    return error_envelope(code, text, False)


# ----- update_agent change list (PRD-22577) ------------------------------------
# The platform (POST /api/agents/{id}/changes) works out what would change and, on a
# switched-on agent, keeps the change under a one-time confirmation value. This server
# stays stateless: it only renders the platform's answer as text for the person.

_INSTRUCTION_DIFF_LINES = 200


def _shown(value: Any) -> str:
    if value is None:
        return "none"
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, (int, float)):
        return str(value)
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _instruction_lines(before: Any, after: Any) -> list[str]:
    """Removed / added lines with 2 lines of context, at most 200 lines."""
    diff = [
        line
        for line in difflib.unified_diff(
            str(before or "").splitlines(), str(after or "").splitlines(), n=2, lineterm=""
        )
        if not line.startswith(("---", "+++"))
    ]
    lines = ["   ..." if d.startswith("@@") else f"   {d[:1] or ' '} {d[1:]}" for d in diff]
    if len(lines) > _INSTRUCTION_DIFF_LINES:
        rest = sum(1 for d in diff[_INSTRUCTION_DIFF_LINES:] if d[:1] in "+-")
        lines = lines[:_INSTRUCTION_DIFF_LINES] + [f"   ... {rest} more changed lines"]
    return lines


def _part_lines(n: int, part: dict) -> list[str]:
    kind = part.get("part")
    if kind == "instructions":
        return [f"{n}. Instructions"] + _instruction_lines(part.get("before"), part.get("after"))
    if kind == "setting":
        return [f"{n}. Setting {part.get('key')}: {_shown(part.get('before'))} -> {_shown(part.get('after'))}"]
    if kind == "skill" and part.get("detail"):
        # PRD-22774: a skill create / file change / delete carries its own one-line text.
        return [f"{n}. {part['detail']}"]
    if kind == "skill":
        return [f"{n}. Skill {part.get('key')}: {_shown(part.get('before'))} -> {_shown(part.get('after'))}"]
    if kind == "subagent":
        # PRD-22855: an add or a remove of one subagent file.
        before, after = part.get("before"), part.get("after")
        if isinstance(after, dict):
            return [f"{n}. Add subagent {after.get('name')} -> delegates to agent \"{after.get('delegate')}\" ({after.get('agentRef')})"]
        if isinstance(before, dict):
            return [f"{n}. Remove subagent {before.get('name')} (delegates to agent \"{before.get('delegate')}\")"]
    if kind == "file":
        # PRD-22712: a rollback also restores package files (subagents, client notes, skill files).
        return [f"{n}. File {part.get('key')}"] + _instruction_lines(part.get("before"), part.get("after"))
    label = str(kind or "change").capitalize()
    return [f"{n}. {label}: {_shown(part.get('before'))} -> {_shown(part.get('after'))}"]


def _render_change_list(data: dict, agent_id: str, tool: str = "mspbotsagent_update_agent") -> str:
    """The platform's preview answer as plain text: what would change and, for a
    switched-on agent, the confirmation value and what Claude must do next.
    PRD-22712: shared by update_agent and rollback_agent (`tool` names the one to call again)."""
    name = data.get("name") or agent_id
    state = "switched on" if data.get("active") else "switched off"
    parts = [p for p in data.get("parts") or [] if isinstance(p, dict)]
    confirmation = data.get("confirmation") if isinstance(data.get("confirmation"), dict) else None
    subject = "rollback" if data.get("targetVersion") is not None else "change"
    if data.get("dryRun"):
        head = ["DRY RUN: nothing was changed.", f'Agent: "{name}" ({state}).']
    elif confirmation:
        head = [
            f'NOT CHANGED YET: "{name}" is switched on.',
            f"This {subject} waits for the person's confirmation.",
        ]
    else:
        head = [f'Agent: "{name}" ({state}).']
    if data.get("targetVersion") is not None:
        head.append(f"Rollback to version {data['targetVersion']}.")
    if not parts:
        return "\n".join(head + ["Nothing would change: the agent already has these values."])
    lines = head + ["", f"Changes ({len(parts)}):"]
    for n, part in enumerate(parts, 1):
        lines += _part_lines(n, part)
    if confirmation:
        value = confirmation.get("value")
        until = str(confirmation.get("expiresAt") or "")[11:16]
        lines += [
            "",
            f"Confirmation value: {value} (one use, this agent and this {subject} only, valid until {until} UTC)",
            "",
            "Show this change list to the person and ask whether to apply it. Only if they say yes,",
            f'call {tool} again with agent_id and confirmation="{value}".',
        ]
    return "\n".join(lines)


async def confirmed_change(
    client: AgentClient, agent_id: str, path: str, tool: str, fields: dict[str, Any],
    dry_run: bool, confirmation: str | None, note: str | None = None,
) -> str:
    """One POST of a confirm-first change (PRD-22577 rule): preview on a switched-on agent, the one-time
    value on the second call. Shared by the skill tools (PRD-22774) and the subagent tools (PRD-22855)."""
    value = (confirmation or "").strip()
    if dry_run and value:
        return error_envelope(
            "invalid_argument", "dry_run and confirmation cannot be combined: dry_run only previews.", False
        )
    body: dict[str, Any] = {k: v for k, v in fields.items() if v not in (None, [], "")}
    if note:
        body["note"] = note
    if value:
        body["confirmation"] = value
    elif not body.get("op"):
        return error_envelope("invalid_argument", "Provide what to change (or confirmation from an earlier call).", False)
    body["mode"] = "preview" if dry_run else "apply"
    try:
        reply = await client.post(f"/api/agents/{agent_id}/{path}", body)
    except AgentError as e:
        return e.to_envelope()
    failure = _platform_failure(reply)
    if failure:
        return failure
    data = (reply or {}).get("data") or {}
    if data.get("applied") is False:
        return f"{_render_change_list(data, agent_id, tool)}\nAgent page: {client.agent_url(agent_id)}"
    return dump_json(data)


# PRD-22579: upload_agent and validate_agent take exactly the same parameters (one definition).
_P_NAME = Annotated[str, Field(description="Agent name — required, must be unique in the tenant.")]

def effective_model(model: str | None) -> str:
    """Absent, null or blank model means the default tier; anything else is sent trimmed."""
    return model.strip() if model and model.strip() else DEFAULT_AGENT_MODEL


# PRD-22962: optional. Leaving it out stores the agent on the Normal tier; the platform decides who may
# name a specific model id (internal staff by role), so the tool only describes the four tiers.
DEFAULT_AGENT_MODEL = "Normal"
_P_MODEL = Annotated[
    str | None,
    Field(
        description=(
            "Model tier: Highest, High, Normal or Low. Leave it out for Normal, "
            "the default for a new agent. Do not invent a model id."
        )
    ),
]

_P_PROMPT = Annotated[str | None, Field(description=f"System prompt / instructions. {PROMPT_PARAM_SENTENCE}")]

_P_DESCRIPTION = Annotated[str | None, Field(description="Short description.")]

_P_PERMISSION = Annotated[
    dict | None,
    Field(
        description=(
            'Map of tool -> "allow" | "ask" | "deny", same keys and rules as '
            "mspbotsagent_upsert_agent_permissions' `permission` parameter. Omit to "
            "get the platform's restricted default, not full autonomy."
        )
    ),
]

_P_INTERRUPT_ON = Annotated[
    dict | None,
    Field(
        description=(
            "Same shape as mspbotsagent_upsert_agent_permissions' `interrupt_on`: "
            'map of tool -> true, or {"allowed_decisions": [...], "description": "..."}.'
        )
    ),
]

_P_REVIEW = Annotated[
    dict | None,
    Field(
        description=(
            'Self-review config: {"rules": [{"rubric": "...", "name": "...", '
            '"description": "...", "triggers": [...]}], "max_iterations": int}. '
            "Every rule needs a non-empty `rubric`; omit to leave self-review off."
        )
    ),
]

_P_APPROVAL = Annotated[
    dict | None,
    Field(
        description=(
            'Human-approval gates: {"rules": [{"name": "...", "intent": "...", '
            '"triggers": [...], "tools": [...], "decisions": ["approve", "reject"]}]}. '
            "Omit for no approval gates."
        )
    ),
]

_P_STEPS = Annotated[int | None, Field(description="Max reasoning steps per run.")]

_P_TOOL_CALL_LIMIT = Annotated[int | None, Field(description="Max tool calls per run.")]

_P_RECURSION_LIMIT = Annotated[int | None, Field(description="Max recursion depth per run.")]

_P_OWNERS = Annotated[
    list[str] | None,
    Field(
        description=(
            "User ids of the tenant who own the agent. Optional when you are "
            "signed in as a person (you become the owner and creator); required "
            "when connected with the workspace key alone."
        )
    ),
]

_P_IDEMPOTENCY_KEY = Annotated[
    str | None,
    Field(
        description=(
            "Set by the platform when a call is replayed or retried. Leave empty. Letters, "
            "digits, - and _ only, max 64."
        ),
        max_length=64,
    ),
]

_P_CONNECTORS = Annotated[
    list[str] | None,
    Field(
        description=(
            "Connectors to select for the agent: the `id` or `integration` key from "
            "mspbotsagent_get_connectors. Each must be installed for the tenant, "
            "otherwise the whole upload is refused and nothing is created. Max 20."
        )
    ),
]

_P_TRIGGERS = Annotated[
    list[dict] | None,
    Field(
        description=(
            "Triggers to create, same field names as mspbotsagent_upsert_trigger: "
            "{name, prompt, type, schedule?, timezone?, trigger_integration?, "
            "trigger_events?, expires_in_days?}. No `enabled` or `run`. Validated "
            "before anything is created. Max 10."
        )
    ),
]


@dataclass
class _Prechecked:
    client: AgentClient
    permission: dict | None
    interrupt_on: dict | None
    connectors: list[dict]


async def _precheck_upload(
    client_factory: Callable[[], AgentClient | None],
    *,
    name: str,
    permission: dict | None,
    interrupt_on: dict | None,
    review: dict | None,
    connectors: list[str] | None,
    triggers: list[dict] | None,
) -> tuple[_Prechecked | None, str | None]:
    """Every check upload_agent runs before it creates anything (PRD-22561, PRD-22579).

    Shared with validate_agent so both give the same error text. Read-only: catalog GETs only.
    Returns (checked inputs, None) or (None, error envelope).
    """
    if not name or not name.strip():
        return None, error_envelope("invalid_argument", "name is required", False)

    client = client_factory()
    if client is None:
        return None, NO_TOKEN

    permission = _normalize_legacy_tool_keys(permission)
    interrupt_on = _normalize_legacy_tool_keys(interrupt_on)
    bad_ids = _invalid_bare_tool_ids(permission) + _invalid_bare_tool_ids(interrupt_on)
    if bad_ids:
        return None, error_envelope(
            "invalid_argument",
            f"Not a recognized built-in tool id: {', '.join(sorted(set(bad_ids)))}. "
            f"Built-ins are: {', '.join(sorted(_KNOWN_BUILTIN_TOOL_IDS))}. A connector "
            "tool id must be in \"vendor.action\" form (e.g. \"qbo.createInvoice\") — "
            "call mspbotsagent_get_connectors first to find the real key.",
            False,
        )
    if review is not None:
        missing = _rules_missing_rubric(review.get("rules") if isinstance(review, dict) else None)
        if missing:
            return None, error_envelope(
                "invalid_argument",
                f"review.rules[{', '.join(map(str, missing))}] missing a non-empty "
                "`rubric`. Every rule needs one — the platform discards the whole "
                "evaluation otherwise.",
                False,
            )

    # PRD-22561: validate connectors and triggers against read-only catalog calls before the
    # agent is created, so a bad entry leaves nothing behind.
    resolved_connectors: list[dict] = []
    if connectors:
        try:
            catalog = await client.get("/api/capabilities/connectors/catalog")
        except AgentError as e:
            return None, e.to_envelope()
        resolved_connectors, problem = resolve_connectors(
            [c for c in (catalog or {}).get("data") or [] if isinstance(c, dict)], connectors
        )
        if problem:
            return None, error_envelope("invalid_argument", problem, False)
    if triggers:
        trigger_catalog = None
        if any(isinstance(t, dict) and t.get("type") == "event" for t in triggers):
            try:
                trigger_catalog = (
                    ((await client.get("/api/tasks/trigger-catalog")) or {}).get("data") or {}
                ).get("list")
            except AgentError as e:
                return None, e.to_envelope()
        problem = validate_triggers(triggers, trigger_catalog)
        if problem:
            return None, error_envelope("invalid_argument", problem, False)
    return _Prechecked(client, permission, interrupt_on, resolved_connectors), None


def register(mcp: FastMCP, client_factory: Callable[[], AgentClient | None]) -> None:

    # ----- permissions -----------------------------------------------------

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    async def mspbotsagent_get_agent_permissions(
        agent_id: Annotated[str, Field(description="Agent to read.")],
    ) -> str:
        """Check what an agent is allowed to do and when it must pause for a
        human ("what can this agent do", "why does it keep asking for
        approval", "who owns this agent"). To change any of it:
        mspbotsagent_upsert_agent_permissions.

        Returns the CURRENT SETTINGS — what is configured right now — never a
        menu of what you may configure:
          permission     {tool -> "allow" | "ask" | "deny"}, SPARSE — an
                         omitted key is ALLOWED. {} therefore means every
                         built-in runs freely: that is full autonomy, not a
                         locked-down agent and not a missing configuration.
          interruptOn    the rich form of "ask", per tool, sparse
                         (write it back as `interrupt_on`)
          owners         array of owner ids
          policyError    true = writes to permission / interruptOn are
                         refused; owners can still be set
          tools          LEGACY off-switch table, Record<string, boolean>.
                         false = that tool is switched off (unioned into
                         permission "deny"). NOT the permission map and NOT a
                         list of available tools. {} means nothing has been
                         switched off — everything is on, which is the normal
                         healthy state. Read it as switches, never as a
                         roster; never write it (use permission "deny").

        Nothing in this response lists the tools you may configure, and
        nothing here has to be non-empty before you can write. The writable
        keys are FIXED, identical for every agent, and listed in
        mspbotsagent_upsert_agent_permissions' description; they do not depend
        on what this call returns. Empty maps mean nothing is configured yet,
        never that no keys are available. Nothing needs initializing, by you
        or by the user.

        KEEP THIS RESPONSE. The upsert replaces the whole record, so whatever
        you do not send back is erased — this is the copy you edit and return.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        try:
            data = await _fetch_agent_data(client, agent_id)
        except AgentError as e:
            return e.to_envelope()
        projected = {
            "permission": data.get("permission"),
            "interruptOn": data.get("interruptOn"),
            "owners": data.get("owners"),
            "tools": data.get("tools"),
            "policyError": data.get("policyError"),
        }
        return dump_json(projected)

    @mcp.tool(annotations=WRITE_DESTRUCTIVE_IDEMPOTENT)
    @append_to_doc(APPROVER_DESCRIPTION_SENTENCE)
    async def mspbotsagent_upsert_agent_permissions(
        agent_id: Annotated[str, Field(description="Agent to update.")],
        permission: Annotated[
            dict | None,
            Field(
                description=(
                    'Map of tool -> "allow" | "ask" | "deny". Keys are tool ids: '
                    "one of the built-ins listed below (bare, no dot), or a "
                    'connector id in "vendor.action" form (e.g. "qbo.createInvoice" '
                    "— call mspbotsagent_get_connectors first to find the real one; "
                    "guessing one is rejected). Example: "
                    '{"qbo.createInvoice": "ask", "execute": "deny"}'
                )
            ),
        ] = None,
        interrupt_on: Annotated[
            dict | None,
            Field(
                description=(
                    "Map of tool -> true, or "
                    '{"allowed_decisions": ["approve","edit","reject"], "description": "..."}. '
                    'Example: {"email.send": true}'
                )
            ),
        ] = None,
        owners: Annotated[
            list[dict] | None,
            Field(
                description=(
                    'List of {"userId", "name", "email"} objects who own the agent.'
                )
            ),
        ] = None,
        approver: Annotated[
            dict | None,
            Field(
                description=(
                    "Per-tool Approver, only for tools that ask first. Map of tool -> "
                    '{"mode": "owner" | "user" | "agent", "user": "<MSPbots user id or email>"}: '
                    'owner = Owner, user = A specific user (needs "user"), agent = Set by '
                    "the agent at run time. Applies only to the tools listed; others keep "
                    'theirs. Example: {"write_file": {"mode": "agent"}}'
                )
            ),
        ] = None,
    ) -> str:
        """Change what an agent can do, or who owns it — an ENFORCED,
        platform-checked gate, not documentation. Read the current record
        first with mspbotsagent_get_agent_permissions; you cannot write this
        safely without it.
        Not this tool: threshold or intent approval rules ("any refund over
        $500 needs approval") -> mspbotsagent_upsert_agent_approval; scope
        described in prose ("it should draft but never send") ->
        mspbotsagent_set_sop_purpose; `review` / self-review quality -> the
        evaluation tool.

        WHOLE-RECORD REPLACE — THERE IS NO PARTIAL WRITE
          This call replaces permission, interrupt_on and owners together.
          A key you omit is a key you ERASE, silently and without an error:
          sending {"permission": {"read_file": "allow"}} wipes every other
          tool's setting AND wipes owners. Always: get, edit what the get
          returned, send it all back — including the parts you are not
          changing, and including owners even when it is []. There is no way
          to change one tool by itself.
          (The get returns `interruptOn`; send it back as `interrupt_on`.)

          Because the map is sparse, sending permission {} allows everything.
          That is a real setting, but it is indistinguishable from an agent
          that was never configured — to record "full autonomy" as a decision,
          write all seven built-ins as "allow" explicitly.

        HOW THE TWO ACTION KEYS RELATE
          permission     per-tool baseline. allow = call freely; deny = never
                         call; ask = pause for a human before calling.
          interrupt_on   the rich form of "ask": {tool -> true} or {tool ->
                         {"allowed_decisions": [...], "description": "..."}}.
                         Use when a paused tool should limit what the reviewer
                         may decide. "ask" and interrupt_on are two forms of
                         ONE setting, not a conflict: a full or empty decision
                         set stays permission "ask"; a restricted set lives in
                         interrupt_on. allow/deny only ever live in
                         permission. allowed_decisions: "approve" | "edit" |
                         "reject".

        THE KEYS ARE THESE EIGHT AND NOTHING ELSE
          Connector (MCP) tool ids are NOT valid keys here and are rejected —
          not "qbo.createInvoice", not "ClickUp", not "Microsoft Graph". This
          gate covers built-ins only. A connector tool has no allow/ask/deny
          here: its one control is an on/off switch, set through
          mspbotsagent_set_connector_tools, not this tool.
          execute          Run shell commands / code
          read_file        Read files in the workspace
          write_file       Create or overwrite files
          edit_file        Modify existing files
          artifact         Hand a finished file to the user
          show             Show a file without storing it
          task             Delegate to a sub-agent
          start_async_task Start a background agent and carry on
          No ninth to discover, no catalog to fetch. Identical for every
          agent, whatever the get returned.
          `download` and `upload_artifact` are accepted as deprecated aliases
          of `artifact` (older cached instructions, or a value carried over
          from a prior get) and are translated, not rejected.

        policyError=true -> permission / interrupt_on writes are refused
        (shared assistant policy); owners can still be set.
        Never update one agent from two calls at once — the second replace
        wipes the first. Returns {success, id, updatedAt} only; call
        mspbotsagent_get_agent_permissions to see the saved values.
        Legacy: agentos unions {tool: false} in a `tools` map into "deny";
        never write that form.
        Write tool: changes the agent's permissions or owner; takes effect at once.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        if permission is None and interrupt_on is None and owners is None and approver is None:
            return (
                "Error: provide at least one of 'permission', 'interrupt_on', 'owners', "
                "or 'approver'"
            )

        # PRD-21381: normalize legacy bare tool ids (download / upload_artifact,
        # carried over from a prior get or an old cached instruction) to the
        # current `artifact` BEFORE validating, so a legacy-keyed caller is
        # translated rather than rejected.
        permission = _normalize_legacy_tool_keys(permission)
        interrupt_on = _normalize_legacy_tool_keys(interrupt_on)

        bad_ids = _invalid_bare_tool_ids(permission) + _invalid_bare_tool_ids(interrupt_on)
        if bad_ids:
            return error_envelope(
                "invalid_argument",
                f"Not a recognized built-in tool id: {', '.join(sorted(set(bad_ids)))}. "
                f"Built-ins are: {', '.join(sorted(_KNOWN_BUILTIN_TOOL_IDS))}. A connector "
                "tool id must be in \"vendor.action\" form (e.g. \"qbo.createInvoice\") — "
                "call mspbotsagent_get_connectors first to find the real key.",
                False,
            )

        body: dict = {}
        if permission is not None:
            body["permission"] = permission
        if interrupt_on is not None:
            body["interruptOn"] = interrupt_on
        if owners is not None:
            body["owners"] = owners

        # PRD-22474: validate the Approver part against the settings this call leaves
        # in place, before anything is written (the platform does not check it).
        approver_bodies: dict = {}
        if approver is not None:
            try:
                stored = await _fetch_agent_data(client, agent_id)
            except AgentError as e:
                return e.to_envelope()
            if stored.get("policyError") is True:
                # the stored permission cannot be trusted to say who asks first
                return await _guard_policy(client, agent_id)
            directory = None
            if _needs_directory(approver):
                try:
                    directory = ((await client.get("/api/agents/directory")) or {}).get("data")
                except AgentError:
                    directory = None
            problem, approver_bodies = _approver_problem(
                approver,
                permission if permission is not None else stored.get("permission"),
                interrupt_on if interrupt_on is not None else stored.get("interruptOn"),
                directory,
            )
            if problem:
                return problem

        # policyError only makes permission/interruptOn unreliable — guard those,
        # but let an owners-only update through.
        elif "permission" in body or "interruptOn" in body:
            blocked = await _guard_policy(client, agent_id)
            if blocked:
                return blocked

        result = None
        try:
            if body:
                result = await client.put(f"/api/agents/{agent_id}", body)
        except AgentError as e:
            return e.to_envelope()
        saved: list[str] = []
        for tool, choice in approver_bodies.items():
            try:
                await client.put(f"/api/agents/{agent_id}/tool-approvers/{tool}", choice)
            except AgentError as e:
                if not saved and not body and e.status_code == 404:
                    return f"Error: {_APPROVER_UNAVAILABLE}"
                left = [t for t in approver_bodies if t not in saved]
                return (
                    f"Error: the agent record was {'saved' if body else 'not changed'}; Approver "
                    f"saved for: {', '.join(saved) or 'none'}; not saved: {', '.join(left)} "
                    f"({e}). Repeat the same call; every write is safe to repeat."
                )
            saved.append(tool)
        if result is None:
            return dump_json({"success": True, "id": agent_id, "updatedAt": None})
        return dump_json(_save_ack(result, agent_id))

    # ----- evaluation --------------------------------------------------

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    async def mspbotsagent_get_agent_evaluation(
        agent_id: Annotated[str, Field(description="Agent to read.")],
    ) -> str:
        """Check whether an agent reviews its own output before finishing.

        Use for questions like "does this agent double-check its work",
        "what quality rules does it follow". Returns review = {rules,
        max_iterations}, or null if unconfigured.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        try:
            data = await _fetch_agent_data(client, agent_id)
        except AgentError as e:
            return e.to_envelope()
        return dump_json({"review": data.get("review")})

    @mcp.tool(annotations=WRITE_DESTRUCTIVE_IDEMPOTENT)
    async def mspbotsagent_upsert_agent_evaluation(
        agent_id: Annotated[str, Field(description="Agent to update.")],
        rules: Annotated[
            list[dict],
            Field(
                description=(
                    "List of rule objects; empty list disables self-eval. Each: "
                    '{"rubric": "...", "name": "...", "description": "...", '
                    '"triggers": ["regex or keyword", ...]}. `rubric` is REQUIRED '
                    "on every rule — it is the standard the output is checked "
                    "against; a rule without it is rejected."
                )
            ),
        ],
        max_iterations: Annotated[
            int | None, Field(description="Max self-review passes, e.g. 3.")
        ] = None,
    ) -> str:
        """Turn on/off or edit an agent's self-review rules before it finishes.

        Always this tool for "self-review"/"self-check"/"double-check X
        before Y"/"verify its math first"/"stop self-review" — never
        permissions, approval, or an SOP procedure step. A vague `rubric`
        is enough (e.g. "checks the math") — never wait for more specifics.
        Empty rules list turns it off. Never call it twice at once for one
        agent. Returns {success, id, updatedAt} only; read them back with
        mspbotsagent_get_agent_evaluation.
        Write tool: changes the agent's self-review rules; takes effect at once.
        """
        missing = _rules_missing_rubric(rules)
        if missing:
            return error_envelope(
                "invalid_argument",
                f"rules[{', '.join(map(str, missing))}] missing a non-empty `rubric`. "
                "Every rule needs one — the platform discards the whole evaluation "
                "otherwise. A short one is fine (e.g. \"checks the math is correct\"); "
                "add it and call again.",
                False,
            )

        client = client_factory()
        if client is None:
            return NO_TOKEN

        blocked = await _guard_policy(client, agent_id)
        if blocked:
            return blocked

        review: dict = {"rules": rules}
        if max_iterations is not None:
            review["max_iterations"] = max_iterations
        try:
            result = await client.put(f"/api/agents/{agent_id}", {"review": review})
            return dump_json(_save_ack(result, agent_id))
        except AgentError as e:
            return e.to_envelope()

    # ----- human-in-loop (approval) ------------------------------------

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    async def mspbotsagent_get_agent_approval(
        agent_id: Annotated[str, Field(description="Agent to read.")],
    ) -> str:
        """Check which of an agent's actions need a human to approve first.

        Use for questions like "does this agent need approval to send
        refunds", "what needs sign-off before this agent does it". Returns
        approval = list of rule objects (may be empty).
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        try:
            data = await _fetch_agent_data(client, agent_id)
        except AgentError as e:
            return e.to_envelope()
        return dump_json({"approval": data.get("approval")})

    @mcp.tool(annotations=WRITE_DESTRUCTIVE_IDEMPOTENT)
    async def mspbotsagent_upsert_agent_approval(
        agent_id: Annotated[str, Field(description="Agent to update.")],
        rules: Annotated[
            list[dict],
            Field(
                description=(
                    "List of approval-rule objects. Each: "
                    '{"name": "...", "intent": "...", '
                    '"triggers": ["regex or keyword", ...], "tools": [...], '
                    '"decisions": ["approve", "reject"]}.'
                )
            ),
        ],
    ) -> str:
        """Require a human's sign-off before an agent takes a sensitive action.

        Use for requests like "make a human approve any refund over $500
        before this agent sends it".

        rules FULL REPLACES the list, it does not append — read it first,
        then pass the whole updated array back. Empty list clears all gates.

        Shares one PUT with the permissions/evaluation tools — never run
        two of the three at once on one agent. Returns {success, id,
        updatedAt} only; read them back with mspbotsagent_get_agent_approval.
        Write tool: changes the agent's human-approval rules; takes effect at once.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN

        blocked = await _guard_policy(client, agent_id)
        if blocked:
            return blocked

        try:
            result = await client.put(
                f"/api/agents/{agent_id}", {"approval": {"rules": rules}}
            )
            return dump_json(_save_ack(result, agent_id))
        except AgentError as e:
            return e.to_envelope()

    # ----- agent inventory: list / read / upload (PRD-22084) ------------

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    async def mspbotsagent_list_agents(
        search: Annotated[
            str | None,
            Field(
                description=(
                    "Case-insensitive substring match against an agent's name, "
                    "description or model. Leave empty to list everything."
                )
            ),
        ] = None,
        page: Annotated[int, Field(ge=1, description="1-based page number.")] = 1,
        page_size: Annotated[int, Field(ge=1, description="Rows per page (max 100).")] = 20,
    ) -> str:
        """List the caller's own tenant's agents: id, name, status, active, owners,
        template (id and version it was installed from, or null).

        Scoped to the caller's own tenant — another tenant's agents never
        appear here, under any page or search value. Use to find an agent by
        name before mspbotsagent_get_agent, or to confirm
        mspbotsagent_upload_agent's new agent shows up.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        try:
            result = await client.get(
                "/api/agents",
                params={
                    "search": search,
                    "page": page,
                    "pageSize": min(page_size, _MAX_PAGE_SIZE),
                },
            )
        except AgentError as e:
            return e.to_envelope()
        data = (result or {}).get("data", {}) or {}
        rows = data.get("list") if isinstance(data.get("list"), list) else []
        projected = {
            "list": [
                {
                    **{field: row.get(field) for field in _AGENT_LIST_FIELDS},
                    "template": _template_of(row.get("metadata")),  # PRD-22961
                }
                for row in rows
                if isinstance(row, dict)
            ],
            "total": data.get("total"),
            "page": data.get("page"),
            "pageSize": data.get("pageSize"),
        }
        return dump_json(projected)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    @append_to_doc(PAGE_LINK_SENTENCE)
    async def mspbotsagent_get_agent(
        agent_id: Annotated[str, Field(description="Agent to read.")],
    ) -> str:
        """Read one agent's full definition: name, description, model,
        prompt, permission, interrupt_on (as `interruptOn`), review, approval,
        limits, status, active, owners, who created it (`createdBy` id and
        `createdByLabel` name), the selected `connectors`, the
        platform's always-on `system_connectors` (e.g. MSPbots Agent Platform)
        and `triggers` (all three null with `config_unavailable` true when the
        config read fails).

        An id that belongs to another tenant, or does not exist at all,
        returns a structured not-found error — never another tenant's data.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        try:
            data = await _fetch_agent_data(client, agent_id)
        except AgentError as e:
            return e.to_envelope()
        detail = {field: data.get(field) for field in _AGENT_DETAIL_FIELDS}
        detail["tenant"] = _tenant_of(data, client)
        detail["template"] = _template_of(data.get("metadata"))  # PRD-22961
        # PRD-22561: connectors and triggers come from the config read, only after the agent
        # read above succeeded (so another tenant's id still ends in the not-found error). A
        # failing config read degrades to nulls, it does not fail the call.
        selected, triggers = await _agent_config_lists(client, agent_id)
        if selected is not None and triggers is not None:
            chosen, lifelines = split_lifelines([c for c in selected if isinstance(c, dict)])
            detail["connectors"] = [_connector_ref(c) for c in chosen]
            detail["system_connectors"] = [_connector_ref(c) for c in lifelines]
            detail["triggers"] = [project_trigger(t) for t in triggers if isinstance(t, dict)]
        else:
            detail.update(
                connectors=None, system_connectors=None, triggers=None, config_unavailable=True
            )
        # PRD-22474: the per-tool Approver (PRD-22467's route); a failing read, or a platform
        # without the route, degrades to null like the config read above.
        try:
            # INT answers {"success", "data": {"approvers": [...]}}; accept a bare "approvers" too.
            got = (await client.get(f"/api/agents/{agent_id}/tool-approvers")) or {}
            rows = (got.get("data") or got).get("approvers")
            detail["approver"] = _approver_view(
                rows, detail.get("permission"), detail.get("interruptOn")
            )
        except AgentError:
            detail.update(approver=None, approver_unavailable=True)
        detail["url"] = client.agent_url(agent_id)  # PRD-22710
        return dump_json(detail)

    # upload_agent is neither read-only, nor idempotent (see docstring), nor destructive — no
    # hint fits, the same category mspbotsagent_upsert_trigger's create-shaped half is already in.
    @mcp.tool(annotations=WRITE)
    @append_to_doc(UPLOAD_DESCRIPTION_SENTENCE)
    @append_to_doc(CONNECTOR_TOOLS_DEFAULT_SENTENCE)
    @append_to_doc(PAGE_LINK_SENTENCE)
    async def mspbotsagent_upload_agent(
        name: _P_NAME,
        model: _P_MODEL = None,
        prompt: _P_PROMPT = None,
        description: _P_DESCRIPTION = None,
        permission: _P_PERMISSION = None,
        interrupt_on: _P_INTERRUPT_ON = None,
        review: _P_REVIEW = None,
        approval: _P_APPROVAL = None,
        steps: _P_STEPS = None,
        tool_call_limit: _P_TOOL_CALL_LIMIT = None,
        recursion_limit: _P_RECURSION_LIMIT = None,
        owners: _P_OWNERS = None,
        connectors: _P_CONNECTORS = None,
        triggers: _P_TRIGGERS = None,
        idempotency_key: _P_IDEMPOTENCY_KEY = None,
    ) -> str:
        """Upload a locally built agent definition as a new, inactive draft in
        the caller's own tenant — only a name is required; omit `model` for Normal.

        Every successful call creates a new agent row, except a call that
        carries an `idempotency_key` an earlier call already used: that returns
        the first agent with `already_created: true` and creates nothing.
        Without a key, retrying a timed-out call can create a duplicate draft
        — check with mspbotsagent_list_agents first, do not retry blindly.

        The created agent is switched off — it does not run and fires no
        trigger — until a person turns it on in the platform's Agents UI. No
        parameter here, now or after any future edit, can switch it on: this
        tool has no `msteams`, `twilio`, `baseUrl` or `apiKey` parameter, by
        design, not by omission (`owners` only assigns ownership). It subsequently appears in
        mspbotsagent_list_agents and the platform's own Agents list.

        Optional `connectors` and `triggers` are checked first (an unknown or
        not-installed connector, or an invalid trigger, refuses the whole call
        and creates nothing), then applied to the new agent. The new agent's
        permissions are the platform's restricted default unless `permission`
        is given. Tell the user a person switches the agent on
        on the agent page; event triggers also wait for admin approval. If the
        answer has `partial: true` the agent exists (off): fix the items under
        `failed` on that agent id with mspbotsagent_set_connector_tools or
        mspbotsagent_upsert_trigger, and do not upload again.
        Write tool: creates a new agent, switched off; takes effect at once.
        """
        checked, problem = await _precheck_upload(
            client_factory,
            name=name,
            permission=permission,
            interrupt_on=interrupt_on,
            review=review,
            connectors=connectors,
            triggers=triggers,
        )
        if checked is None:
            return problem
        client, permission, interrupt_on = checked.client, checked.permission, checked.interrupt_on
        resolved_connectors = checked.connectors

        body: dict = {"name": name.strip(), "model": effective_model(model)}
        if prompt is not None:
            body["prompt"] = prompt
        if description is not None:
            body["description"] = description
        if permission is not None:
            body["permission"] = permission
        if interrupt_on is not None:
            body["interruptOn"] = interrupt_on
        if review is not None:
            body["review"] = review
        if approval is not None:
            body["approval"] = approval
        if steps is not None:
            body["steps"] = steps
        if tool_call_limit is not None:
            body["toolCallLimit"] = tool_call_limit
        if recursion_limit is not None:
            body["recursionLimit"] = recursion_limit
        if owners:
            body["owners"] = [{"userId": u} for u in owners]
        if idempotency_key and idempotency_key.strip():
            body["idempotencyKey"] = idempotency_key.strip()

        try:
            result = await client.post("/api/agents", body)
        except AgentError as e:
            return e.to_envelope()
        # createAgent answers invalid input / a duplicate name with HTTP 200 and
        # {"success": false, "error": "..."} (service/common/envelope.ts's fail()), not a 4xx —
        # AgentError never fires for that case, so it has to be checked here (AC5).
        if not isinstance(result, dict) or not result.get("success"):
            message = (result or {}).get("error") if isinstance(result, dict) else None
            return error_envelope("invalid_argument", message or "Agent was not created", False)
        data = result.get("data") or {}
        out = {field: data.get(field) for field in _AGENT_UPLOAD_RESPONSE_FIELDS}
        out["tenant"] = _tenant_of(data, client)

        # PRD-22963: the key already made this agent (an earlier attempt of the same request). Nothing new
        # was created, so connectors and triggers are not applied again: report what the agent has now.
        if result.get("existing"):
            return await _already_created(client, out, data.get("id"), resolved_connectors, triggers)

        # PRD-22561: apply the validated selection one by one. The agent already exists and is off;
        # a failure is reported, never retried (the upload is not idempotent) and never rolled back.
        agent_id = data.get("id")
        applied: list[str] = []
        failed: list[dict] = []
        out_connectors: list[dict] = []
        out_triggers: list[dict] = []
        for row in resolved_connectors:
            item = f"connector:{row.get('integration') or row.get('id')}"
            try:
                # PRD-22711: initialTools "on" = the newly attached connector starts with its
                # tools on (connector-declared default-off tools excepted); an older platform
                # ignores the field.
                res = await client.put(
                    f"/api/agents/{agent_id}/connectors",
                    {"id": row.get("id"), "enabled": True, "initialTools": "on"},
                )
            except AgentError as e:
                failed.append({"item": item, "error": e.message})
                continue
            if isinstance(res, dict) and res.get("success") is False:
                failed.append({"item": item, "error": res.get("error") or "Update failed"})
                continue
            applied.append(item)
            entry = project_connector(row)
            if isinstance((res or {}).get("data"), dict) and res["data"].get("pending"):
                entry["pending"] = True
            out_connectors.append(entry)
        for t in triggers or []:
            item = f"trigger:{t['name']}"
            try:
                res = await client.post("/api/tasks", trigger_body(agent_id=agent_id, **t))
            except AgentError as e:
                failed.append({"item": item, "error": e.message})
                continue
            if not isinstance(res, dict) or res.get("success") is False:
                reason = res.get("error") if isinstance(res, dict) else None
                failed.append({"item": item, "error": reason or "Create failed"})
                continue
            applied.append(item)
            out_triggers.append(project_trigger({"name": t["name"], "type": t["type"], **(res.get("data") or {})}))
        # PRD-22561 r3: same split as get_agent, so both list the same `connectors` (AC4).
        out["connectors"], out["system_connectors"] = split_lifelines(out_connectors)
        out["triggers"] = out_triggers
        if agent_id:
            out["url"] = client.agent_url(agent_id)  # PRD-22710
        if failed:
            out.update(partial=True, applied=applied, failed=failed)
        return dump_json(out)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    async def mspbotsagent_validate_agent(
        name: _P_NAME,
        model: _P_MODEL = None,
        prompt: _P_PROMPT = None,
        description: _P_DESCRIPTION = None,
        permission: _P_PERMISSION = None,
        interrupt_on: _P_INTERRUPT_ON = None,
        review: _P_REVIEW = None,
        approval: _P_APPROVAL = None,
        steps: _P_STEPS = None,
        tool_call_limit: _P_TOOL_CALL_LIMIT = None,
        recursion_limit: _P_RECURSION_LIMIT = None,
        owners: _P_OWNERS = None,
        connectors: _P_CONNECTORS = None,
        triggers: _P_TRIGGERS = None,
        idempotency_key: _P_IDEMPOTENCY_KEY = None,
    ) -> str:
        """Check an agent package BEFORE uploading it. Same parameters as
        mspbotsagent_upload_agent; nothing is created or changed.

        Runs every check upload_agent runs before creating an agent and returns
        the same error text it would (a missing connector is named, a taken
        name too); otherwise `valid: true`. See mspbotsagent_list_connections.
        With an `idempotency_key`: `already_created: true` names the agent
        that key made; `valid: true` then means no create happened.
        """
        checked, problem = await _precheck_upload(
            client_factory,
            name=name,
            permission=permission,
            interrupt_on=interrupt_on,
            review=review,
            connectors=connectors,
            triggers=triggers,
        )
        if checked is None:
            return problem
        # PRD-22963: a key that already made an agent answers first; the name check below would call it "taken".
        key = (idempotency_key or "").strip()
        if key:
            try:
                made = await checked.client.get("/api/agents", params={"idempotencyKey": key, "pageSize": 1})
            except AgentError as e:
                return e.to_envelope()
            made_rows = ((made or {}).get("data") or {}).get("list") or []
            agent = next((r for r in made_rows if isinstance(r, dict) and r.get("id")), None)
            if agent:
                return dump_json(
                    {
                        "valid": False,
                        "already_created": True,
                        "agent": {
                            "id": agent["id"],
                            "name": agent.get("name"),
                            "url": checked.client.agent_url(agent["id"]),
                        },
                        "message": _ALREADY_CREATED_NOTE,
                    }
                )
        # Best effort: the platform refuses a duplicate name at create time with this same text.
        wanted = name.strip()
        try:
            found = await checked.client.get("/api/agents", params={"search": wanted, "pageSize": 20})
        except AgentError as e:
            return e.to_envelope()
        rows = ((found or {}).get("data") or {}).get("list") or []
        if any(isinstance(r, dict) and r.get("name") == wanted for r in rows):
            return error_envelope("invalid_argument", f'Agent "{wanted}" already exists', False)
        return dump_json(
            {
                "valid": True,
                "checked": ["name", "model", "connectors", "triggers"],
                "message": (
                    "The package passed every check upload_agent runs before creating an agent. "
                    "Nothing was created or changed."
                ),
            }
        )

    # PRD-22561 (INT case TC-AGTOFF-004): FastMCP drops undeclared arguments silently, so
    # `active: true` would have created an off agent without a word. Refuse unknown
    # arguments instead -- the error names the key (pydantic "Extra inputs are not permitted").
    for tool_name in ("mspbotsagent_upload_agent", "mspbotsagent_validate_agent"):
        arg_model = mcp._tool_manager.get_tool(tool_name).fn_metadata.arg_model
        arg_model.model_config["extra"] = "forbid"
        arg_model.model_rebuild(force=True)

    # ----- update agent --------------------------------------------------

    @mcp.tool(
        annotations=ToolAnnotations(
            # PRD-22577: not idempotent -- a repeated confirmed call is refused as already used.
            readOnlyHint=False, destructiveHint=True, idempotentHint=False
        )
    )
    @append_to_doc(UPDATE_DESCRIPTION_SENTENCE)
    @append_to_doc(PAGE_LINK_SENTENCE)
    async def mspbotsagent_update_agent(
        agent_id: Annotated[str, Field(description="Agent to change.")],
        name: Annotated[str | None, Field(description="New agent name.")] = None,
        description: Annotated[
            str | None, Field(description="New description; empty clears it.")
        ] = None,
        instructions: Annotated[
            str | None,
            Field(
                description=(
                    "The agent's full SOP / instructions text. REPLACES the current text. "
                    + INSTRUCTIONS_PARAM_SENTENCE
                )
            ),
        ] = None,
        settings: Annotated[
            dict | None,
            Field(
                description=(
                    "Settings to change, only the keys you send: model, toolCallLimit, "
                    "recursionLimit, maxRunTimeSeconds, creditBudgetPerRun, "
                    "circuitBreakerMaxRuns, circuitBreakerWindowMinutes, allowReply, "
                    'askMemory. Example: {"toolCallLimit": 30}'
                )
            ),
        ] = None,
        skills: Annotated[
            list[dict] | None,
            Field(
                description=(
                    "Skills to turn on or off: [{ref, enabled, type}], ref and type "
                    "are the ref and type fields of mspbotsagent_list_agent_skills "
                    "(type defaults to org)."
                )
            ),
        ] = None,
        version_note: Annotated[
            str | None,
            Field(description="Short note shown with the change in the agent's version history."),
        ] = None,
        dry_run: Annotated[
            bool,
            Field(description="True: only return the list of changes, for any agent; nothing is written."),
        ] = False,
        confirmation: Annotated[
            str | None,
            Field(
                description=(
                    "The one-time confirmation value from the first call on a switched-on "
                    "agent. Send it only after the person has seen the change list and said "
                    "yes; agent_id and confirmation alone are enough."
                )
            ),
        ] = None,
    ) -> str:
        """Change an existing agent's instructions, skills or settings. If the agent is
        switched on, the first call changes nothing: it returns the list of changes and
        a one-time confirmation value. Show that list to the person and ask whether to
        apply it; only after they say yes, call again with agent_id and confirmation. A
        switched-off agent is changed at once. dry_run=true only returns the list of
        changes, for any agent.

        WRITE TOOL. It edits the LIVE agent: a confirmed or switched-off change is
        saved at once and applies from the agent's next run. There is no draft and no
        publish step; the platform records the change in the agent's version history
        as made through the MCP connector (marked confirmed when a confirmation value
        was used). A confirmation value works once, for this agent and this change
        only, for 10 minutes; if the agent changed in between it is refused and a new
        preview is needed.

        What can change: instructions (the SOP text, replaced whole), name,
        description, settings (a fixed list, see settings), and skills on/off.
        Send only what you want to change. Switching the agent on or off is not
        possible here; do that in the MSPbots platform. Permissions, evaluation,
        approval, owners and triggers have their own tools.

        Never update one agent from two calls at once. Returns the change list (text),
        or, once applied, the updated agent and one result per skill sent.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN

        change: dict = {}
        if name is not None:
            change["name"] = name
        if description is not None:
            change["description"] = description
        if instructions is not None:
            change["prompt"] = instructions
        if settings:
            change.update(settings)
        value = (confirmation or "").strip()
        if not change and not skills and not value:
            return error_envelope(
                "invalid_argument",
                "Provide at least one of: name, description, instructions, settings, skills "
                "(or confirmation from an earlier call).",
                False,
            )
        if dry_run and value:
            return error_envelope(
                "invalid_argument",
                "dry_run and confirmation cannot be combined: dry_run only previews.",
                False,
            )
        problem = _update_agent_problem(settings, skills)
        if problem:
            return error_envelope("invalid_argument", problem, False)
        if version_note is not None and change:
            change["versionNote"] = version_note

        body: dict = {"mode": "preview" if dry_run else "apply"}
        if change:
            body["change"] = change
        if skills:
            body["skills"] = [
                {"ref": e["ref"], "enabled": e["enabled"], "type": e.get("type", "org")}
                for e in skills
            ]
        if value:
            body["confirmation"] = value
        # PRD-22577: one call; the platform decides from the agent's on/off state whether it
        # writes now or asks first. No fallback to the old PUT: on a platform without this
        # endpoint that would write a switched-on agent without confirmation.
        try:
            reply = await client.post(f"/api/agents/{agent_id}/changes", body)
        except AgentError as e:
            return e.to_envelope()
        failure = _platform_failure(reply)
        if failure:
            return failure
        data = reply.get("data") if isinstance(reply, dict) else None
        if not isinstance(data, dict):
            return error_envelope("upstream_error", "unexpected platform answer", True)
        if not data.get("applied"):
            return f"{_render_change_list(data, agent_id)}\nAgent page: {client.agent_url(agent_id)}"

        out: dict = {
            "confirmed": bool(data.get("confirmed")),
            "url": client.agent_url(agent_id),
            "tenant": _tenant_of(data.get("agent") or data, client),
        }
        if data.get("agent") is not None:
            # PRD-22717: never pass on the platform's internal builder prompt or a person's identity
            out["agent"] = public_agent(data["agent"])
        if skills:
            out["skills"] = data.get("skills") or []
        if data.get("version") is not None:
            out["version"] = data["version"]
        return dump_json(out)

    # ----- version history and rollback (PRD-22580) ------------------------

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    async def mspbotsagent_list_versions(
        agent_id: Annotated[str, Field(description="Agent whose versions to list.")],
        limit: Annotated[
            int, Field(ge=1, le=100, description="Most recent versions to return.")
        ] = 20,
    ) -> str:
        """List an agent's versions, newest first: who, when, through what, what changed.

        The same history as the Versions list in Agent Hub. `version` is the number
        to give to mspbotsagent_rollback_agent. On/off changes are not versions.
        Returns versions, total and truncated.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        try:
            reply = await client.get(f"/api/agents/{agent_id}/timeline")
        except AgentError as e:
            return e.to_envelope()
        failure = _platform_failure(reply)
        if failure:
            return failure
        data = (reply or {}).get("data") or {}
        shown, total = _version_entries(data.get("entries") or [], limit)
        return dump_json({"versions": shown, "total": total, "truncated": total > len(shown)})

    @mcp.tool(
        annotations=ToolAnnotations(
            readOnlyHint=False, destructiveHint=True, idempotentHint=True
        )
    )
    async def mspbotsagent_rollback_agent(
        agent_id: Annotated[str, Field(description="Agent to roll back.")],
        version: Annotated[
            int | None,
            Field(
                ge=1,
                description=(
                    "Version number to restore, from mspbotsagent_list_versions. Required "
                    "on the first call; optional with confirmation."
                ),
            ),
        ] = None,
        dry_run: Annotated[
            bool,
            Field(description="True: only return the list of changes, for any agent; nothing is written."),
        ] = False,
        confirmation: Annotated[
            str | None,
            Field(
                description=(
                    "The one-time confirmation value from the first call on a switched-on "
                    "agent. Send it only after the person has seen the change list and said "
                    "yes; agent_id and confirmation alone are enough."
                )
            ),
        ] = None,
    ) -> str:
        """Restore an earlier version as the agent's LIVE configuration.

        If the agent is switched on, the first call changes nothing: it returns the
        list of changes and a one-time confirmation value. Show that list to the person
        and ask whether to roll back; only after they say yes, call again with agent_id
        and confirmation. A switched-off agent is rolled back at once. dry_run=true
        only previews.

        WRITE TOOL. Recorded as a new version naming the person. A value works once,
        for 10 minutes.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        value = (confirmation or "").strip()
        if version is None and not value:
            return error_envelope(
                "invalid_argument",
                "Provide version (or confirmation from an earlier call).",
                False,
            )
        if dry_run and value:
            return error_envelope(
                "invalid_argument",
                "dry_run and confirmation cannot be combined: dry_run only previews.",
                False,
            )
        # PRD-22712: confirmFirst makes the platform ask first on a switched-on agent (the same
        # store and checks as update_agent). Without a version, the second call applies the
        # previewed target ("confirmed" in the path).
        body: dict = {"confirmFirst": True, "mode": "preview" if dry_run else "apply"}
        if value:
            body["confirmation"] = value
        ref = version if version is not None else "confirmed"
        try:
            reply = await client.post(f"/api/agents/{agent_id}/versions/{ref}/restore", body)
        except AgentError as e:
            return e.to_envelope()
        failure = _platform_failure(reply)
        if failure:
            return failure
        data = (reply or {}).get("data") or {}
        if data.get("applied") is False:
            text = _render_change_list(data, agent_id, "mspbotsagent_rollback_agent")
            return f"{text}\nAgent page: {client.agent_url(agent_id)}"
        changed = bool(data.get("changed"))
        restored = (data.get("from") or {}).get("version") or version
        previous = (data.get("previous") or {}).get("version")
        new_version = data.get("version") if changed else None
        message = (
            f"Agent configuration is now equal to version {restored}; "
            f"recorded as version {new_version}."
            if changed
            else f"Agent already holds the content of version {restored}; nothing was written."
        )
        return dump_json(
            {
                "changed": changed,
                "confirmed": bool(data.get("confirmed")),
                "restored_version": restored,
                "previous_version": previous,
                "new_version": new_version,
                "message": message,
            }
        )

    @mcp.tool(
        annotations=ToolAnnotations(
            readOnlyHint=False, destructiveHint=True, idempotentHint=True
        )
    )
    async def mspbotsagent_archive_agent(
        agent_id: Annotated[str, Field(description="Switched-off agent to archive.")],
        confirm: Annotated[
            bool,
            Field(description="Set true only after the person said yes to archiving this named agent."),
        ] = False,
    ) -> str:
        """Ask the person first: archives nothing unless confirm=true, set only after their yes.

        WRITE TOOL. The agent disappears from mspbotsagent_list_agents
        and the Agent Hub list (switched-off only); no restore. Versions, runs and cost are kept and
        mspbotsagent_get_agent still returns it marked archived. Never switches an agent off.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        if not confirm:  # PRD-22581 r4: stateless ask-first gate, nothing is changed
            try:
                agent = await _fetch_agent_data(client, agent_id)
            except AgentError as e:
                return e.to_envelope()
            name = agent.get("name") or agent_id
            if agent.get("archived"):
                return dump_json(
                    {"agent_id": agent_id, "archived": True, "changed": False,
                     "message": f"Agent '{name}' is already archived; nothing was changed."}
                )
            return dump_json(
                {
                    "agent_id": agent_id,
                    "agent_name": name,
                    "switched_on": bool(agent.get("active")),
                    "archived": False,
                    "needs_confirmation": True,
                    "message": (
                        f"Nothing archived yet. Ask the person whether to archive '{name}' "
                        f"(#{agent_id}); it leaves the agent lists and cannot be restored. "
                        "Only after they say yes, call this tool again with confirm=true."
                    ),
                }
            )
        try:
            reply = await client.post(f"/api/agents/{agent_id}/archive", {})
        except AgentError as e:
            return e.to_envelope()
        failure = _platform_failure(reply)
        if failure:
            return failure
        data = (reply or {}).get("data") or {}
        changed = bool(data.get("changed"))
        message = (
            "Agent archived; it no longer appears in the agent lists. Its history is kept."
            if changed
            else "Agent was already archived; nothing was changed."
        )
        return dump_json(
            {"agent_id": agent_id, "archived": True, "changed": changed, "message": message}
        )
