"""「板上要动的线」的钉子。

这一层的风险不是算不出来，是**算得太顺**：拿一条从焊盘上方路过的线当"贴着焊盘"，
就会告诉人去剪一段其实承载别处连接的主干线。所以测试重点在两条：
  · 只认端点落在焊盘框内的段（路过的不算）
  · 剪完会不会留孤孔，要按"那孔上还有没有别的同网走线"判，不是一律"没事"

跑：python -m unittest tests.test_rewire
"""

from __future__ import annotations

import unittest
from pathlib import Path

from src.verify import rewire

ROOT = Path(__file__).resolve().parents[1]
FOUR = ROOT / "samples" / "official-4layer" / "board" / "rev3-4layer"


def _pad(x=0.0, y=0.0, w=10.0, h=60.0):
    return {"x": x, "y": y, "w": w, "h": h}


def _tr(net, x1, y1, x2, y2, w=8, layer=1):
    return {"net": net, "x1": x1, "y1": y1, "x2": x2, "y2": y2, "w": w, "layer": layer}


class TestPadAttach(unittest.TestCase):
    def test_a_trace_ending_on_the_pad_counts_as_attached(self):
        rect = rewire.pad_rect(_pad())
        segs = rewire.stubs_at_pad([_tr("3V3", 0, 0, 100, 0)], "3V3", rect)
        self.assertEqual(len(segs), 1)
        self.assertEqual(segs[0]["padEnd"], "start", "端点 1 在焊盘上，该记成 start")
        self.assertEqual(segs[0]["far"], (100.0, 0.0))

    def test_a_trace_ending_on_the_other_side_is_also_attached(self):
        rect = rewire.pad_rect(_pad())
        segs = rewire.stubs_at_pad([_tr("3V3", 100, 0, 0, 0)], "3V3", rect)
        self.assertEqual(len(segs), 1)
        self.assertEqual(segs[0]["padEnd"], "end")
        self.assertEqual(segs[0]["far"], (100.0, 0.0))

    def test_a_trace_passing_over_the_pad_is_not_attached(self):
        # 这条线横穿焊盘：剪了会断别处的路。判据必须把它排除。
        rect = rewire.pad_rect(_pad())
        segs = rewire.stubs_at_pad([_tr("3V3", -500, 0, 500, 0)], "3V3", rect)
        self.assertEqual(segs, [], "路过的线不算贴着焊盘")

    def test_other_nets_are_ignored(self):
        rect = rewire.pad_rect(_pad())
        segs = rewire.stubs_at_pad([_tr("GND", 0, 0, 100, 0)], "3V3", rect)
        self.assertEqual(segs, [])


class TestFarSupport(unittest.TestCase):
    def test_a_via_with_other_traces_is_not_orphaned(self):
        tracks = [_tr("3V3", 0, 0, 100, 0), _tr("3V3", 100, 0, 200, 0)]
        vias = [{"net": "3V3", "x": 100, "y": 0, "diameter": 20}]
        r = rewire._far_support((100.0, 0.0), "3V3", tracks, vias, [], skip_index=0)
        self.assertEqual(r["kind"], "via")
        self.assertEqual(r["otherSegments"], 1)
        self.assertFalse(r["orphanRisk"])

    def test_a_via_with_nothing_else_is_flagged_as_orphan(self):
        # 剪掉唯一那段，这个孔就孤零零挂在板上 —— 必须说出来，孔要一起删。
        tracks = [_tr("3V3", 0, 0, 100, 0)]
        vias = [{"net": "3V3", "x": 100, "y": 0, "diameter": 20}]
        r = rewire._far_support((100.0, 0.0), "3V3", tracks, vias, [], skip_index=0)
        self.assertEqual(r["kind"], "via")
        self.assertEqual(r["otherSegments"], 0)
        self.assertTrue(r["orphanRisk"])

    def test_a_via_of_another_net_does_not_count(self):
        tracks = [_tr("3V3", 0, 0, 100, 0)]
        vias = [{"net": "GND", "x": 100, "y": 0, "diameter": 20}]
        r = rewire._far_support((100.0, 0.0), "3V3", tracks, vias, [], skip_index=0)
        self.assertEqual(r["kind"], "unknown", "别家的孔不算接上")

    def test_nothing_at_the_far_end_is_reported_as_undecided(self):
        tracks = [_tr("3V3", 0, 0, 100, 0)]
        r = rewire._far_support((100.0, 0.0), "3V3", tracks, [], [], skip_index=0)
        self.assertEqual(r["kind"], "unknown")
        self.assertIsNone(r["orphanRisk"], "认不出来就是 None，不许当成 True/False")


@unittest.skipUnless(FOUR.exists(), "缺四层样本工程")
class TestOnRealProject(unittest.TestCase):
    """真工程上的两个掉脚：U1.36(3V3) 与 U1.35(GND)。

    这两个数是**现算的**。如果哪天判据放宽/收窄，这里会先响 ——
    比在 RUN.md 里读到一个变了却没人发现的数字强。
    """

    @classmethod
    def setUpClass(cls):
        cls.dropped = [
            {"net": "3V3", "pin": "36", "name": "VDD_2", "targetThatPin": "PF7"},
            {"net": "GND", "pin": "35", "name": "VSS_2", "targetThatPin": "PF6"},
        ]
        cls.res = rewire.cut_report(FOUR, "U1", cls.dropped)

    def test_it_reads_the_board_and_says_which_one(self):
        self.assertTrue(self.res["available"], self.res.get("why"))
        self.assertEqual(self.res["board"], "PCB1")
        self.assertGreater(self.res["tracks"], 2000)

    def test_the_3v3_pad_has_exactly_one_stub_going_to_a_via(self):
        row = self.res["rows"][0]
        self.assertEqual(row["pad"], "U1.36")
        self.assertEqual(len(row["segments"]), 1)
        seg = row["segments"][0]
        self.assertAlmostEqual(seg["lengthMil"], 80.7, places=1)
        self.assertEqual(seg["layer"], 1)
        self.assertEqual(seg["farSupport"]["kind"], "via")
        # 那个孔上还有别的 3V3 走线，所以剪完不是孤孔
        self.assertFalse(row["orphanRisk"])

    def test_the_gnd_pad_stub_ends_on_another_trace(self):
        row = self.res["rows"][1]
        self.assertEqual(row["pad"], "U1.35")
        self.assertEqual(len(row["segments"]), 1)
        self.assertEqual(row["segments"][0]["farSupport"]["kind"], "trace")

    def test_a_pad_whose_net_disagrees_is_refused_not_guessed(self):
        # U1.48 在板上是 3V3，却按 GND 传进来 —— 这种对不上必须停手
        res = rewire.cut_report(FOUR, "U1", [{"net": "GND", "pin": "48"}])
        row = res["rows"][0]
        self.assertIsNone(row["segments"])
        self.assertIn("对不上", row["note"])

    def test_no_pcb_is_reported_as_no_pcb(self):
        res = rewire.cut_report(ROOT / "docs", "U1", [{"net": "3V3", "pin": "36"}])
        self.assertFalse(res["available"])
        self.assertIn("PCB", res["why"])

    def test_nothing_dropped_is_not_an_empty_alarm(self):
        res = rewire.cut_report(FOUR, "U1", [])
        self.assertTrue(res["available"])
        self.assertEqual(res["rows"], [])


if __name__ == "__main__":
    unittest.main()
