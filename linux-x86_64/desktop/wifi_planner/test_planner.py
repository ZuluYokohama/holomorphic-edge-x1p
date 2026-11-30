import json
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from model import Radio, Survey, channel_for_frequency, compare, example, export_to, manual, text_plan
from network import decode_radio, load_survey


class PlannerTests(unittest.TestCase):
    def test_active_band_context_uses_only_active_paths(self):
        from types import SimpleNamespace
        props = {
            "/p2": dict(Frequency=2437, HwAddress="AA:00:00:00:00:01", Ssid=b"Same name", Strength=60, LastSeen=99),
            "/p5": dict(Frequency=5180, HwAddress="AA:00:00:00:00:02", Ssid=b"Same name"),
            "/p6": dict(Frequency=5935), "/p60": dict(Frequency=60480), "/unknown": dict(Frequency=0)}
        def read(adapters):
            frequency_reads = []
            def call(service,path,interface,method,args,*rest):
                if method == "GetDevices":
                    result = list(adapters)
                elif method == "Get" and args.unpack()[1] == "DeviceType":
                    result = 2
                elif method == "GetAll" and path in adapters:
                    active, paths = adapters[path]
                    result = {"ActiveAccessPoint":active,"AccessPoints":paths}
                elif method == "GetAll" and path in props:
                    result = props[path]
                elif method == "Get" and args.unpack()[1] == "Frequency":
                    frequency_reads.append(path)
                    result = props[path]["Frequency"]
                else:
                    self.fail(f"Unexpected cache operation {method}")
                return SimpleNamespace(unpack=lambda: (result,))
            with patch("network.Gio.bus_get_sync", return_value=SimpleNamespace(call_sync=call)):
                return load_survey(), frequency_reads

        survey, reads = read({"/dev0":("/p5",["/p2","/p5","/p6"])})
        self.assertEqual((survey.active_other_bands, survey.other_band, reads), (("5 GHz",),2,[]))
        self.assertEqual([(r.channel,r.connected) for r in survey.radios],[(6,False)])
        survey, reads = read({"/dev0":("/p6",["/p2"]),"/dev1":("/p60",[]),"/dev2":("/p6",["/p6"])})
        self.assertEqual((survey.active_other_bands,reads),(("6 GHz","other"),["/p6","/p60"]))
        survey, _ = read({"/dev0":("/p5",["/p5"]),"/dev1":("/p2",["/p2"])})
        self.assertEqual(survey.active_other_bands,())
        self.assertTrue(survey.radios[0].connected)
        survey, _ = read({"/dev0":("/p5",["/p5"]),"/dev1":("/p2",[])})
        self.assertEqual(survey.active_other_bands,())
        survey, _ = read({"/dev0":("/",["/p5","/p6"]),"/dev1":("/unknown",[])})
        self.assertEqual(survey.active_other_bands,())
        with self.assertRaises(ValueError):
            Survey("NetworkManager", (), active_other_bands=("an access point name",))

    def test_reference_example(self):
        result = compare(example(), (11, 1, 6, 6), "home", None, 0)
        self.assertEqual([r["score_twentieths"] for r in result["scores"]], [1840, 1940, 480])
        self.assertEqual(result["best_channels"], [11])
        self.assertEqual(result["reduction_twentieths"], 1460)

    def test_overlap_matches_discrete_megahertz_intersection(self):
        def bins(channel):
            center = 2484 if channel == 14 else 2407 + 5 * channel
            return set(range(center - 10, center + 10))
        for neighbor in range(1, 15):
            result = compare(manual(f"{neighbor}, 37", 0), range(1, 14), "", None, 0)
            for row in result["scores"]:
                expected = 37 * len(bins(neighbor) & bins(row["channel"]))
                self.assertEqual(row["score_twentieths"], expected)

    def test_own_identity_and_ties(self):
        data = Survey("manual", (Radio("home", "Shared", 6, 100, 100), Radio("other", "Shared", 1, 80, 100)))
        result = compare(data, (1, 6, 11), "home", 1, 100)
        self.assertEqual(result["best_channels"], [6, 11])
        self.assertEqual(result["preferred_channel"], 6)
        self.assertEqual(result["counts"]["neighbors"], 1)
        self.assertEqual(compare(data, (), None, None, 100)["status"], "choose_home")
        self.assertEqual(compare(data, (), "home", None, 100)["status"], "choose_channels")
        with self.assertRaises(ValueError):
            compare(data, [14], "", None, 100)
        self.assertIsNone(compare(data, [11], "home", None, 100)["reduction_twentieths"])

    def test_freshness_and_limitations(self):
        data = Survey("NetworkManager", (Radio("a", "", 1, 40, 2), Radio("b", "", 1, 20, None)))
        self.assertEqual(compare(data, [1], "", None, 302)["status"], "ranked")
        result = compare(data, [1], "", None, 303)
        self.assertEqual((result["status"], result["counts"]["expired"], result["counts"]["unknown_age"]), ("no_neighbors", 1, 1))
        self.assertEqual(compare(data, [1], "b", None, 0)["status"], "stale_home")
        self.assertEqual(compare(Survey("NetworkManager", ()), [1], "", None, 0)["status"], "no_observations")
        for width, status in ((40, "unsupported_width"), (None, "ranked")):
            data = Survey("manual", (Radio("x", "", 6, 50, 0, width),))
            self.assertEqual(compare(data, [6], "", None, 0)["status"], status)

    def test_input_errors_and_radio_metadata(self):
        for invalid in ("", "5,101", "1,5,-1", "0,0", "3,4,5,6", "a,3"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                manual(invalid, 0)
        self.assertEqual((channel_for_frequency(2484), channel_for_frequency(5180)), (14, None))
        props = dict(Frequency=2437, HwAddress="aa:bb:cc:dd:ee:ff", Ssid=b"x\x00y", Strength=77, LastSeen=-1)
        radio = decode_radio(props, True)
        self.assertEqual((radio.key, radio.label, radio.width, radio.seen), ("AA:BB:CC:DD:EE:FF", "x�y", None, None))
        self.assertTrue(radio.connected)
        self.assertIsNone(decode_radio(dict(Frequency=5180), False))

    def test_readable_plan_discloses_unknowns_and_keeps_identifiers_local(self):
        radios = (Radio("AA:00:00:00:00:01", "Private home", 11, 100, 900),
                  Radio("AA:00:00:00:00:02", "Private neighbor", 1, 55, 900, None),
                  Radio("old", "Old", 1, 99, 12), Radio("timeless", "No time", 6, 70, None))
        result = compare(Survey("NetworkManager", radios), (1, 6, 11), radios[0].key, None, 910)
        plan = text_plan(result)
        self.assertIn("Current channel       11", plan)
        self.assertIn("Recommended channel   11", plan)
        self.assertIn("Tied lowest scores    6, 11", plan)
        self.assertIn("1 older than five minutes, 1 with unknown age", plan)
        self.assertIn("1 unreported", plan)
        self.assertIn("read local Wi-Fi again", plan)
        for value in ("Private home", "Private neighbor", "AA:00:", "timeless"):
            self.assertNotIn(value, plan)
        unknown = compare(manual("6, 80", 1), [1, 6], "", None, 1)
        self.assertIn("Current channel       Unknown", text_plan(unknown))
        self.assertIn("set its 2.4 ghz radio to 20 mhz and channel 1", text_plan(unknown).lower())
        with self.assertRaises(ValueError):
            text_plan(compare(Survey("manual", ()), (1,), "", None, 1))
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            with self.assertRaises(OSError):
                export_to(directory, result, "txt")
            dest = directory / "plan.txt"
            export_to(dest, result, "txt")
            self.assertEqual(dest.read_text(), plan)
            self.assertEqual(stat.S_IMODE(dest.stat().st_mode), 0o600)

    def test_export_has_only_aggregates(self):
        data = Survey("NetworkManager", (Radio("AA:BB:CC:00:00:01", "Secret home", 1, 99, 10),
                                         Radio("AA:BB:CC:00:00:02", "Secret neighbor", 6, 17, 10)))
        result = compare(data, [1, 6], data.radios[0].key, None, 10)
        with tempfile.TemporaryDirectory() as folder:
            dest = Path(folder) / "report.json"
            export_to(dest, result)
            content = dest.read_text()
            self.assertEqual(json.loads(content), result)
            self.assertNotIn("Secret", content)
            self.assertNotIn("AA:BB", content)
            self.assertEqual(stat.S_IMODE(dest.stat().st_mode), 0o600)


if __name__ == "__main__":
    unittest.main()
