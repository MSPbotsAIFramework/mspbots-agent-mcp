# PRD-22705 · Code review

## Round 1 · 2026-12-08 · reviewed 68b2e9b (base e93a92c)
Status: frozen @ 68b2e9b

Verdict: approved

### Findings
1. [suggestion] src/mspbots_agent_mcp/tools/connectors.py:21 — `tool=<name>` with `include_schema=false` also returns the schema; this is the documented design (schema implied), no change needed.
2. [suggestion] src/mspbots_agent_mcp/tools/connectors.py:11 — `serverKey` is dropped from the default reply; it is not needed for reading or flipping a switch, so this matches the design. Mention it in the tool docs only if a caller asks.

Checked: scope matches the tech design (one tool, README, help page, module doc, tests); credentials handling untouched; error envelope `not_found` is structured; README Connector section untouched; no Chinese in the repo; `uv run pytest -q` on the branch: 249 passed, 8 skipped. Base e93a92c is current `main`.
