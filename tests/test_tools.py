"""tools/list snapshot + error-envelope mapping tests.

No network calls: tool enumeration goes through FastMCP's in-process
list_tools(), and the error-code mapping is tested directly against
AgentError, independent of any real HTTP request.
"""

import pytest
from mcp.server.fastmcp import FastMCP

from mspbots_agent_mcp.api_client import AgentError
from mspbots_agent_mcp.config import Settings
from mspbots_agent_mcp.server import create_mcp_server
from mspbots_agent_mcp.tools.agents import (
    _invalid_bare_tool_ids,
    _normalize_legacy_tool_keys,
    _update_agent_problem,
)

# name -> (required params, expected annotation hint set to True)
EXPECTED_TOOLS = {
    # connectors
    "mspbotsagent_get_connectors": (set(), {"readOnlyHint"}),
    # PRD-22579
    "mspbotsagent_list_connections": (set(), {"readOnlyHint"}),
    "mspbotsagent_list_skills": (set(), {"readOnlyHint"}),
    # PRD-22961
    "mspbotsagent_list_templates": (set(), {"readOnlyHint"}),
    "mspbotsagent_get_template": ({"template_id"}, {"readOnlyHint"}),
    "mspbotsagent_validate_agent": ({"name"}, {"readOnlyHint"}),
    "mspbotsagent_list_connector_tools": (
        {"agent_id", "capability_id"},
        {"readOnlyHint"},
    ),
    "mspbotsagent_set_connector_tools": (
        {"agent_id", "capability_id", "tools", "enabled"},
        {"destructiveHint", "idempotentHint"},
    ),
    # PRD-22718: calls one read-only connector tool through the agent's own connection
    "mspbotsagent_try_connector_tool": (
        {"agent_id", "capability_id", "tool"},
        {"readOnlyHint"},
    ),
    # usage (PRD-18216)
    "mspbotsagent_get_usage_overview": (set(), {"readOnlyHint"}),
    "mspbotsagent_list_runs": (set(), {"readOnlyHint"}),
    "mspbotsagent_get_run": ({"agent_id", "run_id", "thread_id"}, {"readOnlyHint"}),
    # schedule (PRD-22270) -- exact name, no prefix: interruptOn matches on it
    "schedule_resume": ({"key", "reason"}, {"idempotentHint"}),
    # recipient lists (PRD-22632): get is read-only; propose never saves (the owner confirms in the chat)
    "mspbotsagent_get_notification_recipients": ({"agent_id"}, {"readOnlyHint"}),
    "mspbotsagent_propose_notification_recipients": (
        {"agent_id", "recipient_list", "operation"},
        set(),
    ),
    # teams channel gate (PRD-22059)
    "mspbotsagent_teams_channel_preview": (
        {"team_id", "channel_id", "body"},
        {"readOnlyHint", "idempotentHint"},
    ),
    "mspbotsagent_teams_channel_send": (
        {"team_id", "channel_id", "body"},
        set(),
    ),
    # triggers
    "mspbotsagent_list_triggers": ({"agent_id"}, {"readOnlyHint"}),
    "mspbotsagent_upsert_trigger": (set(), {"destructiveHint"}),
    "mspbotsagent_delete_trigger": ({"task_id"}, {"destructiveHint"}),
    "mspbotsagent_get_trigger_catalog": (set(), {"readOnlyHint"}),
    "mspbotsagent_list_forms": (set(), {"readOnlyHint"}),
    "mspbotsagent_run_trigger": ({"task_id"}, {"destructiveHint"}),
    # PRD-22770: a test turn or the builder conversation; starts a real run, not idempotent
    "mspbotsagent_send_agent_message": ({"agent_id", "message", "mode"}, {"destructiveHint"}),
    # PRD-22393: starts a held-writes rehearsal run (nothing changes outside); with run_id it only reads
    "mspbotsagent_rehearse_agent": ({"agent_id"}, set()),
    # watches (PRD-22433): the agent says what it waits for and ends; the platform
    # checks it with no model call and wakes the agent. Push can create, so no hints.
    "mspbotsagent_push_watch": ({"agent_id", "key", "instructions", "sources"}, {"destructiveHint"}),
    "mspbotsagent_list_watches": ({"agent_id"}, {"readOnlyHint"}),
    "mspbotsagent_cancel_watch": ({"watch_id"}, {"destructiveHint"}),
    "mspbotsagent_send_standard_event": ({"integration", "event"}, {"destructiveHint"}),
    # agent policy: permissions / evaluation / approval
    "mspbotsagent_get_agent_setup": ({"agent_id"}, {"readOnlyHint", "idempotentHint"}),
    "mspbotsagent_get_agent_permissions": ({"agent_id"}, {"readOnlyHint"}),
    "mspbotsagent_upsert_agent_permissions": ({"agent_id"}, {"destructiveHint", "idempotentHint"}),
    "mspbotsagent_get_agent_evaluation": ({"agent_id"}, {"readOnlyHint"}),
    "mspbotsagent_upsert_agent_evaluation": ({"agent_id", "rules"}, {"destructiveHint", "idempotentHint"}),
    # PRD-22577: not idempotent -- a repeated confirmed call is refused as already used.
    "mspbotsagent_update_agent": ({"agent_id"}, {"destructiveHint"}),
    "mspbotsagent_list_versions": ({"agent_id"}, {"readOnlyHint"}),
    # PRD-22712: version is optional on the confirming call (agent_id + confirmation).
    "mspbotsagent_rollback_agent": ({"agent_id"}, {"destructiveHint", "idempotentHint"}),
    "mspbotsagent_archive_agent": ({"agent_id"}, {"destructiveHint", "idempotentHint"}),
    "mspbotsagent_get_agent_approval": ({"agent_id"}, {"readOnlyHint"}),
    "mspbotsagent_upsert_agent_approval": ({"agent_id", "rules"}, {"destructiveHint", "idempotentHint"}),
    # agent inventory: list / read / upload (PRD-22084)
    "mspbotsagent_list_agents": (set(), {"readOnlyHint"}),
    "mspbotsagent_get_agent": ({"agent_id"}, {"readOnlyHint"}),
    "mspbotsagent_upload_agent": ({"name"}, set()),
    # SOP author
    "mspbotsagent_get_sop_name": ({"agent_id"}, {"readOnlyHint"}),
    "mspbotsagent_set_sop_name": ({"agent_id", "value"}, {"destructiveHint", "idempotentHint"}),
    "mspbotsagent_get_sop_source": ({"agent_id"}, {"readOnlyHint"}),
    "mspbotsagent_set_sop_source": ({"agent_id", "value"}, {"destructiveHint", "idempotentHint"}),
    "mspbotsagent_get_sop_purpose": ({"agent_id"}, {"readOnlyHint"}),
    "mspbotsagent_set_sop_purpose": ({"agent_id", "value"}, {"destructiveHint", "idempotentHint"}),
    "mspbotsagent_get_sop_data_sources": ({"agent_id"}, {"readOnlyHint"}),
    "mspbotsagent_set_sop_data_sources": ({"agent_id", "value"}, {"destructiveHint", "idempotentHint"}),
    # procedure — temporarily not registered in sop_author.py, so not externally
    # visible. Restore these entries together with the two @mcp.tool decorators.
    # "mspbotsagent_get_sop_procedure": ({"agent_id"}, {"readOnlyHint"}),
    # "mspbotsagent_set_sop_procedure": ({"agent_id", "value"}, {"idempotentHint"}),
    "mspbotsagent_get_sop_section_visibility": ({"agent_id"}, {"readOnlyHint"}),
    "mspbotsagent_set_sop_section_visibility": ({"agent_id"}, {"destructiveHint", "idempotentHint"}),
    "mspbotsagent_clear_sop_section": (
        {"agent_id", "section"},
        {"destructiveHint", "idempotentHint"},
    ),
    # SOP library (list + synchronous chat)
    "mspbotsagent_list_sops": (set(), {"readOnlyHint"}),
    # chat_with_sop — temporarily not registered in sops.py, so not externally
    # visible. Restore this entry together with the @mcp.tool decorator (and
    # the skipped tests in tests/test_sops.py).
    # "mspbotsagent_chat_with_sop": ({"sop_id", "message"}, set()),
    # Twilio tenant config
    "mspbotsagent_get_agent_twilio_tenant_config": ({"agent_id"}, {"readOnlyHint"}),
    "mspbotsagent_set_agent_twilio_tenant_config": ({"agent_id"}, {"destructiveHint", "idempotentHint"}),
    # skills (PRD-22774): set_agent_skill_enabled stays out; the switch is update_agent's skills field.
    "mspbotsagent_list_agent_skills": ({"agent_id"}, {"readOnlyHint"}),
    "mspbotsagent_get_agent_skill": ({"agent_id", "ref"}, {"readOnlyHint"}),
    "mspbotsagent_create_agent_skill": ({"agent_id"}, set()),
    "mspbotsagent_update_agent_skill_files": ({"agent_id"}, {"destructiveHint", "idempotentHint"}),
    "mspbotsagent_delete_agent_skill": ({"agent_id"}, {"destructiveHint", "idempotentHint"}),
    # subagents (PRD-22855)
    "mspbotsagent_list_subagents": ({"agent_id"}, {"readOnlyHint"}),
    "mspbotsagent_add_subagent": ({"agent_id"}, set()),
    "mspbotsagent_remove_subagent": ({"agent_id"}, {"destructiveHint", "idempotentHint"}),
    # PRD-22853: per-client setup (definitions -> required settings -> rules -> test; rollout read only)
    "mspbotsagent_list_client_setting_definitions": ({"agent_id"}, {"readOnlyHint"}),
    "mspbotsagent_get_required_client_settings": ({"agent_id"}, {"readOnlyHint"}),
    "mspbotsagent_set_required_client_settings": ({"agent_id", "keys"}, {"destructiveHint", "idempotentHint"}),
    "mspbotsagent_get_client_rules": ({"agent_id", "client_id"}, {"readOnlyHint"}),
    "mspbotsagent_set_client_rules": ({"agent_id", "client_id", "base_hash", "sections"}, {"destructiveHint"}),
    "mspbotsagent_list_client_test_items": ({"agent_id"}, {"readOnlyHint"}),
    "mspbotsagent_start_client_test": ({"agent_id", "client_id"}, {"destructiveHint"}),
    "mspbotsagent_get_client_test": ({"agent_id", "client_id"}, {"readOnlyHint"}),
    "mspbotsagent_get_client_rollout": ({"agent_id"}, {"readOnlyHint"}),
}


@pytest.mark.asyncio
async def test_tools_list_snapshot():
    mcp = create_mcp_server(Settings())
    tools = await mcp.list_tools()
    names = {t.name for t in tools}
    assert names == set(EXPECTED_TOOLS), f"unexpected tool set: {names}"

    by_name = {t.name: t for t in tools}
    # These two tools are deliberate exceptions to the SOP's 500-char
    # description guideline (§2.2, a "should" not a hard rule): their
    # docstrings document real, load-bearing usage guidance (trigger types
    # including "manual"; the permission/interrupt_on relationship and
    # decision values — approval moved out to its own tool per PRD-17564)
    # added upstream after this repo's SOP refactor
    # started. Trimming them to fit 500 chars would drop guidance an agent
    # needs to call these tools correctly — confirmed by cross-checking
    # origin/main's content during a rebase conflict.
    # mspbotsagent_clear_sop_section joins this list for the same reason:
    # it's a destructive, irreversible, multi-branch tool (5 section
    # values, each with a different real-world effect, plus the excluded-
    # sections note) where an agent picking the wrong one can't be undone —
    # the per-section effect table is load-bearing, not decorative
    # (PRD-17514, scope narrowed to 5 sections per Leo Yang's later comment).
    # mspbotsagent_set_agent_twilio_tenant_config joins for the same reason:
    # the three-state (omit/null/value) semantics, the system-key rejection
    # (an agent that doesn't know this exists will send a credential key and
    # get a confusing whole-call rejection), and the intake_playbook-not-
    # intake_prompt distinction are each independently load-bearing for
    # calling it correctly (PRD-17557).
    # mspbotsagent_set_sop_section_visibility joins for the same reason:
    # the explicit "show/hide however phrased, in whatever language" intent-
    # matching guidance is the fix for a real tool-selection accuracy problem
    # (an agent reading only "show" as a query verb would misroute to the
    # read-only sibling tool) — verbatim text requested by the user, not
    # decorative.
    # mspbotsagent_get_agent_permissions and mspbotsagent_upsert_agent_permissions
    # (the latter already listed above) both carry the sparse-map / whole-
    # record-replace semantics spelled out in full: permission's missing-key-
    # means-allowed convention, `tools` being a legacy off-switch table (not
    # the permission map, never write it), and the upsert's omit-a-key-and-
    # you-erase-it behavior. These are non-obvious, silent-data-loss traps —
    # trimming them would reintroduce exactly the bug this text documents.
    # mspbotsagent_get_sop_data_sources joins for the same reason: its rows
    # carry connection status, and `connection` is a single value with two
    # separately load-bearing traps — "unavailable" means the gateway status
    # could not be read, NOT disconnected (reporting it as "not connected" is
    # a wrong answer about a working connector), and because agent level wins
    # over org level, `connection` reads only "agent" when both are connected,
    # so the tenant half is only visible in `tenantConnected`. A model that
    # gets the field list without those two rules will confidently misreport
    # whether a data source works. Field semantics per product's spec, 2026-09-08.
    _LONG_DESCRIPTION_EXCEPTIONS = {
        "mspbotsagent_upsert_trigger",
        "mspbotsagent_get_agent_permissions",
        "mspbotsagent_upsert_agent_permissions",
        "mspbotsagent_clear_sop_section",
        "mspbotsagent_set_sop_section_visibility",
        "mspbotsagent_set_agent_twilio_tenant_config",
        "mspbotsagent_get_sop_data_sources",
        # PRD-22774: the confirm-first rule and what each write tool takes are load-bearing, as for update_agent.
        "mspbotsagent_create_agent_skill",
        "mspbotsagent_update_agent_skill_files",
        "mspbotsagent_delete_agent_skill",
        # PRD-22150: states the live-write / next-run / what-can-change / on-off rules (AC2, AC4)
        # that a client shows next to its approval prompt; trimming would drop them.
        "mspbotsagent_update_agent",
        # PRD-22084: the two things an agent must know before calling it are both
        # load-bearing and both cost words -- it is NOT idempotent (a blind retry
        # of a timed-out call leaves a duplicate draft behind), and the agent it
        # creates is off and cannot be switched on from here, by design rather
        # than by omission (that is the card's own acceptance criterion). A
        # client that reads neither either duplicates agents or waits for one to
        # run that never will.
        "mspbotsagent_upload_agent",
        # PRD-22710: the full-definition field list plus the shared page-link sentence.
        "mspbotsagent_get_agent",
        # PRD-22433: the three source kinds (event / read-only query / time), the four
        # per-outcome instructions, and the same-key-replaces rule are each load-bearing
        # for calling it correctly -- an agent that reads none of them pushes a watch with
        # no way to be answered, or piles up duplicates. Same justification as upsert_trigger.
        "mspbotsagent_push_watch",
        # PRD-22762: each already sat at 495-496 characters of load-bearing usage rules
        # (routing, replace-not-append, no concurrent calls); the required one-sentence
        # "Write tool: ...; takes effect at once." notice pushes them past 500.
        "mspbotsagent_set_connector_tools",
        "mspbotsagent_upsert_agent_evaluation",
        "mspbotsagent_upsert_agent_approval",
        "mspbotsagent_set_sop_purpose",
        "mspbotsagent_set_sop_data_sources",
        "schedule_resume",
    }
    # Collected, not asserted one at a time: a bare `assert` inside the loop
    # stops at the first offender and hides the rest, which is how this budget
    # silently went 10 tools over while the suite reported a single failure.
    too_long = []
    for name, (expected_required, expected_hints) in EXPECTED_TOOLS.items():
        tool = by_name[name]
        required = set(tool.inputSchema.get("required", []))
        assert required == expected_required, f"{name}: required={required}"

        description = tool.description or ""
        if name not in _LONG_DESCRIPTION_EXCEPTIONS and len(description) > 500:
            too_long.append(f"{name} ({len(description)})")
        first_line = description.strip().splitlines()[0] if description.strip() else ""
        assert len(first_line) <= 100, f"{name}: first line too long: {first_line!r}"
        assert "API:" not in description, f"{name}: leaked implementation detail"
        assert "GET /" not in description and "POST /" not in description, (
            f"{name}: leaked implementation detail"
        )

        annotations = tool.annotations
        actual_hints = set()
        if annotations is not None:
            for hint in ("readOnlyHint", "destructiveHint", "idempotentHint"):
                if getattr(annotations, hint, None) is True:
                    actual_hints.add(hint)
        assert actual_hints == expected_hints, f"{name}: hints={actual_hints}"

    assert not too_long, "descriptions over 500 chars: " + ", ".join(too_long)


@pytest.mark.asyncio
async def test_tool_descriptions_are_dedented():
    """What ships to a client is the docstring's text, not its indentation.

    FastMCP passes `fn.__doc__` straight through, so without the dedent in
    create_mcp_server every line of every description carries its eight
    leading spaces into tools/list -- ~10% of this server's description
    bytes on every handshake, and it made the 500-char budget above measure
    the file's layout instead of the text.
    """
    import inspect as _inspect

    tools = await create_mcp_server(Settings()).list_tools()
    assert tools
    for tool in tools:
        description = tool.description or ""
        assert description == _inspect.cleandoc(description), f"{tool.name}: description not dedented"


@pytest.mark.asyncio
async def test_service_instructions_present_and_bounded():
    mcp = create_mcp_server(Settings())
    assert mcp.instructions
    # PRD-22469: raised from 1500 to fit the "output for people" rule; PRD-22474: to 4200 for the approver paragraph (about 0.8k).
    # PRD-22855: to 4300 for one sentence on the subagent tools.
    assert len(mcp.instructions) <= 4300


@pytest.mark.parametrize(
    "status_code,expected_code,expected_retryable",
    [
        (0, "upstream_error", True),
        (400, "invalid_argument", False),
        (401, "unauthorized", False),
        (403, "unauthorized", False),
        (404, "not_found", False),
        (422, "invalid_argument", False),
        (429, "rate_limited", True),
        (500, "upstream_error", True),
        (503, "upstream_error", True),
    ],
)
def test_error_envelope_mapping(status_code, expected_code, expected_retryable):
    import json

    err = AgentError(status_code, "boom")
    envelope = json.loads(err.to_envelope())
    assert envelope["error"]["code"] == expected_code
    assert envelope["error"]["retryable"] is expected_retryable
    assert envelope["error"]["message"] == "boom"


@pytest.mark.parametrize(
    "keys,expected_bad",
    [
        ({"execute": "deny"}, []),
        ({"read_file": "ask", "write_file": "allow"}, []),
        ({"qbo.createInvoice": "ask"}, []),
        ({"send_email": "deny"}, ["send_email"]),
        ({"shell.exec": "deny"}, []),  # dotted — assumed to be a real connector id, unverifiable statically
        ({"execute": "deny", "send_message": "ask"}, ["send_message"]),
        ({"artifact": "allow"}, []),
        ({"show": "deny"}, []),
        (None, []),
        ({}, []),
    ],
    ids=[
        "execute-ok",
        "read-write-ok",
        "connector-dotted-ok",
        "unknown-bare-bad",
        "dotted-assumed-ok",
        "mixed-one-bad",
        "artifact-accepted",
        "show-accepted",
        "none-ok",
        "empty-ok",
    ],
)
def test_invalid_bare_tool_ids(keys, expected_bad):
    assert sorted(_invalid_bare_tool_ids(keys)) == sorted(expected_bad)


def test_normalize_legacy_tool_keys():
    """PRD-21381: `download` and the already-retired `upload_artifact` both
    normalize to the current `artifact`; an already-current key wins if both
    are present; non-dict input passes through unchanged."""
    assert _normalize_legacy_tool_keys({"download": "ask"}) == {"artifact": "ask"}
    assert _normalize_legacy_tool_keys({"upload_artifact": "deny"}) == {"artifact": "deny"}
    assert _normalize_legacy_tool_keys({"download": "ask", "artifact": "deny"}) == {"artifact": "deny"}
    assert _normalize_legacy_tool_keys(None) is None
    assert _normalize_legacy_tool_keys("not-a-dict") == "not-a-dict"


@pytest.mark.parametrize(
    "legacy_key",
    ["download", "upload_artifact"],
    ids=["download-accepted", "upload_artifact-accepted"],
)
def test_legacy_tool_keys_pass_validation_after_normalize(legacy_key):
    """PRD-21381 AC4: a bare legacy key, run through the same
    normalize-then-validate sequence mspbotsagent_upsert_agent_permissions
    uses, is accepted (not rejected) and lands on `artifact`."""
    normalized = _normalize_legacy_tool_keys({legacy_key: "ask"})
    assert normalized == {"artifact": "ask"}
    assert _invalid_bare_tool_ids(normalized) == []


@pytest.mark.asyncio
async def test_clear_sop_section_has_real_enum_constraint():
    # SOP §3 (02-dev-phase-SOP.md): enum-shaped params must carry a real JSON
    # Schema `enum`, not just enum values mentioned in prose. section not
    # only affects tool_use accuracy — it's a destructive action, so a
    # client that skips the enum entirely would only find out it guessed
    # wrong after the (irreversible) API call.
    mcp = create_mcp_server(Settings())
    tools = await mcp.list_tools()
    tool = next(t for t in tools if t.name == "mspbotsagent_clear_sop_section")
    section_schema = tool.inputSchema["properties"]["section"]
    assert set(section_schema.get("enum", [])) == {
        "evaluation",
        "humanInLoop",
        "teams",
        "twilio",
        "orgChart",
    }


@pytest.mark.asyncio
async def test_clear_sop_section_rejects_unknown_section_before_calling_api():
    # FastMCP validates `section` against the Literal via pydantic before
    # the tool function ever runs — confirmed here by asserting the stub
    # client's delete() is never reached, and that the rejection names the
    # real enum (not this repo's own {"error": {...}} shape, which only
    # AgentError.to_envelope() produces — pydantic's ToolError is a
    # different, but equally real, structured rejection).
    from mcp.server.fastmcp.exceptions import ToolError

    from mspbots_agent_mcp.tools import sop_author

    captured = {}

    class _StubClient:
        async def delete(self, path):
            captured["called"] = path
            return {"ok": True}

    mcp = FastMCP(name="test")
    sop_author.register(mcp, lambda: _StubClient())
    with pytest.raises(ToolError) as exc_info:
        await mcp.call_tool(
            "mspbotsagent_clear_sop_section", {"agent_id": "a1", "section": "not_a_real_section"}
        )
    assert "evaluation" in str(exc_info.value)
    assert "called" not in captured, "must reject before ever calling the API"


@pytest.mark.asyncio
async def test_set_twilio_tenant_config_omit_null_value_are_distinguishable():
    # The whole point of the _UNSET sentinel default (see twilio_tenant_
    # config.py's module docstring) is that a plain `= None` default
    # couldn't tell "field absent from the call" apart from "field
    # explicitly set to null" — both parse to Python None. Exercise all
    # three states in one call and inspect the exact body sent upstream:
    # omitted keys must not appear at all (not even as None), an explicit
    # null must appear as None, and a real value must appear as itself.
    from mspbots_agent_mcp.tools import twilio_tenant_config

    captured = {}

    class _StubClient:
        async def patch(self, path, json_body):
            captured["path"] = path
            captured["body"] = json_body
            return {"success": True, "data": {"created": False, "twilio": {}}}

    mcp = FastMCP(name="test")
    twilio_tenant_config.register(mcp, lambda: _StubClient())
    await mcp.call_tool(
        "mspbotsagent_set_agent_twilio_tenant_config",
        {"agent_id": "a1", "welcome_greeting": None, "language": "en-US"},
        # idle_seconds, transfer_groups, etc. all omitted — must not appear in body
    )
    body = captured["body"]
    assert captured["path"] == "/api/agents/a1/twilio/tenant-config"
    assert body == {"welcome_greeting": None, "language": "en-US"}
    assert "idle_seconds" not in body
    assert "transfer_groups" not in body


@pytest.mark.asyncio
async def test_set_twilio_tenant_config_rejects_empty_call_before_calling_api():
    from mspbots_agent_mcp.tools import twilio_tenant_config

    captured = {}

    class _StubClient:
        async def patch(self, path, json_body):
            captured["called"] = path
            return {"success": True, "data": {}}

    mcp = FastMCP(name="test")
    twilio_tenant_config.register(mcp, lambda: _StubClient())
    result = await mcp.call_tool("mspbotsagent_set_agent_twilio_tenant_config", {"agent_id": "a1"})
    text = result[0][0].text
    assert "at least one field" in text
    assert "called" not in captured, "must reject before ever calling the API"


@pytest.mark.asyncio
async def test_twilio_voice_params_carry_the_real_preset_table():
    # voice/say_voice are NOT free text — an invented or mismatched id gets
    # the call disconnected by ConversationRelay (per PRD-17557's updated
    # API doc). There's no "list valid voices" tool for an agent to query,
    # so the preset table has to live in these two params' own descriptions
    # to be usable at call time. Guard the load-bearing values (not just
    # prose) against a future edit silently dropping them.
    mcp = create_mcp_server(Settings())
    tools = await mcp.list_tools()
    tool = next(t for t in tools if t.name == "mspbotsagent_set_agent_twilio_tenant_config")
    props = tool.inputSchema["properties"]
    voice_desc = props["voice"]["description"]
    say_voice_desc = props["say_voice"]["description"]

    # one real id per gender, from the actual PRD-17557 preset table
    assert "UgBBYS2sOqTuMpoF3BR0" in voice_desc  # male-young-friendly (default)
    assert "DXFkLCBUTmvXpp2QwZjA" in voice_desc  # female-customer-support (default)
    assert "Polly.Matthew-Generative" in voice_desc
    assert "say_voice" in voice_desc  # tells the caller the two must be paired

    assert "Polly." in say_voice_desc  # the required-prefix format
    assert "voice" in say_voice_desc  # points back at the pairing requirement


@pytest.mark.asyncio
async def test_upsert_agent_evaluation_rejects_rules_without_rubric_before_calling_api():
    # PRD-20168: the platform drops the whole `review` when a rule has no
    # rubric but still answers success, so the read-back was `review: null`.
    from mspbots_agent_mcp.tools import agents

    captured = {}

    class _StubClient:
        async def get(self, path):
            captured["called"] = path
            return {"data": {}}

        async def put(self, path, json_body):
            captured["called"] = path
            return {"success": True}

    mcp = FastMCP(name="test")
    agents.register(mcp, lambda: _StubClient())
    result = await mcp.call_tool(
        "mspbotsagent_upsert_agent_evaluation",
        {
            "agent_id": "a1",
            "rules": [
                {"rubric": "checks the math", "name": "math"},
                {"name": "no rubric", "description": "d", "triggers": ["x"]},
                {"rubric": "   ", "name": "blank"},
            ],
        },
    )
    text = result[0][0].text
    assert "invalid_argument" in text
    assert "rules[1, 2]" in text
    assert "called" not in captured, "must reject before ever calling the API"


@pytest.mark.asyncio
async def test_upsert_agent_evaluation_sends_rules_with_rubric():
    from mspbots_agent_mcp.tools import agents

    captured = {}

    class _StubClient:
        async def get(self, path):
            return {"data": {}}

        async def put(self, path, json_body):
            captured["path"] = path
            captured["body"] = json_body
            return {"success": True}

    mcp = FastMCP(name="test")
    agents.register(mcp, lambda: _StubClient())
    rules = [{"rubric": "checks the math", "name": "math"}]
    await mcp.call_tool(
        "mspbotsagent_upsert_agent_evaluation",
        {"agent_id": "a1", "rules": rules, "max_iterations": 1},
    )
    assert captured["path"] == "/api/agents/a1"
    assert captured["body"] == {"review": {"rules": rules, "max_iterations": 1}}


@pytest.mark.asyncio
async def test_update_agent_is_declared_a_write_tool():
    """PRD-22150 AC1/AC2: clients list it under write/delete tools and say what it does."""
    tools = {t.name: t for t in await create_mcp_server(Settings()).list_tools()}
    tool = tools["mspbotsagent_update_agent"]
    assert tool.annotations.readOnlyHint is False
    assert tool.annotations.destructiveHint is True
    text = (tool.description or "").lower()
    for phrase in ("live agent", "switched on", "next run", "instructions", "skills", "settings"):
        assert phrase in text, phrase
    assert len((tool.description or "").strip().splitlines()[0]) <= 100


@pytest.mark.asyncio
async def test_update_agent_has_no_active_parameter():
    """PRD-22150 AC4: the on/off switch is not reachable from the tool."""
    tools = {t.name: t for t in await create_mcp_server(Settings()).list_tools()}
    schema = tools["mspbotsagent_update_agent"].inputSchema
    assert not {"active", "enabled"} & set(schema["properties"])
    assert _update_agent_problem({"active": False}, None)
    assert _update_agent_problem({"toolCallLimit": 30, "owners": []}, None)
    assert _update_agent_problem({"toolCallLimit": 30, "allowReply": True}, None) is None
    assert _update_agent_problem(None, [{"ref": "s", "enabled": False}]) is None
    assert _update_agent_problem(None, [{"ref": "s"}])


@pytest.mark.asyncio
async def test_prd22711_one_connector_default_sentence_in_three_descriptions_and_readme():
    """PRD-22711 AC6: upload_agent, list_connector_tools and set_connector_tools state the same
    default, the README says it word for word, and the old "records only the exceptions" is gone."""
    from pathlib import Path

    from mspbots_agent_mcp.tools._common import CONNECTOR_TOOLS_DEFAULT_SENTENCE

    tools = {t.name: t for t in await create_mcp_server(Settings()).list_tools()}
    for name in (
        "mspbotsagent_upload_agent",
        "mspbotsagent_list_connector_tools",
        "mspbotsagent_set_connector_tools",
    ):
        description = tools[name].description or ""
        assert CONNECTOR_TOOLS_DEFAULT_SENTENCE in description, name
        assert "only exceptions are recorded" not in description, name
    readme = " ".join((Path(__file__).resolve().parents[1] / "README.md").read_text().split())
    assert CONNECTOR_TOOLS_DEFAULT_SENTENCE in readme
    assert "records only the exceptions" not in readme
