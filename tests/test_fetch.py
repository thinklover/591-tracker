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
    if isinstance(result, list):
        fetcher.get.side_effect = result
    elif isinstance(result, Exception):
        fetcher.get.side_effect = result
    else:
        fetcher.get.return_value = result
    mod = types.ModuleType("scrapling.fetchers")
    mod.Fetcher = fetcher
    with mock.patch.dict(sys.modules, {"scrapling": types.ModuleType("scrapling"), "scrapling.fetchers": mod}):
        from scraper.fetch import Client
        return Client(blocked_retry_delay=0), fetcher


OK = Page(200, "<script>window.__NUXT__=1</script>".encode())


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

    def test_blocked_retries_once_then_ok(self):
        c, f = client_with([Page(403, b""), OK])
        with mock.patch("scraper.fetch.time.sleep") as sleep:
            self.assertIn("__NUXT__", c.fetch_html("https://x"))
        self.assertEqual(f.get.call_count, 2)
        sleep.assert_called_once()
        self.assertFalse(c.blocked)

    def test_blocked_twice_stops_waiting(self):
        from scraper.fetch import FetchError
        c, f = client_with([Page(403, b""), Page(403, b""), Page(403, b""), OK])
        with mock.patch("scraper.fetch.time.sleep") as sleep:
            with self.assertRaisesRegex(FetchError, r"https://x 回應狀態 403"):
                c.fetch_html("https://x")
            self.assertTrue(c.blocked)
            with self.assertRaisesRegex(FetchError, "回應狀態 403"):  # 已認定被擋：不再等、不再重試
                c.fetch_html("https://x")
            self.assertIn("__NUXT__", c.fetch_html("https://x"))
        self.assertEqual(f.get.call_count, 4)
        sleep.assert_called_once()

    def test_404_not_retried(self):
        c, f = client_with([Page(404, b""), OK])
        with self.assertRaises(Exception):
            c.fetch_html("https://x")
        self.assertEqual(f.get.call_count, 1)


if __name__ == "__main__":
    unittest.main()
