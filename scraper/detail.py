"""解析 591 詳情頁（租屋與商用兩種版面）為精簡的 dict。

parse_detail 回傳 (詳情, 聯絡資料)：詳情存進 listing_details，
刊登者姓名、身份、公司、手機、電話、LINE 存進 listing_contacts。兩張表都只有登入後才能讀。
"""
from __future__ import annotations

import html as htmlmod
import re
from datetime import datetime, timezone

from .nuxt import parse_nuxt

MAX_NEARBY = 8
MAX_PHOTOS = 30

_TAG = re.compile(r"<\s*(br|/p|/div|/li|/h\d)\b[^>]*>", re.I)


class DetailParseError(ValueError):
    pass


def html_to_text(s: str | None) -> str:
    if not s:
        return ""
    s = _TAG.sub("\n", str(s))
    s = re.sub(r"<[^>]+>", "", s)
    s = htmlmod.unescape(s).replace("\xa0", " ").replace("\r", "")
    s = "\n".join(line.strip() for line in s.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", s).strip()


def _ts(v) -> str | None:
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    if n <= 0:
        return None
    return datetime.fromtimestamp(n, timezone.utc).isoformat()


def _num(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _pairs(items, key_name="name", key_value="value") -> list[dict]:
    out = []
    for it in items or []:
        if isinstance(it, dict) and it.get(key_name) and it.get(key_value) not in (None, ""):
            out.append({"label": str(it[key_name]), "value": str(it[key_value])})
    return out


def _photos(nuxt: dict) -> list[str]:
    for e in (nuxt.get("data") or {}).values():
        d = e.get("data") if isinstance(e, dict) else None
        if isinstance(d, dict) and isinstance(d.get("items"), list) and "tags" in d and "total" not in d:
            urls = [it.get("photo") for it in d["items"] if isinstance(it, dict)]
            return [u for u in urls if isinstance(u, str) and u.startswith("https://")][:MAX_PHOTOS]
    return []


def _block(nuxt: dict, *keys: str) -> dict | None:
    for e in (nuxt.get("data") or {}).values():
        d = e.get("data") if isinstance(e, dict) else None
        if isinstance(d, dict) and all(k in d for k in keys):
            return d
    return None


def _rent(d: dict) -> dict:
    pos = d.get("positionRound") or {}
    service = d.get("service") or {}
    link = d.get("linkInfo") or {}
    nearby = []
    for group in pos.get("data") or []:
        for c in group.get("children") or []:
            if c.get("name"):
                nearby.append({"type": group.get("name"), "name": c["name"], "distance": c.get("distanceTxt")})
    calc = d.get("rent_calculation_data") or {}
    return {
        "status": d.get("status"),
        "posted_at": _ts((d.get("favData") or {}).get("posttime")),
        "publish_text": (d.get("publish") or {}).get("postTime"),
        "deposit": calc.get("deposit") or d.get("deposit"),
        "costs": _pairs((d.get("costData") or {}).get("data")),
        "rules": _pairs(service.get("descData"), "label", "value"),
        "attributes": _pairs(d.get("info")) + _pairs((d.get("infoData") or {}).get("data")),
        "facilities": [f["name"] for f in service.get("facility") or [] if f.get("active") and f.get("name")],
        "tags": [t["value"] for t in d.get("tags") or [] if t.get("value")],
        "description": html_to_text((d.get("remark") or {}).get("content")),
        "lat": _num(pos.get("lat")), "lng": _num(pos.get("lng")),
        "community": pos.get("communityName") or None,
        "nearby": nearby[:MAX_NEARBY],
        "poster_role": link.get("roleName") or None,
        "poster_company": re.sub(r"^經紀業[:：]\s*", "", link.get("roleTxt") or "") or None,
        "service_fee": bool(link.get("isServiceFee")) if "isServiceFee" in link else None,
    }


def _clean(v) -> str | None:
    v = str(v or "").strip()
    return v or None


def _rent_contact(d: dict) -> dict:
    link = d.get("linkInfo") or {}
    name = re.sub(r"^[^:：]{1,6}[:：]\s*", "", link.get("name") or "")  # 「仲介: 王小明」→「王小明」
    return {
        "name": _clean(name) or _clean(link.get("imName")),
        "role": _clean(link.get("roleName")),
        "company": _clean(re.sub(r"^經紀業[:：]\s*", "", link.get("roleTxt") or "")),
        "mobile": _clean(link.get("mobile")),
        "phone": _clean(link.get("phone")),
        "line": _clean(link.get("line")),
    }


def _business_contact(d: dict) -> dict:
    link = d.get("linkInfo") or {}
    return {
        "name": _clean(link.get("linkman")) or _clean(link.get("imName")),
        "role": _clean(link.get("identity")),
        "company": _clean(link.get("companyname")) or _clean(link.get("econName")),
        "mobile": _clean(link.get("mobile")),
        "phone": _clean(link.get("phone")),
        "line": _clean(link.get("line")) or _clean(link.get("liff_url")),
    }


def _business(d: dict) -> dict:
    base = d.get("baseInfo") or {}
    m = d.get("mapInfo") or {}
    addr = ((m.get("address") or {}).get("detail")) or {}
    link = d.get("linkInfo") or {}
    other = d.get("otherInfo") or {}
    fav = other.get("favInfo") or {}
    labels = base.get("labelInfo") or {}
    attrs = _pairs(base.get("mainInfo"), "label", "value")
    for side in ("left", "right", "bottom"):
        attrs += _pairs(labels.get(side), "label", "value")
    nearby = []
    for group in m.get("surrounding") or []:
        for c in group.get("data") or []:
            if c.get("name"):
                nearby.append({"type": group.get("name"), "name": c["name"],
                               "distance": re.sub(r"\s+", "", c.get("distanceText") or "") or None})
    fac = []
    for f in (d.get("facilityInfo") or {}).get("facility") or []:
        name = f if isinstance(f, str) else (f.get("name") if isinstance(f, dict) and f.get("active", 1) else None)
        if name:
            fac.append(str(name))
    community = other.get("communityInfo") or {}
    return {
        "status": base.get("status"),
        "posted_at": _ts(fav.get("publish_time")),
        "publish_text": (fav.get("publish") or {}).get("desc"),
        "deposit": base.get("deposit"),
        "costs": [],
        "rules": [],
        "attributes": attrs,
        "facilities": fac,
        "tags": [t["name"] for t in base.get("tags") or [] if t.get("name")],
        "description": html_to_text(d.get("remark")),
        "lat": _num(addr.get("lat")), "lng": _num(addr.get("lng")),
        "community": community.get("community_name") or community.get("case_name") or None,
        "nearby": nearby[:MAX_NEARBY],
        "poster_role": link.get("identity") or None,
        "poster_company": link.get("companyname") or link.get("econName") or None,
        "service_fee": bool(link.get("isServiceFee")) if "isServiceFee" in link else None,
    }


def parse_detail(source: str, html: str) -> tuple[dict, dict]:
    nuxt = parse_nuxt(html)
    if source == "rent":
        d = _block(nuxt, "infoData", "service")
        if d is None:
            raise DetailParseError("找不到租屋詳情資料，591 可能改版或物件已下架")
        out, contact = _rent(d), _rent_contact(d)
    else:
        d = _block(nuxt, "baseInfo", "basicData")
        if d is None:
            raise DetailParseError("找不到商用詳情資料，591 可能改版或物件已下架")
        out, contact = _business(d), _business_contact(d)
    out["photos"] = _photos(nuxt)
    return out, contact
