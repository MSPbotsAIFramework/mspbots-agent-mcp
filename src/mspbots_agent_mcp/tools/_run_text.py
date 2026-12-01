"""Plain-text rendering and secret masking for the run tools (PRD-22578).

Pure functions over already-fetched platform payloads, so they are tested without a network.
Everything that comes out of a run (step output, approval args, error text) goes through
`mask_text` / `mask_value` before it is formatted: a builder reads this text in Claude and must
never see a connector secret in it.
"""

import json
import re
from typing import Any

MASK = "***"
MAX_STEPS = 40
MAX_VALUE_CHARS = 300

# Keys whose value is a secret whatever it looks like (compared lower-cased, "-" and "_" ignored).
_SECRET_KEYS = {
    "authorization", "apikey", "xapikey", "token", "accesstoken", "refreshtoken", "idtoken",
    "secret", "clientsecret", "password", "passwd", "credential", "credentials", "bearer",
    "privatekey", "cookie", "setcookie",
}

# Secrets that show up inside free text (a tool input printed as a string, an error message).
_TEXT_PATTERNS = [
    re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"\b(?:mbk|mbp)_[A-Za-z0-9_-]{6,}"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}"),
    # key=value / "key": "value" for secret-looking keys inside text
    re.compile(
        r"(?i)([\"']?(?:api[_-]?key|x-api-key|access[_-]?token|refresh[_-]?token|client[_-]?secret|"
        r"secret|password|passwd|token|authorization)[\"']?\s*[:=]\s*)(?:\"[^\"]*\"|'[^']*'|[^\s,;&}\]]+)"
    ),
]


def _is_secret_key(key: Any) -> bool:
    return isinstance(key, str) and re.sub(r"[-_\s]", "", key).lower() in _SECRET_KEYS


def mask_text(text: str) -> str:
    out = text
    for pat in _TEXT_PATTERNS[:-1]:
        out = pat.sub(MASK, out)
    return _TEXT_PATTERNS[-1].sub(lambda m: m.group(1) + MASK, out)


def mask_value(value: Any) -> Any:
    """Recursively mask: secret keys lose their value, every string goes through mask_text."""
    if isinstance(value, dict):
        return {k: (MASK if _is_secret_key(k) and v not in (None, "") else mask_value(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [mask_value(v) for v in value]
    if isinstance(value, str):
        return mask_text(value)
    return value


def short(value: Any, limit: int = MAX_VALUE_CHARS) -> str:
    """Masked, single-line, bounded text for any value."""
    masked = mask_value(value)
    text = masked if isinstance(masked, str) else json.dumps(masked, ensure_ascii=False, separators=(",", ":"))
    text = " ".join(text.split())
    # Mask again after joining: a secret split across a line break must not survive.
    text = mask_text(text)
    return text if len(text) <= limit else f"{text[:limit]}... truncated, {len(text) - limit} more characters"


STATUS_FILTERS = {
    "running": "running",
    "success": "completed",
    "failed": "failed",
    "waiting_approval": "attention",
    "stopped": None,  # no server-side filter: matched after the page is read
}

_STATUS_LABEL = {
    "success": "success", "completed": "success", "error": "failed", "failed": "failed", "timeout": "failed",
    "interrupted": "waiting for approval", "running": "running", "pending": "running", "stopped": "stopped",
    "scheduled": "scheduled",
}


def status_label(raw: Any) -> str:
    return _STATUS_LABEL.get(str(raw or "").lower(), str(raw) if raw else "unknown")


def trigger_kind(run: dict) -> str:
    """live | rehearsal | test. Assumption (PRD-22578 open question 1): rehearsal is run origin
    `rehearsal`; the platform marks test and build runs with origin `test` / `build` or a scenario."""
    origin = str(run.get("origin") or "").lower()
    if origin == "rehearsal":
        return "rehearsal"
    if origin in ("test", "build") or run.get("scenario") or run.get("supervised"):
        return "test"
    return "live"


def start_time(value: Any) -> str:
    if not isinstance(value, str) or not value:
        return "start time unknown"
    m = re.match(r"(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})", value)
    return f"{m.group(1)} {m.group(2)} UTC" if m else value


def cost_text(detail: dict | None) -> str:
    if not isinstance(detail, dict) or detail.get("creditsUnavailable") or detail.get("credits") is None:
        return "cost unavailable"
    return f"{float(detail['credits']):.2f} credits"


def run_line(n: int, row: dict, detail: dict | None) -> str:
    approval = row.get("approval")
    waiting = "yes" if approval else "no"
    kind = trigger_kind(row)
    return (
        f"{n}. {start_time(row.get('createdAt'))}  {status_label(row.get('status'))}  {kind}  "
        f"{cost_text(detail)}  approvals waiting: {waiting}  "
        f"agent {short(row.get('agentId'), 60)}  run {row.get('runId')}  thread {row.get('threadId')}"
    )


def step_line(n: int, step: dict) -> str:
    tools = [str(t) for t in (step.get("tools") or [])]
    paused = [str(p.get("action")) for p in (step.get("paused") or []) if isinstance(p, dict) and p.get("action")]
    what = ", ".join(tools) or (f"asked to approve {', '.join(paused)}" if paused else "agent turn")
    out = step.get("output")
    text = ""
    if isinstance(out, dict):
        text = out.get("text") or out.get("summary") or ""
    elif isinstance(out, str):
        text = out
    line = f"{n}. {short(what, 120)} - {status_label(step.get('status'))}"
    if text:
        line += f": {short(text, 160)}"
    return line


def steps_block(steps: Any) -> list[str]:
    if not isinstance(steps, list) or not steps:
        return ["Steps: none recorded"]
    lines = ["Steps:"] + [step_line(i, s) for i, s in enumerate(steps[:MAX_STEPS], 1) if isinstance(s, dict)]
    if len(steps) > MAX_STEPS:
        lines.append(f"... truncated, {len(steps) - MAX_STEPS} more steps")
    return lines


def approvals_block(decision: Any) -> list[str]:
    if decision is None:
        return ["Approvals waiting: unavailable (the approval read failed)"]
    if decision.get("stopped"):
        return ["Approvals waiting: none (the run was stopped)"]
    items = decision.get("interrupts") or []
    if not items:
        return ["Approvals waiting: none"]
    state = "can be decided by the caller" if decision.get("decidable", True) else "only an owner can decide"
    lines = [f"Approvals waiting: {len(items)} ({state}; this tool cannot decide)"]
    for i, it in enumerate(items, 1):
        it = it if isinstance(it, dict) else {}
        name = it.get("action") or it.get("name") or it.get("tool") or "tool call"
        args = it.get("args")
        line = f"{i}. {short(name, 120)}"
        if args:
            line += f" with {short(args)}"
        lines.append(line)
    return lines


def run_text(run_id: str, agent_id: str, detail: dict, decision: dict | None) -> str:
    head = (
        f"Run {run_id} of agent {agent_id}: {status_label(detail.get('status'))}, "
        f"started {start_time(detail.get('createdAt'))}, trigger {trigger_kind(detail)}, cost {cost_text(detail)}"
    )
    lines = [head, *steps_block(detail.get("steps")), *approvals_block(decision)]
    if detail.get("error"):
        lines.append(f"Error: {short(detail['error'], 600)}")
    return "\n".join(lines)
