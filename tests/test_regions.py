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
        crons = re.findall(r'- cron: "([^"]+)"', wf)
        self.assertEqual(crons, [g["cron"] for g in GROUPS.values()])
        options = re.search(r"options: \[(.*?)\]", wf)[1].split(", ")
        self.assertEqual(options, [*GROUPS, "all"])

    def test_frontend_matches_groups(self):
        js = (ROOT / "docs/app.js").read_text(encoding="utf-8")
        for key, g in GROUPS.items():
            self.assertRegex(js, rf'"{key}":\s*{{[^}}]*cron:\s*"{re.escape(g["cron"])}"[^}}]*regions:\s*\[{", ".join(map(str, g["regions"]))}\]')
        for rid, name in REGIONS.items():
            self.assertIn(f'{rid}: "{name}"', js)

    def test_resolve(self):
        self.assertEqual(resolve(None, "15,45 * * * *", None), ("taichung", [8]))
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
