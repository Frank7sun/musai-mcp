# musai-mcp

Unofficial, read-only MCP server for [Bakusai (爆サイ.com)](https://bakusai.com/).
No official API exists; this wraps the public HTML pages. Python standard
library only.

Read-only by design: no posting, no login, no rating actions.

## Tools

| Tool | Description |
| --- | --- |
| `parse_bakusai_url` | Parse a board/thread/post URL into ids (offline) |
| `list_threads` | List threads on a board (30/page, newest first) |
| `search_board` | Filter board thread titles by keyword (max 5 pages) |
| `get_thread` | Get thread posts by res range or latest N (max 200) |
| `search_thread` | Keyword-search post bodies within a thread server-side; returns only matching posts, with optional neighbouring context |
| `list_cached_threads` | List threads in the on-disk cache (metadata only, newest first). No live fetch |
| `get_cached_thread` | Cached posts for one thread by `id` (or URL / ids), `latest` or res range. No live fetch |

Boards and threads are addressed by URL or by `acode` / `ctgid` / `bid`
(and `tid` for threads). `acode` defaults to 3 (Tokyo).

The point of `search_thread` is token economy: a 1000-post thread is
~20 pages of HTML, but a keyword search returns only the matching posts.

## Rate limits and safety

- Live fetches are spaced at least 2.5 seconds apart and cached for
  300 seconds. The site stops serving pages when read too fast
  (`ERROR_CODE:thr_res:860` / `thr_res:841`); on HTTP 403/429 or a
  rate-limit page the call stops with an error. No retries, no
  CAPTCHA/bot-check bypass.
- Only `https://bakusai.com` URLs are fetched.
- Optional on-disk thread cache (`MUSAI_CACHE_DIR`): posts are merged
  by res number, fresh chunks are not refetched. Browse it without any
  live fetch via `list_cached_threads` (id/title/url/res counts/
  `updated_at`/`age_seconds`/`stale`, where stale means older than the
  300-second chunk TTL) and `get_cached_thread`.

Check the site's terms before use; automated access may be restricted.

## Running

Stdio (local):

```sh
python3 bin/bakusai_mcp.py
python3 bin/bakusai_cli.py list-tools
python3 bin/bakusai_cli.py search_thread --args '{"url":"https://bakusai.com/thr_res/acode=3/ctgid=103/bid=5072/tid=13517803/","keyword":"マット"}'
```

HTTP (home-hosted, behind a tunnel):

```sh
MUSAI_MCP_TOKEN=$(python3 -c "import secrets; print(secrets.token_urlsafe(48))") \
  python3 bin/bakusai_http_mcp.py --host 127.0.0.1 --port 8766
```

The HTTP server refuses to start without a token of at least 32
characters, requires `Authorization: Bearer <token>` on `POST /mcp`,
and exposes unauthenticated `GET /healthz` (status/build only). Expose
it through a tunnel (e.g. Cloudflare Tunnel) rather than binding a
public interface. A systemd user unit example is in `deploy/linux/`.

## Tests

```sh
python3 -m unittest discover -s tests -v
```

## References

Design informed by bonnou-shounen/bakusai (MIT), the
sikiapp/siki-site-bakusai README (rate limits, paging quirks), and the
cache/diff idea in SuperActionShootingGame4/bakusai_senbura. No code
was copied from the latter two.
