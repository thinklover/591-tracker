"""極簡 MCP Streamable HTTP client（純 JSON-RPC，只用標準函式庫）。"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request


class MCPError(RuntimeError):
    pass


class _SessionExpired(MCPError):
    pass


class MCPClient:
    PROTOCOL = "2025-03-26"

    def __init__(self, url: str, token: str, timeout: int = 120):
        self.url, self._token, self.timeout = url, token, timeout
        self._session: str | None = None
        self._protocol: str | None = None
        self._id = 0

    def _post(self, payload: dict) -> dict | None:
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": "591-tracker/1.0",
        }
        if self._session:
            headers["Mcp-Session-Id"] = self._session
        if self._protocol:
            headers["MCP-Protocol-Version"] = self._protocol
        req = urllib.request.Request(self.url, json.dumps(payload).encode(), headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                self._session = resp.headers.get("Mcp-Session-Id") or self._session
                if "id" not in payload:
                    resp.read()
                    return None
                if "text/event-stream" in resp.headers.get("Content-Type", ""):
                    return self._read_sse(resp, payload["id"])
                return json.loads(resp.read())
        except urllib.error.HTTPError as e:
            if e.code == 404 and self._session:
                raise _SessionExpired("MCP session 已失效") from None
            # 不帶出 request headers，避免 token 外洩到 log
            raise MCPError(f"MCP HTTP {e.code}: {e.read()[:200]!r}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            raise MCPError(f"MCP 連線失敗: {e}") from None

    @staticmethod
    def _read_sse(resp, want_id) -> dict:
        data: list[str] = []
        for raw in resp:
            line = raw.decode("utf-8").rstrip("\r\n")
            if line.startswith("data:"):
                data.append(line[5:].removeprefix(" "))
            elif not line and data:
                msg = json.loads("\n".join(data))
                data = []
                if msg.get("id") == want_id:
                    return msg
        raise MCPError("MCP SSE 串流結束但沒有收到回應")

    def _rpc(self, method: str, params: dict) -> dict:
        self._id += 1
        msg = self._post({"jsonrpc": "2.0", "id": self._id, "method": method, "params": params})
        if "error" in msg:
            raise MCPError(f"{method}: {msg['error']}")
        return msg["result"]

    def initialize(self) -> None:
        self._session = self._protocol = None
        res = self._rpc("initialize", {
            "protocolVersion": self.PROTOCOL,
            "capabilities": {},
            "clientInfo": {"name": "591-tracker", "version": "1.0"},
        })
        self._protocol = res["protocolVersion"]
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def call_tool(self, name: str, arguments: dict, attempts: int = 3) -> dict:
        for n in range(1, attempts + 1):
            try:
                if self._protocol is None:
                    self.initialize()
                res = self._rpc("tools/call", {"name": name, "arguments": arguments})
                if res.get("isError"):
                    raise MCPError(f"工具 {name} 回報錯誤: {str(res.get('content'))[:300]}")
                return res
            except MCPError as e:
                if isinstance(e, _SessionExpired):
                    self._protocol = None
                if n == attempts:
                    raise
                time.sleep(3 * n)
        raise AssertionError

    def fetch_html(self, url: str) -> str:
        """用 scrapling 的 make_request 抓整頁 HTML。"""
        res = self.call_tool("make_request", {
            "url": url, "extraction_type": "html", "main_content_only": False,
        })
        data = res.get("structuredContent")
        if data is None:
            data = json.loads(next(c["text"] for c in res["content"] if c["type"] == "text"))
        data = data.get("result", data) if isinstance(data, dict) else data
        if data.get("status") != 200:
            raise MCPError(f"{url} 回應狀態 {data.get('status')}")
        content = data["content"]
        return content if isinstance(content, str) else "".join(content)
