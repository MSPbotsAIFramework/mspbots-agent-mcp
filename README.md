# mspbots-agent-mcp

MCP server for the **MSPbots Agent Platform API** — exposes the Agent Platform's
connector inventory, agent triggers (scheduled/event tasks), and per-agent policy
(permissions, self-evaluation, human-in-the-loop approval) to MCP clients.

It follows the same design as the sibling `ticketqa-mcp` service: stateless, no
stored credentials, per-request header authentication over the
[Model Context Protocol](https://modelcontextprotocol.io/) (Streamable HTTP/SSE
transport).

<div align="center">

## MSPbots Connector

**The MCP Gateway built for MSPs: visible, controlled, and your data stays where it belongs.**

[**Get started at connect.mspbots.ai →**](https://connect.mspbots.ai)

</div>

---

MSPbots Connector gives your AI clients one MCP URL to reach your entire MSP stack (RMM, PSA, documentation, security, finance), and gives you control over who can call which tool and a record of everything that was called.

**Hosted service: [connect.mspbots.ai](https://connect.mspbots.ai)** · Free to use.

### Why Connector

![MSPbots Connector](https://stgoss.mspbots.ai/files/mcp/mspbots-mcp.png)

| | |
|---|---|
| **Visible** | Every tool call is logged: who, which vendor, when. Usage dashboard, CSV export, SIEM streaming. |
| **Controlled** | Role-based, per-tool allowlist. Deny by default. |
| **Protected** | Credentials encrypted per record. AI clients never see your vendor passwords or tokens. |
| **MSP-native** | Built for the MSP stack only: RMM, PSA, documentation, security, finance. |

### Quick start

1. **Sign up** at [connect.mspbots.ai](https://connect.mspbots.ai).
2. **Connect your vendors.** Pick from 150+ connectors and authorize each one on the vendor's own page, or bring your own API keys. No extra vendor accounts needed.
3. **Set access.** Create roles and decide which tools each role may call. Nothing is allowed until you allow it.
4. **Add your MCP URL to your AI client.** Copy the URL from your Connector dashboard into Claude, ChatGPT, Cursor, VS Code, Gemini, Codex, or any MCP-capable client.
5. **Ask your AI to do real work**, and watch every call appear in the audit log.

### Features

**Unified gateway**
- One MCP URL for all your AI clients
- 150+ connectors across the MSP stack
- Custom MCP servers supported, free
- Authorization happens on each vendor's own page; the AI never sees passwords or tokens
- Bring your own credentials: use the vendor API keys you already have
- Multiple accounts per app; connect once, reuse across AI clients
- Tool search: finds the right action for the task
- One sign-in; vendor credentials are injected behind the scenes and OAuth tokens refresh automatically

**Visibility**
- Audit log for every tool call (who, which vendor, when)
- Usage dashboard: call volume, top vendors, error rate, per-user activity
- Export audit logs to CSV, or stream to Loki, Graylog, or LogScale (SIEM)
- Optional recording of tool arguments and result summaries (off by default, enabled per organization)

**Control**
- Per-role, per-tool allowlist, deny by default
- owner / admin / member roles
- SCIM provisioning with Entra ID, Okta, JumpCloud, and Google Workspace

**Security**
- Credentials encrypted one record at a time (AES-256-GCM, per-record key)
- AI clients authenticate with OAuth 2.1 + PKCE
- Vendor responses are scanned for prompt-injection patterns and returned as structured data. This is one layer of defense, not a guarantee against every attack.
- Static egress IP for customer firewall and API allowlisting

### Pricing

**Free.**

Links: [connect.mspbots.ai](https://connect.mspbots.ai) · [mspbots.ai](https://mspbots.ai)

---

## When would you use this

This MCP is meta: it doesn't wrap a customer-facing integration, it wraps the
Agent Platform's own admin/config API for an agent. The "users" are platform
admins/builders setting up an agent, or an agent introspecting/adjusting its
own configuration:

- "What connectors does this tenant have hooked up, and which are actually
  connected right now?" → `mspbotsagent_get_connectors`
- "What connectors can *this agent* use / what does it pull data from?" →
  `mspbotsagent_get_sop_data_sources` (agent-scoped — not
  `mspbotsagent_get_connectors`, which is tenant-wide)
- "Make this agent run every Monday morning to summarize open tickets" →
  `mspbotsagent_upsert_trigger` (type `recurring`)
- "Kick this agent off automatically whenever a new ConnectWise ticket comes
  in" → `mspbotsagent_upsert_trigger` (type `event`, after checking
  `mspbotsagent_get_trigger_catalog`)
- "Wait until Friday 9am, then carry on with this task" → `schedule_resume`
- "Lock down what this agent is allowed to do without asking first" →
  `mspbotsagent_upsert_agent_permissions`
- "Require a human to sign off before this agent issues a refund" →
  `mspbotsagent_upsert_agent_approval`
- "Write up this agent's SOP so it has a documented, repeatable procedure" →
  `mspbotsagent_set_sop_purpose` / the other `mspbotsagent_set_sop_*` tools
- "What SOPs does this tenant have / which are still drafts?" →
  `mspbotsagent_list_sops`

## Tools

Every tool takes its credentials from the request headers
(`X-API-Key` / `X-MSP-Tenant-Id` / `X-MSP-Host`) — no token is ever passed as a
tool argument.

### Connectors

| Tool | What it does | Parameters |
|---|---|---|
| `mspbotsagent_get_connectors` | List every connector on the current tenant, returning each one's name, whether it is installed, and its connection status | none |
| `mspbotsagent_list_connector_tools` | List one connector's tools **with their per-agent on/off switch state** (`enabled`); short by default, schemas on request | `agent_id`, `capability_id`, optional `include_schema`, `tool` |
| `mspbotsagent_set_connector_tools` | Switch a connector's tools on/off for one agent (single or batch) | `agent_id`, `capability_id`, `tools[]`, `enabled` |
| `mspbotsagent_try_connector_tool` | Call ONE read-only tool of a connector the agent uses, with the agent's own credentials and switches; result cut at 20000 characters (`truncated`); no run, no run credits, works on a switched-off agent | `agent_id`, `capability_id`, `tool`, optional `arguments` |
| `mspbotsagent_get_agent_setup` | Say whether one agent's Teams bot, phone number and connections are set up, with the Agent Hub link that finishes each item that is not ready (or a line saying an admin does it); read-only, no secrets | `agent_id` |
| `mspbotsagent_list_connections` | List the tenant's installed apps with the key an agent package uses (`package_name`), connection health and each app's tool names; read-only, no credentials or URLs | `connector` (optional filter) |

`mspbotsagent_get_connectors` is **tenant-scoped**: it takes no `agent_id` and
returns the same inventory regardless of which agent is being configured. For
the connectors a *specific* agent is declared to use, see
[`mspbotsagent_get_sop_data_sources`](#agent-sop-author) instead.

The two switch tools operate on **individual tools within a connector**.
A connector attached by mspbotsagent_upload_agent starts with all tools on
(tools it declares default-off excepted); one added later to an existing agent
starts all off. History logs only real changes. `capability_id` is the connector `id` returned by
`mspbotsagent_get_connectors` (or by a `mspbotsagent_get_sop_data_sources`
entry). `mspbotsagent_list_connector_tools` returns the same tool names as
`mspbotsagent_get_sop_data_sources`, adding each tool's `enabled` flag. By
default it returns only `name` and `enabled` (plus `label` / `buildOnly` when
present) so a connector with ~30 tools is not cut off; pass `tool=<name>` for
one tool with its description and `inputSchema`, or `include_schema=true` for
all of them (large).
`mspbotsagent_set_connector_tools` affects only the tool names you pass;
`enabled: false` switches them off (the agent can no longer see or call them),
`enabled: true` switches them back on. A change takes effect on the agent's
**next chat** — there is no ~30s restart to wait out and no need to start a new
thread. The "MSPbots Agent Platform" system connector is fixed: its tools
cannot be switched per agent, and a call on it is refused with an error
(never reported as success); limit an agent through its instructions or an
approval rule instead. For "all on / all off", read the current names first and pass the whole
batch in **one** call (`restartRequired` in the response is always `true`, but
the agent picks the change up on its next chat regardless; `pending: true`
means the switch was saved but not yet synced to the agent's config).

`mspbotsagent_get_connectors` returns one row per connector:

| Field | Description |
|---|---|
| `name` | Connector display name |
| `integration` | Connector/integration key (e.g. `connectwise-command`) |
| `scope` | Connector scope (e.g. `mspbots`) |
| `managed` | How it is managed (e.g. `gateway`) |
| `installed` | Whether it is installed/enabled (bool, from the API's `enabled`) |
| `connected` | Whether it is currently connected (bool, from the API's `connected`) |
| `status` | Derived status: `not_installed` / `connected` / `installed_disconnected` |

> Every connector the API returns also carries a very large base64 `logo` field —
> this service **strips it** to keep responses lean.

Backing endpoint: `GET /apps/mb-platform-agent/api/capabilities/connectors`, which
returns `{"success": true, "data": {"list": [ {connector}, ... ]}}`.

### Triggers (agent scheduled / event tasks)

A trigger runs an agent automatically: on a cron schedule (`recurring`) or when an
event fires in an external integration (`event`). Its primary key is `taskId`, and it
belongs to one `agentId`.

| Tool | What it does | Parameters |
|---|---|---|
| `mspbotsagent_list_triggers` | List all of an agent's triggers (paginated) | `agent_id` (required), `page` (default 1), `page_size` (default 50) |
| `mspbotsagent_upsert_trigger` | Create or modify a trigger (with `task_id` = modify, without = create) | `agent_id`, `task_id`, `name`, `prompt`, `type` (`recurring`/`event`), `enabled`, `expires_in_days` (1-3650; expires at the end of the UTC day N days from the save; omit = platform default of 60 days on create, unchanged on update), `expires_at` (exact end date `YYYY-MM-DD`, or `never` for no end; not together with `expires_in_days`); event: `trigger_conditions` (a list of `{field, operator, value}`, all must match, or one `{op: AND|OR, conditions: [...]}` group; fields and operators per event from `mspbotsagent_get_trigger_catalog`; on update replaces all conditions; an invalid condition is refused with the platform's reason and nothing is saved); recurring: `schedule` (cron, 1h minimum), `timezone`, `run`; event: `trigger_integration`, `trigger_events`; MSPbots Forms: `form_ids`, `client_required` (needs `form_ids`; on update `form_ids` replaces the whole filter) |
| `schedule_resume` | Pause the current run until a time, then resume it in the same run (same `key` again moves the wait) | `resume_at` or `resume_in` (exactly one), `key`, `reason`, `timezone`, `wake_on`, `cancel_on`, `ticket` |
| `mspbotsagent_get_notification_recipients` | Read who gets an agent's approval e-mails and failure alerts (names only; `isDefault` true = the owners) | `agent_id` |
| `mspbotsagent_propose_notification_recipients` | Propose a change to one of the two lists. Never saves: the owner must confirm on the card in the chat; only users of the agent's own tenant can be listed; an unknown or ambiguous name is not proposed and the answer lists the candidates | `agent_id`, `recipient_list` (`approval`/`failure`), `operation` (`set`/`add`/`remove`/`clear`), `people`, `include_owners` |
| `mspbotsagent_teams_channel_preview` | Check a Teams channel post through the platform's safety gate without posting (allowed / denied + reason + the rendered message; nothing is posted, logged or counted) | `team_id`, `channel_id`, `body`, `body_content_type`, `subject`, `importance`, `mention_user_ids` |
| `mspbotsagent_teams_channel_send` | Post to a Teams channel through the safety gate: needs the agent's channel-send switch on, the channel on its list, the channel in the client's Microsoft 365 tenant, and under 20 posts/hour/channel; every attempt is logged | same as preview |
| `mspbotsagent_delete_trigger` | Delete a trigger (cannot be undone) | `task_id` (required) |
| `mspbotsagent_get_trigger_catalog` | List the integration + events combinations that are valid for event triggers | none |
| `mspbotsagent_list_forms` | List the tenant's forms (`id`, `name`, `status`) to pick one for a MSPbots Forms trigger | none |
| `mspbotsagent_run_trigger` | Start one run on an agent switched on by a person; enables only a paused manual trigger | `task_id` (required) |
| `mspbotsagent_send_agent_message` | Write tool. Send one message to an agent and wait for its answer (one blocking turn, up to 300 s; if the wait runs out the run keeps going, never re-send). `mode: test` is a test turn as on the agent page (works on a switched-off agent; the agent's writes ask first or are held); `mode: build` is the agent's builder conversation (changes the agent makes to itself appear in its version history as made by the builder chat). Without `thread_id` a new thread starts; with the `threadId` of an earlier call the same thread continues. Returns `reply`, `runId`, `threadId`, `status` (`completed`, `interrupted`, `no_reply`) and a run `url`. Only agents of the connector's own tenant; `build` needs an agent that has a SOP | `agent_id`, `message`, `mode` (all required), `thread_id` (optional) |
| `mspbotsagent_rehearse_agent` | Write tool. Rehearse an agent on one past ticket of the tenant's connected PSA (HaloPSA today; the platform decides which PSAs are supported): the agent works the ticket as it was created, by its own instructions (any agent, On or Off, any stage), every write is held and recorded and nothing changes in the PSA or other systems. The run is labelled Rehearsal in the agent's Runs and charged as a run. With `ticket_id` it starts one rehearsal (never retried) and waits up to `wait_seconds` (default and maximum 120); with `run_id` it only reads that rehearsal. Returns the outcome, the steps, the held writes (system, action, target, payload summary), the credits, the run link and the agent's output (masked, 8,000 characters per part), which ends with the section "What I did vs what the technician did" the agent writes from the ticket's technician records after its own work (the same text the run page shows under Result); still running at the wait limit returns the run id and link: call again with `run_id`. Refusals (no rights, no PSA connection, sign-in needed, unsupported PSA, ticket not found, already running) are the platform's text and start nothing. Only agents of the connector's own tenant; a bare tenant key is refused | `agent_id` (required), `ticket_id` or `run_id` (exactly one), `wait_seconds` (optional, 0-120) |

> Creating via `upsert` requires `agent_id`/`name`/`prompt`/`type`; `recurring` also
> requires `schedule` (cron, 1h minimum interval), and `event` requires
> `trigger_integration` + `trigger_events`, whose combination must appear in the
> `get_trigger_catalog` catalog. When modifying, submit only the fields you want to
> change.
>
> A MSPbots Forms trigger is `type` `event`, `trigger_integration` `mspbots-forms`,
> `trigger_events` `["response.submitted"]` (runs when the form is submitted; `response.executed`
> is only sent by the form's "Execute once") and `form_ids` from `list_forms`. It is created
> off; a person switches it on in Agent Hub.
>
> Backing endpoints: `GET|POST /api/tasks`, `GET /api/tasks/forms`, `PUT|DELETE /api/tasks/:taskId`,
> `GET /api/tasks/trigger-catalog`, `POST /api/tasks/:taskId/run`.

### Agent policy (permissions / evaluation / approval)

All three blocks of configuration hang off the **same agent record**: the reads share
one GET, and the writes share one **partial** PUT. So **do not write to the same agent
concurrently** (partial patches overwrite each other); and when a read comes back with
`policyError=true`, the upsert tools **refuse to write `permission`/`interruptOn` back**
(owners-only updates are unaffected) to avoid persisting a broken policy. The primary
key is `agentId` throughout.

| Tool | What it does | Parameters |
|---|---|---|
| `mspbotsagent_get_agent_permissions` | Read the permission config: `permission` / `interruptOn` / `owners` / `tools` (read-only) / `policyError` | `agent_id` (required) |
| `mspbotsagent_upsert_agent_permissions` | Update tool permissions, interrupt settings and ownership (partial; the three keys are independent, so sending owners alone is valid); returns `{success, id, updatedAt}` | `agent_id` (required), `permission` (tool→`allow`/`ask`/`deny`), `interrupt_on` (tool→`true` or `{allowed_decisions, description}`), `owners` (`[{userId, name, email}]`), `approver` (tool→`{mode: owner\|user\|agent, user (id or email)}`; per-tool Approver, only for tools that ask first, written one tool at a time through the platform's tool-approvers route; refused with a plain-text error otherwise) — at least one of the four |
| `mspbotsagent_get_agent_evaluation` | Read the self-evaluation config `review = {rules, max_iterations}` | `agent_id` (required) |
| `mspbotsagent_upsert_agent_evaluation` | Set/update the self-evaluation rules (an empty `rules` array turns self-evaluation off); returns `{success, id, updatedAt}` | `agent_id` (required), `rules` (rule array), `max_iterations` |
| `mspbotsagent_get_agent_approval` | Read the human approval rules `approval` (array) | `agent_id` (required) |
| `mspbotsagent_upsert_agent_approval` | Set/update the human approval rules (an empty array removes every approval gate); returns `{success, id, updatedAt}` | `agent_id` (required), `rules` (approval rule array) |
| `mspbotsagent_update_agent` | **Write tool; edits the live agent.** A switched-off agent is changed at once. A switched-on agent is changed only after the person confirmed (PRD-22577): the first call writes nothing and returns the change list (before/after per part) with a one-time confirmation value; the client shows it and asks the person; a second call with `confirmation` applies exactly that change (single use, this agent and this change only, 10 minutes; refused if the agent changed in between). `dry_run` returns the change list for any agent and writes nothing. Effective from the agent's next run; recorded in its version history as made through the MCP connector, marked confirmed when a value was used. Changes instructions, name, description, a fixed list of settings and skills on/off; cannot switch the agent on/off. Instructions must end with the "How to write your final reply" section from the server instructions | `agent_id` (required), `name`, `description`, `instructions`, `settings` (`model`, `toolCallLimit`, `recursionLimit`, `maxRunTimeSeconds`, `creditBudgetPerRun`, `circuitBreakerMaxRuns`, `circuitBreakerWindowMinutes`, `allowReply`, `askMemory`), `skills` (`[{ref, enabled, type}]`), `version_note`, `dry_run`, `confirmation` — at least one change, or `confirmation` alone |
| `mspbotsagent_list_versions` | Read only. An agent's versions, newest first: who, when, through what (Agent Hub, Agent Hub builder chat, MCP, API) and a summary of what changed; `confirmed: true` on a change applied with an update_agent or rollback_agent confirmation value. Same history as the Versions list in Agent Hub; `version` is the input of `mspbotsagent_rollback_agent` | `agent_id` (required), `limit` (optional, default 20, max 100) |
| `mspbotsagent_rollback_agent` | **Write tool; destructive.** Restores an earlier version as the agent's live configuration; recorded as a new version naming the person (`confirmed: true` when a confirmation value was used). On a switched-on agent the first call changes nothing: it returns the target version, the changed parts with before/after and a one-time confirmation value (one use, this agent and this target version, 10 minutes); the agent is rolled back only when the call is repeated with that value after the person confirmed. A switched-off agent is rolled back in one call; `dry_run` previews any agent. Owners and the dev role only. Does not change the agent's on/off state and does not stop a run in progress | `agent_id` (required), `version` (required on the first call, number from `mspbotsagent_list_versions`; optional with `confirmation`), `dry_run` (optional), `confirmation` (optional) |
| `mspbotsagent_list_runs` | Read only. Recent runs of one agent (or the whole tenant), newest first, as text: status, start time, trigger kind (live, rehearsal, test), cost in credits, token total (`tokens unknown` when not recorded), approvals waiting, and the ids `mspbotsagent_get_run` needs; each line ends with `link:` to the run on the agent page. Cost is read per run from the run detail, so it matches Agent Hub; "cost unavailable" means not known. The header says `N shown of T` (T is what paging reaches; `about T` when approximate), names the range used, and notes that chats, wake-ups and steps resumed after an approval are not runs | `agent_id`, `status` (running, success, failed, waiting_approval, stopped), `since`, `until` (ISO time, each alone or both, any age; UTC when no offset), `page`, `page_size` (all optional; default 10, max 20) |
| `mspbotsagent_get_run` | Read only. One run as text: steps in order, the final reply in full (up to 8000 characters per call, line breaks kept; a longer reply ends with an `output truncated at N characters` note naming the `reply_offset` to read the next part), a trace of every model call (model name, input / output / total tokens, duration) and every tool call (tool name, read or write, arguments, result or error, duration) with totals (calls and tokens summed over the model calls, plus credits; 25 trace steps per call, `step_offset` reads the next; a value cut at 600 characters ends with `truncated, N more characters` and `step_no` reads one step in full, 8000 characters per call, `value_offset` the rest; a run whose trace cannot be read prints `Trace: not available`), approvals waiting and their state, cost in credits, the error for a failed run, and a `Run page:` link to the run on the agent page. Secrets in step input, output and approval arguments are shown masked. A run of another tenant answers `not_found`. Cannot start, stop or decide anything | `agent_id`, `run_id`, `thread_id` (all required, from `mspbotsagent_list_runs`), `reply_offset` (optional, default 0: character to start the final reply at), `step_offset` (optional, default 0: first trace step), `step_no` (optional: show that one step in full), `value_offset` (optional, default 0: character to start the step's values at) |
| `mspbotsagent_archive_agent` | **Write tool; destructive.** Archives a switched-off agent: it disappears from `mspbotsagent_list_agents` and the Agent Hub agents list and runs nothing; its versions, runs and usage/cost are kept and `mspbotsagent_get_agent` still returns it marked `archived`. Owners (and the dev role), or a workspace admin when the agent has no owner. A switched-on agent is refused ("switch it off in Agent Hub first"); the tool never switches an agent off. No restore. Two steps: a call without `confirm` archives nothing and returns a preview telling Claude to ask the person; only a second call with `confirm=true` archives. Repeating the call is safe (`changed: false`) | `agent_id` (required), `confirm` (bool, default false) |

Rule object shapes:

- evaluation `rules[]`: `{ rubric, name, description, triggers: [regex/keywords] }`
- approval `rules[]`: `{ name, intent, triggers: [regex/keywords], tools: [...], decisions: [...] }`

> Backing endpoints: `GET /api/agents/:id` (shared by all three getters),
> `PUT /api/agents/:id` (shared by all three upserts, partial: writing
> `permission`/`interruptOn`, `review`, and `approval` respectively).

### Agents (list / read / upload)

Manage the tenant's own agent inventory — separate from the policy block above,
which only ever reads/writes an *existing* agent by id. `mspbotsagent_upload_agent`
always creates an **inactive draft**: the agent never runs and no parameter here
can switch it on, now or after any future edit — only a person in the platform
UI can do that. It is also **not idempotent**: a retried call creates a second
agent row.

| Tool | What it does | Parameters |
|---|---|---|
| `mspbotsagent_list_agents` | List the caller's own tenant's agents: `id` / `name` / `status` / `active` / `owners` / `template` (`id` and `version` it was installed from; null if none) (read-only) | `search` (name/description/model substring), `page` (default 1), `page_size` (default 20, max 100) |
| `mspbotsagent_get_agent` | Read one agent's full definition (plus `url`, the agent's `/next/agent/<id>` page link on the host of the call; `upload_agent` and `update_agent` replies carry it too): name, description, model, prompt, `permission`, `interruptOn`, `review`, `approval`, `steps`/`toolCallLimit`/`recursionLimit`, status, `active`, `owners`, plus the selected `connectors`, the platform's always-on `system_connectors` and the `triggers` (null with `config_unavailable` if that read fails), `template` (`id` and `version` of the marketplace template it was installed from; null if none; PRD-22961), and `approver` (per-tool Approver of the tools that ask first; null with `approver_unavailable` if that read fails) (read-only) | `agent_id` (required) |
| `mspbotsagent_upload_agent` | Upload a locally built agent definition as a new agent that starts switched off (only a person switches it on in Agent Hub or on the agent page) with the restricted permission default; optional `connectors` and `triggers` are validated before anything is created (unknown or not-installed connector, or invalid trigger, refuses the call) and read back in the answer, `partial: true` if one write fails after creation; a call with an `idempotency_key` an earlier call already used returns that first agent with `already_created: true` and creates nothing (PRD-22963); `prompt` must end with the "How to write your final reply" section from the server instructions | `name` (required), `model` (optional: Highest, High, Normal or Low; leave out for Normal), `prompt`, `description`, `permission`, `interrupt_on`, `review` (`{rules, max_iterations}`), `approval` (`{rules}`), `steps`, `tool_call_limit`, `recursion_limit`, `owners` (tenant user ids; optional when you are signed in as a person through the Connector: you become the owner and creator, required with the workspace key alone), `connectors` (ids or integration keys, max 20), `triggers` (max 10; no `enabled`/`run`), `idempotency_key` (optional; set by the platform on a replay, leave empty) |
| `mspbotsagent_validate_agent` | Check an agent package before uploading it: runs every check `upload_agent` runs before creating an agent and returns the same error text (a missing connector is named; a taken name too), or `valid: true`; with an `idempotency_key` it says `already_created: true` (agent id, name, url) when that key already made an agent; read-only, nothing is created | same as `mspbotsagent_upload_agent` |
| `mspbotsagent_list_skills` | List the skills available to agents in the tenant (MSPbots and the tenant's own): name, scope, one-line description, enabled; read-only | none |
| `mspbotsagent_list_templates` | List the marketplace templates offered to the tenant (the Create Agent page list), newest first: `id`, `name`, `purpose`, `version`, `kind`, `updated`, `publisher`, `connectors` (`{id, name, integration}`); never the tenants a template is offered to or publisher ids; read-only (PRD-22961) | `kind` (optional: `agent` or `sop`) |
| `mspbotsagent_get_template` | Read one marketplace template in full: the summary plus `agent`, `skills`, `connectors` (`{id, name, integration}` with allowed / denied tools), `onboarding_prompt`, `sop` and `missing_connectors` (used by the template but not offered to the tenant by the platform; not a connected-or-not check); an id not offered to the tenant is "Template not found"; read-only (PRD-22961) | `template_id` (required) |

`get_agent`, `upload_agent` and `update_agent` results carry `tenant` (`id`, and `name` when the platform sends it): the tenant the call ran in.

`permission`/`interrupt_on` accept the same shapes as the agent-policy tools above;
omitting both lands the new agent on the platform's restricted default permission,
not full autonomy. There is no `msteams`, `twilio`, `baseUrl` or `apiKey`
parameter — channel config and the BYO-LLM-gateway fields stay out of this tool's
typed signature by construction, not by a runtime check.

> Backing endpoints: `GET /api/agents` (`list_agents`), `GET /api/agents/:id`
> (`get_agent`, shared with the policy getters above), `POST /api/agents`
> (`upload_agent`) — all three require the platform's `{ apiKey: true }`
> route opt-in (PRD-22084).

### Agent SOP author

An agent's SOP (standard operating procedure) draft has 5 independent fields, each with
its own read and write tool, and each field writes through its own separate endpoint
(unlike permission/evaluation/approval above, which share a single
`PUT /api/agents/:id`). Every write has the same shape: `PUT {"value": ...}`. The
primary key is `agentId`.

> Even though each field has a different endpoint, all 5 still live on the **same agent
> record** (the `sopAuthor` sub-document), so the rule from
> permission/evaluation/approval applies here too: **do not write to the same agent's
> SOP fields concurrently**, or they may overwrite each other. The SOP itself is a
> document — a planning draft describing what the agent "should do"; the
> permission/evaluation/approval config above is the behavior policy that actually takes
> effect at runtime, deciding what the agent "can actually do". The two are
> complementary but distinct kinds of configuration.

> 🚫 **The two `*_sop_procedure` tools are currently not exposed.** Their
> `@mcp.tool` decorators are commented out in
> `src/mspbots_agent_mcp/tools/sop_author.py`, so they no longer appear in
> `tools/list` and cannot be called by external clients. The implementations stay in
> that file; re-enable by uncommenting the two decorators (and the matching entries in
> `tests/test_tools.py`). The rows below describe them as implemented; the other four
> SOP fields are unaffected.

| Tool | What it does | Parameters |
|---|---|---|
| `mspbotsagent_get_sop_name` | Read the SOP name | `agent_id` (required) |
| `mspbotsagent_set_sop_name` | Set the SOP name (non-empty, ≤60 chars, unique within the tenant, cannot be cleared) | `agent_id` (required), `value` (required) |
| `mspbotsagent_get_sop_source` | Read the source (the original task description the SOP was written from) | `agent_id` (required) |
| `mspbotsagent_set_sop_source` | Set the source (pass null to clear it) | `agent_id` (required), `value` (required, string or null) |
| `mspbotsagent_get_sop_purpose` | Read the purpose (markdown) | `agent_id` (required) |
| `mspbotsagent_set_sop_purpose` | Set the purpose (markdown) | `agent_id` (required), `value` (required) |
| `mspbotsagent_get_sop_data_sources` | Read the dataSources list (structured object) | `agent_id` (required) |
| `mspbotsagent_set_sop_data_sources` | Set the dataSources list (structured object) | `agent_id` (required), `value` (required, object) |
| `mspbotsagent_get_sop_procedure` 🚫 | Read the procedure (markdown) — **currently not exposed** | `agent_id` (required) |
| `mspbotsagent_set_sop_procedure` 🚫 | Set the procedure (markdown) — **currently not exposed** | `agent_id` (required), `value` (required) |

The dataSources `value` shape (each source stores only `integration`, no
`preconditions`):

```json
{
  "sources": [
    { "integration": "open-meteo" },
    { "integration": "ms-graph" }
  ]
}
```

Every entry `mspbotsagent_get_sop_data_sources` reads back is a connector (an MCP
server available to the agent); besides `integration` it carries connection status and
a tool list:

| Field | Type | Meaning |
|---|---|---|
| `integration` | string | Data source key |
| `org` | bool, optional | Present only when the source was added at the organization level |
| `found` | bool | `false` = the referenced connector has been deleted or disabled and is unusable; treat it as non-existent |
| `name` / `description` / `transport` / `endpoint` | string | Connector display info and its MCP endpoint (present only when `found`) |
| `connection` | string | Current connection status, see the table below. **Agent level wins over org level** |
| `tenantConnected` | bool | Whether an organization/tenant-level connection exists |
| `enabled` | bool | Whether the connector is enabled at the organization level |
| `managed` | string, optional | `"gateway"` for gateway-managed connectors |
| `tools` | array | The tools this connector provides (`{name, label, description}`); empty when not connected or when discovery failed |

`connection` values:

| Value | Meaning | How to treat it |
|---|---|---|
| `"agent"` | This agent connected with its own account (agent-level connection) | Usable |
| `"org"` | It is using the organization/tenant-level connection | Usable |
| `"none"` | Not connected (or the connector is disabled for the organization) | Not usable; the user has to connect it first |
| `"unavailable"` | The gateway status could not be read | ⚠️ **Does not mean disconnected** — it just could not be read at this moment. Do not call it "not connected" on this basis |

Two easy mistakes, both written into the tool descriptions:

- `connection` is a single value and agent wins. **When both levels are connected,
  `connection` shows only `"agent"`**, and the tenant half is only visible in
  `tenantConnected`. There is currently no symmetric standalone `agentConnected`
  boolean, so agent level can only be detected via `connection === "agent"`.
- `"none"` and `"unavailable"` must be handled differently: the former really is not
  connected (fine to prompt the user to go connect it), while the latter merely means
  the status could not be read (lean towards still-usable, and do not misreport it).

Summary test: usable = `found === true` and `connection ∈ {agent, org}` (with
`unavailable` leaning usable); unusable = `found === false` or `connection === "none"`.

> `mspbotsagent_get_sop_data_sources` is the **agent-scoped** answer to
> "what connectors does this agent use", and its rows carry connection
> status, so it usually answers "can this agent use X" on its own.
> [`mspbotsagent_get_connectors`](#connectors) is the tenant-wide inventory
> — reach for it when the question is not about a particular agent.

> Backing endpoints: `GET|PUT /api/agents/:id/sop-author/{name,source,purpose,data-sources-list,procedure}`.

### Agent skills

The skills available to an agent come in three kinds: `mspbots` (built into the
platform), `org` (shared across the organization), and `agent` (private to that agent).
Only an agent's own (`agent`) skills can be created, changed or deleted here; `mspbots`
and `org` skills can be listed and (org) read, never written: such a call is refused
with a plain reason and nothing changes. A skill is addressed by its `ref` (the `ref`
and `type` that `mspbotsagent_list_agent_skills` returns are exactly what
`mspbotsagent_update_agent`'s `skills` field takes to switch a skill on or off).

| Tool | What it does | Parameters |
|---|---|---|
| `mspbotsagent_list_agent_skills` | List the agent's skills with `ref`, `type`, name, description, `on`, scope, version, last change and file paths | `agent_id` |
| `mspbotsagent_get_agent_skill` | Read one skill back: SKILL.md and every other file (path and text), version, last change, `writable` | `agent_id`, `ref` |
| `mspbotsagent_create_agent_skill` | Create the agent's own skill; returns its `ref` and `type` | `agent_id`, `name`, `description` (required on the first call), `content` (SKILL.md text), `files`, `dry_run`, `confirmation` |
| `mspbotsagent_update_agent_skill_files` | Add or replace files (`files`) and remove files (`delete_paths`) of one skill; other files stay; publishes a new version | `agent_id`, `ref`, `files`, `delete_paths`, `note`, `dry_run`, `confirmation` |
| `mspbotsagent_delete_agent_skill` | Delete the agent's own skill and uninstall it | `agent_id`, `ref`, `dry_run`, `confirmation` |

**Confirm first on a switched-on agent.** The three write tools follow the same rule as
`mspbotsagent_update_agent`: on a switched-on agent the first call changes nothing and
returns the change list and a one-time confirmation value; the person is shown the list
and asked, and only then the tool is called again with `agent_id` and `confirmation`. A
switched-off agent is changed at once; `dry_run=true` only previews. Each applied change is
recorded in the agent's history as a "skill changed" entry marked as made through the MCP
(and as confirmed when a value was used). Switching a skill on or off is not a skill tool:
use `mspbotsagent_update_agent`.

Create takes `name` and `description` (the description goes into the SKILL.md front matter,
which the skill list shows); without `content` a minimal SKILL.md is generated. At most 40
files, 256 KB each.

> Backing endpoints: `GET /api/agents/:id/skills`, `GET /api/agents/:id/skills/:ref/files`,
> `POST /api/agents/:id/skill-changes` (mb-platform-agent; release the platform first).

### Agent subagents

A subagent is another agent of the same tenant that an agent can hand work to (Agent Hub stores
it as `agents/agent-<delegate id>.md` pointing at the delegate's assistant). Adding and removing
follow the `mspbotsagent_update_agent` rule (PRD-22577): a switched-off agent is changed at once;
on a switched-on agent the first call changes nothing and returns the change list with a one-time
confirmation value, and a second call with `confirmation` applies exactly that change. Each applied
add or remove is one entry in the agent's version history made by the signed-in person (marked
confirmed when a value was used), so `mspbotsagent_list_versions` shows it and
`mspbotsagent_rollback_agent` can undo it. The delegate's own instructions are not written here
(use `mspbotsagent_update_agent` on the delegate). The platform's refusals reach Claude as plain
text: delegate not found or in another tenant, delegate without assistant, the agent itself, a name
that is not a subagent, and an agent the signed-in person may not change.

| Tool | What it does | Parameters |
|---|---|---|
| `mspbotsagent_list_subagents` | List the agent's subagents: `file`, the delegate (`id`, `name`) and description; read-only | `agent_id` |
| `mspbotsagent_add_subagent` | Add another agent of the tenant as a subagent | `agent_id`, `delegate_agent_id` (required on the first call), `dry_run`, `confirmation` |
| `mspbotsagent_remove_subagent` | Remove one subagent; the delegate is not touched | `agent_id`, `name` (the `file` from the list; required on the first call), `dry_run`, `confirmation` |

> Backing endpoints: `GET /api/agents/:id/subagents`, `POST /api/agents/:id/subagent-changes`
> (mb-platform-agent; release the platform first: before that, add and remove answer a not-found error and list still works).

### Per-client agent setup (PRD-22853)

An agent that serves an MSP's clients is set up per client. Use the tools in this order: client setting
definitions, then the agent's required client settings, then a client's rules file, then a client test.
Every call runs as the signed-in person: the platform applies the same access rule as Agent Hub (the agent's
owners, the dev role, or anyone when the agent has no owners), the same compare-and-write for rules, and
records the version or history entry under that person. Changing the rollout (confirm, go live, pause,
resume) is not offered here; it stays in Agent Hub.

| Tool | What it does | Parameters |
|---|---|---|
| `mspbotsagent_list_client_setting_definitions` | Step 1: the tenant's client setting definitions (key, label, tenant default), the list the Settings tab offers | `agent_id` |
| `mspbotsagent_get_required_client_settings` | Step 2: the client settings the agent requires (a run for a client that lacks one waits) | `agent_id` |
| `mspbotsagent_set_required_client_settings` | Step 2: replace the required list with these definition keys (a key that is not a definition is refused before anything is saved; `[]` removes all); shows in the Settings tab and the agent's history | `agent_id`, `keys` |
| `mspbotsagent_get_client_rules` | Step 3: one client's rules file for the agent, its `hash` (the `base_hash` of the next write), who changed it and when, the agent's version | `agent_id`, `client_id` |
| `mspbotsagent_set_client_rules` | Step 3: write the file through the platform's compare-and-write; an outdated `base_hash` is refused with who changed it and the current text, nothing saved; a `Never` section is required | `agent_id`, `client_id`, `base_hash`, `sections` (`[{heading, body}]`), `preamble`, `overwrite` |
| `mspbotsagent_list_client_test_items` | Step 4: the ticket a test would use for each client, and the clients that have none | `agent_id` |
| `mspbotsagent_start_client_test` | Step 4: start a test on one item (a real run as the signed-in person); returns the test with its id; refused while one is running, with no item, or when the agent can run code | `agent_id`, `client_id`, `item_id` |
| `mspbotsagent_get_client_test` | Step 4: the client's latest test (running, passed or blocked, with its steps), the same view as the Clients & access drawer | `agent_id`, `client_id` |
| `mspbotsagent_get_client_rollout` | Read which clients the agent serves and each one's state. Read only | `agent_id` |

A platform that does not yet have these routes answers `not_available`.

### SOP library (list + synchronous chat)

> 🚫 **`mspbotsagent_chat_with_sop` is currently not exposed.** Its `@mcp.tool`
> decorator is commented out in `src/mspbots_agent_mcp/tools/sops.py`, so it no
> longer appears in `tools/list` and cannot be called by external clients (its
> dedicated tests in `tests/test_sops.py` are `@pytest.mark.skip`-ed to match).
> The implementation stays in that file; re-enable by uncommenting the
> decorator (and the matching entry in `tests/test_tools.py`, and the skipped
> tests). Everything below describes it as implemented; `mspbotsagent_list_sops`
> is unaffected and still exposed.

A **SOP** (standard operating procedure) is a tenant-level record, and creating one
also opens a **dedicated agent** for it. That agent is what
`mspbotsagent_chat_with_sop` talks to, which is why it takes only `sop_id`, never
`agent_id`. This is a different thing from [Agent SOP author](#agent-sop-author) above:
those tools edit the **SOP draft sections** attached to an agent, while these read the
**SOP library** and actually run a turn of conversation.

| Tool | What it does | Parameters |
|---|---|---|
| `mspbotsagent_list_sops` | List the tenant's SOPs with pagination, returning each one's status and owning agent | `search` (fuzzy match on name only, does not search the body), `status` (`draft`/`published`), `page` (default 1), `page_size` (default 20, max 100) |
| `mspbotsagent_chat_with_sop` 🚫 | Hold **one synchronous turn** of conversation with a SOP's agent: blocks until the whole turn finishes, then returns the reply — **currently not exposed** | `sop_id` (required), `message` (required), `thread_id` (continue the same conversation), `new_thread` (start a new one) |

`mspbotsagent_list_sops` returns the backend's `GET /api/sops` response as-is
(`{total, list}`; every field on each row, snake_case, nothing projected away —
e.g. `id`/`name`/`description`/`status`/`source`/`tags`/`agent_id`/`agent_live`/`updated_at`).
`agent_live` being `false` means that agent record no longer exists — the SOP is still
readable, but it cannot be talked to, and no parameter on either tool can bring it back.

**How "the user names a SOP in their own words" turns into a `sop_id`:**
the backend's `search` only does `name ILIKE '%…%'` (`service/sop/db.ts:88`) — it does
not match description / tags / body, and there is no fuzzy, synonym or cross-language
matching. **So a miss does not mean it does not exist**; it usually just means the
wording differs (the user says "the refund one", the SOP is called `Refund Handling`).
Dropping the user's own words straight into `search`, getting 0 rows, and then
answering "there is no such SOP" is the most expensive mistake on this path. The right
move is to **not pass `search`**, read each row's `name` + `description` and pick it
yourself, using `total` to decide whether to page. Use `search` only for a name fragment
you already know for certain. This guidance lives in the `search` parameter's own
description (parameter descriptions do not count towards the 500-char limit), and is
guarded by `test_search_param_warns_that_a_miss_is_not_an_absence` in
`tests/test_sops.py`.

**When you only have an `agent_id`**: every `list_sops` row carries `agent_id`, so list
them and match on it to get the `sop_id`; `mspbotsagent_get_usage_overview` rows carry
both `sopId` and `agentId` too. Do not try to parse the agent's name — although a SOP
agent is created as `${sop.name} #${sop.id}` and renames propagate, `PUT /api/agents/:id`
lets a user change `name` directly, which decouples it immediately, and an ordinary
agent can be given the same name too.

`mspbotsagent_chat_with_sop` returns
`sopId`/`sopName`/`agentId`/`threadId`/`status`/`reply`, where `status` explains an
empty reply:

| `status` | Meaning |
|---|---|
| `completed` | Ran normally; `reply` is the last user-visible assistant message of this turn |
| `interrupted` | Paused on a human approval gate, with `pausedActions` attached; someone has to decide in the Agent Platform before it continues |
| `no_reply` | Finished, but produced no assistant message |

`reply` is extracted the same way the frontend's `lastAssistantText` does it in
`components/assistant-ui/aegra/messages.ts`: scan backwards for a
`type=ai`/`role=assistant` message, skipping the internal messages the UI hides
(`rubric_grader`, `sop_context`, `sop_suffix`, `compact_summary`, `task_notification`).

> ⚠️ **This call path differs from the other tools in two ways — do not revert them to
> the defaults:**
> 1. It **turns retries off** (`retries=0`). A request that runs an agent is not
>    idempotent — re-sending after a lost response **runs the agent again** instead of
>    recovering the first result.
> 2. It raises the read timeout to **300s** (the 30s default cannot survive a real agent
>    turn; Aegra's own backstop is 1 hour). The error returned on timeout carries
>    `retryable=false` and says explicitly: do not re-send, ask again on the same
>    conversation instead.
>
> Backing endpoints: `GET /api/sops` (returns `{list, total}` when paginated),
> `GET /api/sops/:id` (to get `agent_id`), `POST /api/agents/:id/run/wait`. That last
> one **signals a failed run with HTTP 200 + `{"success": false}`** rather than a
> 4xx/5xx, so this tool checks the `success` field explicitly to avoid reading a failure
> as "succeeded but said nothing".

### Tool classes

Every tool is classified as `Read` (`readOnlyHint: true`), `Write (additive)`
(`readOnlyHint: false`, `destructiveHint: false`: creates or records something new, overwrites
nothing) or `Write (destructive)` (`readOnlyHint: false`, `destructiveHint: true`: overwrites,
removes or starts real runs). MCP clients use these hints to ask the person before a write.
A new tool must be added here with its class; `tests/test_tool_annotations.py` fails
otherwise. `Listed: no` tools are not registered today and keep their class for the day they are.

| Tool | Class | Listed |
|---|---|---|
| `mspbotsagent_add_subagent` | Write (additive) | yes |
| `mspbotsagent_archive_agent` | Write (destructive) | yes |
| `mspbotsagent_cancel_watch` | Write (destructive) | yes |
| `mspbotsagent_chat_with_sop` | Write (destructive) | no |
| `mspbotsagent_clear_sop_section` | Write (destructive) | yes |
| `mspbotsagent_create_agent_skill` | Write (additive) | yes |
| `mspbotsagent_delete_agent_skill` | Write (destructive) | yes |
| `mspbotsagent_delete_trigger` | Write (destructive) | yes |
| `mspbotsagent_get_agent` | Read | yes |
| `mspbotsagent_get_agent_approval` | Read | yes |
| `mspbotsagent_get_agent_evaluation` | Read | yes |
| `mspbotsagent_get_agent_permissions` | Read | yes |
| `mspbotsagent_get_agent_skill` | Read | yes |
| `mspbotsagent_get_agent_twilio_tenant_config` | Read | yes |
| `mspbotsagent_get_connectors` | Read | yes |
| `mspbotsagent_get_client_rollout` | Read | yes |
| `mspbotsagent_get_client_rules` | Read | yes |
| `mspbotsagent_get_client_test` | Read | yes |
| `mspbotsagent_get_required_client_settings` | Read | yes |
| `mspbotsagent_list_client_setting_definitions` | Read | yes |
| `mspbotsagent_list_client_test_items` | Read | yes |
| `mspbotsagent_set_client_rules` | Write (destructive) | yes |
| `mspbotsagent_set_required_client_settings` | Write (destructive) | yes |
| `mspbotsagent_start_client_test` | Write (destructive) | yes |
| `mspbotsagent_get_notification_recipients` | Read | yes |
| `mspbotsagent_get_run` | Read | yes |
| `mspbotsagent_get_sop_data_sources` | Read | yes |
| `mspbotsagent_get_sop_name` | Read | yes |
| `mspbotsagent_get_sop_procedure` | Read | no |
| `mspbotsagent_get_sop_purpose` | Read | yes |
| `mspbotsagent_get_sop_section_visibility` | Read | yes |
| `mspbotsagent_get_sop_source` | Read | yes |
| `mspbotsagent_get_trigger_catalog` | Read | yes |
| `mspbotsagent_list_forms` | Read | yes |
| `mspbotsagent_get_usage_overview` | Read | yes |
| `mspbotsagent_list_agent_skills` | Read | yes |
| `mspbotsagent_list_agents` | Read | yes |
| `mspbotsagent_get_agent_setup` | Read | yes |
| `mspbotsagent_list_connections` | Read | yes |
| `mspbotsagent_list_connector_tools` | Read | yes |
| `mspbotsagent_list_runs` | Read | yes |
| `mspbotsagent_list_skills` | Read | yes |
| `mspbotsagent_list_templates` | Read | yes |
| `mspbotsagent_get_template` | Read | yes |
| `mspbotsagent_list_sops` | Read | yes |
| `mspbotsagent_list_subagents` | Read | yes |
| `mspbotsagent_list_triggers` | Read | yes |
| `mspbotsagent_list_versions` | Read | yes |
| `mspbotsagent_list_watches` | Read | yes |
| `mspbotsagent_propose_notification_recipients` | Write (additive) | yes |
| `mspbotsagent_push_watch` | Write (destructive) | yes |
| `mspbotsagent_remove_subagent` | Write (destructive) | yes |
| `mspbotsagent_rollback_agent` | Write (destructive) | yes |
| `mspbotsagent_run_trigger` | Write (destructive) | yes |
| `mspbotsagent_rehearse_agent` | Write (additive) | yes |
| `mspbotsagent_send_agent_message` | Write (destructive) | yes |
| `mspbotsagent_send_standard_event` | Write (destructive) | yes |
| `mspbotsagent_set_agent_twilio_tenant_config` | Write (destructive) | yes |
| `mspbotsagent_set_connector_tools` | Write (destructive) | yes |
| `mspbotsagent_set_sop_data_sources` | Write (destructive) | yes |
| `mspbotsagent_set_sop_name` | Write (destructive) | yes |
| `mspbotsagent_set_sop_procedure` | Write (destructive) | no |
| `mspbotsagent_set_sop_purpose` | Write (destructive) | yes |
| `mspbotsagent_set_sop_section_visibility` | Write (destructive) | yes |
| `mspbotsagent_set_sop_source` | Write (destructive) | yes |
| `mspbotsagent_teams_channel_preview` | Read | yes |
| `mspbotsagent_teams_channel_send` | Write (additive) | yes |
| `mspbotsagent_try_connector_tool` | Read | yes |
| `mspbotsagent_update_agent` | Write (destructive) | yes |
| `mspbotsagent_update_agent_skill_files` | Write (destructive) | yes |
| `mspbotsagent_upload_agent` | Write (additive) | yes |
| `mspbotsagent_upsert_agent_approval` | Write (destructive) | yes |
| `mspbotsagent_upsert_agent_evaluation` | Write (destructive) | yes |
| `mspbotsagent_upsert_agent_permissions` | Write (destructive) | yes |
| `mspbotsagent_upsert_trigger` | Write (destructive) | yes |
| `mspbotsagent_validate_agent` | Read | yes |
| `schedule_resume` | Write (additive) | yes |

## Quick Start

### Docker (recommended)

```bash
docker compose up --build
```

The server starts on `http://localhost:8080`.

### Local (uv)

```bash
uv sync
python -m mspbots_agent_mcp
```

## Health Check

```bash
curl http://localhost:8080/health
# {"status": "ok"}
```

No credentials are required for the health endpoint.

## Authentication

Every request to `/mcp` must include the following HTTP headers (provided by the
MCP caller — kept consistent with `ticketqa-mcp`):

| Header | Type | Required | Description | Example |
|---|---|---|---|---|
| `X-API-Key` | string | Yes | An access credential already issued by the Agent Platform (JWT bearer token). This service forwards it verbatim as the downstream request's `Authorization: Bearer <token>`. | `X-API-Key: <jwt-bearer-token>` |
| `X-MSP-Tenant-Id` | string | Yes | Tenant identifier. Renamed to the `X_Tenant_ID` header when forwarded to the downstream API (the tenant is also embedded in the JWT). | `X-MSP-Tenant-Id: <tenant-id>` |
| `X-MSP-Host` | string | Yes | The host the Agent API lives on. | `X-MSP-Host: https://agent.mspbots.ai` |

> ⏳ **Transition (from 2026-09-23)**: `X-API-Key` replaces the former
> `X-MSP-Token`. Credentials saved before the rename still sit in the registry
> under the old name and the gateway injects them verbatim, so the middleware
> falls back to reading `X-MSP-Token` when `X-API-Key` is absent. When both are
> present `X-API-Key` wins. Once every tenant credential has been re-saved under
> the new name, delete the fallback in `server.py` and
> `tests/test_middleware.py::test_legacy_token_header_is_still_accepted`.
>
> `X-MSP-Tenant-Id` is **not** affected by this rename — still required, still
> forwarded downstream.

Missing any of the three headers returns `401 Unauthorized`.

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `MCP_HTTP_PORT` | `8080` | Listening port |
| `MCP_HTTP_HOST` | `0.0.0.0` | Listening host |

## MCP Endpoint

```
POST http://localhost:8080/mcp
```

Connect your MCP client with:
- Transport: `http` (Streamable HTTP / SSE)
- Headers: `X-API-Key`, `X-MSP-Tenant-Id`, `X-MSP-Host` (all required)

## Test Example

```bash
curl -X POST http://localhost:8080/mcp \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -H "X-API-Key: <token>" \
  -H "X-MSP-Tenant-Id: <tenant-id>" \
  -H "X-MSP-Host: https://agent.mspbots.ai" \
  -d '{
    "jsonrpc": "2.0",
    "id": 1,
    "method": "tools/call",
    "params": { "name": "mspbotsagent_get_connectors", "arguments": {} }
  }'
```

> ⚠️ This is a public repository. Never write real tokens, tenant ids or other
> sensitive values into any committed file — the `<token>` / `<tenant-id>` above are
> placeholders only.

### Start a run

`mspbotsagent_run_trigger(task_id)` starts one run after a person switches the agent on in Agent Hub. It is a non-idempotent write tool. It can turn on a paused manual trigger, but cannot turn on an agent or a paused schedule/event trigger. API-created schedules stay paused; a requested first run is reported as skipped.

### Talk to an agent

`mspbotsagent_send_agent_message(agent_id, message, mode, thread_id?)` sends one message to an agent and waits for its answer. `mode: "test"` is a test turn, as on the agent page; it works on a switched-off agent and the agent's write actions ask first or are held (`status: "interrupted"`, the action has not happened). `mode: "build"` is the agent's builder conversation, and needs an agent that has a SOP. Without `thread_id` a new thread starts; send back the `threadId` of an earlier reply to continue it. It is a non-idempotent write tool that starts a real run (build mode lets the agent change itself) and is never retried; if the 300 s wait runs out the run keeps going, so do not re-send. Only agents of the connector's own tenant can be addressed.
