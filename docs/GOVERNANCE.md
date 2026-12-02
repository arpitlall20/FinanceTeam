# Governance

## Leadership

| Person | Role(s) | Leads |
|---|---|---|
| Arpit (@arpitlall20) | **CFO**, **CTO** | Finance agents; platform, integrations and the IT team |
| *TBD* | Financial Controller | Second approver, reviews auditor findings |
| *TBD* | IT Lead | Daily operations, deployments, connector credentials |
| *TBD* | Security Officer | Access reviews, secrets rotation, vendor risk |
| *TBD* | External Approver | Independent second signature (an accountant or board member) |

Edit `config/org.yaml` to fill these roles. Placeholders cannot approve anything.

## RACI

R = Responsible, A = Accountable, C = Consulted, I = Informed.

| Activity | Agents | CFO | CTO | Controller / External | IT Lead | Security |
|---|---|---|---|---|---|---|
| Month-end close | R | A | I | C | I | – |
| Journal entries ≤ $10k | R (propose) | A (approve) | – | C | – | – |
| Journal entries > $10k or restricted accounts | R (propose) | A (approve #1) | – | A (approve #2) | – | – |
| Management report sign-off | R (draft) | A | I | C | – | – |
| Finance policies (`policies.yaml`) | – | A | C | C | – | – |
| Agent prompts, tools, permissions (`agents.yaml`) | – | C | A | I | R | C |
| Model provider and integrations | – | C | A | – | R | C |
| Access review (quarterly) | R (security agent) | I | A | I | C | R |
| Incident response | R (IT ops agent detects) | I | A | – | R | R |

## Segregation of duties

These are enforced in code (`governance/sod.py`, checked before every run):

1. **No self-review.** A workflow step's `checker` must be a different agent from its maker.
2. **Independent agents are read-only.** The `auditor` and `security_officer` can never hold `write` tools.
3. **Agents cannot approve.** Only people listed in `org.yaml` can, and only for roles the policy allows.
4. **Dual control.** Above $10k, or for restricted accounts, two *different* people must approve.

### Known conflict: one person is CFO and CTO

The CTO can change what agents are allowed to do, and the CFO approves their financial output. When one person holds both roles, nobody independently checks that combination. Until the team grows:

- **Dual control for high-value entries.** Entries over $10k need a second approver (External Approver or Financial Controller). They stay pending until that person is set up, by design.
- **All config changes go through pull requests.** The git history is the record of every permission change.
- **Monthly independent review.** The external approver reviews `git log config/` and `financeteam it access-review` each month.

`financeteam it access-review` reports this conflict until it is resolved.

## Approval policy

This is defined in `config/policies.yaml`. Rules are checked top to bottom and the first match applies:

| Action | Limit | Approver roles | People needed |
|---|---|---|---|
| post_journal_entry | ≤ 10,000 | CFO, Controller | 1 |
| post_journal_entry | > 10,000 | CFO, Controller, External | 2 distinct |
| (any entry on a restricted account) | – | as above | 2 distinct |
| report_signoff | – | CFO | 1 |
| exception_review | – | CFO, Controller | 1 |
| access_change | – | CTO, Security | 1 |
