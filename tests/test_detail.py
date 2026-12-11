import unittest
from unittest import mock

from scraper import __main__ as m
from scraper.detail import DetailParseError, html_to_text, parse_detail
from scraper.fetch import FetchError


def nuxt(body: str, args: str = '0,""') -> str:
    return f"<script>window.__NUXT__=(function(a,b){{return {body}}}({args}))</script>"


ALBUM = ('$fAlbum:{status:1,data:{tags:[{key:"picture",name:"圖片",type:3,count:2}],'
         'items:[{photo:"https:\\u002F\\u002Fimg1.591.com.tw\\u002F1.jpg",isCover:1},'
         '{photo:"https:\\u002F\\u002Fimg1.591.com.tw\\u002F2.jpg",isCover:0}],purposes:[]}}')

RENT = nuxt('{data:{$fLogin:{status:a,msg:"no login",data:{}},' + ALBUM + ','
            '$fDetail:{status:1,data:{title:"永春捷運套房",status:"open",deposit:"押金二個月租金",'
            'tags:[{id:2,value:"近捷運"},{id:3,value:"拎包入住"}],'
            'info:[{name:"類型",value:"獨立套房"},{name:"樓層",value:"1F\\u002F4F"}],'
            'publish:{postTime:"此房屋在1小時前發佈"},'
            'positionRound:{communityName:b,lat:"25.04",lng:"121.57",data:[{name:"交通",children:'
            '[{name:"永春站",distanceTxt:"距房屋約57公尺"}]}]},'
            'service:{facility:[{name:"冰箱",active:1},{name:"車位",active:0}],'
            'descData:[{label:"養寵物",value:"不可養寵物"}]},'
            'remark:{content:"\\u003Cp\\u003E請洽0988-156-239沈先生\\u003C\\u002Fp\\u003E\\u003Cp\\u003E歡迎看屋&nbsp;!\\u003C\\u002Fp\\u003E"},'
            'costData:{data:[{name:"押金",value:"二個月租金"},{name:"管理費",value:"無"}]},'
            'infoData:{data:[{name:"屋齡",value:"-"},{name:"權狀坪數",value:"8坪"}]},'
            'linkInfo:{name:"仲介: 沈耀澤",imName:"沈先生",roleName:"仲介",roleTxt:"經紀業: 長頸鹿不動產",'
            'mobile:"0988-156-239",phone:b,line:"https:\\u002F\\u002Fline.me\\u002Fti\\u002Fp\\u002Fabc",isServiceFee:1},'
            'favData:{posttime:1796966961},rent_calculation_data:{deposit:"二個月租金"}}}}}')

BUSINESS = nuxt('{data:{' + ALBUM + ','
                '$fBiz:{status:1,data:{basicData:{id:20614913},baseInfo:{title:"K18店面",status:"open",'
                'deposit:"押金面議",mainInfo:[{label:"使用坪數",value:"289.56"}],'
                'labelInfo:{left:[{label:"型態",value:"電梯大樓"}],right:[{label:"最短租期",value:"兩年"}],bottom:[]},'
                'tags:[{id:1,name:"7日上新"}]},facilityInfo:{facility:[]},'
                'linkInfo:{linkman:"吳小姐",identity:"仲介",companyname:"京安國際企業有限公司",'
                'mobile:"0981-109-399",phone:"02-25988639",liff_url:"https:\\u002F\\u002Fliff.line.me\\u002Fx",isServiceFee:1},'
                'remark:"\\u003Cp\\u003E專線&nbsp;0981-109-399\\u003Cbr\\u003E公司 02-2598-8639\\u003C\\u002Fp\\u003E",'
                'mapInfo:{address:{detail:{lat:"25.0295907",lng:"121.5481795"}},surrounding:[{name:"交通",'
                'data:[{name:"成功國宅站",distanceText:"距店面  約68公尺"}]}]},'
                'otherInfo:{favInfo:{publish_time:1796967450,publish:{desc:"57分鐘前發佈"}},'
                'communityInfo:{community_name:a,case_name:"敦化南路"}}}}}}', '"",0')


class DetailTest(unittest.TestCase):
    def test_rent(self):
        d, c = parse_detail("rent", RENT)
        self.assertEqual(d["posted_at"], "2026-12-11T05:29:21+00:00")
        self.assertEqual(d["deposit"], "二個月租金")
        self.assertEqual(d["facilities"], ["冰箱"])
        self.assertEqual(d["rules"], [{"label": "養寵物", "value": "不可養寵物"}])
        self.assertIn({"label": "權狀坪數", "value": "8坪"}, d["attributes"])
        self.assertEqual(d["photos"], ["https://img1.591.com.tw/1.jpg", "https://img1.591.com.tw/2.jpg"])
        self.assertEqual((d["lat"], d["lng"]), (25.04, 121.57))
        self.assertEqual(d["nearby"][0]["name"], "永春站")
        self.assertEqual(d["poster_company"], "長頸鹿不動產")
        self.assertEqual(d["description"], "請洽0988-156-239沈先生\n歡迎看屋 !")
        # 聯絡資料
        self.assertEqual((c["name"], c["role"], c["mobile"], c["phone"]), ("沈耀澤", "仲介", "0988-156-239", None))
        self.assertEqual(c["line"], "https://line.me/ti/p/abc")

    def test_business(self):
        d, c = parse_detail("business", BUSINESS)
        self.assertEqual(d["posted_at"], "2026-12-11T05:37:30+00:00")
        self.assertEqual(d["deposit"], "押金面議")
        self.assertIn({"label": "最短租期", "value": "兩年"}, d["attributes"])
        self.assertEqual(d["nearby"][0]["distance"], "距店面約68公尺")
        self.assertEqual(d["community"], "敦化南路")
        self.assertEqual(d["description"], "專線 0981-109-399\n公司 02-2598-8639")
        self.assertEqual((c["name"], c["company"], c["mobile"], c["phone"]),
                         ("吳小姐", "京安國際企業有限公司", "0981-109-399", "02-25988639"))

    def test_wrong_page(self):
        with self.assertRaises(DetailParseError):
            parse_detail("rent", BUSINESS)

    def test_html_to_text(self):
        self.assertEqual(html_to_text("<p>a&amp;b</p><p>市話 (02)2345-6789<br/>手機&nbsp;0912345678</p>"),
                         "a&b\n市話 (02)2345-6789\n手機 0912345678")


class FakeStore:
    def __init__(self):
        self.details, self.contacts = [], []

    def missing_details(self, source, regions, limit):
        return {"rent": [(1, "https://rent.591.com.tw/1"), (2, "https://rent.591.com.tw/2"),
                         (3, "https://rent.591.com.tw/3")],
                "business": [(9, "https://business.591.com.tw/rent/9")]}[source][:limit]

    def save_detail(self, row):
        self.details.append(row)

    def save_contact(self, row):
        self.contacts.append(row)


class FetchDetailsTest(unittest.TestCase):
    def run_fetch(self, pages, limit=10):
        client = mock.Mock()
        def fetch(url):
            v = pages[url.rsplit("/", 1)[1]]
            if isinstance(v, Exception):
                raise v
            return v
        client.fetch_html.side_effect = fetch
        store, counts = FakeStore(), {}
        with mock.patch.object(m.time, "sleep"):
            errors = m.fetch_details(client, store, ["rent", "business"], [1], limit, counts)
        return store, counts["details"], errors

    def test_mixed(self):
        store, stat, errors = self.run_fetch({
            "1": RENT, "2": FetchError("https://rent.591.com.tw/2 回應狀態 404"),
            "3": FetchError("timeout"), "9": BUSINESS})
        self.assertEqual(stat, {"ok": 2, "gone": 1, "error": 0, "retry": 1})
        self.assertEqual(errors, [])
        self.assertEqual([r["listing_id"] for r in store.details], [1, 9, 2])  # 來源輪流；暫時錯誤不寫入
        self.assertEqual(store.details[2]["status"], "gone")
        self.assertEqual([r["listing_id"] for r in store.contacts], [1, 9])
        self.assertEqual(store.contacts[0]["mobile"], "0988-156-239")
        self.assertNotIn("posted_at", store.details[0]["detail"])

    def test_limit_round_robin(self):
        store, _, _ = self.run_fetch({"1": RENT, "2": RENT, "3": RENT, "9": BUSINESS}, limit=2)
        self.assertEqual([r["listing_id"] for r in store.details], [1, 9])

    def test_all_failed_is_error(self):
        store = FakeStore()
        store.missing_details = lambda s, rg, n: [(i, f"https://x/{i}") for i in range(1, 6)] if s == "rent" else []
        client = mock.Mock()
        client.fetch_html.side_effect = FetchError("blocked")
        with mock.patch.object(m.time, "sleep"):
            errors = m.fetch_details(client, store, ["rent", "business"], [1], 10, {})
        self.assertEqual(len(errors), 1)
        self.assertEqual(store.details, [])


class DetailsOnlyTest(unittest.TestCase):
    def test_retries_failed_and_stops_when_done(self):
        store = FakeStore()
        store.failed_details = lambda s, rg, n: [(7, "https://rent.591.com.tw/7")] if s == "rent" else []
        pages = {"1": RENT, "2": RENT, "3": RENT, "7": RENT, "9": BUSINESS}
        done: set = set()
        real_missing = store.missing_details
        store.missing_details = lambda s, rg, n: [x for x in real_missing(s, rg, n) if x[0] not in done]
        store.failed_details_orig = store.failed_details
        store.failed_details = lambda s, rg, n: [x for x in store.failed_details_orig(s, rg, n) if x[0] not in done]
        orig_save = store.save_detail
        store.save_detail = lambda row: (done.add(row["listing_id"]), orig_save(row))
        client = mock.Mock()
        client.stats = {"ok": 0, "failed": 0}
        client.fetch_html.side_effect = lambda url: pages[url.rsplit("/", 1)[1]]
        with mock.patch.object(m.time, "sleep"):
            rc = m.details_only(client, store, ["rent", "business"], [1], 5)
        self.assertEqual(rc, 0)
        self.assertEqual(sorted(r["listing_id"] for r in store.details), [1, 2, 3, 7, 9])

    def test_deadline(self):
        store = FakeStore()
        client = mock.Mock()
        client.fetch_html.return_value = RENT
        with mock.patch.object(m.time, "sleep"):
            m.fetch_details(client, store, ["rent", "business"], [1], 10, {}, deadline=1)
        self.assertEqual(store.details, [])


if __name__ == "__main__":
    unittest.main()


def test_region_detail_limit():
    from scraper.__main__ import region_detail_limit
    assert region_detail_limit(150, 1) == 150
    assert region_detail_limit(500, 1) == 500
    assert region_detail_limit(150, 5) == 30
    assert region_detail_limit(150, 11) == 30
    assert region_detail_limit(150, 22) == 30
    assert region_detail_limit(500, 11) == 46
    assert region_detail_limit(5, 3) == 5
    assert region_detail_limit(0, 3) == 0
