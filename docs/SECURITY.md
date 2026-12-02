# Security

## Principles

1. **Least privilege.** Each agent has an explicit tool allow-list. Service accounts in outside systems get the minimum permissions.
2. **Humans hold the keys to money.** No agent can post, pay or change access. Agents can only request.
3. **Everything is logged.** The hash-chained audit log also gets an off-site, write-once copy.
4. **Data is not instructions.** Content from ledgers, documents and MCP tools is treated as untrusted input.

## Threats and mitigations

| Threat | Mitigation |
|---|---|
| Prompt injection through invoice text or descriptions | Ground rules in every prompt; write tools gated by approval; the auditor re-performs the work; security findings logged |
| An agent invents numbers | Numbers come only from tools; the auditor re-performs them; the reporter must mark anything unverified |
| Leaked API key | `.env` is git-ignored; secret manager in production; quarterly rotation; separate keys per environment |
| One person with too much power (CFO + CTO) | Dual control above $10k; config changes by PR; monthly external review (see GOVERNANCE.md) |
| Tampering with the audit log | Hash chain plus `financeteam audit verify`, and a write-once off-site copy |
| Vendor or model risk | Provider-neutral design; fallback provider; vendor review by the Security Officer |
| Sensitive data sent to a model provider | Send agents only the data they need; check the provider's data-retention terms; consider zero-retention agreements for production |

## Identity (to do before production)

The CLI's `--as <person>` flag is a **local placeholder**, not authentication. Before real use:

- Put approvals behind SSO (Microsoft Entra ID fits well if you use Dynamics), or approval buttons in Teams or Slack tied to the user's identity.
- Record the authenticated identity in the audit log.
- Enforce MFA for every approver.

## Reporting a vulnerability

Contact the CTO (@arpitlall20) privately. Do not open a public issue.
