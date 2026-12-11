import unittest

from scraper.fetch import LOCAL_GIVE_UP, HybridClient
from scraper.mcp_client import MCPError


class Fake:
    def __init__(self, results):
        self.results, self.calls = list(results), []

    def fetch_html(self, url):
        self.calls.append(url)
        r = self.results.pop(0) if self.results else "<html>__NUXT__</html>"
        if isinstance(r, Exception):
            raise r
        return r


class HybridTest(unittest.TestCase):
    def test_local_success_skips_mcp(self):
        local, mcp = Fake([]), Fake([])
        c = HybridClient("auto", local, mcp)
        c.fetch_html("u1")
        c.fetch_html("u2")
        self.assertEqual((len(local.calls), len(mcp.calls)), (2, 0))
        self.assertEqual(c.stats, {"local": 2, "mcp": 0, "local_failed": 0})

    def test_fallback_then_give_up_on_local(self):
        local = Fake([MCPError("blocked")] * 10)
        mcp = Fake([])
        c = HybridClient("auto", local, mcp)
        for i in range(LOCAL_GIVE_UP + 3):
            self.assertIn("__NUXT__", c.fetch_html(f"u{i}"))
        self.assertEqual(len(local.calls), LOCAL_GIVE_UP)  # 之後不再試本機
        self.assertEqual(len(mcp.calls), LOCAL_GIVE_UP + 3)
        self.assertEqual(c.stats["local_failed"], LOCAL_GIVE_UP)
        self.assertEqual(c.last_local_error, "blocked")

    def test_keeps_local_after_it_worked_once(self):
        local = Fake(["ok __NUXT__"] + [MCPError("timeout")] * 5)
        mcp = Fake([])
        c = HybridClient("auto", local, mcp)
        for i in range(6):
            c.fetch_html(f"u{i}")
        self.assertEqual(len(local.calls), 6)  # 曾成功過就不放棄，個別失敗才改走 MCP
        self.assertEqual(len(mcp.calls), 5)

    def test_404_is_final(self):
        local, mcp = Fake([MCPError("https://x 回應狀態 404")]), Fake([])
        c = HybridClient("auto", local, mcp)
        with self.assertRaisesRegex(MCPError, "404"):
            c.fetch_html("https://x")
        self.assertEqual(mcp.calls, [])

    def test_local_only_raises(self):
        c = HybridClient("local", Fake([MCPError("blocked")]), None)
        with self.assertRaises(MCPError):
            c.fetch_html("u")

    def test_mcp_only(self):
        mcp = Fake([])
        c = HybridClient("mcp", None, mcp)
        c.fetch_html("u")
        self.assertEqual(c.stats["mcp"], 1)


if __name__ == "__main__":
    unittest.main()
