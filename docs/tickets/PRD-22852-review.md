# PRD-22852 · Code review
Status: frozen @ 8b36842

## Round 1 · 2026-12-17 · reviewed dev/PRD-22852 @ 8b36842 (base 07a1fdd, derived from git merge-base origin/main)

Verdict: approved

### Findings
1. [suggestion] src/mspbots_agent_mcp/tools/triggers.py:57 — `form_ids=[]` yields `triggerFilter: {formIds: []}`; the platform refuses it with its own plain reason, so behaviour is correct. A client-side message would be a possible later nicety.
2. [suggestion] tests/test_trigger_forms.py:77 — TC-FORMS-012 only checks refusal pass-through because `trigger_conditions` (PRD-22773) is not on main; the real filter-plus-conditions case is manual TC-FORMS-013 on INT after PRD-22773 lands.

Checked: credentials path unchanged (client factory), no state shared between requests, tool names and params match the technical design, errors pass through as envelopes, tests updated (snapshot, annotations, help page), README Connector section untouched, no Chinese in the repo diff, no stray files.
