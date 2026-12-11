import unittest

from scraper.listings import EmptyPageError, page_url, parse_list, parse_page
from scraper.nuxt import NuxtParseError, find_list_data, parse_nuxt

ITEM = ('{id:22000001,title:"\\uD83C\\uDFE0\\u003C測試 \\"引號\\"",url:c,price:"26,000",price_unit:d,kind_name:e,'
        'area:a,area_name:"11.7坪",floor_name:"4F\\u002F9F",address:"中山區-撫順街",refresh_time:"1分鐘內更新",'
        'mobile:"0900",ok:!0,n:void 0}')


def page(items: str) -> str:
    return ('<script>window.__NUXT__=(function(a,b,c,d,e){return {data:{x:{data:{items:[' + items +
            '],total:"1",topData:[{id:9,title:"廣告"}]}}},state:{topDataList:[{id:9}]}}}'
            '(0,"","https:\\u002F\\u002Frent.591.com.tw\\u002F22000001","元/月","整層住家"))</script>')


class ParserTest(unittest.TestCase):
    def test_row(self):
        rows = parse_page("rent", page(ITEM))
        self.assertEqual(len(rows), 1)  # topData 廣告不會混進來
        r = rows[0]
        self.assertEqual(r["title"], '🏠<測試 "引號"')
        self.assertEqual((r["listing_id"], r["price"], r["area_ping"], r["floor"], r["district"]),
                         (22000001, 26000, 11.7, "4F/9F", "中山區"))
        self.assertNotIn("mobile", r["raw"])

    def test_empty_city(self):
        empty = page("").replace('total:"1"', 'total:"0"')
        self.assertEqual(parse_list("rent", empty, 24), ([], 0))

    def test_region_and_total(self):
        rows, total = parse_list("rent", page(ITEM), 8)
        self.assertEqual((rows[0]["region"], total), (8, 1))

    def test_empty_page_fails(self):
        with self.assertRaises(EmptyPageError):
            parse_page("rent", page(""))

    def test_changed_layout_fails(self):
        with self.assertRaises(NuxtParseError):
            parse_nuxt("<html></html>")
        with self.assertRaises(NuxtParseError):
            find_list_data({"data": {}})

    def test_sort_param(self):
        u = page_url("rent", 8, 2)
        self.assertIn("sort=posttime_desc", u)
        self.assertIn("region=8", u)
        self.assertIn("page=2", u)
        self.assertIn("kind=5", page_url("business", 1, 1))


if __name__ == "__main__":
    unittest.main()

    def test_cover_from_photo_list(self):
        from scraper.listings import _cover
        self.assertEqual(_cover({"cover": "https://a/1.jpg"}), "https://a/1.jpg")
        self.assertEqual(_cover({"photoList": ["https://a/2.jpg"]}), "https://a/2.jpg")
        self.assertEqual(_cover({"photoList": [{"src": "https://a/3.jpg"}]}), "https://a/3.jpg")
        self.assertIsNone(_cover({"photoList": [None, {"x": 1}]}))


def test_nuxt_assignments_before_return():
    """有影片的物件，Nuxt 會在 return 前先設定共用物件的屬性。"""
    from scraper.nuxt import parse_nuxt
    html = ('<script>window.__NUXT__=(function(a,b,c,Q){Q.ai_video_use=b;Q["x\\"y"]=c;Q.n.k=a;Q.list[0]=a;'
            'return {data:{v:Q,s:"ok"}}}(1,"z",[2],{n:{},list:[0]}));</script>')
    assert parse_nuxt(html) == {"data": {"v": {"n": {"k": 1}, "list": [1], "ai_video_use": "z", 'x"y': [2]},
                                         "s": "ok"}}
