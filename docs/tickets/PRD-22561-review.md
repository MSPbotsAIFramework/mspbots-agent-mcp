# PRD-22561 · Code review

Status: frozen @ 6c9a84d

## Round 1 · 2026-11-30 · reviewed dev/PRD-22561 70847f3 (base 80e1060)

Verdict: approved

### Findings
1. [suggestion] src/mspbots_agent_mcp/tools/agents.py:927 — the `out_triggers.append(project_trigger({...}))` line is over the usual line length; wrap it for readability.
2. [suggestion] src/mspbots_agent_mcp/tools/agents.py:~890-930 — the apply loop for connectors and triggers could move into `_agent_setup.py` so `upload_agent` stays short; not needed now.

Checked: credentials stay in headers (no new credential parameters); `enabled` / `run` / `active` cannot reach the platform (trigger keys whitelist, covered by tests); connectors and triggers are validated before the agent is created, so a refused upload leaves nothing behind; the unknown-connector error names the connector; `get_agent` reads the config only after the agent read succeeds (tenant isolation kept) and degrades to nulls; `upsert_trigger` refactor to the shared `trigger_body` keeps the same body. Tests: `uv run pytest` 142 passed, 8 skipped. No Chinese text in the repo files.
