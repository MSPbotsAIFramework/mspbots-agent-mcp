# PRD-22561 · Code review

Status: frozen @ ccec520

## Round 1 · 2026-11-30 · reviewed dev/PRD-22561 70847f3 (base 80e1060)

Verdict: approved

### Findings
1. [suggestion] src/mspbots_agent_mcp/tools/agents.py:927 — the `out_triggers.append(project_trigger({...}))` line is over the usual line length; wrap it for readability.
2. [suggestion] src/mspbots_agent_mcp/tools/agents.py:~890-930 — the apply loop for connectors and triggers could move into `_agent_setup.py` so `upload_agent` stays short; not needed now.

Checked: credentials stay in headers (no new credential parameters); `enabled` / `run` / `active` cannot reach the platform (trigger keys whitelist, covered by tests); connectors and triggers are validated before the agent is created, so a refused upload leaves nothing behind; the unknown-connector error names the connector; `get_agent` reads the config only after the agent read succeeds (tenant isolation kept) and degrades to nulls; `upsert_trigger` refactor to the shared `trigger_body` keeps the same body. Tests: `uv run pytest` 142 passed, 8 skipped. No Chinese text in the repo files.

## Round 2 · 2026-11-30 · reviewed dev/PRD-22561 c51bc62 (base 674ce73, delta since the merged round 1)

Verdict: approved

### Findings
1. [suggestion] src/mspbots_agent_mcp/tools/agents.py:933 — the fix reaches into FastMCP's private `_tool_manager` / `fn_metadata.arg_model`; it works on the pinned version and is covered by a test, but a version bump may break it. A public hook, if the library gains one, would be safer.

Checked: the delta is one block that sets `extra=forbid` on the upload_agent argument model and one test; a top-level `active: true` is now refused with an error naming the key and nothing is written (test asserts no writes); other tools are untouched; round 1 behaviour unchanged. Self-test record (docs/tickets/PRD-22561-r2.md) lists the failed case TC-AGTOFF-014 (platform default connector, not caused by this MCP) and two blocked cases with reasons; the case file was not loosened. Tests: `uv run pytest` 143 passed, 8 skipped. No Chinese text in src or README.

## Round 3 · 2026-11-30 · reviewed dev/PRD-22561 8efc871 (base d4aab6d, code commit ff03a0d)

Verdict: approved

### Findings
1. [suggestion] src/mspbots_agent_mcp/tools/agents.py:937 — the upload response's `system_connectors` only carries lifelines the builder named in `connectors`, so it is normally `[]` while get_agent lists MSPbots Agent Platform there. AC4 compares `connectors` only and holds; the dev leg recorded this in r3 Self-test. Saying so in the upload_agent docstring would avoid surprise.
2. [suggestion] src/mspbots_agent_mcp/tools/_agent_setup.py:119 — `PLATFORM_LIFELINES` is a hand-kept mirror of mb-platform-agent `SYSTEM_INJECTED_INTEGRATIONS`; a new platform lifeline shows under `connectors` until this set is updated (design option A, risk accepted and commented in code).

Checked: previous rounds had no must-fix, nothing to verify under Fixes. The delta since main d4aab6d is one code commit (ff03a0d): `split_lifelines` matches `integration` case-insensitively; get_agent splits the config's selected rows into `connectors` (chosen) and `system_connectors` (lifelines), and the degraded path sets all three of connectors, system_connectors, triggers to null with `config_unavailable` true; the config read still happens only after the agent read succeeds, so tenant isolation is unchanged; the upload response uses the same split. The change is additive (`connectors` keeps its shape). No new calls, writes, headers or credential handling. Tests: new `test_get_agent_keeps_platform_lifelines_out_of_connectors` (TC-AGTOFF-024) covers mixed case, lifeline-only and degraded paths; two exact-match assertions in `tests/test_agents.py` gained the additive field (not a loosened check). `uv run pytest`: 147 passed, 8 skipped. No Chinese text in src, tests, README or this record. README Connector section: differs from the skill reference only in the free/pricing wording removed on main by a person (3b13393, before this ticket); this branch changed only the get_agent tool row, so it is not a finding for this ticket.

## Round 4 · 2026-12-04 · reviewed dev/PRD-22561 ccec520 (base main fa5dc49, from the r4 Handoff)

Verdict: approved

### Findings
1. [suggestion] docs/tickets/PRD-22561-r4.md:108 — `gitleaks detect` was not run (not installed on dev01). The delta is docs only; a manual scan of the r4 doc and the ledger for tokens, keys and passwords found none, so no secret is at risk this round. Installing gitleaks on dev01 would close the gap for code rounds.

Checked: `fa5dc49...ccec520` touches `docs/tickets/` only (PRD-22561-r4.md new, one "Superseded by" line in PRD-22561-r3.md, ledger results); no change under `src/`, `tests/`, `README.md` or `pyproject.toml`, so the MCP checklist items on tools, headers and tests carry over from round 3 unchanged (code still at ff03a0d, contained in main via 5f2e1ba). The ledger validates (`ticket_store.py validate`: 25 cases), all 25 `pass`; the five r4 cases (TC-AGTOFF-007, 009, 010, 014, 025) carry dated INT evidence on the deployed build (main fa5dc49, INT job e62babecbd10) with agent ids and tool output as returned, and no expectation was loosened (the r4 doc says only `result`, `evidence`, `notes`, `reason` and the 014 precondition changed; the diff agrees). The r3 doc gained only its "Superseded by" line. No Chinese text in the r4 doc, the ledger or this record. The README Connector wording deviation is pre-existing on main (3b13393) and not touched here.

