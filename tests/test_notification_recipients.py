"""PRD-22632: recipient-list tool wrappers -- stub client, no network."""

import asyncio
import json

from mcp.server.fastmcp import FastMCP

from mspbots_agent_mcp.api_client import AgentError
from mspbots_agent_mcp.server import _DedentedDocs
from mspbots_agent_mcp.tools import notification_recipients


class StubClient:
    def __init__(self, result=None, error=None):
        self.result, self.error, self.calls = result, error, []

    async def get(self, path, params=None):
        self.calls.append(("GET", path, None, None))
        if self.error:
            raise self.error
        return self.result

    async def post(self, path, body, retries=None):
        self.calls.append(("POST", path, body, retries))
        if self.error:
            raise self.error
        return self.result


def _tools(client):
    mcp = FastMCP("t")
    notification_recipients.register(_DedentedDocs(mcp), lambda: client)
    tools = mcp._tool_manager._tools
    return (
        tools["mspbotsagent_get_notification_recipients"].fn,
        tools["mspbotsagent_propose_notification_recipients"].fn,
    )


def run(coro):
    return asyncio.run(coro)


def test_get_reads_the_lists():
    c = StubClient({"approval": {"people": [], "isDefault": True}})
    get, _ = _tools(c)
    out = run(get(agent_id="a1"))
    assert c.calls == [("GET", "/api/agents/a1/notification-recipients", None, None)]
    assert json.loads(out)["approval"]["isDefault"] is True


def test_propose_posts_a_proposal_and_never_retries():
    c = StubClient({"saved": False, "proposalId": "p1"})
    _, propose = _tools(c)
    out = run(propose(agent_id="a1", recipient_list="failure", operation="add", people=["Tim"], include_owners=True))
    method, path, body, retries = c.calls[0]
    assert (method, path, retries) == ("POST", "/api/agents/a1/notification-recipients/propose", 0)
    assert body == {"list": "failure", "operation": "add", "people": ["Tim"], "includeOwners": True}
    assert json.loads(out)["saved"] is False


def test_propose_omits_include_owners_when_not_given():
    c = StubClient({"saved": False})
    _, propose = _tools(c)
    run(propose(agent_id="a1", recipient_list="approval", operation="clear"))
    assert c.calls[0][2] == {"list": "approval", "operation": "clear", "people": []}


def test_a_bare_404_says_the_platform_does_not_have_it_yet():
    c = StubClient(error=AgentError(404, "Not found"))
    get, _ = _tools(c)
    err = json.loads(run(get(agent_id="a1")))["error"]
    assert err["code"] == "not_available" and err["retryable"] is False


def test_the_platform_refusal_reaches_the_model():
    c = StubClient(error=AgentError(400, "Only users of this tenant can be added to a recipient list: x@y.z"))
    _, propose = _tools(c)
    err = json.loads(run(propose(agent_id="a1", recipient_list="approval", operation="add", people=["x@y.z"])))["error"]
    assert "Only users of this tenant" in err["message"]
