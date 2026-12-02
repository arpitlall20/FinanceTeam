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
| One person with too much power (CFO + CTO) | Accepted risk. An independent agent reviews every request, every decision is logged with the brief shown, and config changes go through pull requests (see GOVERNANCE.md) |
| Approving without understanding | A detailed brief is built in code for every request, and approval requires confirming you have read it |
| Tampering with the audit log | Hash chain plus `financeteam audit verify`, and a write-once off-site copy |
| Vendor or model risk | Provider-neutral design; fallback provider; vendor review by the Security Officer |
| Sensitive data sent to a model provider | Send agents only the data they need; check the provider's data-retention terms; consider zero-retention agreements for production |

## Identity (to do before production)

The CLI's `--as <person>` flag and the web app's "Acting as" selector are **local placeholders**, not authentication. Before real use:

- Put approvals behind SSO (Microsoft Entra ID fits well if you use Dynamics), or approval buttons in Teams or Slack tied to the user's identity.
- Record the authenticated identity in the audit log.
- Enforce MFA for every approver.

## Web app

- It listens only on `127.0.0.1` (your own computer). Listening on a network address needs `FINANCETEAM_WEB_TOKEN`, and even then don't expose it until SSO is in place.
- Requests with a foreign `Host` header are refused, which blocks DNS-rebinding attacks.
- Every change request must be JSON with an `X-FinanceTeam` header, so other websites can't submit forms to it.
- An approved action can execute only once (it is claimed atomically before running).

## API keys entered in the web app

- A key is tested against the provider's model list first, which uses no tokens. It is saved only if the test passes.
- It is saved to the local `.env` file, which git ignores (owner-only permissions on macOS/Linux), and loaded into the running app.
- The full key is never sent back to the browser or written to the audit log. Only a masked form such as `sk-ant-…a1b2` is stored.
- Only someone holding the **CTO** role can save, remove or switch keys. Every change is audit-logged.
- Possible upgrade: store keys in the operating system's credential store (Windows Credential Manager or macOS Keychain) instead of `.env`.

## Reporting a vulnerability

Contact the CTO (@arpitlall20) privately. Do not open a public issue.
