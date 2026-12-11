"""591 來源設定，以及把內嵌資料轉成資料庫欄位。"""
from __future__ import annotations

import re
from urllib.parse import urlencode

from .nuxt import find_list_data, parse_nuxt

# 網站「最新」選項對應的排序參數（兩站相同）
SORT_LATEST = "posttime_desc"

SOURCES = {
    "rent": ("https://rent.591.com.tw/list", {"region": 1}),
    "business": ("https://business.591.com.tw/list", {"type": 1, "region": 1, "kind": 5}),
}

# 聯絡人資訊與大量圖片不存進公開可讀的資料庫
_DROP_RAW = {"linkman", "mobile", "role_name", "photoList", "ding_rent_price"}


class EmptyPageError(RuntimeError):
    pass


def page_url(source: str, page: int) -> str:
    base, params = SOURCES[source]
    return f"{base}?{urlencode({**params, 'sort': SORT_LATEST, 'page': page})}"


def _number(v) -> float | None:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return v or None
    m = re.fullmatch(r"[\d,]+(?:\.\d+)?", str(v or "").strip())
    return float(m[0].replace(",", "")) if m else None


def _cover(item: dict) -> str | None:
    """封面圖：租屋有 cover；商用只有 photoList，取第一張。"""
    if str(item.get("cover") or "").startswith("https://"):
        return item["cover"]
    for p in item.get("photoList") or []:
        url = p if isinstance(p, str) else (p.get("src") or p.get("url")) if isinstance(p, dict) else None
        if isinstance(url, str) and url.startswith("https://"):
            return url
    return None


def to_row(source: str, item: dict) -> dict:
    listing_id, title, url = item.get("id"), item.get("title"), item.get("url")
    if not listing_id or not title or not str(url).startswith("https://"):
        raise ValueError(f"物件缺少 id/title/url，591 可能改版：{sorted(item)[:10]}")
    address = item.get("address") or ""
    area = _number(item.get("area")) or _number(str(item.get("area_name") or "").removesuffix("坪"))
    kind = item.get("kind_name") or None
    if source == "business":  # 商用全是「店面」，改用更細的店面型態
        kind = item.get("store_type_name") or kind
    return {
        "source": source,
        "listing_id": int(listing_id),
        "title": title,
        "url": url,
        "price": _number(item.get("price")),
        "price_unit": item.get("price_unit") or None,
        "kind": kind,
        "area_ping": area,
        "floor": item.get("floor_name") or None,
        "address": address or None,
        "district": address.split("-")[0] if "-" in address else None,
        "updated_text": item.get("refresh_time") or None,
        "raw": {**{k: v for k, v in item.items() if k not in _DROP_RAW}, "cover": _cover(item)},
    }


_AGE_UNITS = {"分鐘": 1, "小時": 60, "天": 1440}


def age_minutes(text: str | None) -> int | None:
    """把 591 的「5分鐘內更新」「3小時內更新」轉成分鐘；看不懂的格式回傳 None。"""
    text = str(text or "")
    if "剛剛" in text:
        return 0
    m = re.search(r"(\d+)\s*(分鐘|小時|天)", text)
    return int(m[1]) * _AGE_UNITS[m[2]] if m else None


def parse_page(source: str, html: str) -> list[dict]:
    items = find_list_data(parse_nuxt(html))["items"]
    if not items:
        raise EmptyPageError("解析出 0 筆物件，591 可能已改版")
    return [to_row(source, it) for it in items]
