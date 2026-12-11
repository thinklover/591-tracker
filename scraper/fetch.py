"""抓網頁：在這台機器（GitHub Actions）上直接用 Scrapling 的 Fetcher（curl_cffi 模擬 Chrome）抓。"""
from __future__ import annotations


class FetchError(RuntimeError):
    """抓取失敗。HTTP 狀態錯誤的訊息格式為「{url} 回應狀態 {status}」，呼叫端用來判斷是否已下架。"""


class Client:
    def __init__(self, timeout: int = 30, retries: int = 3):
        from scrapling.fetchers import Fetcher

        self._fetcher, self.timeout, self.retries = Fetcher, timeout, retries
        self.stats = {"ok": 0, "failed": 0}
        self.last_error = ""

    def fetch_html(self, url: str) -> str:
        try:
            html = self._fetch(url)
        except FetchError as e:
            self.stats["failed"] += 1
            self.last_error = str(e)[:300]
            raise
        self.stats["ok"] += 1
        return html

    def _fetch(self, url: str) -> str:
        try:
            page = self._fetcher.get(url, timeout=self.timeout, retries=self.retries, retry_delay=2,
                                     impersonate="chrome", stealthy_headers=True)
        except Exception as e:  # noqa: BLE001 - 網路錯誤種類很多，一律視為這次抓取失敗
            raise FetchError(f"{url} 抓取失敗：{type(e).__name__}: {str(e)[:200]}") from None
        if page.status != 200:
            raise FetchError(f"{url} 回應狀態 {page.status}")
        body = page.body
        html = body.decode("utf-8", "replace") if isinstance(body, (bytes, bytearray)) else str(body)
        if "__NUXT__" not in html:  # 591 的正常頁面一定有；沒有多半是驗證頁或被擋
            raise FetchError(f"{url} 抓到的頁面沒有資料（可能被 591 擋下）")
        return html
