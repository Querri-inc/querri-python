---
name: querri-cli
description: Work with the Querri data analysis platform via the querri CLI. Use this skill whenever the user wants to interact with Querri — creating or managing projects, uploading files, loading data sources, running analysis via chat, asking the Library agent, building dashboards, sharing resources, handling API keys, managing users, working with access policies, embedded analytics, or any other Querri CLI operation. Also use when debugging Querri CLI issues, scripting automation against the Querri API, or exploring what the querri command can do.
---

# Querri CLI Skill

Querri is a data analysis platform. The `querri` CLI talks to the Querri API.

**Install:** `pip install querri`
**Upgrade:** `pip install --upgrade querri`

The CLI is self-documenting — run `querri <command> --help` for full flag details.

## Start with the Library agent

For almost any request (a question about data, an analysis, a dashboard, a rule, a
View), ask the Library agent. It finds the right data and does the work:

```bash
querri library list-libraries                 # once per org
querri library use <library_id>
querri --json library chat "What was net revenue by region last quarter?"
querri --json library chat "Now make a dashboard of it"      # same chat
querri --json library chat "Something unrelated" --new       # fresh chat
```

Use `project chat` only to work inside one project you already have, and
`library ask` for a quick read-only answer with its SQL.

### Never call it finished unless it is

Every agent command says how the work ended, in its exit code and in `--json` as
`outcome`. **Only exit 0 (`done`) means finished.** The text can sound finished
when the work is not, so read the outcome, not the prose.

| Exit | `outcome` | What to do |
|---|---|---|
| 0 | `done` | Report the result |
| 1 | `failed` | Say it failed, and give `message`. Do not repeat it blindly: `error` says why (`credit_refused` means no credits left) |
| 10 | `needs_answer` | Put the question to the person. `choices` holds the options when there are any |
| 11 | `needs_approval` | Show the person what the agent wants to do. See below |
| 12 | `working` | It goes on in the background. Check it with `library job <chat_id>` |
| 13 | `partial` | Say what is missing: `message` names it |
| 14 | `cut_off` | The answer is incomplete. Say so; look at the chat before you ask again |

`project chat` also exits 10 when the agent gave its full answer and then offered a
next step. Report the answer, and pass on the offer.

### When it needs a yes

The agent asks before it creates, changes or deletes most things. The chat then
waits and refuses other messages (exit 11). **Only a person approves it,
in Querri: give them the link.**

1. Tell the person what the agent wants to do: each entry in `approvals` has a
   `plan` with `title`, `effects` and `warnings`.
2. Give them `chat_url`, and wait for them to say they have decided.
3. If they do not want it, cancel it. The action is not done, and the chat can go on:

```bash
querri library chat --chat-id <chat_id> --cancel
querri library chat --chat-id <chat_id> "Use Finance instead" --cancel   # and say what to do
```

### When it works in the background

```bash
querri --json library job <chat_id>               # read it once
querri --json library job <chat_id> --wait        # up to 8 minutes; --timeout SECONDS
querri library job <chat_id> --stop               # stop it; what it made is kept
```

It exits with the same codes; 11 here can mean a plan that a person starts
in Querri, so give them `chat_url`. Needs a signed-in person, not an API key.

## Critical: Global Flags Must Come First

`--json`, `--no-interactive`, `--project`, and `--chat` are **global flags** and must appear **before** the subcommand:

```bash
querri --json project list          # correct
querri project list --json          # WRONG — will error
querri --no-interactive project chat ...    # correct
```

`-p` is **reserved globally** for `--project`. No subcommand uses `-p` as a short alias.

## Auth

```bash
querri whoami                        # check who you're logged in as + host
querri auth login                    # browser-based login (interactive only)
querri --json whoami                 # machine-readable auth info
```

Tokens are stored at `~/.querri/tokens.json`. The CLI auto-refreshes them. For non-interactive/scripted use, set `QUERRI_API_KEY` instead of relying on stored tokens.

## Core Workflows

### 1. Upload a file and analyze it

```bash
# Upload a file (CSV, Excel, JSON, etc.)
querri --json file upload path/to/data.csv

# Create a project (auto-selects it as active)
querri --json project new "My Analysis"

# Add the file to the project (triggers ingestion + agent summary)
querri --json project add-source <file_id>

# Ask a question
querri --json project chat -m "What are the top 5 products by revenue?"
```

### 2. Non-interactive / scripted use

Always pass `--no-interactive` to prevent prompts and `--json` for parseable output:

```bash
FILE_ID=$(querri --json --no-interactive file upload data.csv | python3 -c "import sys,json; print(json.load(sys.stdin)['id'])")
PROJ_ID=$(querri --json --no-interactive project new "Automated Analysis" | python3 -c "import sys,json; print(json.load(sys.stdin)['id'])")
querri --json --no-interactive --project "$PROJ_ID" project add-source "$FILE_ID"
querri --json --no-interactive --project "$PROJ_ID" project chat -m "Summarize the data"
```

**Commands that delete, or that give someone access, ask first.** In a script they
do nothing and exit 1 (`confirmation_required`) unless you pass `--yes`. Get the
person's yes before you add it. These are every `delete`, `key new`, `user new`,
`user update` with a role, `share ... add`, `share source org`,
`workspace add-member` and `policy remove`.

### 3. Work with an existing project

```bash
querri --json project list                              # list all projects
querri project select "My Analysis"                     # fuzzy-match by name, set active
querri --json --project <id> project chat -m "..."      # use specific project without selecting
```

## Projects

```bash
querri project new "Name"                          # create + auto-select
querri project new "Name" -d "description"        # with description
querri project list                                # list all (FGA-filtered)
querri project get [project_id]                    # detail (default: active)
querri project select <name_or_uuid>               # set active project
querri project update [id] --name "New Name"       # rename
querri project delete <id> [--yes]                 # delete
querri project show [id]                           # visual step DAG
querri project run [id] --wait                     # run; exits 12 if --timeout passes first
querri project run-status [id]                     # check run status
querri project run-cancel [id]                     # cancel running pipeline
querri project add-source <file_id> [project_id]  # load a file into project
```

**FGA note:** Projects are only visible to users who have been granted access via FGA. A project created via the CLI will be visible in `project list` — if it's not, it means the FGA grant failed during creation (check server logs for `[FGA]` errors).

## Files

```bash
querri file upload path/to/file.csv               # upload single file
querri file upload file.csv --wait                # and wait until it can be queried
querri source ready --wait                        # wait for every source in the workspace
querri file upload "data/*.csv"                   # glob batch upload
querri --json file upload file.csv                # upload + get JSON with id
querri file list                                   # list uploaded files
querri file get <file_id>                          # file details + column info
querri file delete <file_id> [--yes]               # delete
```

Supported formats: CSV, Excel (.xlsx/.xls), JSON, Parquet, and others.

## Chat

`querri project chat` is the convenience command for sending messages to the AI in a project. `querri chat` is a management command for listing and inspecting chat sessions.

### Sending messages

```bash
querri project chat -m "What is the average revenue by region?"   # send message
querri project chat -m "break it down by region"                   # CONTINUES the same chat
querri project chat -m "..." --fast                                # quicker, no checking pass
querri project chat -m "..." --thorough                            # full checking (--model is ignored)
querri project chat -m "..." --reasoning                           # show reasoning traces
querri project chat show                                            # show conversation history
querri project chat cancel                                          # cancel active stream
```

**One chat per project — keep the thread going.** The CLI remembers which chat
each project is "in" (per-project, persisted in `~/.querri/tokens.json`).
Repeated `project chat -m "..."` calls on the same project **automatically
continue the same conversation** — you do **not** need to pass `--chat <uuid>`,
and this works whether the project came from `--project <id>` or
`project select`. Source loads from `project add-source` also land in that one
thread. So for a multi-step analysis, just keep calling `project chat -m "..."`:

```bash
querri --no-interactive --project "$PID" project chat -m "step 1: overview"
querri --no-interactive --project "$PID" project chat -m "step 2: now by region"   # same thread
querri --no-interactive --project "$PID" project chat -m "step 3: now by quarter"  # same thread
```

**Rarely use `--new`.** It forks a brand-new chat and fragments the analysis
across threads. Only reach for it when you deliberately want to start a fresh,
unrelated conversation in the project. Prefer continuing the existing chat;
if you ever need to target a specific chat explicitly, pass the global
`--chat <uuid>` flag (before the subcommand) rather than `--new`.

```bash
querri project chat -m "start a completely separate analysis" --new   # forks — avoid unless intended
```

Chat responses include `message_id`, `text` (the AI response), `tool_calls` (analysis steps run), `files` (any generated files), `reasoning`, and `outcome` with `exit_code` (see the table at the top).

### Managing chat sessions

All `querri chat` commands default to the active project and chat. Pass explicit IDs to override.

```bash
querri chat list [project_id]                              # list chats (default: active project)
querri chat get [project_id] [chat_id]                     # chat detail
querri chat new [project_id]                               # create a new chat session
querri chat stream [project_id] [chat_id] --message "..."  # stream to a specific chat
querri chat cancel [project_id] [chat_id]                  # cancel a specific chat
querri chat delete [project_id] [chat_id] [--yes]          # delete
```

## Views

A view is a named SQL query over sources that can be materialized into a table. Views are created either by writing SQL directly or by describing what you want to an AI authoring agent.

### Referencing sources in view SQL — `FROM {source:UUID}` (NOT a table name)

This is the single most important and least obvious thing about views, and it differs from `source query`:

- **View SQL** references each source with the placeholder token **`FROM {source:<source-uuid>}`** (lowercase-hex UUID). The server substitutes the token with a DuckDB scan of that source's materialized data before running the query. A plain table name like `FROM orders` will **not** resolve.
- **`source query`** (a different command, see Sources) registers the one source as a DuckDB view literally named `data`, so there you write `FROM data`.

```bash
# Direct SQL view over one source — note the {source:UUID} token:
querri view new --name "Orders limpios" \
  --sql "SELECT * FROM {source:1ab54fa0-1e9e-49bb-9b0a-8ce265f47ec1} WHERE status <> 'cancelled'"

# Join two sources — one token per source:
querri view new --name "Pedidos con cliente" \
  --sql "SELECT o.*, c.name FROM {source:<orders-uuid>} o JOIN {source:<customers-uuid>} c ON o.cust_id = c.id"
```

Get the UUIDs from `querri --json source list`. The token form is exactly `{source:UUID}` — the server parses it with the regex `\{source:([a-f0-9-]+)\}`, so uppercase or non-UUID strings will not match.

### Sources must be MATERIALIZED to be used in a view

A view can only scan a source that has a materialized **QDF** (the parquet/iceberg-backed table). If you reference a source that isn't materialized, `view run`/`view preview` fails with HTTP 422:
`Source '<uuid>' has not been materialized (no QDF attached)`.

- **CSV / JSON / Parquet uploads auto-materialize at upload time** → usable in views immediately. ✅
- **Excel (`.xlsx`/`.xls`) uploads do NOT auto-materialize.** By design, Excel files are registered-but-unparsed and only get a QDF on demand when an analysis (a project chat / `xlsx_inspect`) reads a specific sheet — so a brand-new `.xlsx` source has `row_count: null`, `columns: []`, and **cannot be referenced in a view**. ⚠️
- **Workaround for spreadsheets:** convert the sheet to CSV and upload that (`querri file upload data.csv`), then point the view at the CSV's source UUID.
- A **materialized view is itself a queryable source** — its UUID works both in `source query --source-id <viewid> --sql "... FROM data"` and as a `{source:<viewid>}` token inside another view.

### Two creation flows

**AI agent flow** — describe what you want; the agent writes the SQL (including the `{source:...}` tokens) and auto-generates a name and description:

```bash
querri view new --prompt "monthly revenue by product line"
querri view new -n "Revenue" --prompt "revenue by region"    # AI + custom name
```

⚠️ **Verify the source the agent chose.** The authoring agent picks which source(s) to scan and does not surface the chosen UUID in the CLI output — it can pick the wrong one. Always check `querri --json view get <uuid>` and read `sql_definition` to confirm the `FROM {source:...}` UUID is the one you intended; if not, fix it with `view update <uuid> --sql "..."`.

**Direct SQL flow** — provide the SQL yourself (with `{source:UUID}` tokens, see above); the view is created immediately:

```bash
querri view new --name "Orders" --sql "SELECT * FROM {source:<uuid>}"
```

Running `querri view new` with no flags drops into interactive mode, prompting for name, SQL, description, and AI prompt (all optional). At least one of `--prompt` or `--sql` is required.

### Iterating with `view chat`

After a view exists, continue the AI conversation to refine its SQL:

```bash
querri view chat <UUID> -m "join customers with orders by customer_id"
querri view chat <UUID> -m "add a filter for active customers only"
```

It exits 1 when the change failed and 10 when the agent waits for your reply.
`--json` prints the view, the agent's `text`, and `view_changed`. The server does
not report every failure here: if you asked for a change and `view_changed` is
false, the SQL is as it was.

### Other view commands

```bash
querri view list                                   # list all views
querri view get <uuid>                             # view details
querri view update <uuid> --sql "..."              # update SQL definition
querri view preview <uuid>                         # preview rows without materializing
querri view run [--view-ids <uuid,uuid>]         # materialize (omit for full DAG); 13 = some failed, 12 = still building
querri view delete <uuid> [--yes]                  # delete
```

## Sources

A source is a connected data set — either ingested from a file or synced from a connector. Sources are the raw inputs that projects and views query over.

```bash
querri source list [--search TEXT]                 # list all sources
querri source get <source_id>                     # source detail
querri source describe <source_id>                # schema: columns, types, row count
querri source data <source_id>                    # preview paginated row data
querri source query --source-id ID --sql SQL      # run SQL against source
querri source ask <source_id> "question"          # NL question on source
querri source new --name "X" --file f.json          # create source from JSON file
querri source update <source_id> --name "..."     # update config
querri source ready [--wait]                      # exits 0 when every source can be queried
querri source delete <source_id> [--yes]          # delete
querri source connectors                          # list available connector types
```

`source new` reads a JSON array of objects from `--file` or stdin.

**Important — `source query` table name**: The source data is registered in DuckDB as a view
called `data`. Always write `FROM data` in your SQL:

```bash
querri source query --source-id <ID> --sql "SELECT * FROM data LIMIT 10"
querri source query --source-id <ID> --sql "SELECT col1, COUNT(*) FROM data GROUP BY col1"
```

Using any other table name (e.g. `FROM source`, `FROM contacts`) will return HTTP 400.
(This `FROM data` convention is **only** for `source query`. Inside a **view's** SQL you instead
reference sources as `FROM {source:UUID}` — see the Views section.)

**Is a source materialized (queryable)?** There's no explicit `materialized` flag, but
`querri --json source describe <id>` (or `source get`) tells you: a materialized source has a
populated `row_count` and non-empty `columns`; an unmaterialized one (e.g. a freshly uploaded
`.xlsx`) returns `row_count: null` and `columns: []`. Only materialized sources can be queried
or referenced in a view (CSV/JSON/Parquet materialize on upload; Excel does not — see Views).

## Dashboards

Make and change dashboards with the Library agent:

```bash
querri library chat "Build a dashboard of revenue by region and month" --new
```

```bash
querri dashboard list
querri dashboard get <dashboard_id>
querri dashboard update <id> --name "..."         # name and description only
querri dashboard refresh <id> --wait              # exits 0 only when every project behind it ran
querri dashboard refresh-status <id>
```

`refresh --wait` exits 1 when no project ran and 13 when some did not
(`failed_projects` in `--json`). Delete a dashboard in the Querri app.

## Workspaces

A workspace is where things are homed: it decides who sees them by default and
what an agent searches. The active one rides on every request.

```bash
querri workspace list                     # kind: personal | named | company
querri workspace use finance              # slug, name or id; --none clears
querri workspace members finance          # user_id, email, name, role
querri --workspace finance <command>      # one command, without changing the stored one
```

`list` / `show` / `members` work with an API key (every workspace in the org) or
a login (the ones you can enter). `new`, `add-member` and `move` (files) need
`querri auth login`. `querri auth switch-org` clears the active workspace and
project — they belong to the old org.

## Data Library

The active library is stored per host + organization (`querri library use <id>`),
so switching org never aims commands at another org's library.

```bash
querri library list-libraries / use <id> / status
querri library get <node_id>                       # Views: build status, rows, workspace, shared to
querri library facts [--in finance]                # list Facts
querri library fact-kinds                          # what record-fact --kind accepts
querri library record-fact "Net revenue excludes tax" --kind rule -a <node_id>
querri library kpi-create "ARR" -c efficiency      # categories match any case
querri library move <node_id>... --to finance      # re-home Facts/KPIs/Collections/questions
querri library delete <node_id> [--yes]            # asks first
querri library view-build "Revenue" -s "Orders 2026" -s customers   # names or ids
querri library chat "build a view of orders by month"
querri library chat "Build the view"                # answer its choice card
querri library job <chat_id>                       # background work
```

Library creates (collections, questions, facts, KPIs) are homed in the active
workspace — sent as `workspace_id`, so it holds for an API key too.
`record-fact` prints server warnings (e.g. `targets_not_visible`: an attached
node can't be seen from the fact's workspace) on stderr; the fact is still saved.
A KPI is one measure with no breakdown — for "by region", build a View.

**Choice cards.** When the Librarian ends on a question ("Build this view?"),
`library chat` prints it with numbered options. In a terminal it prompts; in a
script it exits 10: send the option's label, or your own words, as the next
message in the same chat. (`--answer <number|label>` answers a card in the same
call that brings it up, so it sends your message first.) On a review card a plain
"yes" builds it, so send one only after the person said yes. `--json` returns the card as `choices`; when `--answer` was
used, `{"turns": [...]}`. The printed
reply is every text segment the agent streamed (`narrative`), not just its last
sentence.

## Sharing & Access

```bash
# Every `add` asks first; pass --yes in scripts.
# Any item → a whole workspace (type passes through; the server says what it shares)
querri share workspace add collection <id> --to finance [--relation editor]
querri share workspace remove collection <id> --from finance
querri share workspace list collection <id>
querri share project add <project_id> --workspace finance [--permission edit]

# Projects
querri share project add <project_id> --user-id <user_id> [--permission view]
querri share project remove <project_id> <user_id>
querri share project list <project_id>

# Dashboards
querri share dashboard add <dashboard_id> --user-id <user_id> [--permission view]
querri share dashboard remove <dashboard_id> <user_id>
querri share dashboard list <dashboard_id>

# Sources
querri share source add <source_id> --user-id <user_id> [--permission view]
querri share source org <source_id> [--permission view] [--disable]   # org-wide sharing on/off
```

## API Keys

```bash
querri key list
querri key get <key_id>
querri key new --name "My Key" --scopes "admin:projects:read,admin:projects:write"
querri key delete <key_id>       # new and delete ask first (--yes)
```

Valid scopes (an unknown name is rejected with `400 invalid_parameters`):
- `data:read` / `data:write`
- `embed:session:create`, `embed:role:assign` (grant a Custom Role the user does not hold at session create — permanently; needs `api.write_scopes.use` + `admin.embed.manage` + `admin.people.manage`)
- `admin:users:read` / `admin:users:write`
- `admin:policies:read` / `admin:policies:write`
- `admin:projects:read` / `admin:projects:write`
- `admin:dashboards:read` / `admin:dashboards:write`
- `admin:sources:read` / `admin:sources:write`
- `admin:files:read` / `admin:files:upload` / `admin:files:delete`
- `admin:keys:manage`, `admin:audit:read`, `admin:usage:read`
- `admin:permissions:read` / `admin:permissions:write`
- `admin:skills:read` / `admin:skills:write`
- `admin:library:read` / `admin:library:write` / `admin:library:seed`
- `*` (every scope, including `embed:role:assign`)

Scopes follow a person's role. A JWT login gets its active role's scopes (Guest is read-only). A key acts for its creator **and** its bound user: it keeps only the scopes both currently hold, and permission checks made for it (embed role grants, the user commands' role guards) use the permissions both hold. A new key can't carry more than they hold (`permission_denied`, reason `scope_exceeds_role`; the refused scopes are in the response body's `detail.error.scopes`). Only an Admin may bind a key to someone else (`permission_denied`, permission `org.admin`, reason `role_denied`). `--bound-user-id` can't be a pseudo id (`api_key:…`, `jwt:…`, `embed:…`, `public`, `embed-api`, the service id) — `400`. A key created by another key keeps that key's creator and bound user (a bound key can only create keys bound to the same user, else `400 invalid_parameters`), workspace, sources (equal or narrower) and exactly its access policies; each IP allow-list entry must sit inside one of the parent's IPs/CIDRs, and it can't expire later or have a higher rate limit than the parent. Servers released after 2026-10-21 apply all of this; earlier servers cap only keys created in Settings, and check embed role grants against the bound user, else the creator.

## Users

```bash
querri user list
querri user get <user_id>
querri user new --email "user@example.com" --first-name "..." --last-name "..."
querri user update <user_id> --role admin --first-name "..."   # admin | member | guest
querri user update <user_id> --role-id ev-datapro            # a Custom Role, by id or key
querri user new --email "user@example.com" --role-id ev-datapro
querri user delete <user_id>     # new, delete and a role change ask first (--yes)
```

With `--role-id` the seat follows the custom role; pass `--role` too only if it
names the same seat (else `role_conflict`). `querri role list` shows the roles.

On servers released after 2026-10-21, `user new` / `update` / `delete` (and `session get` for a user that doesn't exist yet) can be refused: `escalation_denied` (403, exit 6 — you'd give or remove a role with permissions you don't hold; for a key, permissions its creator and bound user don't both hold; the body lists them under `missing`) or `last_admin` (409, exit 1 — the org must keep an Admin).

## Access Policies (Row-Level Security)

```bash
querri policy list
querri policy get <policy_id>
querri policy new --name "Region Filter" --source-ids <source_id> --row-filters '[...]'
querri policy update <id> --name "..." --source-ids "..." --row-filters '[...]'
querri policy assign <policy_id> --user-ids <user_id1,user_id2>
querri policy remove <policy_id> <user_id>
querri policy resolve --user-id <user_id> --source-id <source_id>  # effective access
querri policy columns [--source-id <source_id>]                    # available columns
querri policy delete <id>
```

## Embedded Analytics (Sessions)

```bash
querri session new --user-id <user_id> [--origin <url>] [--ttl 3600] [--role <role id or key>]
querri session list
querri session get --user <user_id> [--role <role id or key>]   # get-or-create convenience
querri session refresh --token <token>
querri session revoke --session-id <session_id>
querri session ui-config --org <org_id>            # public embed UI config (chrome/theme/privacy)
```

`--role` grants are **permanent**: a role the user doesn't hold is added to their role assignment (later sessions and the app see it). `session revoke` does not remove it; an admin removes it in Settings → People. No `role_id` in the output with `--role` set means the role was not applied — an older server ignores `--role` and the session runs as the user's own role. `session new`, `session refresh` and `session list` show `Role ID`.

## Administration

```bash
querri usage org                                   # org-wide usage report
querri usage user <user_id>                        # per-user usage
querri audit list                                  # audit log events
querri audit list --action "project.create"        # filter by action
querri settings context                            # the org's AI context (Settings → Customize)
querri flags list [--on]                           # feature flags decided for this org
```

## Environment Variables

| Variable | Purpose |
|---|---|
| `QUERRI_API_KEY` | API key (preferred for scripting over stored JWT) |
| `QUERRI_HOST` | Server host (default: `https://app.querri.com`; locally: `http://localhost`) |
| `QUERRI_ORG_ID` | Organization ID override |
| `QUERRI_PROJECT_ID` | Active project override (same as `--project`) |
| `QUERRI_CHAT_ID` | Active chat override (same as `--chat`) |
| `QUERRI_USER_ID` | User ID for operations that require one |

## JSON Output Shape Reference

See `references/json-shapes.md` for the exact fields returned by each command.

## Errors and Exit Codes

| Exit | Meaning |
|---|---|
| 0 | Success |
| 1 | Other error |
| 2 | Authentication failed |
| 3 | Not found |
| 4 | Rate limited |
| 5 | Server error |
| 6 | Forbidden (403) — e.g. `permission_denied`, `insufficient_scope`, an embed role refusal |
| 10 | The agent needs your answer |
| 11 | The agent needs your approval |
| 12 | Still working; you stopped waiting, or it goes on in the background |
| 13 | Only partly done |
| 14 | Cut off, or an ending this version does not know |

With `--json`, every error prints one JSON object on stdout — the same keys and values as CLI
2.1.0, plus `exit_code` (the process exit code; added in 2.2.0). An API error prints:

```json
{"error": "api_error", "message": "...", "code": "permission_denied", "status": "403",
 "type": "permission_error", "request_id": "req_...", "doc_url": "...", "exit_code": 6}
```

- `error`: `auth_failed` (401), `not_found` (404), `rate_limited` (429), `server_error` (5xx),
  `not_implemented` (501), else `api_error` — **a 403 is `api_error`**, as in 2.1.0.
- `code`: the API error code when the server sent one (e.g. `permission_denied`,
  `escalation_denied`, `last_admin`), **else the exit code** (a number). Read `exit_code` for
  the exit code; don't infer it from `code`.
- `status`, `type`, `request_id`, `doc_url`: present only when set; `status` is a string.
- `permission` / `reason` are **not** JSON keys (2.1.0 never printed them). Text mode appends them
  to the message (`(permission: dashboards.list.view, reason: role_denied)`); the Python SDK
  exposes them as `APIError.permission` / `.reason`.

Other errors print `{"error": "<kind>", "message": "...", "code": <exit code>, "exit_code": <exit
code>}` (plus `hint` on a missing-credentials error). `querri auth switch-org` with one org prints
`{"error": "single_org", "message": "...", "exit_code": 1}`.

Agent commands that end without finishing print their normal output plus `outcome`, `exit_code`
and `message`. A `failed` or `cut_off` one also has `error`, a short reason.

## Troubleshooting

See `references/troubleshooting.md` for common issues and fixes.
