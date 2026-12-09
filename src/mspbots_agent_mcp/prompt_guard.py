"""Keep the platform's internal builder prompt out of what this server returns (PRD-22717).

For an agent built from an SOP the platform stores, as the agent's prompt, its own builder
contract fenced by BUILDER_CONTRACT_START / END, with the signed-in user's identity JSON
filled in. Some platform replies (the update_agent reply) carry that stored prompt. It is
internal and holds a person's email, so it must never reach the MCP client.

The platform cleans its own reply as well (PRD-22717); this is the same rule on our side, so a
platform that still returns the raw prompt does not leak it through this server. The markers
and the identity shape mirror mb-platform-agent shared/sop-author.ts and
service/agent/prompt-identity.ts; if those change, change these with them.
"""

from __future__ import annotations

import re
from typing import Any

BUILDER_CONTRACT_START = "<!-- BUILDER_CONTRACT_START (do not edit by hand) -->"
BUILDER_CONTRACT_END = "<!-- BUILDER_CONTRACT_END -->"

_JSON_STRING = r'"(?:[^"\\]|\\.)*"'
_INJECTED_IDENTITY = re.compile(
    r'\{"id":' + _JSON_STRING + r',"email":' + _JSON_STRING + r',"displayName":' + _JSON_STRING
    + r',"timezoneId":' + _JSON_STRING + r',"timezoneName":' + _JSON_STRING + r"\}"
)


def public_prompt(text: str | None) -> str:
    """The agent's own instructions: every builder-contract span removed (markers included; a
    START without an END removes to the end), then any injected identity JSON; "" if nothing is left."""
    rest = text or ""
    out = ""
    start = rest.find(BUILDER_CONTRACT_START)
    while start != -1:
        out += rest[:start]
        end = rest.find(BUILDER_CONTRACT_END, start + len(BUILDER_CONTRACT_START))
        rest = "" if end == -1 else rest[end + len(BUILDER_CONTRACT_END):]
        start = rest.find(BUILDER_CONTRACT_START)
    return _INJECTED_IDENTITY.sub("", out + rest).strip()


def public_agent(agent: Any) -> Any:
    """An agent object from the platform with its prompt cleaned by public_prompt; the prompt key
    is dropped when nothing of the agent's own is left. Anything else passes through unchanged."""
    if not isinstance(agent, dict) or not isinstance(agent.get("prompt"), str):
        return agent
    raw = agent["prompt"]
    if BUILDER_CONTRACT_START not in raw and not _INJECTED_IDENTITY.search(raw):
        return agent
    out = {k: v for k, v in agent.items() if k != "prompt"}
    cleaned = public_prompt(raw)
    if cleaned:
        out["prompt"] = cleaned
    return out
