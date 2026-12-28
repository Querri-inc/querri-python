# Data Library — CLI + SDK reference

The Data Library is Querri's knowledge-graph + semantic-search layer over Collections, Questions, Sources, Views, KPIs, and Facts. The `querri library` CLI subcommand + `client.library` SDK resource expose the full surface.

This doc is the user-facing reference. For module-level architecture see [`~/Q/Querri/server-api/querri_core/library/MODULE.md`](https://github.com/Querri-inc/server-api/blob/feat/data-overview/server-api/querri_core/library/MODULE.md) and the program-level [`documentation/data-library/`](https://github.com/Querri-inc/server-api/tree/feat/data-overview/documentation/data-library).

## Auth + setup

```bash
export QUERRI_API_KEY=qk_...
export QUERRI_ORG_ID=<tenant-id>      # required for API-key auth
export QUERRI_HOST=http://localhost   # dev; production defaults to https://app.querri.com
```

Most commands take `--library-id` explicitly. To save typing, set an active library once and subsequent commands pick it up:

```bash
querri library use lib_<tenant-id>_<uuid>
```

The active library is stored in `~/.querri/library_context.json`. Override per-call with `--library-id` or `QUERRI_LIBRARY_ID`.

## Quick start — the demo path

```bash
# 1. Create a library and select it.
querri library create-library "Primary Library"
querri library use <library-id-printed-above>

# 2. Seed it with realistic demo data (5 collections, 16 sources, ~150 series).
querri library seed-demo --fixture demo-acme

# 3. Inspect.
querri library status
querri library list Collection
querri library list ViewStub

# 4. Search semantically.
querri library search "customer churn signals"
querri library zoom "marketing attribution by channel" --zoom 50 --explain

# 5. Chat with the Librarian agent.
querri library chat "What collections relate to revenue?" --new --show-tools

# 6. Record a Fact (CLI-direct OR via the agent).
querri library record-fact \
  "orders.status enum gained 'awaiting_carrier' in Mar 2026" \
  --attach <source-node-id> --kind data_quality

# 7. Have the agent build a new view.
querri library chat \
  "Build a view called orders_by_country that sums total_amount grouped by shipping_country, using the orders source." \
  --show-tools
```

## CLI reference

All commands accept `--json` (a top-level flag, e.g. `querri --json library status`) for scripting.

### Workspace state

| Command | What it does |
|---|---|
| `querri library use <library-id>` | Set active library (persists across invocations). |
| `querri library status [--library-id <id>]` | Counts per node_kind + tenant + total. |
| `querri library health` | Tenant-scoped health probe (Mongo doc count, embedding model). |

### Create

| Command | What it does |
|---|---|
| `querri library create-library <name> [--summary <s>]` | New `Library` node. |
| `querri library create-collection <name> [--anchor "<text>"] [--summary <s>]` | New `Collection`. With `--anchor` also mints an `AnchorQuestion` + the `anchor_of` edge in one call. |
| `querri library create-question <text> [--refining] [--name <n>]` | Anchor question by default; pass `--refining` for a `RefiningQuestion`. |
| `querri library add-refining <anchor-id> "<text>"` | New `RefiningQuestion` linked to the anchor via `refines`. |
| `querri library link <a> <b> <relation> [--weight X] [--confidence X]` | Bidirectional edge between two existing nodes. `<relation>` is one of `contains`, `anchor_of`, `refines`, `parent_of`, `in_category`, `uses_source`, `uses_view`, `connector_provides`, `view_built_from`, `series_in`, `about`, `semantic_neighbor`, `mentions`. |

### Read

| Command | What it does |
|---|---|
| `querri library get <node-id>` | Fetch a single node by id. |
| `querri library list <node-kind> [--limit N]` | All nodes of a given kind in the active library. |
| `querri library search <query> [--kind K] [--limit N] [--surface S]` | Vector ANN search — flat top-K, no graph traversal. Fast surface. |
| `querri library zoom <query> [--zoom N] [--budget N] [--top-k N] [--threshold X] [--kind K] [--explain]` | Vector-seeded multi-focal graph zoom: ANN-resolves focals, BFS up to 2 hops, scores by `edge.confidence × edge.weight × (zoom/100)^hops`. `--explain` prints per-stage latency + algorithm decisions. |
| `querri library zoom --focal <id> [--focal <id>] [--zoom N]` | Skip ANN; zoom directly from given focal IDs (for iterative drill-in). |

### Write — facts + view commissioning

| Command | What it does |
|---|---|
| `querri library record-fact "<statement>" --attach <node-id> [--attach <id>] [--kind <K>] [--evidence <url>] [--confidence X]` | Create a `Fact` node + `about` edges to each `--attach` target. `--kind` is one of `contextual_note` (default), `data_quality`, `timing`, `scope_constraint`. |
| `querri library view-rename <view-stub-id> [--name "<name>"] [--display-name "<title>"] [--summary "<text>"]` | Rename / re-describe a view across BOTH its layers — the graph ViewStub (re-embedded for search/routing) and the legacy source doc the Sources tab renders. `--display-name` defaults to a sentence-cased `--name` (`revenue_by_channel` → `Revenue by channel`). SDK: `client.library.rename_view(...)`. |
| `querri library chat "<message>" [--new] [--chat-id <id>] [--answer <n>] [--cancel] [--show-tools]` | Ask the Library agent: questions, analysis, dashboards, rules, views. `--answer` answers its choice card. An action it needs a yes for is approved in Querri; `--cancel` drops it. `--show-tools` prints its tool calls. The chat id persists per library, so later calls continue the same conversation; `--new` starts fresh. |
| `querri library job <chat-id> [--wait] [--timeout <s>] [--stop]` | Read or stop the work the agent runs in the background. Needs a signed-in person, not an API key. |

The agent commands exit 0 only when the work is done: 1 failed, 10 needs your
answer, 11 needs your approval, 12 still working, 13 partly done, 14 cut off.
`--json` has the same in `outcome` and `exit_code`.

### Bulk / admin

| Command | What it does |
|---|---|
| `querri library seed-demo [--fixture <name>]` | Apply a named demo fixture (currently: `demo-acme`). Writes both library_graph stubs AND real legacy `sources` + `connectors` docs so the Views agent can resolve fixture sources. Idempotent. |
| `querri library backfill [--library-id <id>] [--no-series]` | Walk the tenant's existing `connectors` + `sources` collections and create matching stubs in `library_graph`. Idempotent. |

## SDK reference

Sync (`client.library`) and async (`client.library` on `AsyncQuerri`) have identical surfaces.

```python
from querri import Querri

client = Querri(api_key="qk_...", org_id="<tenant>", host="http://localhost")

# Workspace
status = client.library.status(library_id="lib_...")
print(status.counts_by_kind)            # {"Collection": 8, "Fact": 4, ...}

# Search
hits = client.library.search(query="churn risk", library_id="lib_...", limit=5)
for h in hits.results:
    print(h.score, h.node_kind, h.name)

# Vector-seeded graph zoom
zoom = client.library.zoom(
    library_id="lib_...",
    query="channel attribution and ROI",
    zoom=50, budget_tokens=2000, top_k_focal=4,
)
for f in zoom.focal_nodes:
    print(f.score, f.confidence_tier, f.node_kind, f.name)
for n in zoom.subgraph_nodes:
    print(n.edge_strength, n.hops, "/".join(n.edge_path), n.name)

# Record a fact via the API directly
fact = client.library.record_fact(
    library_id="lib_...",
    statement="orders.status enum gained 'awaiting_carrier' in Mar 2026",
    fact_kind="data_quality",
    source_node_ids=["src_..."],
    evidence_refs=["https://runbooks/orders-status-evolution"],
    confidence=0.95,
)

# Chat — drained ChatResponse
result = client.library.chat(
    library_id="lib_...",
    message="What collections relate to revenue?",
    chat_id=None,                       # omit to start fresh
)
print(result.outcome, result.message)   # "done", or how else it ended and why
print(result.narrative)                 # every text segment the agent streamed
print(result.tool_calls)                # list of {name, input, result, duration_ms}
# result.assistant_message is the LAST turn's text only — a run that writes its
# findings, calls a tool, then closes with one sentence holds just that sentence.

# The agent may end on a choice card ("Build this view?"). Answer it by sending
# the chosen option's label as the next message in the same chat:
from querri.resources.library import choice_label
if result.choices:
    label = choice_label(result.choices, "1")   # number or label, any case
    result = client.library.chat(
        library_id="lib_...", message=label, chat_id=result.chat_id,
    )

# The agent may wait for a yes before it acts. A person gives it in Querri. Until
# then the chat refuses other messages, unless you cancel what it waits for.
if result.outcome == "needs_approval":
    for action in result.approvals:
        print((action.get("plan") or {}).get("title"))
    result = client.library.chat(
        library_id="lib_...", message="Leave it as it is", chat_id=result.chat_id,
        cancel_pending=True,
    )

# It may also leave work running in the background (signed-in people only).
if result.outcome == "working":
    job = client.library.get_job(result.chat_id)

# Chat — streaming events (sync iterator)
for event in client.library.chat_stream(
    library_id="lib_...",
    message="Build a payment_failures view from the payments source",
):
    print(event["type"], event.get("toolName") or event.get("delta", "")[:80])
```

### Streaming event types

The chat stream yields these `type`s. New ones may appear, so skip any you do
not know:

| Type | Payload |
|---|---|
| `data-chat-id` | The chat's id, first in the stream |
| `text-delta` | `{id, delta}`: a piece of the agent's text |
| `tool-input-available` | `{toolCallId, toolName, input}`: right before a tool runs |
| `tool-output-available` | `{toolCallId, output}`: what it returned. Match it to its call by `toolCallId` |
| `data-approval-request` | An action that waits for a yes |
| `data-approval-result` | What became of an action that was decided |
| `error` | `{errorText}`: the turn failed |
| `finish` | The turn's own end. A stream without it was cut off |

A `finish` does not mean the work is done: the turn may have ended on a question,
an approval or an error. `client.library.chat()` reads all of this for you and
puts the answer in `result.outcome`.

## Scopes

Library routes require API-key scopes:

| Scope | Routes |
|---|---|
| `admin:library:read` | GET `/library/nodes`, `/library/nodes/{id}`, `/library/status`, `/library/health`, POST `/library/search`, `/library/zoom` |
| `admin:library:write` | POST `/library/libraries`, `/library/collections`, `/library/questions/*`, `/library/edges`, `/library/facts`, `/library/backfill`, `/library/seed-fixture`, `/library/chat` |

The wildcard `*` superadmin scope satisfies both. With JWT auth (the CLI after
`querri auth login`) the scopes follow your active role (Custom Roles), so
whether you hold the write scope depends on that role; a Guest role is
read-only. An API key keeps only the scopes both its creator and its bound
user currently hold (servers released after 2026-10-21; earlier servers cap
only keys created in Settings).
