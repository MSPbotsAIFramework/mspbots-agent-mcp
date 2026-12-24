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
MAX_REPLY_CHARS = 8000  # PRD-22709: size of one Final reply part in get_run; reply_offset reads the rest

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


def trigger_kind(*sources: dict | None) -> str:
    """live | rehearsal | test, for one run. The list row and the run detail carry different
    fields (the detail has `testMode` and no `origin`), so both tools pass every record they hold
    and get the same answer (PRD-22578 r2). `rehearsal` is origin `rehearsal`; a test or build run is
    `testMode`, origin `test` / `build`, a scenario or supervised."""
    runs = [r for r in sources if isinstance(r, dict)]
    origins = {str(r.get("origin") or "").lower() for r in runs}
    if "rehearsal" in origins:
        return "rehearsal"
    if origins & {"test", "build"} or any(r.get("testMode") or r.get("scenario") or r.get("supervised") for r in runs):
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


def tokens_text(detail: dict | None) -> str:
    """PRD-22773: token total of a run from its detail (`tokens`: a number or {total...}); unknown if absent."""
    raw = detail.get("tokens") if isinstance(detail, dict) else None
    if isinstance(raw, dict):
        raw = raw.get("total") if raw.get("total") is not None else raw.get("total_tokens")
    return f"{raw} tokens" if isinstance(raw, (int, float)) and not isinstance(raw, bool) else "tokens unknown"


def run_line(n: int, row: dict, detail: dict | None, page_url: str | None = None) -> str:
    approval = row.get("approval")
    waiting = "yes" if approval else "no"
    kind = trigger_kind(row, detail)
    return (
        f"{n}. {start_time(row.get('createdAt'))}  {status_label(row.get('status'))}  {kind}  "
        f"{cost_text(detail)}  {tokens_text(detail)}  approvals waiting: {waiting}  "
        f"agent {short(row.get('agentId'), 60)}  run {row.get('runId')}  thread {row.get('threadId')}"
        + (f"  link: {page_url}" if page_url else "")
    )


def step_line(n: int, step: dict, reply_shown: bool = False) -> str:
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
        line += ": see Final reply below" if reply_shown else f": {short(text, 160)}"
    return line


def steps_block(steps: Any, reply_shown: bool = False) -> list[str]:
    if not isinstance(steps, list) or not steps:
        return ["Steps: none recorded"]
    shown = [s for s in steps[:MAX_STEPS] if isinstance(s, dict)]
    lines = ["Steps:"] + [
        # PRD-22709: the last step of the run is the one whose text is the final reply
        step_line(i, s, reply_shown and len(steps) <= MAX_STEPS and i == len(shown))
        for i, s in enumerate(shown, 1)
    ]
    if len(steps) > MAX_STEPS:
        lines.append(f"... truncated, {len(steps) - MAX_STEPS} more steps")
    return lines


def _message_text(content: Any) -> str:
    """A platform message's content is a string or a list of `{type: "text", text}` blocks."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            b if isinstance(b, str) else str(b.get("text") or "")
            for b in content
            if isinstance(b, str) or (isinstance(b, dict) and b.get("type", "text") == "text")
        )
    return ""


def _kind(msg: dict) -> str:
    return str(msg.get("type") or msg.get("role") or "").lower()


def final_reply(detail: dict) -> tuple[str, str | None]:
    """The run's final reply (PRD-22709) and a note when only the platform's cut copy exists.

    Preferred: the non-tool messages after the last human message of `output.messages` (no size cap
    on the platform side). Fallback: the last step's `output.text`, which the platform cuts at 4000
    characters and flags with `truncated`."""
    out = detail.get("output")
    messages = [m for m in (out.get("messages") if isinstance(out, dict) else None) or [] if isinstance(m, dict)]
    last_human = max((i for i, m in enumerate(messages) if _kind(m) in ("human", "user")), default=-1)
    parts = [
        t for m in messages[last_human + 1:]
        if _kind(m) not in ("tool", "human", "user") and (t := _message_text(m.get("content")).strip())
    ]
    if parts:
        return "\n\n".join(parts), None
    steps = [s for s in (detail.get("steps") or []) if isinstance(s, dict)]
    step_out = steps[-1].get("output") if steps else None
    if isinstance(step_out, dict) and step_out.get("text"):
        note = (
            "output truncated by the platform at 4000 characters; open the run on the agent page to read the rest."
            if step_out.get("truncated") else None
        )
        return str(step_out["text"]), note
    return "", None


def reply_block(text: str, platform_note: str | None = None, offset: int = 0) -> list[str]:
    """The Final reply section. Masks the whole text first (a secret cannot straddle a cut), keeps
    line breaks, and returns at most MAX_REPLY_CHARS characters starting at `offset`."""
    if not text:
        return []
    text = mask_text(text)
    total = len(text)
    if offset >= total:
        return [f"Final reply: nothing after character {offset} (reply has {total} characters)."]
    end = min(offset + MAX_REPLY_CHARS, total)
    if end < total:
        # prefer a line break in the last 20% of the window so a table row is not split
        nl = text.rfind("\n", offset + MAX_REPLY_CHARS * 4 // 5, end)
        end = nl + 1 if nl > 0 else end
    span = "" if offset == 0 and end == total else f", showing {offset}-{end}"
    lines = [f"Final reply ({total} characters{span}):", text[offset:end].rstrip("\n")]
    if end < total:
        lines.append(
            f"output truncated at {end} characters of {total}. "
            f"Call get_run again with reply_offset={end} to read the next part."
        )
    else:
        lines.append(platform_note or "end of reply")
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
    lines.extend(_approval_lines(items))
    return lines


def _approval_lines(items: list) -> list[str]:
    """One numbered line per pending action. The platform shape is
    `interrupts[].value.action_requests[{name, args, description}]`; a flat `{action, args}` item is
    still accepted. An interrupt with no named action prints as a bare "tool call"."""
    lines: list[str] = []
    for it in items:
        it = it if isinstance(it, dict) else {}
        value = it.get("value") if isinstance(it.get("value"), dict) else {}
        requests = [r for r in (value.get("action_requests") or []) if isinstance(r, dict)] or [it]
        for req in requests:
            name = req.get("action") or req.get("name") or req.get("tool") or "tool call"
            args = req.get("args")
            questions = args.get("questions") if isinstance(args, dict) else None
            line = f"{len(lines) + 1}. {short(name, 120)}"
            if questions:
                line += f" asks {short(questions)}"
            elif args:
                line += f" with {short(args)}"
            if req.get("description"):
                line += f" - {short(req['description'], 200)}"
            lines.append(line)
    return lines


def run_text(
    run_id: str, agent_id: str, detail: dict, decision: dict | None, reply_offset: int = 0, page_url: str | None = None,
    trace_lines: list[str] | None = None,
) -> str:
    head = (
        f"Run {run_id} of agent {agent_id}: {status_label(detail.get('status'))}, "
        f"started {start_time(detail.get('createdAt'))}, trigger {trigger_kind(detail)}, cost {cost_text(detail)}"
    )
    reply, note = final_reply(detail)
    lines = [
        head,
        *([f"Run page: {page_url}"] if page_url else []),
        *steps_block(detail.get("steps"), reply_shown=bool(reply)),
        *(trace_lines or []),
        *reply_block(reply, note, reply_offset),
        *approvals_block(decision),
    ]
    if detail.get("error"):
        lines.append(f"Error: {short(detail['error'], 600)}")
    return "\n".join(lines)


# PRD-22770: the reply helpers of a synchronous turn (chat_with_sop, send_agent_message).
# A turn runs a real agent: tool calls, LLM latency, possibly a sub-agent.
# Aegra's own safety net is an hour; waiting that long inside a tool call is
# useless, so we give up earlier and tell the caller the run is still going.
CHAT_READ_TIMEOUT = 300.0

# Mirrors components/assistant-ui/aegra/messages.ts in mb-platform-agent:
# these are internal scaffolding messages the web UI hides, and reading one
# back as "the agent's reply" would be wrong.
_HIDDEN_SOURCES = {
    "rubric_grader",
    "sop_context",
    "sop_suffix",
    "compact_summary",
    "task_notification",
    "rehearsal_compare",  # PRD-22395: the platform's compare instruction in an agent rehearsal
}


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts = [
        str(part.get("text") or "")
        for part in content
        if isinstance(part, dict) and part.get("text") is not None
    ]
    return "\n".join(part for part in parts if part)


def _is_hidden(message: dict) -> bool:
    if message.get("name") == "rubric_grader":
        return True
    kwargs = message.get("additional_kwargs")
    source = kwargs.get("lc_source") if isinstance(kwargs, dict) else None
    return str(source or "") in _HIDDEN_SOURCES


def last_assistant_text(run_output: Any) -> str:
    messages = run_output.get("messages") if isinstance(run_output, dict) else None
    if not isinstance(messages, list):
        return ""
    for message in reversed(messages):
        if not isinstance(message, dict):
            continue
        if message.get("type") != "ai" and message.get("role") != "assistant":
            continue
        if _is_hidden(message):
            continue
        text = _text_of(message.get("content")).strip()
        if text:
            return text
    return ""


def paused_actions(run_output: Any) -> list[dict]:
    interrupts = run_output.get("__interrupt__") if isinstance(run_output, dict) else None
    first = interrupts[0] if isinstance(interrupts, list) and interrupts else None
    value = first.get("value") if isinstance(first, dict) else None
    requests = value.get("action_requests") if isinstance(value, dict) else None
    if not isinstance(requests, list):
        return []
    return [
        {
            "action": str(request.get("name") or ""),
            "reason": str(request.get("description") or ""),
            "args": request.get("args") if isinstance(request.get("args"), dict) else None,
        }
        for request in requests
        if isinstance(request, dict)
    ]
