# Connect Claude to MSPbots

Use Claude Desktop or Claude Code to list, read, build and change the agents in your MSPbots Agent workspace. This page takes you from nothing to a working connection, tells you what Claude can and cannot do there, and what to check if it does not connect.

## Before you start

- You can sign in to your MSPbots Agent workspace.
- Claude Desktop or Claude Code is installed on your computer.
- You know which environment you are connecting to. Production uses `https://agent.mspbots.ai/apps/mb-ontology-app/mcp`. For a test environment, your MSPbots contact gives you the test address.

## The address to connect to

Claude connects to the Context Engine entry of MSPbots, the `mb-ontology-app` MCP. In production its address is:

`https://agent.mspbots.ai/apps/mb-ontology-app/mcp`

There is nothing to copy from a dashboard. Below it is written as `<your MCP URL>`. For a test environment, use the test address your MSPbots contact gives you instead. Each person signs in as themselves, so the address alone gives no access.

## Connect Claude Desktop

1. In Claude Desktop, open **Settings** and then **Connectors**.
2. Choose **Add custom connector**.
3. Give it a name, for example `MSPbots Agent`, and paste `<your MCP URL>`.
4. Save, then sign in as yourself when Claude asks you to. Use your own MSPbots account, not a shared one.
5. Restart Claude Desktop if the connector does not appear right away.

Menu names can change between Claude versions. If a label differs, look for the page where custom connectors are added.

## Connect Claude Code

1. In a terminal, run: `claude mcp add --transport http mspbots-agent <your MCP URL>`
2. Start Claude Code and run `/mcp`. Select `mspbots-agent` and sign in as yourself when asked.

## Check that it works

Ask Claude: "List my MSPbots agents." The answer shows the agents of your own workspace. If it lists them, you are connected.

## Sign in as yourself

When you reach the connector through your own sign-in, you are recorded as the person behind every change you make, and as the creator and owner of every agent you upload. Only an owner of an agent, or a user with the dev role, can change it. Anyone else is refused with a message that says who may. You only ever reach your own workspace.

## What Claude can do

These are all the tools the connector offers today.

| Tool | What it does |
|---|---|
| `mspbotsagent_add_subagent` | Add another agent of your workspace as a subagent of an agent (asks first when the agent is switched on). |
| `mspbotsagent_archive_agent` | Archive a switched-off agent: it disappears from the agent lists. |
| `mspbotsagent_cancel_watch` | Cancel a watch so it will not wake the agent. |
| `mspbotsagent_create_agent_skill` | Create a skill of an agent's own (asks first when the agent is switched on). |
| `mspbotsagent_clear_sop_section` | Permanently delete the data of one whole SOP Author module. |
| `mspbotsagent_delete_agent_skill` | Delete one of an agent's own skills (asks first when the agent is switched on). |
| `mspbotsagent_delete_trigger` | Stop and remove a trigger for good. |
| `mspbotsagent_get_agent` | Read one agent's full definition, including the template it was installed from. |
| `mspbotsagent_get_template` | Read one marketplace template in full, with the connectors your workspace is missing. |
| `mspbotsagent_get_agent_approval` | Check which of an agent's actions need a human to approve first. |
| `mspbotsagent_get_agent_evaluation` | Check whether an agent reviews its own output before finishing. |
| `mspbotsagent_get_agent_permissions` | Check what an agent is allowed to do and when it must pause for a person. |
| `mspbotsagent_get_agent_skill` | Read one skill of an agent back: its files, version and last change. |
| `mspbotsagent_get_agent_setup` | Check whether an agent's Teams bot, phone number and connections are set up, with the link to finish each. |
| `mspbotsagent_get_agent_twilio_tenant_config` | Read the workspace-level part of an agent's Twilio channel settings. |
| `mspbotsagent_get_connectors` | List the connectors available to the whole workspace. |
| `mspbotsagent_list_client_setting_definitions` | Per-client setup, step 1: list the client settings your workspace defines. |
| `mspbotsagent_get_required_client_settings` | Per-client setup, step 2: see which client settings an agent requires before it runs for a client. |
| `mspbotsagent_set_required_client_settings` | Per-client setup, step 2: choose which client settings an agent requires. |
| `mspbotsagent_get_client_rules` | Per-client setup, step 3: read one client's rules for an agent. |
| `mspbotsagent_set_client_rules` | Per-client setup, step 3: write one client's rules; refused, with the reason, if someone changed them since you read them. |
| `mspbotsagent_list_client_test_items` | Per-client setup, step 4: see which ticket a test would use for each client. |
| `mspbotsagent_start_client_test` | Per-client setup, step 4: start a test of the agent for one client. |
| `mspbotsagent_get_client_test` | Per-client setup, step 4: read the result of a client's latest test. |
| `mspbotsagent_get_client_rollout` | See which clients an agent serves and where each one stands (read only). |
| `mspbotsagent_get_notification_recipients` | See who gets an agent's approval e-mails and failure alerts. |
| `mspbotsagent_get_run` | Read one run: its steps in order, approvals waiting, cost in credits and any error. |
| `mspbotsagent_get_sop_data_sources` | Read the systems one agent is declared to use. |
| `mspbotsagent_get_sop_name` | Read the name of the agent's SOP draft. |
| `mspbotsagent_get_sop_purpose` | Read what the agent produces and its boundaries. |
| `mspbotsagent_get_sop_section_visibility` | Read which optional sections show in the agent's SOP document. |
| `mspbotsagent_get_sop_source` | Read the original request the SOP was written from. |
| `mspbotsagent_get_trigger_catalog` | List the integration events that can trigger an agent. |
| `mspbotsagent_list_forms` | List the forms of this tenant, to pick one for a Forms trigger. |
| `mspbotsagent_get_usage_overview` | Read the workspace usage report: spend, runs, agents and a per-agent breakdown. |
| `mspbotsagent_list_agent_skills` | List the skills of one agent with their ids and on or off. |
| `mspbotsagent_list_agents` | List the agents of your workspace. |
| `mspbotsagent_list_connections` | List the apps your workspace has connected. |
| `mspbotsagent_list_connector_tools` | Read the on and off switch of each tool of one connector for one agent. The reply is short; ask for one tool's schema by name. |
| `mspbotsagent_list_runs` | List recent runs of one agent or of the whole workspace, newest first. |
| `mspbotsagent_list_skills` | List the skills available to agents in your workspace. |
| `mspbotsagent_list_sops` | List the SOPs, the procedures your agents follow. |
| `mspbotsagent_list_templates` | List the marketplace templates offered to your workspace. |
| `mspbotsagent_list_subagents` | List the other agents an agent can hand work to. |
| `mspbotsagent_list_triggers` | List what is set up to run an agent automatically. |
| `mspbotsagent_list_versions` | List an agent's versions, newest first, with who changed what and when. |
| `mspbotsagent_list_watches` | List what an agent is waiting for, with when each watch ends and whether it is still open. |
| `mspbotsagent_propose_notification_recipients` | Propose who gets an agent's approval e-mails or failure alerts; nothing changes until the owner confirms. |
| `mspbotsagent_push_watch` | Have the agent end a run now and be woken later, when a reply, a read-only check or a deadline answers what it is waiting for. |
| `mspbotsagent_remove_subagent` | Remove one subagent from an agent (asks first when the agent is switched on). |
| `mspbotsagent_rollback_agent` | Restore an earlier version as the agent's live configuration. |
| `mspbotsagent_run_trigger` | Start one run after a person switches the agent on in Agent Hub; turns on only a paused manual trigger. |
| `schedule_resume` | Pause a run until a time, then continue it in the same run. |
| `mspbotsagent_send_agent_message` | Send one message to an agent and wait for its answer, as a test turn or in its builder conversation, in a new or an existing thread. Starts a real run. |
| `mspbotsagent_rehearse_agent` | Rehearse an agent on one past ticket of your connected PSA: the agent works the ticket as it was created, every write is held (nothing changes), and you get the steps, the held writes, the credits and a link to the run. Charged as a run. |
| `mspbotsagent_send_standard_event` | Send one event of an approved event type, so a watch or trigger waiting on it fires. |
| `mspbotsagent_set_agent_twilio_tenant_config` | Set or clear workspace-level Twilio channel settings for an agent. |
| `mspbotsagent_set_connector_tools` | Turn a connector's tools on or off for one agent. |
| `mspbotsagent_try_connector_tool` | Try one read-only tool of a connector the agent uses and see its result, before the agent runs. |
| `mspbotsagent_set_sop_data_sources` | Record a system the agent's SOP should read data from. |
| `mspbotsagent_set_sop_name` | Name or rename the agent's SOP draft. |
| `mspbotsagent_set_sop_purpose` | Record what the agent produces and its boundaries. |
| `mspbotsagent_set_sop_section_visibility` | Show or hide sections in the agent's SOP document. |
| `mspbotsagent_set_sop_source` | Record or clear the original request the SOP was written from. |
| `mspbotsagent_teams_channel_preview` | Check a Teams channel post without posting it. |
| `mspbotsagent_teams_channel_send` | Post a new message to a Teams channel. |
| `mspbotsagent_update_agent` | Change an existing agent's instructions, skills or settings. |
| `mspbotsagent_update_agent_skill_files` | Add, change or remove files of one of an agent's own skills (asks first when the agent is switched on). |
| `mspbotsagent_upload_agent` | Upload a locally built agent as a new agent that starts switched off. |
| `mspbotsagent_upsert_agent_approval` | Require a person's sign-off before an agent takes a sensitive action. |
| `mspbotsagent_upsert_agent_evaluation` | Turn an agent's self-review on or off, or edit its rules. |
| `mspbotsagent_upsert_agent_permissions` | Change what an agent can do, or who owns it. |
| `mspbotsagent_upsert_trigger` | Set up or change when an agent runs automatically, or turn that off. |
| `mspbotsagent_validate_agent` | Check an agent package before uploading it. |

Claude normally asks you to approve each tool that changes something, so you see every change before it is made. Every change is recorded in the agent's version history, marked as made through the connector.

## What Claude cannot do

- **Switch an agent on or off.** Switching an agent on is done in Agent Hub, by a person. A newly uploaded agent starts switched off and runs nothing until someone switches it on in Agent Hub.
- **Confirm a client, go live, pause or resume a client.** The per-client rollout can be read from Claude but is changed in Agent Hub, by a person.
- Change an agent that belongs to someone else, unless you are one of its owners or have the dev role.
- Reach another workspace.
- Use a tool that is not in the table above. Tools are added over time and this page is updated when they are.

## If it does not connect

Check these in order:

1. **Signed in as yourself.** Sign in with your own MSPbots account and complete the sign-in Claude asks for.
2. **Right address.** The MCP URL must be the one for the environment you want: production or the test address from your MSPbots contact. Paste it again in full, with nothing added at the end.
3. **Restart the client.** Quit Claude Desktop completely and open it again, or start a new Claude Code session.
4. **Workspace connected.** Check in MSPbots Agent that the MSPbots Agent connector is connected for your workspace (Capabilities, Connectors).

If it still does not connect, contact MSPbots support and tell them which client you use, which environment, and the exact message Claude shows. Do not send your MCP URL or any password.
