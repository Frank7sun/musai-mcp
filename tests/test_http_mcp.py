import json, os, sys, threading, unittest, urllib.error, urllib.request
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bin"))
from bakusai_core import BakusaiClient, ThreadCache
from bakusai_http_mcp import make_server
from test_bakusai import FakeFetcher

TOKEN = "x" * 40

class TestHttp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        client = BakusaiClient(fetcher=FakeFetcher(), cache=ThreadCache(cache_dir=""))
        client.cache.dir = None
        cls.server = make_server("127.0.0.1", 0, TOKEN, client=client)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown(); cls.server.server_close()
    def req(self, path, body=None, token=None):
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}",
            data=data, method="POST" if data else "GET",
            headers={"Content-Type": "application/json",
                     **({"Authorization": f"Bearer {token}"} if token else {})})
        try:
            with urllib.request.urlopen(r, timeout=5) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()
    def test_healthz_and_401(self):
        self.assertEqual(self.req("/healthz")[0], 200)
        self.assertEqual(self.req("/mcp", {"jsonrpc": "2.0", "id": 1, "method": "ping"})[0], 401)
    def test_tools_list_and_call(self):
        s, b = self.req("/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, TOKEN)
        self.assertEqual(s, 200)
        self.assertEqual(len(json.loads(b)["result"]["tools"]), 5)
        s, b = self.req("/mcp", {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": "parse_bakusai_url",
                       "arguments": {"url": "https://bakusai.com/thr_tl/acode=3/ctgid=103/bid=5072/"}}}, TOKEN)
        self.assertEqual(s, 200)
        self.assertFalse(json.loads(b)["result"]["isError"])
    def test_short_token_refused(self):
        with self.assertRaises(ValueError):
            make_server("127.0.0.1", 0, "short")

if __name__ == "__main__":
    unittest.main()
