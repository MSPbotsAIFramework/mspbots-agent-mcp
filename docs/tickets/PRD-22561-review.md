# PRD-22561 · Code review

Status: frozen @ c51bc62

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
