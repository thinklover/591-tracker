"""抓網頁：優先在本機（GitHub Actions）直接用 Scrapling 抓，失敗時改用 Scrapling MCP 伺服器。

FETCH_MODE 環境變數：
- auto（預設）：先本機抓；被擋或失敗就改用 MCP（有設定 token 時）。本機連續失敗數次後，
  這次執行剩下的請求都直接走 MCP。
- local：只用本機。
- mcp：只用 MCP 伺服器（舊做法）。
錯誤一律以 MCPError 拋出，訊息格式與 MCP 相同（例如「{url} 回應狀態 404」），呼叫端不用分辨來源。
"""
from __future__ import annotations

import re

from .mcp_client import MCPClient, MCPError

# 這些狀態代表物件真的不存在，換方式抓也一樣，不必改走 MCP
_FINAL = re.compile(r"回應狀態 (404|410)\b")
LOCAL_GIVE_UP = 3  # 本機一次都沒成功、連續失敗這麼多次就放棄本機


class LocalClient:
    """在這台機器上用 Scrapling 的 Fetcher（curl_cffi 模擬 Chrome）抓，與 MCP 的 make_request 相同。"""

    def __init__(self, timeout: int = 30):
        from scrapling.fetchers import Fetcher  # 延遲載入：沒安裝時只影響本機模式

        self._fetcher, self.timeout = Fetcher, timeout

    def fetch_html(self, url: str) -> str:
        try:
            page = self._fetcher.get(url, timeout=self.timeout, retries=2, impersonate="chrome",
                                     stealthy_headers=True)
        except Exception as e:  # noqa: BLE001 - 網路錯誤種類很多，一律視為這次抓取失敗
            raise MCPError(f"本機抓取失敗：{type(e).__name__}: {str(e)[:200]}") from None
        if page.status != 200:
            raise MCPError(f"{url} 回應狀態 {page.status}")
        body = page.body
        html = body.decode("utf-8", "replace") if isinstance(body, (bytes, bytearray)) else str(body)
        if "__NUXT__" not in html:  # 591 的正常頁面一定有；沒有多半是驗證頁或被擋
            raise MCPError(f"{url} 本機抓到的頁面沒有資料（可能被擋）")
        return html


class HybridClient:
    def __init__(self, mode: str, local: LocalClient | None, mcp: MCPClient | None):
        if not local and not mcp:
            raise ValueError("沒有可用的抓取方式")
        self.mode, self.local, self.mcp = mode, local, mcp
        self.stats = {"local": 0, "mcp": 0, "local_failed": 0}
        self._local_ok_once = False
        self._local_streak = 0
        self.last_local_error = ""

    @property
    def local_active(self) -> bool:
        return self.local is not None and (self.mcp is None or self._local_ok_once
                                           or self._local_streak < LOCAL_GIVE_UP)

    def fetch_html(self, url: str) -> str:
        if self.local_active:
            try:
                html = self.local.fetch_html(url)
            except MCPError as e:
                if _FINAL.search(str(e)) or self.mcp is None:
                    raise
                self.stats["local_failed"] += 1
                self._local_streak += 1
                self.last_local_error = str(e)[:300]
                if not self.local_active:
                    print(f"::warning::本機直接抓取連續失敗 {self._local_streak} 次，這次改用 MCP 伺服器：{e}",
                          flush=True)
            else:
                self.stats["local"] += 1
                self._local_ok_once, self._local_streak = True, 0
                return html
        html = self.mcp.fetch_html(url)
        self.stats["mcp"] += 1
        return html


def make_client(mode: str, mcp_url: str, token: str | None) -> HybridClient:
    mode = (mode or "auto").strip().lower()
    if mode not in ("auto", "local", "mcp"):
        raise ValueError(f"FETCH_MODE 只能是 auto、local 或 mcp，不是 {mode!r}")
    mcp = MCPClient(mcp_url, token) if token and mode in ("auto", "mcp") else None
    local = None
    if mode in ("auto", "local"):
        try:
            local = LocalClient()
        except ImportError:
            if mode == "local":
                raise
            print("::warning::未安裝 scrapling，改用 MCP 伺服器", flush=True)
    if mode == "mcp" and not mcp:
        raise ValueError("FETCH_MODE=mcp 需要 SCRAPLING_MCP_TOKEN")
    return HybridClient(mode, local, mcp)
