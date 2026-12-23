#!/usr/bin/env python3
"""Bakusai (爆サイ.com) read-only core.

Unofficial wrapper. Read-only: no posting, no login, no rating actions.
The on-disk thread cache can be browsed without any live fetch via
list_cached_threads / get_cached_thread.
Stdlib only. Build tag: MUSAI_MCP_BUILD=v1.1-20261223

Rate limits: the site stops serving pages when read too fast
(ERROR_CODE:thr_res:860 / thr_res:841, per the siki-site-bakusai README),
so live fetches are spaced >=2.5s, cached, and any block stops the call.
"""
import datetime
import html as html_mod
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

BUILD_TAG = "MUSAI_MCP_BUILD=v1.1-20261223"
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
ALLOWED_HOSTS = {"bakusai.com", "www.bakusai.com"}
POSTS_PER_PAGE = 50
THREADS_PER_PAGE = 30
MAX_THREAD_PAGES = 20
MAX_BOARD_PAGES = 5
MAX_POSTS = 200
MAX_MATCHES = 100


class BlockedError(RuntimeError):
    pass


class FetchError(RuntimeError):
    pass


def _check_url(url):
    p = urllib.parse.urlparse(url)
    if p.scheme != "https" or p.hostname not in ALLOWED_HOSTS:
        raise ValueError(f"only https bakusai.com URLs are allowed: {url}")
    return url


class HttpFetcher:
    """Rate-limited (>=2.5s), cached fetcher. Stops on 403/429/block pages."""

    def __init__(self, min_interval=2.5, cache_ttl=300, opener=None):
        self.min_interval = max(2.5, float(min_interval))
        self.cache_ttl = cache_ttl
        self._cache = {}
        self._last = 0.0
        self.request_count = 0
        self._opener = opener or urllib.request.build_opener()

    def _throttle(self):
        wait = self.min_interval - (time.monotonic() - self._last)
        if self._last and wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()
        self.request_count += 1

    def __call__(self, url):
        _check_url(url)
        hit = self._cache.get(url)
        if hit and time.monotonic() - hit[0] < self.cache_ttl:
            return hit[1]
        # Normal Chrome navigation headers. Without the Sec-Fetch set the
        # site ignores the p= page segment and serves a fixed page
        # (verified live 2026-12-23); senbura sends the same headers.
        req = urllib.request.Request(url, headers={
            "User-Agent": USER_AGENT, "Accept-Language": "ja",
            "Accept": "text/html,application/xhtml+xml,application/xml;"
                      "q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Sec-Fetch-Dest": "document", "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "same-origin", "Sec-Fetch-User": "?1",
            "Upgrade-Insecure-Requests": "1"})
        self._throttle()
        try:
            with self._opener.open(req, timeout=30) as r:
                raw = r.read()
                charset = r.headers.get_content_charset() or "utf-8"
        except urllib.error.HTTPError as e:
            if e.code in (403, 429):
                raise BlockedError(
                    f"HTTP {e.code} for {url}; stopping, not retrying") from e
            raise FetchError(f"HTTP {e.code} for {url}") from e
        except urllib.error.URLError as e:
            raise FetchError(f"fetch failed for {url}: {e.reason}") from e
        text = raw.decode(charset, errors="replace")
        m = re.search(r"ERROR_CODE:thr_(?:res|tl):(\d+)", text)
        if m:
            raise BlockedError(
                f"bakusai rate-limit page (ERROR_CODE thr:{m.group(1)}) for "
                f"{url}; stopping, retry later")
        self._cache[url] = (time.monotonic(), text)
        return text


# ---------- URL parsing / building ----------

_SEG = re.compile(r"(acode|ctrid|ctgid|bid|tid|rrid|p|tp|ttgid|rw)=(\d+)")


def parse_bakusai_url(url):
    _check_url(url)
    path = urllib.parse.urlparse(url).path
    segs = dict(_SEG.findall(path))
    kind = None
    if "/thr_res_show/" in path:
        kind = "post"
    elif "/thr_res/" in path:
        kind = "thread"
    elif "/thr_tl/" in path:
        kind = "board"
    out = {"url": url, "kind": kind}
    for k in ("acode", "ctrid", "ctgid", "bid", "tid", "rrid"):
        if k in segs:
            out[k] = int(segs[k])
    if kind == "thread" and "tid" in out:
        out["thread_url"] = thread_url(out)
    if kind == "board" and "bid" in out:
        out["board_url"] = board_url(out)
    return out


def _ids(args, need_tid=False):
    ids = {}
    if args.get("url"):
        ids.update(parse_bakusai_url(args["url"]))
    for k in ("acode", "ctgid", "bid", "tid"):
        if args.get(k) is not None:
            ids[k] = int(args[k])
    ids.setdefault("acode", 3)
    if "ctgid" not in ids or "bid" not in ids:
        raise ValueError("ctgid and bid are required (or pass a bakusai url)")
    if need_tid and "tid" not in ids:
        raise ValueError("tid is required (or pass a thread url)")
    return ids


def board_url(ids, page=1):
    base = (f"https://bakusai.com/thr_tl/acode={ids['acode']}/"
            f"ctgid={ids['ctgid']}/bid={ids['bid']}/")
    return base if page == 1 else base + f"p={page}/"


def thread_url(ids):
    return (f"https://bakusai.com/thr_res/acode={ids['acode']}/"
            f"ctgid={ids['ctgid']}/bid={ids['bid']}/tid={ids['tid']}/")


def thread_page_url(ids, chunk):
    """chunk is 1-based; chunk 1 holds res 1-50 (plus OP #0 when present)."""
    return thread_url(ids) + f"p={chunk}/tp=1/rw=1/"


# ---------- Parsers ----------

def _clean(text):
    text = html_mod.unescape(text or "")
    text = re.sub(r"[ \t　]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    return text.strip()


class _ThreadParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.posts = []
        self.title = ""
        self._cur = None
        self._field = None
        self._depth = 0
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = a.get("class", "")
        if tag == "title":
            self._in_title = True
        if tag == "div" and "res_list_article" in cls:
            m = re.match(r"res(\d+)$", a.get("id", ""))
            self._cur = {"res": int(m.group(1)) if m else None,
                         "time": "", "name": "", "body": ""}
            self._depth = 1
            return
        if self._cur is not None:
            if tag == "div":
                self._depth += 1
                if "resbody" in cls:
                    self._field = "body"
            elif tag == "span" and a.get("itemprop") == "commentTime":
                self._field = "time"
            elif tag == "dd" and "name" in cls.split():
                self._field = "name"
            elif tag == "br" and self._field == "body":
                self._cur["body"] += "\n"

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        if self._cur is None:
            return
        if tag in ("span", "dd") and self._field in ("time", "name"):
            self._field = None
        if tag == "div":
            self._depth -= 1
            if self._field == "body" and self._depth <= 1:
                self._field = None
            if self._depth <= 0:
                cur, self._cur = self._cur, None
                if cur["res"] is not None and cur["time"] != "0000/00/00 00:00":
                    cur["time"] = _clean(cur["time"])
                    cur["name"] = _clean(cur["name"]).strip("[]")
                    cur["body"] = _clean(cur["body"])
                    self.posts.append(cur)

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif self._cur is not None and self._field:
            self._cur[self._field] += data


def parse_thread_page(text):
    parser = _ThreadParser()
    parser.feed(text)
    title = _clean(parser.title)
    total = None
    m = re.search(r"｜(\d+)レス｜", title)
    if m:
        total = int(m.group(1))
    m2 = re.match(r"^(.*)\s+-\s+[^｜]*掲示板｜\d+レス｜爆サイ\.com.*$", title)
    short = m2.group(1) if m2 else title
    posts = sorted({p["res"]: p for p in parser.posts}.values(),
                   key=lambda p: p["res"])
    return {"title": short, "total_res": total, "posts": posts}


_BOARD_ITEM = re.compile(
    r'<span class="thrNumber">(\d+)</span>\s*'
    r'<a href="(/thr_res/[^"]+)" class="adult_thr_title[^"]*" '
    r'title="([^"]*)">.*?</a>\s*'
    r'<span class="thrListContent">\s*<span>\s*([^<]*?)\s*</span>.*?'
    r'chart_balloon[^>]*>閲覧数</span>\s*</span>\s*<span>(\d+)</span>.*?'
    r'comment_balloon[^>]*>レス数</span>\s*</span>\s*<span>(\d+)</span>',
    re.S)


def parse_board_page(text):
    title = ""
    m = re.search(r"<title>(.*?)</title>", text, re.S)
    if m:
        title = _clean(re.sub(r"<[^>]+>", "", m.group(1)))
        title = re.sub(r"｜爆サイ\.com.*$", "", title)
    threads = []
    for num, href, t, updated, views, res in _BOARD_ITEM.findall(text):
        ids = parse_bakusai_url("https://bakusai.com" + href)
        threads.append({
            "rank": int(num), "title": _clean(t), "tid": ids.get("tid"),
            "url": ids.get("thread_url"), "updated": _clean(updated),
            "views": int(views), "res_count": int(res)})
    return {"board_title": title, "threads": threads}


# ---------- Disk cache (thread posts, diff-merged) ----------

class ThreadCache:
    """Optional on-disk cache: posts merged by res number per thread.

    Chunk freshness is tracked so a fresh chunk is not refetched; an old
    chunk is refetched and merged (new/changed posts overwrite by res).
    Disabled unless MUSAI_CACHE_DIR is set.
    """

    def __init__(self, cache_dir=None, ttl=300):
        self.dir = cache_dir if cache_dir is not None else os.environ.get(
            "MUSAI_CACHE_DIR") or None
        self.dir = self.dir or None
        self.ttl = ttl
        if self.dir:
            try:
                os.makedirs(self.dir, exist_ok=True)
            except OSError:
                pass  # cache is best-effort; never break startup/tools

    def _path(self, ids):
        return os.path.join(
            self.dir, f"thread-{ids['ctgid']}-{ids['bid']}-{ids['tid']}.json")

    def load(self, ids):
        if not self.dir:
            return None
        try:
            with open(self._path(ids), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def save(self, ids, data):
        if not self.dir:
            return
        try:
            tmp = self._path(ids) + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            os.replace(tmp, self._path(ids))
        except OSError:
            pass  # cache write failure must not break the tool

    def entries(self):
        """All cached threads as (ids, store, mtime); no live fetch.

        ids come from the store when present (newer entries), else from
        the filename thread-{ctgid}-{bid}-{tid}.json with acode=3.
        Corrupt/unreadable files are skipped.
        """
        if not self.dir:
            return []
        try:
            names = os.listdir(self.dir)
        except OSError:
            return []
        out = []
        for name in names:
            m = re.fullmatch(r"thread-(\d+)-(\d+)-(\d+)\.json", name)
            if not m:
                continue
            ids = {"acode": 3, "ctgid": int(m.group(1)),
                   "bid": int(m.group(2)), "tid": int(m.group(3))}
            store = self.load(ids)
            if not isinstance(store, dict):
                continue
            if isinstance(store.get("ids"), dict):
                ids = {**ids, **{k: int(v) for k, v in store["ids"].items()
                                 if k in ("acode", "ctgid", "bid", "tid")}}
            try:
                mtime = os.path.getmtime(self._path(ids))
            except OSError:
                mtime = 0
            out.append((ids, store, mtime))
        return out


# ---------- Client / tools ----------

class BakusaiClient:
    def __init__(self, fetcher=None, cache=None):
        self.fetch = fetcher or HttpFetcher()
        self.cache = cache or ThreadCache()

    def _thread_chunk(self, ids, chunk, store):
        """Return (title,total,posts) for a chunk, using disk cache if fresh."""
        key = str(chunk)
        entry = store.get("chunks", {}).get(key)
        if entry and time.time() - entry["fetched_at"] < self.cache.ttl:
            posts = [store["posts"][str(r)] for r in entry["res"]
                     if str(r) in store["posts"]]
            return store.get("title"), store.get("total_res"), posts, True
        parsed = parse_thread_page(self.fetch(thread_page_url(ids, chunk)))
        for p in parsed["posts"]:
            store["posts"][str(p["res"])] = p
        store.setdefault("chunks", {})[key] = {
            "fetched_at": time.time(),
            "res": [p["res"] for p in parsed["posts"]]}
        if parsed["title"]:
            store["title"] = parsed["title"]
        if parsed["total_res"]:
            store["total_res"] = parsed["total_res"]
        return parsed["title"], parsed["total_res"], parsed["posts"], False

    def _open_store(self, ids):
        store = self.cache.load(ids) or {"posts": {}, "chunks": {}}
        store.setdefault("posts", {})
        store.setdefault("chunks", {})
        store["ids"] = {k: ids[k] for k in ("acode", "ctgid", "bid", "tid")}
        return store

    def _cached_meta(self, ids, store, mtime):
        fetched = [c.get("fetched_at") or 0
                   for c in (store.get("chunks") or {}).values()]
        updated = max(fetched + [mtime or 0])
        age = max(0.0, time.time() - updated) if updated else None
        return {"id": f"thread-{ids['ctgid']}-{ids['bid']}-{ids['tid']}",
                "acode": ids["acode"], "ctgid": ids["ctgid"],
                "bid": ids["bid"], "tid": ids["tid"],
                "title": store.get("title"), "url": thread_url(ids),
                "total_res": store.get("total_res"),
                "res_count": len(store.get("posts") or {}),
                "updated_at": datetime.datetime.fromtimestamp(
                    updated, datetime.timezone.utc).isoformat()
                if updated else None,
                "updated_at_epoch": updated or None,
                "age_seconds": round(age, 1) if age is not None else None,
                "stale": bool(age is not None and age > self.cache.ttl)}

    def list_cached_threads(self, args):
        """Browse the on-disk thread cache (metadata only, no live fetch)."""
        limit = max(1, min(int(args.get("limit") or 50), 200))
        metas = [self._cached_meta(ids, store, mtime)
                 for ids, store, mtime in self.cache.entries()]
        metas.sort(key=lambda m: m["updated_at_epoch"] or 0, reverse=True)
        return {"cache_enabled": bool(self.cache.dir),
                "count": min(len(metas), limit), "total": len(metas),
                "threads": metas[:limit]}

    def get_cached_thread(self, args):
        """Cached posts for one thread (no live fetch, ever).

        Address by id from list_cached_threads, or url / ctgid+bid+tid.
        Default: latest 50 cached posts; latest/start_res/end_res as in
        get_thread, capped at 200 posts.
        """
        if args.get("id"):
            m = re.fullmatch(r"thread-(\d+)-(\d+)-(\d+)", str(args["id"]))
            if not m:
                raise ValueError(f"cached thread not found: {args['id']}")
            ids = {"acode": 3, "ctgid": int(m.group(1)),
                   "bid": int(m.group(2)), "tid": int(m.group(3))}
        else:
            ids = _ids(args, need_tid=True)
        store = self.cache.load(ids)
        if not isinstance(store, dict) or not store.get("posts"):
            raise ValueError(
                "thread is not in the disk cache; fetch it once with "
                "get_thread or search_thread first")
        if isinstance(store.get("ids"), dict):
            ids = {**ids, **{k: int(v) for k, v in store["ids"].items()
                             if k in ("acode", "ctgid", "bid", "tid")}}
        try:
            mtime = os.path.getmtime(self.cache._path(ids))
        except (OSError, TypeError):
            mtime = 0
        posts = [store["posts"][k] for k in
                 sorted(store["posts"], key=lambda k: int(k))]
        if args.get("start_res") is not None or args.get("end_res") is not None:
            start = int(args.get("start_res") or 1)
            end = int(args.get("end_res") or start + MAX_POSTS - 1)
            if end < start:
                raise ValueError("end_res must be >= start_res")
            selected = [p for p in posts if start <= p["res"] <= end]
        else:
            latest = max(1, min(int(args.get("latest") or 50), MAX_POSTS))
            selected = posts[-latest:]
            start = selected[0]["res"] if selected else None
            end = selected[-1]["res"] if selected else None
        selected = selected[:MAX_POSTS]
        return {**self._cached_meta(ids, store, mtime),
                "from_cache": True, "start_res": start, "end_res": end,
                "count": len(selected), "posts": selected}

    def list_threads(self, args):
        ids = _ids(args)
        page = max(1, int(args.get("page") or 1))
        limit = min(THREADS_PER_PAGE, max(1, int(args.get("limit") or 30)))
        parsed = parse_board_page(self.fetch(board_url(ids, page)))
        return {"board_title": parsed["board_title"], "page": page,
                "count": len(parsed["threads"]),
                "threads": parsed["threads"][:limit]}

    def search_board(self, args):
        ids = _ids(args)
        keyword = str(args.get("keyword") or "").strip()
        if not keyword:
            raise ValueError("keyword is required")
        max_pages = min(MAX_BOARD_PAGES, max(1, int(args.get("max_pages") or 3)))
        matches, scanned = [], 0
        for page in range(1, max_pages + 1):
            parsed = parse_board_page(self.fetch(board_url(ids, page)))
            scanned += len(parsed["threads"])
            matches += [t for t in parsed["threads"]
                        if keyword.lower() in t["title"].lower()]
            if not parsed["threads"]:
                break
        return {"keyword": keyword, "pages_scanned": page,
                "threads_scanned": scanned, "count": len(matches),
                "threads": matches}

    def get_thread(self, args):
        ids = _ids(args, need_tid=True)
        latest = args.get("latest")
        start = int(args.get("start_res") or 1)
        end = args.get("end_res")
        store = self._open_store(ids)
        title = total = None
        if latest:
            latest = min(MAX_POSTS, max(1, int(latest)))
            # Probe chunk 1 for total_res (cached on disk when fresh).
            title, total, _, _ = self._thread_chunk(ids, 1, store)
            if not total:
                raise FetchError("could not determine total res count")
            end = total
            start = max(1, total - latest + 1)
        end = int(end) if end else start + POSTS_PER_PAGE - 1
        if end < start:
            raise ValueError("end_res must be >= start_res")
        if end - start + 1 > MAX_POSTS:
            end = start + MAX_POSTS - 1
        chunks = range((start - 1) // POSTS_PER_PAGE + 1,
                       (end - 1) // POSTS_PER_PAGE + 2)
        posts, fetched = {}, 0
        for chunk in chunks:
            t, tot, chunk_posts, from_cache = self._thread_chunk(
                ids, chunk, store)
            title = title or t
            total = total or tot
            fetched += 0 if from_cache else 1
            for p in chunk_posts:
                if start <= p["res"] <= end:
                    posts[p["res"]] = p
            if chunk_posts and max(p["res"] for p in chunk_posts) < start:
                break
        self.cache.save(ids, store)
        out = [posts[k] for k in sorted(posts)]
        return {"title": title, "url": thread_url(ids), "total_res": total,
                "start_res": start, "end_res": end, "count": len(out),
                "pages_fetched": fetched, "posts": out}

    def search_thread(self, args):
        ids = _ids(args, need_tid=True)
        keywords = args.get("keywords") or (
            [args["keyword"]] if args.get("keyword") else [])
        keywords = [str(k).strip() for k in keywords if str(k).strip()]
        if not keywords:
            raise ValueError("keyword or keywords is required")
        max_pages = min(MAX_THREAD_PAGES,
                        max(1, int(args.get("max_pages") or 20)))
        context = min(3, max(0, int(args.get("context_res") or 0)))
        max_matches = min(MAX_MATCHES,
                          max(1, int(args.get("max_matches") or 50)))
        store = self._open_store(ids)
        title = total = None
        all_posts, scanned, fetched = {}, 0, 0
        for chunk in range(1, max_pages + 1):
            t, tot, chunk_posts, from_cache = self._thread_chunk(
                ids, chunk, store)
            title = title or t
            total = total or tot
            fetched += 0 if from_cache else 1
            for p in chunk_posts:
                all_posts[p["res"]] = p
            scanned += len(chunk_posts)
            if total and chunk * POSTS_PER_PAGE >= total:
                break
            if not chunk_posts:
                break
        self.cache.save(ids, store)
        matches = []
        for res in sorted(all_posts):
            body = all_posts[res]["body"]
            hit = [k for k in keywords if k.lower() in body.lower()]
            if hit:
                entry = dict(all_posts[res], matched=hit)
                if context:
                    entry["context"] = [
                        all_posts[r] for r in range(res - context, res + context + 1)
                        if r in all_posts and r != res]
                matches.append(entry)
                if len(matches) >= max_matches:
                    break
        complete = bool(total) and scanned >= min(total, max_pages * POSTS_PER_PAGE) \
            and max_pages * POSTS_PER_PAGE >= total
        return {"title": title, "url": thread_url(ids), "total_res": total,
                "keywords": keywords, "posts_scanned": scanned,
                "pages_fetched": fetched, "complete_scan": complete,
                "count": len(matches), "matches": matches}


TOOLS = [
    {"name": "parse_bakusai_url",
     "description": "Parse a bakusai.com board/thread/post URL into ids. Offline.",
     "inputSchema": {"type": "object", "properties": {
         "url": {"type": "string"}}, "required": ["url"]}},
    {"name": "list_threads",
     "description": "List threads on a board (30/page, newest first). "
                    "Pass url or ctgid+bid (acode defaults to 3=Tokyo).",
     "inputSchema": {"type": "object", "properties": {
         "url": {"type": "string"}, "acode": {"type": "integer"},
         "ctgid": {"type": "integer"}, "bid": {"type": "integer"},
         "page": {"type": "integer"}, "limit": {"type": "integer"}}}},
    {"name": "search_board",
     "description": "Filter board thread titles by keyword across pages "
                    "(max 5 pages). Title match only.",
     "inputSchema": {"type": "object", "properties": {
         "url": {"type": "string"}, "acode": {"type": "integer"},
         "ctgid": {"type": "integer"}, "bid": {"type": "integer"},
         "keyword": {"type": "string"}, "max_pages": {"type": "integer"}},
      "required": ["keyword"]}},
    {"name": "get_thread",
     "description": "Get thread posts by res range (start_res/end_res) or "
                    "latest N. Max 200 posts per call.",
     "inputSchema": {"type": "object", "properties": {
         "url": {"type": "string"}, "acode": {"type": "integer"},
         "ctgid": {"type": "integer"}, "bid": {"type": "integer"},
         "tid": {"type": "integer"}, "start_res": {"type": "integer"},
         "end_res": {"type": "integer"}, "latest": {"type": "integer"}}}},
    {"name": "search_thread",
     "description": "Keyword-search post bodies within a thread server-side; "
                    "returns only matching posts (optional context_res "
                    "neighbours). Scans up to 20 pages (1000 posts).",
     "inputSchema": {"type": "object", "properties": {
         "url": {"type": "string"}, "acode": {"type": "integer"},
         "ctgid": {"type": "integer"}, "bid": {"type": "integer"},
         "tid": {"type": "integer"}, "keyword": {"type": "string"},
         "keywords": {"type": "array", "items": {"type": "string"}},
         "max_pages": {"type": "integer"}, "context_res": {"type": "integer"},
         "max_matches": {"type": "integer"}}}},
    {"name": "list_cached_threads",
     "description": "List threads in the on-disk cache (metadata only: "
                    "id/title/url/total_res/res_count/updated_at/age_seconds/"
                    "stale), newest first. No live fetch.",
     "inputSchema": {"type": "object", "properties": {
         "limit": {"type": "integer",
                   "description": "max entries, 1-200, default 50"}}}},
    {"name": "get_cached_thread",
     "description": "Get cached posts for one thread by id from "
                    "list_cached_threads (or url / ctgid+bid+tid). "
                    "latest (default 50) or start_res/end_res, max 200. "
                    "No live fetch; errors if the thread was never cached.",
     "inputSchema": {"type": "object", "properties": {
         "id": {"type": "string"}, "url": {"type": "string"},
         "acode": {"type": "integer"}, "ctgid": {"type": "integer"},
         "bid": {"type": "integer"}, "tid": {"type": "integer"},
         "start_res": {"type": "integer"}, "end_res": {"type": "integer"},
         "latest": {"type": "integer"}}}},
]


def call_tool(client, name, args):
    args = args or {}
    if name == "parse_bakusai_url":
        return parse_bakusai_url(args["url"])
    if name == "list_threads":
        return client.list_threads(args)
    if name == "search_board":
        return client.search_board(args)
    if name == "get_thread":
        return client.get_thread(args)
    if name == "search_thread":
        return client.search_thread(args)
    if name == "list_cached_threads":
        return client.list_cached_threads(args)
    if name == "get_cached_thread":
        return client.get_cached_thread(args)
    raise ValueError(f"unknown tool: {name}")
