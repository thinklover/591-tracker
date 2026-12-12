import re
import unittest
from pathlib import Path

from scraper.regions import GROUPS, REGIONS, resolve

ROOT = Path(__file__).resolve().parent.parent


class RegionsTest(unittest.TestCase):
    def test_every_region_in_exactly_one_group(self):
        grouped = [r for g in GROUPS.values() for r in g["regions"]]
        self.assertEqual(sorted(grouped), sorted(REGIONS))

    def test_workflow_matches_groups(self):
        wf = (ROOT / ".github/workflows/scrape.yml").read_text(encoding="utf-8")
        self.assertNotIn("schedule:", wf)  # 改由外部定時任務觸發
        options = re.search(r"options: \[(.*?)\]", wf)[1].split(", ")
        self.assertEqual(options, [*GROUPS, "all"])

    def test_frontend_matches_groups(self):
        js = (ROOT / "docs/app.js").read_text(encoding="utf-8")
        for key, g in GROUPS.items():
            self.assertRegex(js, rf'"{key}":\s*{{[^}}]*cron:\s*"{re.escape(g["cron"])}"[^}}]*regions:\s*\[{", ".join(map(str, g["regions"]))}\]')
        for rid, name in REGIONS.items():
            self.assertIn(f'{rid}: "{name}"', js)

    def test_resolve(self):
        self.assertEqual(resolve("taichung", None, None), ("taichung", [8]))
        self.assertEqual(resolve("north", None, None)[1], [2, 4, 5, 7, 21])
        self.assertEqual(resolve(None, None, None), ("taipei", [1]))
        self.assertEqual(resolve("taipei", None, [24, 25]), ("custom", [24, 25]))
        self.assertEqual(len(resolve("all", None, None)[1]), len(REGIONS))
        with self.assertRaises(ValueError):
            resolve(None, "1 2 3 4 5", None)
        with self.assertRaises(ValueError):
            resolve(None, None, [9])


if __name__ == "__main__":
    unittest.main()


def test_frontend_preview_url_matches_scraper():
    """網站的預覽網址要和爬蟲實際抓的網址一致。"""
    from urllib.parse import urlencode
    from scraper.listings import SORT_LATEST, SOURCES
    js = (ROOT / "docs/app.js").read_text(encoding="utf-8")
    assert f'SORT_LATEST = "{SORT_LATEST}"' in js
    for s, (base, params) in SOURCES.items():
        assert f'list: "{base}"' in js
        js_params = "{}" if not params else "{ " + ", ".join(f"{k}: {v}" for k, v in params.items()) + " }"
        assert f"params: {js_params}" in js, s
