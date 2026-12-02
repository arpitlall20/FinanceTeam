# Governance

## How decisions are made

```
agent proposes ──► detailed brief built in code ──► reviewing agent recommends ──► Arpit decides (final)
 (e.g. bookkeeper)   (effect, checks, risks)          (e.g. Financial Controller)     reads brief, ticks "I have read
                                                                                      this", approves or rejects
```

- **Agents propose and review.** They can never give final approval, and they never execute anything that changes an outside system.
- **Arpit gives every final approval:** as CFO for finance, and as CTO for access and integration changes.
- **Every request comes with a brief** (`governance/brief.py`). It covers what is being approved, why, the effect on each account in plain English, the effect on profit and the balance sheet, where the change goes, automatic checks (balanced, evidence, duplicate, policy limits), risks, the reviewing agent's recommendation and reasons, and what happens if you approve or reject.
- **Approval needs confirmation.** In the web app you tick "I have read this brief". In the CLI you type `YES` or pass `--confirm`. The brief you saw is stored with your approval in the audit log.

## Who holds which role

| Role | Held by | Does |
|---|---|---|
| **CFO** | **Arpit** | Final approval: journals, report sign-offs, exception reviews |
| **CTO** | **Arpit** | Final approval: access and integration changes; owns the platform and the IT team |
| Financial Controller | `financial_controller` agent (independent) | Reviews every finance request and recommends a decision |
| IT Lead | `it_ops` agent | Daily health checks, flags issues to the CTO |
| Security Officer | `security_officer` agent (independent) | Reviews access-change requests and runs access reviews |

These are set in `config/org.yaml` (`people`, `agent_roles`) and `config/agents.yaml` (`holds_role`).

## Approval policy (`config/policies.yaml`)

| Action | Reviewed by (agent) | Final approval | Extra flags in the brief |
|---|---|---|---|
| post_journal_entry ≤ 10,000 | Financial Controller | CFO | — |
| post_journal_entry > 10,000 | Financial Controller | CFO | **High value** |
| Any entry on a restricted account (3000 Equity, 2500 Related-party loans) | Financial Controller | CFO | **Restricted account** |
| report_signoff | Financial Controller | CFO | Lists other unsettled items in the same run |
| exception_review | Financial Controller | CFO | Lists the auditor's findings |
| access_change | Security Officer | CTO | — |

An agent never reviews its own request. If the requester is the usual reviewer, the auditor agent reviews it instead.

## Segregation of duties (enforced in code, checked before every run)

1. **No self-review.** A workflow step's checker must be a different agent, and no agent reviews its own approval request.
2. **Reviewers are independent and read-only.** The auditor, Financial Controller and Security Officer agents can never hold write tools.
3. **Agents can never give final approval.** Only people in `org.yaml` can. A policy that names an agent-held role as final approver is a configuration **error**.
4. **Final approval needs confirmation** that the brief was read.

### Accepted risk: one person is CFO and CTO

Arpit can both change what agents may do (CTO) and approve their financial output (CFO). This is recorded as an **accepted risk** in `config/policies.yaml` and shows as *info* in `financeteam it access-review`. Mitigations:

- An independent agent reviews every request before Arpit decides.
- Every decision, with the brief that was shown, is in the tamper-evident audit log.
- Changes to agents, policies and integrations go through pull requests, so git keeps the history.

If the business grows, or an auditor or bank asks for independent sign-off, add a second person to `org.yaml` and set `distinct_approvers: 2` on the rules that need it.
