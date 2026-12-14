import re
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from scraper.notify import MAX_IN_EMAIL, build_email, matches

ROOT = Path(__file__).resolve().parent.parent

ROW = {"source": "business", "region": 1, "title": "大安區 捷運旁一樓店面", "price": Decimal("80000"),
       "kind": "店面", "area_ping": Decimal("30.5"), "address": "台北市大安區復興南路", "district": "大安區",
       "detail": {"poster_role": "屋主", "service_fee": False}, "contact_role": "屋主"}


class MatchTest(unittest.TestCase):
    def test_empty_filters_match_everything(self):
        self.assertTrue(matches({}, ROW))

    def test_each_condition(self):
        ok = [
            {"regions": [1, 3]}, {"source": "business"}, {"districts": ["大安區"]},
            {"price_min": 50000, "price_max": 80000}, {"area_min": 30, "area_max": "31"},
            {"keywords": ["捷運", "停車"]}, {"exclude": ["頂加"]}, {"poster_roles": ["屋主"]}, {"no_service_fee": True},
        ]
        bad = [
            {"regions": [3]}, {"source": "rent"}, {"districts": ["信義區"]},
            {"price_max": 79999}, {"area_min": 31}, {"keywords": ["停車"]}, {"exclude": ["一樓"]},
            {"poster_roles": ["仲介", "代理人"]},
        ]
        for f in ok:
            self.assertTrue(matches(f, ROW), f)
        for f in bad:
            self.assertFalse(matches(f, ROW), f)

    def test_conditions_are_and(self):
        self.assertTrue(matches({"regions": [1], "districts": ["大安區"], "price_max": 90000}, ROW))
        self.assertFalse(matches({"regions": [1], "districts": ["大安區"], "price_max": 70000}, ROW))

    def test_kind_no_longer_a_condition(self):
        self.assertTrue(matches({"kinds": ["辦公"]}, ROW))  # 舊設定留下的類型不再影響

    def test_missing_values_fail_bounds(self):
        self.assertFalse(matches({"price_max": 100000}, {**ROW, "price": None}))
        self.assertTrue(matches({"keywords": ["復興"]}, ROW))  # 地址也算

    def test_without_detail_poster_conditions_ignored(self):
        f = {"poster_roles": ["仲介"], "no_service_fee": True}
        self.assertFalse(matches(f, ROW))
        self.assertTrue(matches(f, {**ROW, "detail": None}))
        self.assertFalse(matches({"no_service_fee": True}, {**ROW, "detail": {"service_fee": True}}))

    def test_keywords_as_text(self):
        self.assertTrue(matches({"keywords": "停車、捷運"}, ROW))


class EmailTest(unittest.TestCase):
    def row(self, i, region=1):
        return {"source": "rent", "listing_id": i, "attempts": 0, "region": region, "district": "大安區",
                "title": f"<b>物件{i}</b>", "url": f"https://rent.591.com.tw/{i}", "price": Decimal("25000"),
                "price_unit": "元/月", "kind": "整層住家", "area_ping": Decimal("20"), "floor": "3F/5F",
                "address": "台北市", "first_seen_at": None, "name": "王先生", "role": "屋主", "company": None,
                "mobile": "0912-345-678", "phone": None, "line": None, "poster_role": None}

    def test_build(self):
        rows = [self.row(1), self.row(2, 3)]
        subject, body, text = build_email(rows, 120, datetime(2026, 12, 13, 6, 30, tzinfo=timezone.utc))
        self.assertEqual(subject, "591 新物件通知：120 筆（12/13 14:30）")
        self.assertIn("&lt;b&gt;物件1&lt;/b&gt;", body)  # 標題要跳脫
        self.assertNotIn("<b>物件1", body)
        self.assertIn("新北市", body)
        self.assertIn("0912-345-678", body)
        self.assertIn("25,000 元/月", text)
        self.assertIn("還有 118 筆", text)
        self.assertGreater(MAX_IN_EMAIL, 0)


class SchemaTest(unittest.TestCase):
    def test_frontend_rpcs_exist(self):
        sql = (ROOT / "supabase/schema.sql").read_text(encoding="utf-8")
        js = (ROOT / "docs/notify.js").read_text(encoding="utf-8")
        for name in set(re.findall(r'rpc\("(\w+)"', js)):
            self.assertRegex(sql, rf"function public\.{name}\(", name)

    def test_secret_table_not_readable(self):
        sql = (ROOT / "supabase/schema.sql").read_text(encoding="utf-8")
        grants = re.findall(r"grant select on ([^;]+) to anon", sql)
        self.assertTrue(grants)
        for g in grants:
            self.assertNotIn("notify_secrets", g)
            self.assertNotIn("notify_settings", g)

    def test_workflow_runs_notify(self):
        wf = (ROOT / ".github/workflows/scrape.yml").read_text(encoding="utf-8")
        self.assertIn("python -m scraper.notify", wf)
        self.assertIn("actions: read", wf)

    def test_assets_loaded(self):
        html = (ROOT / "docs/index.html").read_text(encoding="utf-8")
        versions = set(re.findall(r"\?v=(\w+)", html))
        self.assertEqual(len(versions), 1)
        self.assertIn("notify.js?v=", html)


if __name__ == "__main__":
    unittest.main()
