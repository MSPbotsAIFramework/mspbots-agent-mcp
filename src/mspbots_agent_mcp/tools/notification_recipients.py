"""PRD-22632: the two tools for an agent's recipient lists (who is e-mailed about its waiting
approvals and its failed unattended runs). Thin pass-throughs to the platform: the platform
decides who may be listed (users of the agent's own tenant only), stores a proposal and, only after
the owner clicks Confirm in the chat, saves it. Nothing here can save a list.
"""

from collections.abc import Callable
from typing import Annotated, Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from .._json import dump_json, error_envelope
from ..api_client import AgentClient, AgentError
from ._annotations import WRITE
from ._common import NO_TOKEN

_PATH = "/api/agents/{}/notification-recipients"


def _from_error(e: AgentError) -> str:
    # A bare 404 "Not found" is a platform that does not have the routes yet (platform releases first).
    if e.status_code == 404 and e.message.strip().rstrip(".").lower() == "not found":
        return error_envelope(
            "not_available", "Recipient lists are not available on this platform yet.", False
        )
    return e.to_envelope()


def register(mcp: FastMCP, client_factory: Callable[[], AgentClient | None]) -> None:

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    async def mspbotsagent_get_notification_recipients(
        agent_id: Annotated[str, Field(description="Agent to read.")],
    ) -> str:
        """Read who gets an agent's approval e-mails and failure alerts.

        Returns {approval, failure, owners}: each list has `people` (names only),
        `includeOwners` and `isDefault` (true = the owners get them, as before).
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        try:
            return dump_json(await client.get(_PATH.format(agent_id)))
        except AgentError as e:
            return _from_error(e)

    @mcp.tool(annotations=WRITE)
    async def mspbotsagent_propose_notification_recipients(
        agent_id: Annotated[str, Field(description="Agent whose list changes.")],
        recipient_list: Annotated[
            Literal["approval", "failure"],
            Field(description="approval = approval e-mails; failure = failure alerts."),
        ],
        operation: Annotated[
            Literal["set", "add", "remove", "clear"],
            Field(description="clear = back to the owners (default)."),
        ],
        people: Annotated[
            list[str] | None,
            Field(description="Names or e-mails of users of this tenant. Not for clear."),
        ] = None,
        include_owners: Annotated[
            bool | None,
            Field(description="Also send to the owners. Omit to keep (on when first set)."),
        ] = None,
    ) -> str:
        """Propose a change to a recipient list. It is NOT saved.

        The owner must confirm on the card shown in the chat; until then nothing
        changes. Only people of this tenant can be listed. If a name matches no
        one or several people, nothing is proposed and the answer lists them:
        ask the owner which one is meant, then call again.
        Write tool: records a pending proposal; the recipient list changes only after the owner confirms; takes effect at once.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN
        body: dict = {"list": recipient_list, "operation": operation, "people": people or []}
        if include_owners is not None:
            body["includeOwners"] = include_owners
        try:
            # A proposal is not idempotent (a new one supersedes the open one): never retry blindly.
            result = await client.post(_PATH.format(agent_id) + "/propose", body, retries=0)
            return dump_json(result)
        except AgentError as e:
            return _from_error(e)
