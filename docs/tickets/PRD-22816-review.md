# PRD-22816 · Code review

Status: frozen @ c93845e

## Round 1 · 2026-12-15 · reviewed dev/PRD-22816 c93845e (base d3c9e85)

Verdict: approved

### Findings
1. [suggestion] docs/tickets/PRD-22816.ac.json:25 — the `tests` entries for TC-TRGEXP-003, -005 and -006 name `test_omitted_sends_no_expiry`, `test_utc_day_rollover` and `test_upload_validates_and_converts`; the real tests in tests/test_trigger_expiry.py are `test_omitted_sends_nothing`, `test_year_rollover` and `test_upload_validation_and_body`. Fix the names in a later ticket; the cases themselves pass.
2. [suggestion] src/mspbots_agent_mcp/tools/triggers.py:109 — the `Field(...)` block for `expires_in_days` is indented deeper than the surrounding parameters; cosmetic.

### Checked
- Correctness: `trigger_body` converts `expires_in_days` to `expiresAt` (UTC today + N, 1..3650, bool refused) and sends nothing when omitted, so create keeps the platform 60-day default and update leaves expiry unchanged; the platform contract (expiresAt as YYYY-MM-DD, rejected only if before today) accepts every N >= 1. `upload_agent` shares `trigger_body` and `validate_triggers` rejects invalid values before anything is created.
- Scope: only triggers.py, _agent_setup.py, README tools row, tests and ticket docs changed; no platform change.
- Security / state: no credential or header handling touched; no shared state added.
- Tests: re-ran `uv run pytest -q` on the branch: 326 passed, 8 skipped. README change is in the Tools table, not the Connector section. No Chinese text in src, tests, README or ticket docs.
