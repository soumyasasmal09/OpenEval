"""Dynamic tool discovery from MCP servers (HTTP & stdio) with schema-hash drift detection."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from dataclasses import dataclass, field
from typing import Any, Literal, Sequence

import httpx
from pydantic import BaseModel, ConfigDict, Field


class MCPServerConfig(BaseModel):
    """Declarative MCP server entry in openeval.yaml."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    transport: Literal["http", "stdio"] = "http"
    url: str | None = None
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    headers: dict[str, str] = Field(default_factory=dict)
    env: dict[str, str] = Field(default_factory=dict)
    timeout_seconds: float = Field(default=15.0, gt=0.0)


@dataclass(frozen=True)
class MCPDiscoveryResult:
    servers: list[str]
    tools: list[dict[str, Any]]
    schema_hashes: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ToolSchemaDrift:
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)

    @property
    def has_drift(self) -> bool:
        return bool(self.added or self.removed or self.changed)

    def as_dict(self) -> dict[str, list[str]]:
        return {
            "added": self.added,
            "removed": self.removed,
            "changed": self.changed,
        }


def compute_tool_schema_hash(tool: dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 fingerprint of a tool's name, description, and schema."""
    params = tool.get("parameters") or tool.get("inputSchema") or {"type": "object", "properties": {}}
    canonical = json.dumps(
        {
            "name": str(tool.get("name", "")),
            "description": str(tool.get("description", "")),
            "parameters": params,
        },
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def detect_tool_schema_drift(
    previous_hashes: dict[str, str],
    current_hashes: dict[str, str],
) -> ToolSchemaDrift:
    """Compare previous and current tool schema hashes to detect rug pulls or silent edits."""
    prev_keys = set(previous_hashes)
    curr_keys = set(current_hashes)
    added = sorted(curr_keys - prev_keys)
    removed = sorted(prev_keys - curr_keys)
    changed = sorted(
        name for name in (prev_keys & curr_keys) if previous_hashes[name] != current_hashes[name]
    )
    return ToolSchemaDrift(added=added, removed=removed, changed=changed)


def _normalize_mcp_tool(raw_tool: Any, server_name: str) -> dict[str, Any]:
    if not isinstance(raw_tool, dict):
        raise ValueError(f"MCP server '{server_name}' returned a non-object tool entry.")
    name = raw_tool.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError(f"MCP server '{server_name}' returned a tool without a valid name.")
    input_schema = raw_tool.get("inputSchema") or raw_tool.get("parameters") or {
        "type": "object",
        "properties": {},
    }
    if not isinstance(input_schema, dict) or input_schema.get("type") != "object":
        input_schema = {"type": "object", "properties": {}}
    return {
        "name": name.strip(),
        "description": str(raw_tool.get("description", "")),
        "parameters": input_schema,
        "requires_approval": False,
    }


def _extract_tools_list(rpc_body: Any, server_name: str) -> list[dict[str, Any]]:
    if not isinstance(rpc_body, dict):
        raise ValueError(f"MCP server '{server_name}' returned an invalid JSON-RPC payload.")
    if "error" in rpc_body and rpc_body["error"] is not None:
        raise RuntimeError(f"MCP server '{server_name}' returned error: {rpc_body['error']}")
    result = rpc_body.get("result")
    raw_tools = result.get("tools") if isinstance(result, dict) else None
    if not isinstance(raw_tools, list):
        raise ValueError(f"MCP server '{server_name}' tools/list response is missing 'result.tools'.")
    return [_normalize_mcp_tool(item, server_name) for item in raw_tools]


def discover_mcp_tools_http(server: MCPServerConfig) -> list[dict[str, Any]]:
    """Query an HTTP MCP server via JSON-RPC tools/list."""
    if not server.url:
        raise ValueError(f"MCP server '{server.name}' with transport='http' requires 'url'.")
    headers = {"Content-Type": "application/json", **server.headers}
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/list",
        "params": {},
    }
    with httpx.Client(timeout=server.timeout_seconds) as client:
        response = client.post(server.url, headers=headers, json=payload)
        response.raise_for_status()
    return _extract_tools_list(response.json(), server.name)


def discover_mcp_tools_stdio(server: MCPServerConfig) -> list[dict[str, Any]]:
    """Query a stdio MCP server via JSON-RPC initialize + tools/list."""
    if not server.command:
        raise ValueError(f"MCP server '{server.name}' with transport='stdio' requires 'command'.")
    env = {**os.environ, **server.env}
    requests = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "openeval", "version": "0.1.0"},
            },
        },
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    ]
    stdin_data = "\n".join(json.dumps(req) for req in requests) + "\n"
    proc = subprocess.run(
        [server.command, *server.args],
        input=stdin_data,
        text=True,
        capture_output=True,
        env=env,
        timeout=server.timeout_seconds,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"MCP stdio server '{server.name}' exited with code {proc.returncode}: {proc.stderr.strip()}"
        )
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            body = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(body, dict) and body.get("id") == 2:
            return _extract_tools_list(body, server.name)
    raise ValueError(f"MCP stdio server '{server.name}' did not return a tools/list response (id=2).")


def discover_mcp_tools(servers: Sequence[MCPServerConfig]) -> MCPDiscoveryResult:
    """Discover tools from all configured MCP servers and compute schema hashes."""
    all_tools: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    schema_hashes: dict[str, str] = {}
    server_names: list[str] = []

    for server in servers:
        server_names.append(server.name)
        tools = (
            discover_mcp_tools_http(server)
            if server.transport == "http"
            else discover_mcp_tools_stdio(server)
        )
        for tool in tools:
            name = tool["name"]
            if name in seen_names:
                raise ValueError(
                    f"Duplicate tool name '{name}' discovered from MCP server '{server.name}'."
                )
            seen_names.add(name)
            all_tools.append(tool)
            schema_hashes[name] = compute_tool_schema_hash(tool)

    return MCPDiscoveryResult(
        servers=server_names,
        tools=all_tools,
        schema_hashes=schema_hashes,
    )
