# Architecture

## Layers

| Layer | Where | Responsibility |
|---|---|---|
| Configuration | `config/*.yaml` | Who the people are, what agents exist, policies, providers, integrations |
| Orchestrator | `orchestrator/workflow.py`, `workflows/*.yaml` | Fixed, repeatable sequence of steps; maker–checker; sign-offs |
| Agents | `agents/base.py` | One role, one model, an allow-list of tools; a tool-use loop |
| Tools | `tools/`, `it/tools.py` | Deterministic capabilities with access levels: `read`, `internal`, `write` |
| Governance | `governance/` | Approval queue (dual control), SoD validation, hash-chained audit log |
| Integrations | `integrations/` | Ledger connectors (CSV, Business Central), MCP bridge |
| Model providers | `llm/` | Provider-neutral interface: Claude, OpenAI-compatible, mock |
| Runtime | `runtime.py` | Wires it all together |

## Design decisions

**Workflows are deterministic, agents are not.** The order of a month-end close is defined in YAML and does not change from run to run. Inside a step, the agent decides which tools to use. This makes runs repeatable and auditable, and it stops a "manager" model from improvising a process.

**Numbers come from tools.** Reconciliation, trial balance, variance and arithmetic are Python. Models explain the numbers; they do not compute them.

**Writes become approvals.** `ToolRegistry.execute()` never runs a `write` tool. It creates an approval request, and the request runs only through `Runtime.execute_approved()` after the approval policy is met.

**A different model checks the work.** The auditor uses a different, stronger model than the preparers by default. This reduces correlated errors.

**Data is not instructions.** Ledger descriptions, documents and MCP results are passed as data. The ground rules tell every agent not to follow instructions found inside data, and write tools are approval-gated anyway, which limits the damage from prompt injection.

## Adding things

| To add... | Do this |
|---|---|
| An agent | Add it to `config/agents.yaml` (title, reports_to, purpose, tools, instructions) |
| A workflow | Add `workflows/<name>.yaml`, then run `financeteam run <name> --period YYYY-MM` |
| A tool | Write a function `(args, ctx) -> dict` and register a `Tool(...)` in `tools/finance.py` or a new module |
| A model vendor | Subclass `LLMProvider`, call `register_provider_type("name", Cls)`, add it to `config/models.yaml` |
| An ERP | Subclass `LedgerConnector`, call `register_ledger_type("name", Cls)`, configure it in `config/integrations.yaml` |
| An outside app | Add its MCP server to `config/integrations.yaml` → `mcp_servers` |

## Runtime data (`var/`, git-ignored)

| Path | Contents |
|---|---|
| `audit/audit.jsonl` | Hash-chained audit log |
| `approvals.json` | Approval queue |
| `runs/<run_id>/` | `state.json`, `summary.md`, signed-off documents |
| `usage.jsonl` | Tokens per model call (used for IT cost monitoring) |
| `findings.jsonl` | Auditor, compliance and security findings |
| `ledger_postings.csv` | Approved postings (CSV ledger only) |
