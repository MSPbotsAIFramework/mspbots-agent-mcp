"""PRD-22589: the customer help page stays honest (no network, no secrets).

docs/help/connect-claude.md is the source of the public "Connect Claude to
MSPbots" wiki page. The tests keep its tool table equal to the registered
tools and keep internal addresses and secrets out of it.
"""

import re
from pathlib import Path

import pytest

from mspbots_agent_mcp.config import Settings
from mspbots_agent_mcp.server import create_mcp_server

PAGE = Path(__file__).resolve().parent.parent / "docs" / "help" / "connect-claude.md"


def _page() -> str:
    return PAGE.read_text(encoding="utf-8")


def _table_tool_names(text: str) -> set[str]:
    return set(re.findall(r"^\| `([a-z0-9_]+)` \|", text, re.M))


@pytest.mark.asyncio
async def test_page_lists_every_registered_tool():
    registered = {t.name for t in await create_mcp_server(Settings()).list_tools()}
    assert _table_tool_names(_page()) == registered


def test_page_has_no_secret_or_internal_address():
    text = _page()
    forbidden = [
        r"eyJ[A-Za-z0-9_-]{5,}",
        r"Bearer\s",
        r"X-API-Key\s*:\s*\S",
        r"\b10\.\d{1,3}\.\d{1,3}\.\d{1,3}\b",
        r"\b192\.168\.\d{1,3}\.\d{1,3}\b",
        r"\b172\.(1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}\b",
        r"\.internal\b",
        r"localhost",
        r"127\.0\.0\.1",
        r"\bmbk_[A-Za-z0-9]+",
    ]
    for pattern in forbidden:
        assert not re.search(pattern, text), f"page matches {pattern!r}"


def test_page_states_agent_hub_limits():
    text = " ".join(_page().split()).lower()
    assert "switching an agent on is done in agent hub" in text
    assert "newly uploaded agent starts switched off" in text


def test_page_gives_mb_ontology_address():
    # PRD-22589 r3: the page gives the mb-ontology-app MCP address and no longer names the frozen Connector.
    text = _page()
    assert "https://agent.mspbots.ai/apps/mb-ontology-app/mcp" in text
    assert "connect.mspbots.ai" not in text
