# PRD-22580 · Code review

Status: frozen @ 25de63a

## Round 1 · 2026-12-01 · reviewed dev/PRD-22580 @ 25de63a (base 20f9a09)

Verdict: approved

### Findings
1. [suggestion] src/mspbots_agent_mcp/tools/agents.py:1146 — list_versions reads the whole timeline and slices locally; fine for now, revisit if histories get very large.
2. [suggestion] src/mspbots_agent_mcp/tools/agents.py:1171 — the 409 refusals of the restore route reach the client as invalid_argument with the platform text kept; a dedicated conflict code could help clients later.

Checked: tool names, params and annotations match the tech design (list_versions readOnlyHint; rollback_agent destructiveHint, idempotentHint); no credential handling or shared state added; no Chinese in the diff; README rows added; tests added and registry updated; full suite re-run on the branch: 155 passed, 8 skipped. Manual INT cases are left to the INT test leg.

## Round 2 · 2026-12-07 · reviewed dev/PRD-22580 @ 8b0ecbd (base 5480354)

Verdict: approved

### Findings
No must-fix. The tool code (merged into main @ 75f1e03, round 1) is unchanged; the only diff against the merge base is three redo notes in docs/tickets/PRD-22580.md. Round 1 suggestions still stand and were not re-raised.

Checked: diff limited to docs; no code, tests or README changes; no Chinese in the record or ticket doc; the notes state that the six manual INT cases stay not run until PRD-22684 is on INT, which matches the case ledger (unchanged).
