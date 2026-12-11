"""解析 591 頁面內嵌的 window.__NUXT__=(function(a,b,…){return {…}}(v1,v2,…))。

只做資料字面值解析，不執行網頁的 JavaScript（CI 環境裡有 secrets）。
"""
from __future__ import annotations

import json
import re


class NuxtParseError(ValueError):
    pass


class _Ref:
    __slots__ = ("name",)

    def __init__(self, name: str):
        self.name = name


_STR = re.compile(r'"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'', re.S)
_NUM = re.compile(r"-?(?:0x[0-9a-fA-F]+|(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)")
_IDENT = re.compile(r"[A-Za-z_$][\w$]*")
_ESC = re.compile(r"\\(u\{[0-9a-fA-F]+\}|u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2}|\r\n|.)", re.S)
_SIMPLE = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v", "0": "",
           "\n": "", "\r\n": ""}
_CONST = {"true": True, "false": False, "null": None, "undefined": None,
          "NaN": None, "Infinity": None}


def _unescape(body: str) -> str:
    def sub(m: re.Match) -> str:
        e = m[1]
        if e[0] in "ux" and len(e) > 1:
            return chr(int(e[1:].strip("{}"), 16))
        return _SIMPLE.get(e, e)

    out = _ESC.sub(sub, body)
    # 合併 \uD83D\uDE00 這類代理對；落單的代理字元換成 U+FFFD
    return out.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


class _Parser:
    def __init__(self, s: str, pos: int = 0):
        self.s, self.i = s, pos

    def fail(self, why: str):
        raise NuxtParseError(f"{why}（位置 {self.i}: {self.s[self.i:self.i + 40]!r}）")

    def ws(self):
        while self.i < len(self.s) and self.s[self.i].isspace():
            self.i += 1

    def peek(self) -> str:
        self.ws()
        return self.s[self.i:self.i + 1]

    def eat(self, tok: str):
        self.ws()
        if not self.s.startswith(tok, self.i):
            self.fail(f"預期 {tok!r}")
        self.i += len(tok)

    def match(self, rx: re.Pattern) -> str | None:
        self.ws()
        m = rx.match(self.s, self.i)
        if m:
            self.i = m.end()
            return m[0]
        return None

    def seq(self, close: str) -> list:
        out = []
        while self.peek() != close:
            if self.peek() == ",":  # 稀疏陣列
                self.i += 1
                out.append(None)
                continue
            out.append(self.value())
            if self.peek() == ",":
                self.i += 1
            elif self.peek() != close:
                self.fail(f"預期 , 或 {close}")
        self.i += 1
        return out

    def obj(self) -> dict:
        out = {}
        while self.peek() != "}":
            key = self.match(_STR)
            key = _unescape(key[1:-1]) if key else (self.match(_IDENT) or self.match(_NUM))
            if key is None:
                self.fail("無法辨識的物件鍵")
            self.eat(":")
            out[key] = self.value()
            if self.peek() == ",":
                self.i += 1
            elif self.peek() != "}":
                self.fail("預期 , 或 }")
        self.i += 1
        return out

    def value(self):
        c = self.peek()
        if c == "{":
            self.i += 1
            return self.obj()
        if c == "[":
            self.i += 1
            return self.seq("]")
        if c in ('"', "'"):
            s = self.match(_STR)
            return _unescape(s[1:-1]) if s else self.fail("字串未結束")
        if c == "!":
            self.i += 1
            return not self.value()
        num = self.match(_NUM)
        if num:
            if "0x" in num:
                return int(num, 16)
            f = float(num)
            return int(f) if f.is_integer() and not re.search(r"[.eE]", num) else f
        name = self.match(_IDENT)
        if name == "void":
            self.value()
            return None
        if name == "new":
            return self.value()
        if name in _CONST:
            return _CONST[name]
        if name:
            if self.peek() == "(":  # Date(…)、Map(…)、Array(…) 等，內容保留即可
                self.i += 1
                args = self.seq(")")
                return args[0] if args else None
            return _Ref(name)
        self.fail("無法辨識的值")


def _resolve(v, env: dict):
    if isinstance(v, _Ref):
        if v.name not in env:
            raise NuxtParseError(f"未定義的變數 {v.name}")
        return env[v.name]
    if isinstance(v, dict):
        return {k: _resolve(x, env) for k, x in v.items()}
    if isinstance(v, list):
        return [_resolve(x, env) for x in v]
    return v


_HEAD = re.compile(r"window\.__NUXT__\s*=\s*\(function\(([^)]*)\)\s*\{")
_RETURN = re.compile(r"return\b")
_PATH = re.compile(r"\.([A-Za-z_$][\w$]*)|\[\s*(" + _STR.pattern + r"|\d+)\s*\]", re.S)


def _assignments(p: "_Parser") -> list[tuple[str, list, object]]:
    """有共用物件時，Nuxt 會在 return 前先寫 a.x=b;a["y"]=c; 這類設定。"""
    out = []
    while not p.match(_RETURN):
        name = p.match(_IDENT) or p.fail("預期 return 或設定式")
        path = []
        while True:
            m = _PATH.match(p.s, p.i)
            if not m:
                break
            p.i = m.end()
            if m[1]:
                path.append(m[1])
            else:
                k = m[2]
                path.append(_unescape(k[1:-1]) if k[0] in "\"'" else int(k))
        if not path:
            p.fail("設定式缺少屬性")
        p.eat("=")
        out.append((name, path, p.value()))
        if p.peek() in (";", ","):
            p.i += 1
    return out


def parse_nuxt(html: str) -> dict:
    m = _HEAD.search(html)
    if not m:
        raise NuxtParseError("頁面中找不到 window.__NUXT__（591 可能改版或擋下了請求）")
    params = [p.strip() for p in m[1].split(",") if p.strip()]
    p = _Parser(html, m.end())
    sets = _assignments(p)
    body = p.value()
    if p.peek() == ";":
        p.i += 1
    p.eat("}")
    p.eat("(")
    args = p.seq(")")
    if len(args) != len(params):
        raise NuxtParseError(f"__NUXT__ 參數數量不符：{len(params)} != {len(args)}")
    env = dict(zip(params, args))
    for name, path, v in sets:
        if name not in env:
            raise NuxtParseError(f"未定義的變數 {name}")
        target = env[name]
        try:
            for k in path[:-1]:
                target = target[k]
            target[path[-1]] = _resolve(v, env)
        except (KeyError, IndexError, TypeError):
            raise NuxtParseError(f"無法套用設定 {name}.{'.'.join(map(str, path))}") from None
    return _resolve(body, env)


def find_list_data(nuxt: dict) -> dict:
    """找出主列表區塊 {items: […], total, topData…}。

    只回傳主列表；topData／topDataList（置頂廣告）與推薦區塊在其他鍵，不會被取用。
    """
    blocks = [
        e["data"] for e in (nuxt.get("data") or {}).values()
        if isinstance(e, dict) and isinstance(e.get("data"), dict)
        and isinstance(e["data"].get("items"), list) and "total" in e["data"]
    ]
    if len(blocks) != 1:
        raise NuxtParseError(f"預期恰有 1 個列表區塊，實際 {len(blocks)} 個")
    return blocks[0]


if __name__ == "__main__":
    import sys
    print(json.dumps(find_list_data(parse_nuxt(sys.stdin.read())), ensure_ascii=False, indent=1))
