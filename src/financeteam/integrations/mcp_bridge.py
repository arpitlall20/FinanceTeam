"""Turn any MCP server into agent tools.

This is the general answer to "what if an agent needs Dynamics / Xero / Slack / a database /
some other outside tool?" — if the system has an MCP server (Microsoft ships them for
Dynamics 365 Business Central, Finance & Operations and Dataverse), list it in
config/integrations.yaml and grant its tools to specific agents.

Rules enforced here:
  * Tools are READ unless named in `write_tools`; write tools go through human approval.
  * Write tools are never granted to independent agents (auditor, security officer).
  * Tool names are namespaced as "<server>__<tool>" so they can't shadow built-ins.

Requires `pip install -e '.[mcp]'`. Uses one short-lived stdio session per call (simple and
robust; switch to a pooled session if you need lower latency).
"""

from __future__ import annotations

import asyncio
import json
import os
from typing import TYPE_CHECKING, Any

from ..tools.base import Access, Tool, ToolContext

if TYPE_CHECKING:
    from ..runtime import Runtime


def mcp_available() -> bool:
    try:
        import mcp  # noqa: F401
        return True
    except ImportError:
        return False


def _params(server: dict[str, Any]):
    from mcp import StdioServerParameters

    env = {k: os.environ[k] for k in server.get("env_passthrough", []) if k in os.environ}
    env.update(server.get("env", {}))
    env.setdefault("PATH", os.environ.get("PATH", ""))
    return StdioServerParameters(command=server["command"], args=server.get("args", []), env=env)


async def _list_tools(server: dict[str, Any]) -> list[Any]:
    from mcp import ClientSession
    from mcp.client.stdio import stdio_client

    async with stdio_client(_params(server)) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            return (await session.list_tools()).tools


async def _call_tool(server: dict[str, Any], name: str, args: dict[str, Any]) -> Any:
    from mcp import ClientSession
    from mcp.client.stdio import stdio_client

    async with stdio_client(_params(server)) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool(name, args)
            parts = [getattr(c, "text", None) or str(c) for c in result.content]
            text = "\n".join(parts)
            try:
                return json.loads(text)
            except ValueError:
                return {"result": text, "is_error": bool(getattr(result, "isError", False))}


def load_mcp_tools(runtime: "Runtime") -> tuple[dict[str, list[str]], list[str]]:
    """Register MCP tools. Returns (grants: agent -> tool names, warnings)."""
    servers = runtime.settings.integrations.get("mcp_servers") or []
    grants: dict[str, list[str]] = {}
    warnings: list[str] = []
    if not servers:
        return grants, warnings
    if not mcp_available():
        return grants, [f"{len(servers)} MCP server(s) configured but the 'mcp' package is not installed"]

    for server in servers:
        sname = server["name"]
        try:
            remote_tools = asyncio.run(_list_tools(server))
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"MCP server '{sname}' unavailable: {exc}")
            continue
        write_set = set(server.get("write_tools", []))
        for rt in remote_tools:
            local_name = f"{sname}__{rt.name}"
            access = Access.WRITE if rt.name in write_set else Access.READ

            def _run(args: dict[str, Any], ctx: ToolContext, _srv=server, _n=rt.name) -> Any:
                return asyncio.run(_call_tool(_srv, _n, args))

            runtime.registry.register(Tool(
                name=local_name,
                description=f"[{sname} via MCP] {rt.description or rt.name}",
                input_schema=rt.inputSchema or {"type": "object", "properties": {}},
                func=_run,
                access=access,
                source=f"mcp:{sname}",
            ))
            for agent in server.get("grant_to", []):
                cfg = runtime.settings.agent_config(agent)
                if access == Access.WRITE and cfg.get("independent"):
                    warnings.append(f"Refused to grant write tool {local_name} to independent agent {agent}")
                    continue
                grants.setdefault(agent, []).append(local_name)
    return grants, warnings
