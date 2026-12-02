# Roadmap

## Phase 1: Foundation (this release)
- [x] Agent team, IT team, CFO and CTO leadership
- [x] Deterministic workflows with maker–checker
- [x] Approval queue with dual control, SoD checks, hash-chained audit log
- [x] Claude, OpenAI-compatible and mock providers
- [x] CSV ledger, Business Central connector, MCP bridge
- [x] IT health, access review and usage reporting
- [x] Local web app: dashboard, approvals, runs, ask an agent, team, IT, audit, configuration

## Phase 2: Pilot on real data
- [ ] Connect the real ledger (Business Central or other) in read-only mode
- [ ] Back-test `month_end_close` on 3 past periods and compare with the actual close
- [ ] Fill the External Approver and Controller roles
- [ ] Off-site, write-once copy of the audit log
- [ ] Scheduled runs (month-end close and IT daily check)

## Phase 3: Production
- [ ] SSO and MFA in front of the web app (replaces "acting as"), then host it for the team
- [ ] Secret manager integration
- [ ] Alerting on `it health`
- [ ] Evaluation suite: known-answer test cases per agent, run in CI
- [ ] Cost budgets per agent

## Phase 4: Expand the team
- [ ] Accounts payable agent (invoice capture → 3-way match → payment proposal, approval-gated)
- [ ] Accounts receivable and collections agent
- [ ] Tax and BAS-preparation agent (prepares only; a registered agent lodges)
- [ ] Treasury and cash-forecast agent
- [ ] Multi-entity consolidation
