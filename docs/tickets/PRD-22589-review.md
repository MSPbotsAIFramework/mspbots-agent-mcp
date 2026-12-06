# PRD-22589 · Code review

Status: frozen @ 7bbbfc9 (round 6 appended)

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

## Round 5 · 2026-12-05 · reviewed dev/PRD-22589 770bdc2 (base 0b3e431)

Verdict: approved

### Findings
1. [suggestion] docs/tickets/PRD-22589-r3.md:7 — The frozen r3 document's `Status:` line was edited to point at e05635e when the redo note was appended. The note itself is fine; a separate redo section without touching the frozen header would keep the freeze marker stable.
2. [suggestion] docs/help/connect-claude.md (tool table) — Round 1 suggestion still stands (hand-kept tool table; the guard test catches drift in the repo, but the live page lags until the wiki is republished, as TC-HELP-009 shows this round).

Checked: the diff against main 0b3e431 is docs only: `README.md` (Connector section re-synced; a script compare with `vendor-mcp-development/reference/readme-connector-section.md` gives a word-for-word match), the r3 document (redo note, self-test, handoff) and the case ledger (valid JSON; evidence refreshed; no case definition changed). No server code, tools or tests changed. Full suite re-run on the review worktree: 209 passed, 8 skipped. No Chinese characters in the repo. TC-HELP-009 fails on the live page only: the repo page source lists all 45 registered tools (TC-HELP-001 passes), and the live page predates PRD-22632's two notification-recipient tools. That is not a code defect; the connector wiki step in this release republishes the page. Done when 1 (TC-HELP-004 / 005 / 008) stays a human-only run for Tom Lan on INT and waits on PRD-22559.

## Round 6 · 2026-12-05 · reviewed dev/PRD-22589 7bbbfc9 (base ff8051e)

Verdict: approved

### Findings
1. [suggestion] docs/help/connect-claude.md (tool table) — Round 1 suggestion still stands (hand-kept tool table; the guard test catches drift in the repo, the live page lags until the wiki step republishes it). No new findings.

Checked: the diff against main ff8051e is documentation and the case ledger only (PRD-22589-r3.md superseded marker, PRD-22589-r4.md, ac.json: valid JSON, same 10 cases, no case definition changed, TC-HELP-009 now recorded as failing on the stale live page with a note). No server code, tools, tests or page source changed. Full suite re-run on the review worktree: 209 passed, 8 skipped. The page source has no connect.mspbots.ai. No Chinese characters in the diff or in this record. TC-HELP-009 is a live-page lag, not a code defect; the wiki step republishes it. Done when 1 stays a human-only run for Tom Lan on INT.

## Round 7 · 2026-12-06 · reviewed dev/PRD-22589 3d8663c (base 607c8ae)

Verdict: approved

### Findings
1. [suggestion] docs/help/connect-claude.md (tool table) — Round 1 suggestion still stands (hand-kept tool table; the guard test catches drift). No new findings.

Checked: the diff against main 607c8ae is documentation and the case ledger only (PRD-22589-r5.md, a superseded-by line in r3, ac.json: valid JSON, same cases, only TC-HELP-009 / 010 / 012 results and evidence changed). No server code, tools, tests or page source changed. Live page re-read in this review: HTTP 200, connect.mspbots.ai count 0, mb-ontology-app address present, Agent Hub sentence present, the newest notification-recipient tool is listed, which supports the republished-page evidence. No Chinese characters in the diff. Done when 1 (TC-HELP-004 / 005 / 008) stays a human-only run for Tom Lan on INT.
