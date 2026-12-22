#!/usr/bin/env python3
"""Home-hosted Streamable-HTTP MCP server for Bakusai read-only tools.

Stdlib only. Binds 127.0.0.1 by default; expose it through a tunnel
(Cloudflare Tunnel / Tailscale) rather than binding a public interface.
Auth is a single Bearer token from MUSAI_MCP_TOKEN (min 32 chars).
The token and tool arguments are never logged.

Endpoints:
  POST /mcp     JSON-RPC (initialize / ping / tools/list / tools/call);
                notifications/* -> 202 with empty body. Stateless.
  GET  /healthz {"status": "ok", "build": ...} (no auth, nothing else)
  GET  /mcp     405 (no server-initiated SSE stream)
"""
import argparse
import hmac
import json
import os
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bakusai_core import BUILD_TAG, BakusaiClient
from bakusai_mcp import handle

MAX_BODY = 256 * 1024
MIN_TOKEN_LEN = 32


def _valid_token(token):
    return isinstance(token, str) and len(token) >= MIN_TOKEN_LEN


def make_server(host, port, token, client=None):
    if not _valid_token(token):
        raise ValueError(
            f"MUSAI_MCP_TOKEN must be set and at least {MIN_TOKEN_LEN} characters")
    state = {"token": token, "client": client or BakusaiClient(),
             "lock": threading.Lock()}

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "musai-mcp/1.0"

        # Never log request lines/headers (could carry the token or args).
        def log_message(self, fmt, *args):
            pass

        def _send_json(self, status, obj, extra_headers=None):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (extra_headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _send_empty(self, status):
            self.send_response(status)
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()

        def _path(self):
            return urllib.parse.urlsplit(self.path).path

        def _authorized(self):
            header = self.headers.get("Authorization") or ""
            if not header.startswith("Bearer "):
                return False
            return hmac.compare_digest(header[len("Bearer "):], state["token"])

        def do_GET(self):
            path = self._path()
            if path == "/healthz":
                self._send_json(200, {"status": "ok", "build": BUILD_TAG})
            elif path == "/mcp":
                self._send_json(405, {"error": "method not allowed"},
                                {"Allow": "POST"})
            else:
                self._send_json(404, {"error": "not found"})

        def do_POST(self):
            if self._path() != "/mcp":
                self._send_json(404, {"error": "not found"})
                return
            raw_len = self.headers.get("Content-Length")
            try:
                length = int(raw_len) if raw_len is not None else -1
            except ValueError:
                length = -1
            if length < 0:
                self._send_json(400, {"jsonrpc": "2.0", "id": None, "error": {
                    "code": -32600, "message": "invalid request"}})
                return
            if length > MAX_BODY:
                self.close_connection = True
                self._send_json(413, {"error": "request body too large"})
                return
            raw = self.rfile.read(length) if length else b""
            # Auth after reading the body: replying with unread body left
            # on a keep-alive connection corrupts the next request.
            if not self._authorized():
                self._send_json(401, {"error": "unauthorized"},
                                {"WWW-Authenticate": "Bearer"})
                return
            try:
                msg = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                self._send_json(400, {"jsonrpc": "2.0", "id": None, "error": {
                    "code": -32700, "message": "parse error"}})
                return
            if not isinstance(msg, dict) or not isinstance(msg.get("method"), str):
                self._send_json(400, {"jsonrpc": "2.0", "id": None, "error": {
                    "code": -32600, "message": "invalid request"}})
                return
            # Serialize tool calls: preserves the core fetcher's >=2.5s rate
            # limit and cache behavior under the threading server.
            with state["lock"]:
                resp = handle(state["client"], msg)
            if resp is None:  # notification
                self._send_empty(202)
            else:
                self._send_json(200, resp)

        def _method_not_allowed(self):
            if self._path() in ("/mcp", "/healthz"):
                self._send_json(405, {"error": "method not allowed"})
            else:
                self._send_json(404, {"error": "not found"})

        do_PUT = _method_not_allowed
        do_DELETE = _method_not_allowed
        do_PATCH = _method_not_allowed

    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    return server


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default=os.environ.get("MUSAI_MCP_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int,
                        default=int(os.environ.get("MUSAI_MCP_PORT", "8766")))
    args = parser.parse_args(argv)
    token = os.environ.get("MUSAI_MCP_TOKEN", "")
    if not _valid_token(token):
        print(f"error: set MUSAI_MCP_TOKEN (at least {MIN_TOKEN_LEN} characters) "
              "in the environment; refusing to start without it", file=sys.stderr)
        return 2
    server = make_server(args.host, args.port, token)
    print(f"musai-mcp http listening on http://{args.host}:{args.port}/mcp "
          f"({BUILD_TAG})", file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
