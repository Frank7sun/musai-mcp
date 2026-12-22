#!/usr/bin/env python3
"""Stdio MCP server for Bakusai read-only tools. Newline-delimited JSON-RPC."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bakusai_core import BUILD_TAG, TOOLS, BakusaiClient, call_tool


SUPPORTED_PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26")


def handle(client, msg):
    method, mid = msg.get("method"), msg.get("id")
    if mid is None:  # notification
        return None
    try:
        if method == "initialize":
            requested = (msg.get("params") or {}).get("protocolVersion")
            result = {"protocolVersion": requested if requested in SUPPORTED_PROTOCOLS
                      else SUPPORTED_PROTOCOLS[0],
                      "capabilities": {"tools": {}},
                      "serverInfo": {"name": "musai-mcp", "version": "1.0.0"},
                      "instructions": f"Read-only unofficial Bakusai wrapper. {BUILD_TAG}"}
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            params = msg.get("params") or {}
            try:
                out = call_tool(client, params.get("name"), params.get("arguments"))
                result = {"content": [{"type": "text",
                                       "text": json.dumps(out, ensure_ascii=False, indent=2)}],
                          "structuredContent": out, "isError": False}
            except Exception as e:  # tool-level error
                result = {"content": [{"type": "text", "text": f"{type(e).__name__}: {e}"}],
                          "isError": True}
        else:
            return {"jsonrpc": "2.0", "id": mid,
                    "error": {"code": -32601, "message": f"method not found: {method}"}}
    except Exception as e:
        return {"jsonrpc": "2.0", "id": mid,
                "error": {"code": -32603, "message": f"{type(e).__name__}: {e}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def main():
    client = BakusaiClient()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        resp = handle(client, msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
