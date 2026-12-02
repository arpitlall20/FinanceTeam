# IT operations (led by the CTO)

The IT team is human-led and agent-assisted:

| Who | Does |
|---|---|
| **CTO** (Arpit) | Owns the platform, model vendors, integrations, security and incidents |
| IT Lead (TBD) | Daily operations, deployments, backups, connector credentials |
| Security Officer (TBD) | Access reviews, secrets rotation, vendor risk |
| `it_ops` agent | Daily health, connector status, usage and cost summary |
| `security_officer` agent | Access matrix review, least-privilege recommendations, SoD issues |

## Daily (business days)

```bash
financeteam run it_daily_check --period $(date +%Y-%m)
financeteam it health          # exits non-zero if any check fails → use in cron/CI alerts
```

## Runbooks

| ID | Symptom | Action |
|---|---|---|
| RB-1 | Model provider fails health check | Check the API key in the secret store and the provider status page. To keep work moving, set `FINANCETEAM_PROVIDER` to the fallback provider and tell the CFO which runs used it. |
| RB-2 | Ledger connector fails | Check credentials and expiry (Entra app secret), network access and the API version. Do not run month-end close until fixed. |
| RB-3 | Audit log verification fails | **P1.** Freeze workflows. Preserve `var/` as-is (copy, don't modify). Compare with the off-site copy of the audit log. Inform the CFO and External Approver. |
| RB-4 | Approval queue older than 48h | Nudge the approvers. If a second approver is missing, escalate to the CFO to fill the role in `org.yaml`. |
| RB-5 | Agent stopped early (`max_turns`) | Review the run's `state.json`. Re-run the step, or raise `max_turns` for that agent through a PR. |
| RB-6 | Usage or cost spike | Run `financeteam it usage`. Look for loops or oversized context, and cap by agent. |
| RB-7 | Suspected prompt injection (an agent acting on instructions found in data) | Reject the related approvals. Record a finding. Review the source document. Tighten the agent's tools. |

Severity levels: **P1** data integrity or security (respond immediately) · **P2** close blocked (same day) · **P3** degraded (within 2 days) · **P4** hygiene.

## Change management

- Changes to `config/`, `workflows/` and `src/` go through pull requests. `CODEOWNERS` requests the CTO's review (and the CFO's for policies).
- CI runs the test suite, including the segregation-of-duties checks, on every PR.
- Prompt changes are code changes. Re-run `month_end_close` on a past period with the mock and then the real provider, and compare the outputs before merging.

## Access and secrets

- Secrets live in `.env` locally. In production use a secret manager (Azure Key Vault, AWS Secrets Manager or 1Password). **Never commit them.**
- Rotate API keys and Entra client secrets **quarterly**, or right away if someone leaves.
- Use separate API keys per environment (dev, prod) so usage and incidents can be traced.
- Give ERP service accounts least privilege: read GL, and write only to a staging journal batch.

## Backups and retention

- Back up `var/` daily. Ship `var/audit/audit.jsonl` to write-once storage (S3 Object Lock or Azure immutable blob).
- Keep audit logs for at least 7 years. This matches financial record-keeping norms; confirm the exact period with your accountant.

## Monitoring to add in production

- Scheduled `it health` with alerts (email, Teams or Slack)
- Error rates and latency per provider
- Token spend per agent per day against a budget
