"""Page-link helpers for fake clients (PRD-22710): same shape as AgentClient, fixed host."""

PAGE = "https://int.example.test/apps/mb-platform-agent/next/agent"


class LinkMixin:
    tenant_id = "t-test"

    def agent_url(self, agent_id):
        return f"{PAGE}/{agent_id}"

    def run_url(self, agent_id, run_id):
        return f"{PAGE}/{agent_id}?run={run_id}"
