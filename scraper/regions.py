"""縣市代碼與排程分組。

591 的 region 代碼（租屋、商用相同），2026-12 實際逐一查證；9、16、18、20、27 以後不是縣市。
GROUPS 的 cron 必須與 .github/workflows/scrape.yml 的 schedule 完全一致（用來判斷是哪一組觸發），
也要與 docs/app.js 的 GROUPS 一致（網站推算下次更新時間）。
"""
from __future__ import annotations

REGIONS: dict[int, str] = {
    1: "台北市", 2: "基隆市", 3: "新北市", 4: "新竹市", 5: "新竹縣", 6: "桃園市", 7: "苗栗縣",
    8: "台中市", 10: "彰化縣", 11: "南投縣", 12: "嘉義市", 13: "嘉義縣", 14: "雲林縣", 15: "台南市",
    17: "高雄市", 19: "屏東縣", 21: "宜蘭縣", 22: "台東縣", 23: "花蓮縣", 24: "澎湖縣", 25: "金門縣",
    26: "連江縣",
}

# 時間為 UTC；分鐘錯開，避免同一時間大量請求 591
GROUPS: dict[str, dict] = {
    "taipei": {"name": "台北市", "regions": [1], "cron": "0,30 * * * *"},
    "new-taipei": {"name": "新北市", "regions": [3], "cron": "5,35 * * * *"},
    "taoyuan": {"name": "桃園市", "regions": [6], "cron": "10,40 * * * *"},
    "taichung": {"name": "台中市", "regions": [8], "cron": "15,45 * * * *"},
    "tainan": {"name": "台南市", "regions": [15], "cron": "20,50 * * * *"},
    "kaohsiung": {"name": "高雄市", "regions": [17], "cron": "25,55 * * * *"},
    "north": {"name": "北部其他", "regions": [2, 4, 5, 7, 21], "cron": "7 * * * *"},
    "south": {"name": "中南東其他", "regions": [10, 11, 13, 12, 14, 19, 23, 22, 24, 25, 26],
              "cron": "37 */2 * * *"},
}


def group_for_schedule(cron: str) -> str:
    for key, g in GROUPS.items():
        if g["cron"] == cron.strip():
            return key
    raise ValueError(f"找不到排程 {cron!r} 對應的分組，請確認 scrape.yml 與 scraper/regions.py 一致")


def resolve(group: str | None, schedule: str | None, regions: list[int] | None) -> tuple[str, list[int]]:
    """回傳 (分組名稱, 縣市代碼)。優先順序：指定縣市 > 排程 > 分組；都沒有時為台北市。"""
    if regions:
        bad = [r for r in regions if r not in REGIONS]
        if bad:
            raise ValueError(f"不認得的縣市代碼：{bad}")
        return "custom", regions
    if schedule:
        group = group_for_schedule(schedule)
    group = group or "taipei"
    if group == "all":
        return "all", [r for g in GROUPS.values() for r in g["regions"]]
    if group not in GROUPS:
        raise ValueError(f"不認得的分組 {group!r}，可用：all、{'、'.join(GROUPS)}")
    return group, list(GROUPS[group]["regions"])
