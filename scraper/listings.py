"""591 來源設定，以及把內嵌資料轉成資料庫欄位。"""
from __future__ import annotations

import re
from urllib.parse import urlencode

from .nuxt import find_list_data, parse_nuxt

# 網站「最新」選項對應的排序參數（兩站相同）
SORT_LATEST = "posttime_desc"

# 縣市由 region 參數決定（見 regions.py）
SOURCES = {
    "rent": ("https://rent.591.com.tw/list", {}),
    "business": ("https://business.591.com.tw/list", {"type": 1, "kind": 5}),
}

# 聯絡人資訊與大量圖片不存進公開可讀的資料庫
_DROP_RAW = {"linkman", "mobile", "role_name", "photoList", "ding_rent_price"}


class EmptyPageError(RuntimeError):
    pass


def page_url(source: str, region: int, page: int) -> str:
    base, params = SOURCES[source]
    return f"{base}?{urlencode({**params, 'region': region, 'sort': SORT_LATEST, 'page': page})}"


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


def to_row(source: str, item: dict, region: int = 1) -> dict:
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
        "region": region,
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


def parse_list(source: str, html: str, region: int = 1) -> tuple[list[dict], int]:
    """解析列表頁，回傳 (物件, 該縣市物件總數)。該縣市目前沒有任何物件時回傳 ([], 0)。"""
    data = find_list_data(parse_nuxt(html))
    try:
        total = int(str(data.get("total") or 0).replace(",", ""))
    except ValueError:
        total = -1  # 看不懂就不用來判斷最後一頁
    items = data["items"]
    if not items:
        if total == 0:
            return [], 0
        raise EmptyPageError("解析出 0 筆物件，591 可能已改版")
    return [to_row(source, it, region) for it in items], total


def parse_page(source: str, html: str, region: int = 1) -> list[dict]:
    return parse_list(source, html, region)[0]
