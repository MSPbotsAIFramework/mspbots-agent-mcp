"""Send one message to an agent and wait for its answer (PRD-22770).

A test turn (as the agent page's Test run) or the agent's builder conversation, in a new or an
existing thread. Backed by POST /api/agents/{id}/message, which is tenant-bound and starts a real run.
"""

from collections.abc import Callable
from typing import Annotated, Literal

from mcp.server.fastmcp import FastMCP
from pydantic import Field

from .._json import dump_json, error_envelope
from ..api_client import AgentClient, AgentError
from ._annotations import WRITE_DESTRUCTIVE
from ._common import NO_TOKEN
from ._run_text import CHAT_READ_TIMEOUT, last_assistant_text, paused_actions


def register(mcp: FastMCP, client_factory: Callable[[], AgentClient | None]) -> None:

    @mcp.tool(annotations=WRITE_DESTRUCTIVE)
    async def mspbotsagent_send_agent_message(
        agent_id: Annotated[str, Field(description="The agent to talk to (from list_agents).")],
        message: Annotated[str, Field(description="What to say to the agent.")],
        mode: Annotated[
            Literal["test", "build"],
            Field(description="test = a test turn (works on a switched-off agent); build = the agent's builder conversation."),
        ],
        thread_id: Annotated[
            str | None,
            Field(description="threadId from an earlier call, to continue that thread. Omit for a new thread."),
        ] = None,
    ) -> str:
        """Write tool: starts a real run; build mode lets the agent change itself; takes effect at once.

        One call is one blocking turn (minutes); returns reply, runId, threadId.
        Send threadId back to continue that thread. In test mode the agent's
        writes ask first or are held. If the wait times out the run keeps going:
        never re-send. Only agents of the connector's own tenant.
        """
        client = client_factory()
        if client is None:
            return NO_TOKEN

        body: dict = {"message": message, "mode": mode}
        if thread_id:
            body["threadId"] = thread_id

        try:
            result = await client.post(
                f"/api/agents/{agent_id}/message",
                body,
                read_timeout=CHAT_READ_TIMEOUT,
                retries=0,  # a lost response must not start a second run
            )
        except AgentError as e:
            if e.status_code == 0:
                return error_envelope(
                    "upstream_error",
                    f"No reply within {int(CHAT_READ_TIMEOUT)}s ({e.message}). The run is probably "
                    "still executing. Do not re-send this message; read the run with "
                    "mspbotsagent_list_runs / mspbotsagent_get_run once it lands.",
                    False,
                )
            return e.to_envelope()

        # The platform answers 200 with success=false for a failed run.
        if isinstance(result, dict) and result.get("success") is False:
            parts = (result.get("error"), result.get("details"))
            return error_envelope("upstream_error", " — ".join(str(p) for p in parts if p) or "Agent run failed", False)

        data = (result or {}).get("data") or {}
        run_output = data.get("result") or {}
        run_error = run_output.get("__error__") if isinstance(run_output, dict) else None
        if isinstance(run_error, dict):
            return error_envelope(
                "upstream_error", str(run_error.get("message") or run_error.get("error") or "Run failed"), False
            )

        paused = paused_actions(run_output)
        reply = last_assistant_text(run_output)
        run_id = data.get("runId")
        payload: dict = {
            "agentId": agent_id,
            "mode": mode,
            "threadId": data.get("threadId"),
            "runId": run_id,
            "status": "interrupted" if paused else ("completed" if reply else "no_reply"),
            "reply": reply,
        }
        if run_id:
            payload["url"] = client.run_url(agent_id, run_id)
        if paused:
            payload["pausedActions"] = paused
            payload["note"] = (
                "The run paused for approval or a hold and stays paused until someone decides in the "
                "Agent Platform; the action has not happened. The reply is what the agent said before pausing."
            )
        elif not reply:
            payload["note"] = "The run finished without producing an assistant message."
        return dump_json(payload)
