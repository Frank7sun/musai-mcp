import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bin"))
from bakusai_core import (BakusaiClient, ThreadCache, board_url, call_tool,
                          parse_bakusai_url, parse_board_page,
                          parse_thread_page, thread_page_url)

THREAD_HTML = """<html><head><title>【吉原】SAMPLE 74 - 吉原ソープ・お店掲示板｜3レス｜爆サイ.com東京版</title></head><body>
<dl id="res_list">
<div class="article res_list_article" id="res1"><dt><div class="res_meta_wrap"><span class="resnumb"><a>#1</a></span>&ensp;<span itemprop="commentTime">2026/12/01 10:00</span></div></dt><dd class="body"><div class="resbody" itemprop="commentText">first post<br>second line</div><br></dd><div class="name_goodbad_box"><span class="name-wapper"><dd class="name">[匿名さん]</dd></span></div></div>
<div class="article res_list_article" id="res2"><dt><div class="res_meta_wrap"><span class="resnumb"><a>#2</a></span>&ensp;<span itemprop="commentTime">2026/12/01 10:05</span></div></dt><dd class="body"><div class="resbody" itemprop="commentText"><span data-tipso="x" class="resOverlay"><a href="/thr_res_show/acode=3/ctgid=103/bid=5072/tid=111/rrid=1/">&gt;&gt;1</a></span><br>マット の話</div><br></dd><div class="name_goodbad_box"><span class="name-wapper"><dd class="name">[匿名さん]</dd></span></div></div>
<div class="article res_list_article" id="res0"><dt><div class="res_meta_wrap"><span class="resnumb"><a>#0</a></span><span itemprop="commentTime">0000/00/00 00:00</span></div></dt><dd class="body"><div class="resbody"></div></dd><div class="name_goodbad_box"><span class="name-wapper"><dd class="name">[匿名さん]</dd></span></div></div>
</dl></body></html>"""

BOARD_HTML = """<html><head><title>吉原ソープ・お店掲示板｜爆サイ.com東京版</title></head><body><ul>
<li><span class="thrNumber">1</span> <a href="/thr_res/acode=3/ctgid=103/bid=5072/tid=111/tp=2/" class="adult_thr_title thr_status_icon" title="SAMPLE SHOP 74">SAMPLE SHOP 74</a>
<span class="thrListContent"><span>1時間前</span>
<span class="chart_count_area"><span class="thrlis_chart_space"><span class="chart_balloon newslis_count">閲覧数</span></span><span>12345</span></span>
<span class="comment_count_area newslis_count"><span class="thrlis_comment_space"><span class="comment_balloon newslis_count">レス数</span></span><span>1000</span></span>
</span></li></ul></body></html>"""

IDS = {"acode": 3, "ctgid": 103, "bid": 5072, "tid": 111}

class FakeFetcher:
    def __init__(self): self.urls = []
    def __call__(self, url):
        self.urls.append(url)
        return BOARD_HTML if "/thr_tl/" in url else THREAD_HTML

class TestParse(unittest.TestCase):
    def test_url(self):
        out = parse_bakusai_url("https://bakusai.com/thr_res/acode=3/ctgid=103/bid=5072/tid=111/rrid=2/")
        self.assertEqual(out["kind"], "thread"); self.assertEqual(out["tid"], 111)
    def test_board_url_paging(self):
        self.assertTrue(board_url(IDS, 1).endswith("bid=5072/"))
        self.assertTrue(board_url(IDS, 2).endswith("p=2/"))
        self.assertTrue(board_url(IDS, 3).endswith("p=3/"))
    def test_thread_page_url(self):
        self.assertIn("p=1/tp=1/rw=1/", thread_page_url(IDS, 1))
        self.assertIn("p=2/", thread_page_url(IDS, 2))
        self.assertIn("p=3/", thread_page_url(IDS, 3))
    def test_thread_page(self):
        out = parse_thread_page(THREAD_HTML)
        self.assertEqual(out["total_res"], 3)
        self.assertEqual([p["res"] for p in out["posts"]], [1, 2])
        self.assertIn("マット", out["posts"][1]["body"])
        self.assertIn(">>1", out["posts"][1]["body"])
    def test_board_page(self):
        out = parse_board_page(BOARD_HTML)
        self.assertEqual(out["threads"][0]["tid"], 111)
        self.assertEqual(out["threads"][0]["res_count"], 1000)

class TestTools(unittest.TestCase):
    def setUp(self):
        self.client = BakusaiClient(fetcher=FakeFetcher(),
                                    cache=ThreadCache(cache_dir=""))
        self.client.cache.dir = None
    def test_list_and_search_board(self):
        out = call_tool(self.client, "list_threads", dict(IDS))
        self.assertEqual(out["count"], 1)
        out = call_tool(self.client, "search_board", dict(IDS, keyword="sample", max_pages=1))
        self.assertEqual(out["count"], 1)
    def test_get_and_search_thread(self):
        out = call_tool(self.client, "get_thread", dict(IDS, start_res=1, end_res=2))
        self.assertEqual(out["count"], 2)
        out = call_tool(self.client, "search_thread",
                        dict(IDS, keyword="マット", context_res=1))
        self.assertEqual(out["count"], 1)
        self.assertEqual(out["matches"][0]["res"], 2)
        self.assertEqual(out["matches"][0]["context"][0]["res"], 1)

if __name__ == "__main__":
    unittest.main()

class TestCachedThreads(unittest.TestCase):
    """Disk-cache browsing must never fetch live."""

    def setUp(self):
        import tempfile
        self.dir = tempfile.mkdtemp(prefix="musai-cache-test-")
        self.client = BakusaiClient(fetcher=FakeFetcher(),
                                    cache=ThreadCache(cache_dir=self.dir))
        call_tool(self.client, "get_thread", dict(IDS, start_res=1, end_res=2))
        # From here on, any live fetch is a test failure.
        def no_fetch(url):
            raise AssertionError(f"live fetch during cache browse: {url}")
        self.client.fetch = no_fetch

    def test_list_cached_threads_metadata(self):
        out = call_tool(self.client, "list_cached_threads", {})
        self.assertTrue(out["cache_enabled"])
        self.assertEqual(out["total"], 1)
        meta = out["threads"][0]
        self.assertEqual(meta["id"], "thread-103-5072-111")
        self.assertEqual((meta["acode"], meta["ctgid"], meta["bid"],
                          meta["tid"]), (3, 103, 5072, 111))
        self.assertIn("SAMPLE", meta["title"])
        self.assertTrue(meta["url"].endswith("tid=111/"))
        self.assertEqual(meta["res_count"], 2)
        self.assertEqual(meta["total_res"], 3)
        self.assertIsNotNone(meta["updated_at"])
        self.assertFalse(meta["stale"])
        self.assertNotIn("posts", meta)

    def test_get_cached_thread_by_id_and_range(self):
        out = call_tool(self.client, "get_cached_thread",
                        {"id": "thread-103-5072-111"})
        self.assertTrue(out["from_cache"])
        self.assertEqual([p["res"] for p in out["posts"]], [1, 2])
        out = call_tool(self.client, "get_cached_thread",
                        dict(IDS, start_res=2, end_res=2))
        self.assertEqual([p["res"] for p in out["posts"]], [2])
        out = call_tool(self.client, "get_cached_thread",
                        {"id": "thread-103-5072-111", "latest": 1})
        self.assertEqual([p["res"] for p in out["posts"]], [2])

    def test_get_cached_thread_not_cached(self):
        with self.assertRaises(ValueError):
            call_tool(self.client, "get_cached_thread",
                      {"id": "thread-103-5072-999"})
        with self.assertRaises(ValueError):
            call_tool(self.client, "get_cached_thread", {"id": "../etc/passwd"})

    def test_cache_disabled(self):
        client = BakusaiClient(fetcher=FakeFetcher(),
                               cache=ThreadCache(cache_dir=""))
        out = call_tool(client, "list_cached_threads", {})
        self.assertFalse(out["cache_enabled"])
        self.assertEqual(out["total"], 0)
