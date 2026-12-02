## What changes

## Why

## Control impact
- [ ] Changes an agent's tools or permissions (`config/agents.yaml`): CTO review
- [ ] Changes finance policy or approval limits (`config/policies.yaml`): CFO review
- [ ] Adds or changes an integration or model provider: CTO review and security note
- [ ] Changes a prompt or instructions: re-ran `month_end_close` on a past period and compared the output
- [ ] None of the above

## Checks
- [ ] `pytest` passes
- [ ] `financeteam it access-review` shows no new errors
