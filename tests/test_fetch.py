import sys
import types
import unittest
from unittest import mock


class Page:
    def __init__(self, status, body):
        self.status, self.body = status, body


def client_with(result):
    """建立 Client，Fetcher.get 回傳（或拋出）result；不需要真的安裝 scrapling。"""
    fetcher = mock.Mock()
    if isinstance(result, Exception):
        fetcher.get.side_effect = result
    else:
        fetcher.get.return_value = result
    mod = types.ModuleType("scrapling.fetchers")
    mod.Fetcher = fetcher
    with mock.patch.dict(sys.modules, {"scrapling": types.ModuleType("scrapling"), "scrapling.fetchers": mod}):
        from scraper.fetch import Client
        return Client(), fetcher


class FetchTest(unittest.TestCase):
    def test_ok(self):
        c, f = client_with(Page(200, "<script>window.__NUXT__=1</script>".encode()))
        self.assertIn("__NUXT__", c.fetch_html("https://x"))
        self.assertEqual(c.stats, {"ok": 1, "failed": 0})
        self.assertEqual(f.get.call_args.kwargs["impersonate"], "chrome")

    def test_status_error_keeps_format(self):
        from scraper.fetch import FetchError
        c, _ = client_with(Page(404, b""))
        with self.assertRaisesRegex(FetchError, r"https://x 回應狀態 404"):
            c.fetch_html("https://x")
        self.assertEqual(c.stats, {"ok": 0, "failed": 1})

    def test_blocked_page(self):
        from scraper.fetch import FetchError
        c, _ = client_with(Page(200, b"<html>captcha</html>"))
        with self.assertRaisesRegex(FetchError, "可能被 591 擋下"):
            c.fetch_html("https://x")

    def test_network_error(self):
        from scraper.fetch import FetchError
        c, _ = client_with(ConnectionError("reset"))
        with self.assertRaisesRegex(FetchError, "ConnectionError"):
            c.fetch_html("https://x")
        self.assertIn("reset", c.last_error)


if __name__ == "__main__":
    unittest.main()
