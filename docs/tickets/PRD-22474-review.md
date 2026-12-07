# PRD-22474 · Code review

Status: frozen @ round 1

## Round 1 · 2026-12-07 · reviewed dev/PRD-22474 @ 7ce690a (base 463cfac)

Verdict: approved

### Findings
1. [suggestion] src/mspbots_agent_mcp/tools/agents.py (upsert, approver-only call) — the ack returns `updatedAt: null` when only Approver is written; acceptable, could read it back later.
2. [suggestion] src/mspbots_agent_mcp/approver_guidance.py — wording lives in one module and is covered by TC1/TC2; no change needed.

Checks: diff vs main touches only upsert_agent_permissions (new `approver` parameter + one sentence of <= 200 chars), get_agent (`approver` key, degrades to null), server instructions paragraph, README tool tables; tests re-run on the branch: 230 passed, 8 skipped. Validation (tool asks first, mode, user) runs before any write; credentials untouched; no Chinese in the diff. INT cases TC8-TC13 need PRD-22467 on INT and an INT key; they belong to QA.
