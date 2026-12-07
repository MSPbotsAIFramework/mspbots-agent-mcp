"""How a builder names the approver in an agent's approval requests (PRD-22474).

One source for the server instructions paragraph and the sentence added to the
upsert_agent_permissions description. Wording only: the server never writes
this into an agent's instructions.
"""

from __future__ import annotations

APPROVER_PARAGRAPH = "\n".join(
    [
        "Naming the approver. Each tool that asks first has a per-tool setting "
        '"Approver" with three choices: "Owner", "A specific user", or '
        '"Set by the agent at run time". Set it with mspbotsagent_upsert_agent_permissions '
        "(parameter approver) and read it back with mspbotsagent_get_agent.",
        "When the approver should depend on the situation (for example the ticket's assigned "
        'technician), set that tool\'s Approver to "Set by the agent at run time" and write '
        "into the agent's instructions: before asking, pass the person's email as approver.",
        'For tools set to "Owner" or to "A specific user" the approver field is ignored; do '
        "not tell the agent to pass it.",
        "If the agent cannot find the person, it passes nothing; the platform falls back to "
        "owner, then creator, then tenant admins.",
    ]
)

# At most 200 characters (PRD-22474).
APPROVER_DESCRIPTION_SENTENCE = (
    'To name who approves a tool that asks first, send approver; see "Naming the approver" '
    "in the server instructions before you write the agent's instructions."
)
