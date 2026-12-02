# Notes for AI coding assistants working on this repo

- Run tests with `PYTHONPATH=src python -m pytest -q`. They are offline, using the mock provider.
- Never weaken a control to make something work. Do not bypass `ToolRegistry.execute` for write tools, give independent agents write tools, or let agents approve.
- New tools: compute numbers in Python; models only explain them.
- New write capabilities must use `access=Access.WRITE` plus a `validator`, `amount_fn` and `summary_fn`.
- Config is the source of truth for people, agents and policies. Don't hard-code roles.
- Never commit `.env` or anything under `var/`.
