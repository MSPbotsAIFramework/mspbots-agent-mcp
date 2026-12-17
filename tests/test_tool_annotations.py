"""PRD-22762: every listed tool declares readOnlyHint and a class in the README table."""

import re
from pathlib import Path

import pytest

from mspbots_agent_mcp.config import Settings
from mspbots_agent_mcp.server import create_mcp_server

README = Path(__file__).resolve().parents[1] / "README.md"
CLASSES = {"Read", "Write (additive)", "Write (destructive)"}
# update_agent / rollback_agent / archive_agent already carry their own "takes effect" wording.
_OWN_NOTICE = {
    "mspbotsagent_update_agent",
    "mspbotsagent_rollback_agent",
    "mspbotsagent_archive_agent",
    # PRD-22774: confirm-first like update_agent; their notice says when a change is saved.
    "mspbotsagent_create_agent_skill",
    "mspbotsagent_update_agent_skill_files",
    "mspbotsagent_delete_agent_skill",
    # PRD-22855: confirm-first too.
    "mspbotsagent_add_subagent",
    "mspbotsagent_remove_subagent",
}


def _readme_classes():
    section = README.read_text().split("### Tool classes", 1)[1].split("\n### ", 1)[0]
    rows = re.findall(r"^\| `(\w+)` \| ([^|]+?) \| (yes|no) \|$", section, re.M)
    return {name: (cls, listed == "yes") for name, cls, listed in rows}


async def _tools():
    return {t.name: t for t in await create_mcp_server(Settings()).list_tools()}


@pytest.mark.asyncio
async def test_every_listed_tool_has_read_only_hint():
    tools = await _tools()
    missing = [
        n for n, t in tools.items() if t.annotations is None or not isinstance(t.annotations.readOnlyHint, bool)
    ]
    assert not missing, f"tools without readOnlyHint: {missing}"


@pytest.mark.asyncio
async def test_readme_table_matches_listed_tools():
    tools = await _tools()
    table = _readme_classes()
    assert {c for c, _ in table.values()} <= CLASSES
    assert {n for n, (_, listed) in table.items() if listed} == set(tools)


@pytest.mark.asyncio
async def test_hints_match_readme_class():
    tools = await _tools()
    table = _readme_classes()
    for name, tool in tools.items():
        cls = table[name][0]
        a = tool.annotations
        if cls == "Read":
            assert a.readOnlyHint is True, name
        else:
            assert a.readOnlyHint is False, name
            assert a.destructiveHint is (cls == "Write (destructive)"), name


@pytest.mark.asyncio
async def test_write_tools_say_they_take_effect_at_once():
    tools = await _tools()
    table = _readme_classes()
    for name, tool in tools.items():
        if table[name][0] != "Read" and name not in _OWN_NOTICE:
            assert "takes effect at once" in (tool.description or ""), name


@pytest.mark.asyncio
async def test_update_agent_annotation_unchanged():
    tools = await _tools()
    a = tools["mspbotsagent_update_agent"].annotations
    assert (a.readOnlyHint, a.destructiveHint, a.idempotentHint) == (False, True, False)
