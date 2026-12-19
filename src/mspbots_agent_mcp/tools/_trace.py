"""Run trace rendering for get_run (PRD-22773): model calls with tokens, tool calls with arguments
and results, totals and paging. Pure functions over the platform's trace read, so they are tested
without a network. Every value goes through `mask_value` / `mask_text` before it is cut."""

import json
from typing import Any

from ._run_text import mask_text, mask_value, short

TRACE_PAGE = 25  # trace steps per get_run call
MAX_TRACE_VALUE_CHARS = 600  # one argument or result inside the trace listing
MAX_STEP_VALUE_CHARS = 8000  # one argument or result per call with step_no

NOT_DEPLOYED = "trace read not available on this platform build"


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _detail_int(usage: dict, group: str, key: str) -> int | None:
    details = usage.get(group)
    return _int(details.get(key)) if isinstance(details, dict) else None


def tokens_of(step: dict) -> dict[str, int | None]:
    """in / out / total / cache_read / reasoning for one model call; None = not recorded (never 0)."""
    usage = step.get("usage") if isinstance(step.get("usage"), dict) else {}
    tokens_in, tokens_out = _int(usage.get("input_tokens")), _int(usage.get("output_tokens"))
    total = _int(usage.get("total_tokens"))
    if total is None and tokens_in is not None and tokens_out is not None:
        total = tokens_in + tokens_out
    return {
        "in": tokens_in, "out": tokens_out, "total": total,
        "cache_read": _detail_int(usage, "input_token_details", "cache_read"),
        "reasoning": _detail_int(usage, "output_token_details", "reasoning"),
    }


def _num(value: int | None) -> str:
    return "unknown" if value is None else str(value)


def duration_text(ms: Any) -> str:
    if not isinstance(ms, (int, float)) or isinstance(ms, bool):
        return "unknown"
    return f"{ms:.0f}ms" if ms < 1000 else f"{ms / 1000:.1f}s"


def model_names(detail: dict, model_calls: int) -> list[str | None]:
    """The model name of each model call, paired in order with the AI messages of the run output;
    only when the counts match (a sub-agent or a compaction would shift the pairing), else unknown."""
    out = detail.get("output")
    messages = [m for m in (out.get("messages") if isinstance(out, dict) else None) or [] if isinstance(m, dict)]
    names: list[str | None] = []
    for m in messages:
        if str(m.get("type") or m.get("role") or "").lower() not in ("ai", "assistant"):
            continue
        meta = m.get("response_metadata") if isinstance(m.get("response_metadata"), dict) else {}
        name = meta.get("model_name") or meta.get("model")
        names.append(str(name) if name else None)
    return names if len(names) == model_calls else [None] * model_calls


def _value_text(value: Any, limit: int) -> tuple[str, bool]:
    text = short(value, limit)
    return text, "... truncated, " in text[-60:]


def model_line(n: int, step: dict, model: str | None) -> str:
    t = tokens_of(step)
    parts = [f"in {_num(t['in'])}"]
    if t["cache_read"] is not None:
        parts.append(f"cache_read {t['cache_read']}")
    parts.append(f"out {_num(t['out'])}")
    if t["reasoning"] is not None:
        parts.append(f"reasoning {t['reasoning']}")
    parts.append(f"total {_num(t['total'])}")
    return f"{n}. model call  {short(model, 80) if model else 'unknown'}  {' / '.join(parts)}  duration {duration_text(step.get('durationMs'))}"


def tool_line(n: int, step: dict) -> str:
    kind = step.get("callKind") if step.get("callKind") in ("read", "write") else "unknown"
    args, cut_a = _value_text(step.get("arguments"), MAX_TRACE_VALUE_CHARS)
    line = f"{n}. tool call  {short(step.get('toolName') or 'unknown', 120)}  {kind}  args {args}"
    cut = cut_a
    if step.get("error"):
        err, cut_e = _value_text(step.get("error"), MAX_TRACE_VALUE_CHARS)
        line += f"  error {err}"
        cut = cut or cut_e
    else:
        res, cut_r = _value_text(step.get("result"), MAX_TRACE_VALUE_CHARS)
        line += f"  result {res}"
        cut = cut or cut_r
    line += f"  duration {duration_text(step.get('durationMs'))}"
    return line + (f"  (read in full: step_no={n})" if cut else "")


def totals_line(steps: list[dict], credits: str) -> str:
    models = [s for s in steps if s.get("kind") == "model_call"]
    tools = [s for s in steps if s.get("kind") == "tool_call"]
    toks = [tokens_of(s) for s in models]

    def total(key: str) -> str:
        known = [t[key] for t in toks if t[key] is not None]
        if not known:
            return "unknown"
        return str(sum(known))

    missing = sum(1 for t in toks if t["total"] is None)
    if missing and missing < len(toks):
        tokens = f"tokens total {total('total')} ({missing} of {len(toks)} model calls have no usage recorded)"
    else:
        tokens = f"tokens in {total('in')} / out {total('out')} / total {total('total')}"
    return f"Totals: {len(models)} model calls, {len(tools)} tool calls, {tokens}, {credits}"


def trace_block(trace: dict | None, detail: dict, credits: str, offset: int = 0, reason: str | None = None) -> list[str]:
    """Totals line plus one page of trace lines. `trace` is the platform's `data`; None = not read."""
    if trace is None:
        return [f"Trace: not available ({reason or NOT_DEPLOYED})"]
    steps = [s for s in trace.get("steps") or [] if isinstance(s, dict)]
    if not trace.get("available", True) or not steps:
        return ["Trace: not available (no calls are recorded for this run)"]
    models = iter(model_names(detail, sum(1 for s in steps if s.get("kind") == "model_call")))
    named = [(s, next(models) if s.get("kind") == "model_call" else None) for s in steps]
    total = len(named)
    if offset >= total:
        return [totals_line(steps, credits), f"Trace: nothing after step {offset} (run has {total} steps)."]
    page = named[offset:offset + TRACE_PAGE]
    lines = [totals_line(steps, credits), f"Trace (steps {offset + 1}-{offset + len(page)} of {total}):"]
    for i, (step, model) in enumerate(page, offset + 1):
        lines.append(model_line(i, step, model) if step.get("kind") == "model_call" else tool_line(i, step))
    if offset + len(page) < total:
        lines.append(f"Call get_run again with step_offset={offset + len(page)} to read the next steps.")
    return lines


def _part(value: Any, offset: int) -> list[str]:
    masked = mask_value(value)
    text = masked if isinstance(masked, str) else json.dumps(masked, ensure_ascii=False)
    text = mask_text(text)
    total = len(text)
    if offset >= total and total:
        return [f"nothing after character {offset} (value has {total} characters)"]
    end = min(offset + MAX_STEP_VALUE_CHARS, total)
    lines = [text[offset:end]]
    if end < total:
        lines.append(f"truncated at {end} characters of {total}; call get_run with step_no and value_offset={end} to read the next part")
    return lines


def step_detail(n: int, step: dict, model: str | None, value_offset: int = 0) -> list[str]:
    """One step in full: up to MAX_STEP_VALUE_CHARS per value per call, masked as a whole before the cut."""
    if step.get("kind") == "model_call":
        return [model_line(n, step, model)]
    lines = [tool_line(n, step).split("  args ")[0]]
    lines += ["Arguments:", *_part(step.get("arguments"), value_offset)]
    if step.get("error"):
        lines += ["Error:", *_part(step.get("error"), value_offset)]
    else:
        lines += ["Result:", *_part(step.get("result"), value_offset)]
    lines.append(f"duration {duration_text(step.get('durationMs'))}")
    return lines


