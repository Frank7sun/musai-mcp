#!/usr/bin/env python3
"""CLI helper: bakusai_cli.py <tool> --args '{"url": "..."}'  |  list-tools"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bakusai_core import TOOLS, BakusaiClient, call_tool


def main(argv=None):
    ap = argparse.ArgumentParser(description="Bakusai read-only CLI")
    ap.add_argument("tool", help="tool name, or list-tools")
    ap.add_argument("--args", default="{}", help="JSON object of tool arguments")
    a = ap.parse_args(argv)
    if a.tool == "list-tools":
        print(json.dumps(TOOLS, ensure_ascii=False, indent=2))
        return 0
    try:
        out = call_tool(BakusaiClient(), a.tool, json.loads(a.args))
    except Exception as e:
        print(json.dumps({"error": f"{type(e).__name__}: {e}"}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
