import unittest
from unittest import mock

from scraper import __main__ as m
from scraper.listings import EmptyPageError, age_minutes


class AgeTest(unittest.TestCase):
    def test_age(self):
        self.assertEqual(age_minutes("29分鐘內更新"), 29)
        self.assertEqual(age_minutes("14小時內更新"), 14 * 60)
        self.assertEqual(age_minutes("2天前更新"), 2 * 1440)
        self.assertEqual(age_minutes("剛剛更新"), 0)
        self.assertIsNone(age_minutes("2026-12-01"))
        self.assertIsNone(age_minutes(None))


def fake_rows(page: int, ages: list[str]):
    return [{"listing_id": page * 100 + i, "updated_text": a} for i, a in enumerate(ages)]


class AutoPagingTest(unittest.TestCase):
    def run_scrape(self, pages, ages_by_page, window=20, total=10_000):
        fetched = []
        client = mock.Mock()
        client.fetch_html.side_effect = lambda url: url
        def parse(source, url, region):
            self.assertIn("region=8", url)
            page = int(url.rsplit("page=", 1)[1])
            fetched.append(page)
            v = ages_by_page.get(page)
            if isinstance(v, list) and v and isinstance(v[0], Exception):  # 依序丟出／回傳
                v = v.pop(0)
            if isinstance(v, Exception):
                raise v
            return fake_rows(page, ages_by_page.get(page, ["1分鐘內更新"])), total
        counts, errors = {}, []
        with mock.patch.object(m, "parse_list", parse), mock.patch.object(m.time, "sleep"):
            rows = m.scrape(client, "rent", 8, pages, window, counts, errors)
        self.counts = counts
        return fetched, rows, errors

    def test_stops_when_older_than_window(self):
        fetched, rows, _ = self.run_scrape(None, {1: ["1分鐘內更新", "8分鐘內更新"],
                                                   2: ["9分鐘內更新", "25分鐘內更新"],
                                                   3: ["30分鐘內更新"]})
        self.assertEqual(fetched, [1, 2])
        self.assertEqual(len(rows), 4)

    def test_unknown_text_stops(self):
        fetched, _, _ = self.run_scrape(None, {1: ["看不懂"]})
        self.assertEqual(fetched, [1])

    def test_max_pages(self):
        fetched, _, _ = self.run_scrape(None, {})
        self.assertEqual(len(fetched), m.MAX_PAGES)

    def test_fixed_pages_ignore_age(self):
        fetched, _, _ = self.run_scrape(3, {1: ["5天前更新"]})
        self.assertEqual(fetched, [1, 2, 3])

    def test_skips_one_failed_page_but_stops_after_two(self):
        fetched, _, errors = self.run_scrape(None, {2: RuntimeError("x"), 3: ["1分鐘內更新"],
                                                    4: RuntimeError("x"), 5: RuntimeError("x")})
        self.assertEqual(fetched, [1, 2, 3, 4, 5])
        self.assertEqual(len(errors), 3)

    def test_retries_empty_page_once(self):
        fetched, rows, errors = self.run_scrape(None, {2: [EmptyPageError("x"), "1分鐘內更新"],
                                                       3: ["30分鐘內更新"]})
        self.assertEqual((fetched, errors), ([1, 2, 2, 3], []))
        self.assertEqual(len(rows), 3)

    def test_empty_page_twice_is_error(self):
        fetched, _, errors = self.run_scrape(3, {2: [EmptyPageError("x"), EmptyPageError("x")]})
        self.assertEqual(fetched, [1, 2, 2, 3])
        self.assertEqual(len(errors), 1)

    def test_empty_city(self):
        fetched, rows, errors = self.run_scrape(None, {1: []}, total=0)
        self.assertEqual((fetched, rows, errors), ([1], [], []))

    def test_stops_at_last_page(self):
        # 共 3 筆：第 1 頁 2 筆、第 2 頁 1 筆，都很新也不會去抓第 3 頁
        fetched, rows, _ = self.run_scrape(None, {1: ["1分鐘內更新"] * 2, 2: ["2分鐘內更新"]}, total=3)
        self.assertEqual(fetched, [1, 2])
        self.assertEqual(len(rows), 3)
        self.assertEqual(self.counts["8"]["rent"], {"1": 2, "2": 1})


if __name__ == "__main__":
    unittest.main()
