# PRD-22589 · Code review

Status: frozen @ 7ea2d48 (round 4 appended)

## Round 1 · 2026-12-01 · reviewed dev/PRD-22589 fa8a4b6 (base 4f013ae)

Verdict: approved

### Findings
1. [suggestion] docs/help/connect-claude.md:1 — The INT address is not on the page (it is not known to be public); the page points to the Connector dashboard and "your MSPbots contact". Done when 4 outranks Done when 1 here; if the INT address turns out to be public, add it in the wiki step or a follow-up.
2. [suggestion] docs/help/connect-claude.md (tool table) — Hand-kept tool list; the test guards drift, but a generated list would remove the manual copy (already noted as a follow-up in the design).

Checked: scope matches the technical design (page source + guard test, no server change); tool table equals registered tools (test passes, full suite 200 passed, 8 skipped, re-run on the review worktree); no secret, internal host or IP on the page; page states that switching an agent on is done in Agent Hub and that new uploads start switched off; no Chinese characters in the repo changes; README untouched; self-test evidence matches the branch code (docs-only commit after the tested sha).

## Round 2 · 2026-12-02 · reviewed dev/PRD-22589 474d1d2 (base d5330fd)

Verdict: approved

### Findings
1. [suggestion] docs/tickets/PRD-22589.md:160 — Round 1 suggestions still stand (INT address not on the page; hand-kept tool table). No new findings.

Checked: the only change since base is one design-note line (docs only); the page source and guard test are already on main from round 1. Full suite re-run on this commit: 203 passed, 8 skipped. No Chinese characters in the diff. Done when 3 (links from PRD-22563 / PRD-22559) is outside this repo and stays a not-run case for the INT test leg.

## Round 3 · 2026-12-02 · reviewed dev/PRD-22589 d79eeb0 (base 4941110)

Verdict: approved

### Findings
1. [suggestion] docs/tickets/PRD-22589-r2.md — Round 1 suggestions still stand (INT address not on the page; hand-kept tool table). No new findings.

Checked: the only change since main is documentation and the case ledger (PRD-22589-r2.md, two superseding notes, TC-HELP-009 / TC-HELP-010 entries in the ac.json, which stays valid JSON); no code or page source changed; the live page https://docs.mspbots.ai/connectors/connect-claude/ answers HTTP 200; the evidence in the ledger matches the r2 document; no Chinese characters in the diff. Done when 1 and 3 stay not-run cases for a person / the INT test leg.

## Round 4 · 2026-12-02 · reviewed dev/PRD-22589 7ea2d48 (base f48048a)

Verdict: approved

### Findings
1. [suggestion] docs/help/connect-claude.md (tool table) — Round 1 suggestions still stand (hand-kept tool table). The INT address is intentionally not on the page; it comes from the card (Done when 1). No new findings.

Checked: scope matches the r3 technical design (page source edit plus `test_page_gives_mb_ontology_address`, no server change); the page gives `https://agent.mspbots.ai/apps/mb-ontology-app/mcp` and `connect.mspbots.ai` appears nowhere (count 0); no token, key or internal host on the page; the "does not connect" checks no longer refer to the dashboard; full suite re-run on the review worktree: 204 passed, 8 skipped; no Chinese characters in the repo; README untouched; the ledger is valid JSON; self-test evidence (tested at 26e4e54) matches HEAD 7ea2d48, which only adds docs. Done when 1 stays a human step (Tom Lan, INT, waits on PRD-22559); the wiki step must republish the page because the text changed.
