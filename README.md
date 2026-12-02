# FinanceTeam

An **agentic finance team**: analyst, bookkeeper, auditor, compliance officer, FP&A modeller and reporting agents, plus an **IT operations team**. Every agent is governed by people: a CFO, a CTO and approvers.

> **Leadership:** Arpit ([@arpitlall20](https://github.com/arpitlall20)) is **CFO** and **CTO** and gives **every final approval**. Agents hold the Financial Controller, IT Lead and Security Officer roles: they review and recommend, but never approve. See [`config/org.yaml`](config/org.yaml).

Agents prepare, check and explain the work. Each request reaches Arpit with a **detailed brief** of exactly what he is approving: the effect on each account, on profit and on the balance sheet, automatic checks, risks, and the reviewing agent's recommendation. Nothing changes a ledger or an ERP until he approves, and everything is written to a tamper-evident audit log.

```mermaid
flowchart TB
    subgraph Leadership["Decisions"]
        CFO["CFO — Arpit"]
        CTO["CTO — Arpit"]
        FC["Financial Controller agent<br/>(reviews, recommends)"]:::ind
    end

    subgraph Finance["Finance agents (report to CFO)"]
        DS[Data Steward] --> BK[Bookkeeper]
        DS --> AN[Analyst]
        BK --> CO[Compliance Officer]
        AN --> CO
        CO --> RP[Reporter]
        AU[Auditor — independent]:::ind
        FP[FP&A Modeller]
    end

    subgraph IT["IT agents (report to CTO)"]
        OPS[IT Ops]
        SEC[Security & Access — independent]:::ind
    end

    BK -. "checked by" .-> AU
    AN -. "checked by" .-> AU

    subgraph Platform
        ORC[Orchestrator<br/>workflows/*.yaml]
        TOOLS[Tool registry<br/>read / internal / write]
        GOV[Approvals + SoD + Audit log]
        LLM[Model providers<br/>Claude · OpenAI-compatible · mock]
        CONN[Connectors<br/>CSV · Dynamics 365 BC · any MCP server]
    end

    Finance --> TOOLS
    IT --> TOOLS
    TOOLS -- "write actions" --> GOV
    GOV -- "approve / reject" --> CFO
    GOV -- "brief + review" --> FC
    TOOLS --> CONN
    CTO --> IT
    CFO --> Finance
    classDef ind fill:#fff3cd,stroke:#b58900
```

## Quick start

```bash
git clone https://github.com/arpitlall20/FinanceTeam && cd FinanceTeam
python -m venv .venv && source .venv/bin/activate
pip install -e ".[anthropic,dev]"
# Add your Claude API key in the web app: Settings → AI model connection → Test → Save & use
# (or copy .env.example to .env and add ANTHROPIC_API_KEY there)

# Try it offline first: no API key, deterministic mock model
financeteam --provider mock run month_end_close --period 2026-11
financeteam approvals list
financeteam approvals approve <id> --as arpit   # shows the brief; type YES to approve

# Then with Claude
financeteam run month_end_close --period 2026-11
financeteam ask analyst "Why did software costs rise in 2026-11 vs 2026-10?"
```

### Web app (control centre)

**On Windows, just double-click `Start FinanceTeam.bat`.** The first time, it sets everything up. After that it updates the project from GitHub and opens the app in your browser. It uses Claude once you have added your API key, and the offline demo model until then. To add the key, open **Settings → AI model connection**, paste it, click **Test**, then **Save & use**. The app switches to Claude straight away. Close the black window to stop it. For a desktop icon, right-click the file → **Send to → Desktop (create shortcut)**.

Or from a terminal:

```bash
financeteam web                     # opens http://127.0.0.1:8000 in your browser
financeteam --provider mock web     # same, offline with the mock model
```

From the browser you can **ask any agent to do something, with up to 10 attachments** (PDF, images, Excel, Word, CSV, text) and **get files back** (Excel, CSV, Word, Markdown) to download. You can also start workflows, approve or reject journal entries and sign-offs, read each run's step-by-step output and the auditor's verdicts, ask any agent a question, see the org chart and every agent's permissions, check IT health, access issues and model usage, and browse the audit trail. It runs only on your own computer and needs no extra installs. Press **Ctrl+C** in the terminal to stop it.

Other commands:

| Command | What it does |
|---|---|
| `financeteam org` | Leadership and who leads which agents |
| `financeteam agents` | Every agent, its owner, model and tools (with access level) |
| `financeteam run it_daily_check --period 2026-11` | IT team's daily health, access and SoD review |
| `financeteam it health` | Platform health: providers, connectors, audit integrity, approval queue |
| `financeteam it access-review` | Who (human or agent) can do what, plus segregation-of-duties issues |
| `financeteam it usage` | Model calls and tokens per agent (and cost, once pricing is set) |
| `financeteam audit verify` | Check the audit log has not been altered |

## The team

| Agent | Reports to | Job | Can change external systems? |
|---|---|---|---|
| Data Steward | CFO | Data completeness and consistency | No |
| Bookkeeper | CFO | Bank reconciliation, proposes journals | **Proposes** (human approval) |
| Financial Analyst | CFO | Variance analysis and commentary | No |
| FP&A Modeller | CFO | Budgets, forecasts, scenarios | No |
| Internal Auditor | CFO | Independently re-performs and challenges work | No (independent) |
| Financial Controller | CFO | Reviews every finance approval request and recommends a decision | No (independent) |
| Compliance Officer | CFO | Checks against policy and limits | No |
| Reporting Analyst | CFO | Management pack | No |
| Finance Assistant | CFO | General helper: reads your attachments, answers questions, makes spreadsheets and documents | No |
| IT Operations (IT Lead) | CTO | Health, connectors, usage and cost | No |
| Security & Access (Security Officer) | CTO | Access reviews; reviews access-change requests | No (independent) |

## Controls built in

- **Maker–checker:** workflow steps name a `checker`. An agent can never review its own work.
- **Final approval is yours, with a detailed brief:** write tools become approval requests. Each one comes with a brief built in code, plus a recommendation from an independent reviewing agent (Financial Controller or Security Officer). You confirm you have read the brief before approving. High-value entries and restricted accounts are flagged.
- **Segregation of duties:** reviewing agents can never hold write tools, agents never review their own requests, and agents can never give final approval. Holding both CFO and CTO is recorded as an accepted risk, along with its mitigations.
- **Hash-chained audit log:** every prompt, tool call, output and approval is logged, and any edit is detected.
- **Numbers come from code:** reconciliations, variances and arithmetic run as tools, not as model guesses.
- **Changes are reviewed:** `CODEOWNERS` sends changes to agents, policies and integrations to the CTO and CFO.

See [docs/GOVERNANCE.md](docs/GOVERNANCE.md).

## Using Dynamics 365 or another outside tool

There are two routes, and both keep the same controls:

1. **Ledger connector** (`src/financeteam/integrations/`): a small class that maps an ERP to the agents' finance tools. A **Dynamics 365 Business Central** connector is included. Switch to it in `config/integrations.yaml`.
2. **MCP servers:** any system with a Model Context Protocol server becomes a set of agent tools through config alone. Microsoft ships MCP servers for Business Central, Dynamics 365 Finance & Operations and Dataverse. Tools are read-only unless you list them under `write_tools`, and write tools still need human approval.

Full guide: [docs/INTEGRATIONS.md](docs/INTEGRATIONS.md).

## Swapping models

Claude is the default. Each agent picks a `provider` and `model` in `config/agents.yaml`. Out of the box you also get any **OpenAI-compatible** endpoint (OpenAI, Azure OpenAI, Ollama, vLLM) and an offline **mock**. To add another vendor, implement one class (`LLMProvider.complete`) and register it. See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Repo map

```
config/            org chart, agents, policies, models, integrations   ← start here
workflows/         month_end_close, it_daily_check
src/financeteam/
  agents/          agent tool-use loop
  orchestrator/    deterministic workflow runner (maker–checker, sign-offs)
  governance/      approvals, segregation of duties, audit log
  tools/           finance tools, calculator, tool registry
  integrations/    CSV, Dynamics 365 Business Central, MCP bridge
  llm/             Claude, OpenAI-compatible, mock providers
  it/              health checks, access review, usage
  web/             local web app (control centre)
data/sample/       demo ledger + bank statement
docs/              architecture, governance, IT operations, integrations, security, roadmap
```

## Status

v0.1: a working foundation for a single company with CSV data. See [docs/ROADMAP.md](docs/ROADMAP.md) for what comes next (web approvals UI, SSO, scheduling, more ERPs).
