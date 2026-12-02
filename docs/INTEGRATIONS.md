# Integrations: Dynamics 365 and other outside tools

**Question: what if an agent needs Dynamics, or some other outside tool?**

Agents never call outside systems directly. They call **tools**, and tools reach outside systems through one of two routes. Either way, the controls stay the same: an allow-list per agent, read-only by default, human approval for writes, and an audit log of every call.

```
agent ──► tool registry ──► (1) Ledger connector  ──► Dynamics 365 BC / Xero / NetSuite / SAP / CSV
                         └► (2) MCP bridge         ──► any MCP server (Dynamics, Dataverse, Slack, SQL, ...)
             │
             └─ write? ──► approval queue ──► human(s) approve ──► executed
```

## Route 1: Ledger connector (built in for Business Central)

Use this for your **system of record**. The standard finance tools (`get_gl_entries`, `reconcile_bank`, `post_journal_entry`, ...) then run on it, unchanged.

### Dynamics 365 Business Central setup

1. **Microsoft Entra ID:** register an app, add the API permission *Dynamics 365 Business Central → API.ReadWrite.All (Application)*, grant admin consent and create a client secret.
2. **Business Central:** open *Microsoft Entra Applications*, add the client ID and assign least-privilege permission sets (read G/L; write only to journals if you will post).
3. Create a dedicated **general journal batch** for agent-proposed entries (for example `AGENTS`) and note its ID.
4. Fill in `.env`: `BC_TENANT_ID`, `BC_CLIENT_ID`, `BC_CLIENT_SECRET`, `BC_ENVIRONMENT`, `BC_COMPANY_ID`.
5. In `config/integrations.yaml`:

```yaml
ledger:
  type: business_central
  bank_account_no: "2910"
  journal_id: "<journal batch id>"
  bank_statement_csv: data/bank/2026-11.csv   # or replace with a bank-feed MCP server
```

6. Run `financeteam it health` and check the connector shows ✅.

**Safety:** an approved journal is **staged** as journal lines in that batch. It is *not* posted. A person posts the batch inside Business Central, which gives you a second human checkpoint inside the ERP.

## Route 2: MCP servers (any tool, through config alone)

The Model Context Protocol (MCP) is the standard way to plug outside systems into AI agents. Microsoft provides MCP servers for **Business Central**, **Dynamics 365 Finance & Operations (ERP MCP)** and **Dataverse** (used by Dynamics 365 Sales and Customer Service). Many other products have one too (Xero, Slack, SQL databases, SharePoint, and more).

```bash
pip install -e ".[mcp]"      # Start FinanceTeam.bat installs this for you
```

```yaml
# config/integrations.yaml
mcp_servers:
  - name: bc
    command: python
    args: ["-m", "mcp_business_central"]          # community BC server; or Microsoft's endpoint via a proxy
    env_passthrough: [BC_TENANT_ID, BC_CLIENT_ID, BC_CLIENT_SECRET, BC_ENVIRONMENT]
    grant_to: [data_steward, analyst, auditor]     # who gets these tools
    write_tools: []                                # e.g. ["create_purchase_invoice"] → approval-gated
```

What happens next (you can check it on the web app's **Integrations** page):

- Each MCP tool is registered as `bc__<tool>` and granted only to the listed agents.
- Tools are **read-only** unless named in `write_tools`. Write tools become approval requests.
- Write tools are **never** granted to independent agents (the auditor and security officer).
- Every call is in the audit log.

> Microsoft's hosted MCP endpoints use Entra ID sign-in, and the Business Central server is read-only unless you enable write operations in Business Central itself. Keep it that way at first. The current bridge connects to **stdio** servers. For a hosted HTTP endpoint, add an HTTP transport in `integrations/mcp_bridge.py`, or run it through a local stdio proxy.

## Which route should I use?

| Situation | Use |
|---|---|
| Main ledger the close runs on | Ledger connector: deterministic, tested, the tools stay the same |
| Extra context (CRM pipeline, contracts, HR headcount, Slack) | MCP server |
| Quick experiment with a new system | MCP server |
| A system with no MCP server and no connector | Write a small connector (about 100 lines, see `csv_ledger.py`) or a small MCP server |

## Adding another ERP connector

```python
from financeteam.integrations import register_ledger_type
from financeteam.integrations.base import LedgerConnector

class XeroConnector(LedgerConnector):
    name = "xero"
    def gl_entries(self, period): ...
    def bank_transactions(self, period): ...
    def post_journal_entry(self, entry): ...   # only ever called after approval

register_ledger_type("xero", XeroConnector)
```

## Model providers

See `config/models.yaml`. Claude (`anthropic`) is the default. `openai_compatible` covers OpenAI, Azure OpenAI, Ollama, vLLM and similar endpoints. You can mix providers per agent, for example a different vendor for the auditor so the reviewer's model differs from the preparer's.
