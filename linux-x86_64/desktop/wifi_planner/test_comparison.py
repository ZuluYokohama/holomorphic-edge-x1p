import json
from pathlib import Path
import tempfile
import unittest

from comparison import comparison_text, export_comparison, take_after, take_before
from model import Radio, Survey, example, manual


class ComparisonTests(unittest.TestCase):
    channels = (1,6,11)

    def test_manual_change_and_current_channel_counterfactual(self):
        before = take_before(manual("6,96\n1,65\n6,91\n11,20",100), self.channels,"entry-1",None,100,1)
        result = take_after(before,manual("11,96\n1,65\n6,84\n11,35",190),self.channels,"entry-1",None,190,2)
        self.assertEqual((result["change_twentieths"],result["before_channel_in_after_survey_twentieths"]),(-56*20,84*20))
        self.assertTrue(result["matched_before_recommendation"])
        self.assertEqual(result["elapsed_seconds"],90)
        with tempfile.TemporaryDirectory() as root:
            for fmt in ("txt","json"):
                p = Path(root) / ("my review."+fmt)
                export_comparison(p,result,fmt)
                self.assertEqual(p.stat().st_mode & 0o777,0o600)
                if fmt=="json": self.assertEqual(json.loads(p.read_text()), result)
                else: self.assertIn("Modeled overlap fell by 56 points",p.read_text())

    def test_cache_reuse_identity_source_and_privacy(self):
        key = "DE:AD:BE:EF:00:12"
        def live(home_seen, other_seen):
            return Survey("NetworkManager", (Radio(key,"Secret home",6,80,home_seen,None),
                Radio("another","Secret neighbor",1,60,other_seen,20), Radio("recent","Hidden",6,40,95,None)))
        before = take_before(live(90,90),self.channels,key,None,100,1)
        for data,own,serial,msg in ((live(90,120),key,2,"predates"),(live(110,110),key,1,"second survey"),
                          (live(110,120),"another",2,"same home"),(manual("1,40",110),"",2,"same source")):
            with self.subTest(msg=msg), self.assertRaisesRegex(ValueError,msg):
                take_after(before,data,self.channels,own,6,130,serial)
        with self.assertRaisesRegex(ValueError,"supported-channel"):
            take_after(before,live(120,120),[6],key,None,130,2)
        data=take_after(before,live(120,120),self.channels,key,None,130,2)
        self.assertEqual(data["after"]["earlier_cache_rows_excluded"],1)
        self.assertEqual(data["after"]["oldest_neighbor_age_seconds"],10)
        text=json.dumps(data)+comparison_text(data)
        for secret in (key,"Secret home","Secret neighbor","DE:AD","Hidden"):
            self.assertNotIn(secret,text)
        with self.assertRaisesRegex(ValueError,"cached neighbor readings.*NetworkManager to refresh"):
            take_after(before,live(120,90),self.channels,key,None,130,2)

    def test_followup_freshness_and_manual_retry(self):
        def local(times):
            radios = [Radio("home", "Home", 6, 90, 510)]
            radios += [Radio(str(i), "", 1, 40, seen) for i, seen in enumerate(times)]
            return Survey("NetworkManager", tuple(radios))
        baseline = Survey("NetworkManager", (Radio("home","Home",6,90,98),Radio("n","",1,40,97)))
        before = take_before(baseline,self.channels,"home",None,100,1)
        for times, expected in (([99], "first capture or earlier"), ([], "no neighboring 2.4 GHz"),
                ([200,None,530,99], "1 older than five minutes, 2 with an unknown age")):
            with self.subTest(times=times), self.assertRaisesRegex(ValueError,expected):
                take_after(before,local(times),self.channels,"home",None,520,2)
        result = take_after(before,local([99,200,None,511]),self.channels,"home",None,520,3)
        self.assertEqual(result["after"]["counts"]["neighbors"],1)
        self.assertEqual(result["after"]["earlier_cache_rows_excluded"],1)
        self.assertEqual(result["after"]["counts"]["expired"],1)
        self.assertEqual(result["after"]["counts"]["unknown_age"],1)

        first = take_before(manual("6,90\n1,40",100),self.channels,"entry-1",None,100,1)
        with self.assertRaisesRegex(ValueError,"entered neighbor readings.*Enter after survey"):
            take_after(first,manual("6,90\n1,40,23",120),self.channels,"entry-1",None,120,2)
        updated = take_after(first,manual("6,90\n1,40,3",125),self.channels,"entry-1",None,125,3)
        self.assertEqual(updated["after"]["oldest_neighbor_age_seconds"],3)

    def test_ineligible_sources_widths_channels_and_unchanged_result(self):
        with self.assertRaisesRegex(ValueError,"manual survey"):
            take_before(example(),self.channels,"home",None,100,1)
        data = Survey("NetworkManager",(Radio("a","",1,40,100,40),Radio("b","",6,70,100)))
        with self.assertRaisesRegex(ValueError,"other than 20"):
            take_before(data,self.channels,"a",None,100,1)
        for current in (None,13):
            with self.assertRaisesRegex(ValueError,"current router channel"):
                take_before(manual("6,70",100),self.channels,"",current,100,1)
        b=take_before(manual("6,70",100),self.channels,"",1,100,1)
        a=take_after(b,manual("6,70",110),self.channels,"",1,110,2)
        self.assertIn("unchanged",comparison_text(a))
        a=take_after(b,manual("1,70",110),self.channels,"",1,110,2)
        self.assertIn("rose by 70",comparison_text(a))


if __name__ == "__main__":
    unittest.main()
