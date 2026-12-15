"""铜间距自算复核 + 设计规则读取的钉子。

为什么要有这一组
----------------
C 段要「副本上 DRC error 0」。可 DRC 要开客户端会话，离线/沙箱里跑不了 ——
跑不了的时候，**空表长得跟「0 条错误」一模一样**。所以：

  · 规则从工程文件里读（`RULE/SAFE/safeClearance` 写着 6 mil），不靠我们假设 8/8；
  · 自己按解析几何把铜间距量一遍，量不了就说「未采集」+ 为什么；
  · 两份结果并列（`src/verify/review.py`），不许混成一句「通过」。

跑：python -m unittest tests.test_geom
"""

from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FOUR = ROOT / "samples" / "official-4layer" / "board" / "rev3-4layer"
PCB = FOUR / "pcb" / "PCB1.epcb2"


@unittest.skipUnless(PCB.exists(), "缺四层样本工程")
class TestRules(unittest.TestCase):
    def test_rules_come_from_the_project_file_not_from_our_assumption(self):
        from src.verify.rules import read_rules
        r = read_rules(PCB)
        # 官方四层板写的是 6 mil 间距、线宽 5/10 mil、过孔 Ø24
        self.assertEqual(r.get("clearance"), 6.0)
        self.assertEqual(r.get("trackMin"), 5.0)
        self.assertEqual(r.get("trackDef"), 10.0)
        self.assertAlmostEqual(r.get("defRadius", 0) * 2, 24.0, places=1)

    def test_no_rule_record_means_unknown_not_zero(self):
        from src.verify.rules import read_rules
        self.assertEqual(read_rules(ROOT / "nope.epcb2"), {})


@unittest.skipUnless(FOUR.exists(), "缺四层样本工程")
class TestGeomCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from src.verify import geom
        cls.geom = geom
        cls.res = geom.check(FOUR)

    def test_it_measures_with_the_boards_own_clearance(self):
        self.assertTrue(self.res.get("available"), self.res.get("why"))
        self.assertEqual(self.res["clearance"], 6.0)
        self.assertGreater(self.res["checkedPairs"], 1000)
        # 样本板本身就有 16 处贴着 0.5mm QFP 焊盘的窄间距（4.34 mil 起）
        self.assertGreater(self.res["count"], 0)

    def test_tightening_the_rule_can_only_find_more(self):
        loose = self.geom.check(FOUR, clearance=4.0)
        tight = self.geom.check(FOUR, clearance=8.0)
        self.assertLessEqual(loose["count"], self.res["count"])
        self.assertGreaterEqual(tight["count"], self.res["count"])

    def test_a_copy_with_no_new_problem_reports_zero_new(self):
        same = self.geom.check(FOUR)
        self.assertEqual(self.geom.new_findings(self.res, same), [],
                         "同一块板跟自己比，新增必须是 0")
        worse = self.geom.check(FOUR, clearance=8.0)
        self.assertGreater(len(self.geom.new_findings(self.res, worse)), 0,
                           "收紧规则后新增必须认出来 —— 否则差集是死的")

    def test_no_pcb_says_so_instead_of_returning_zero(self):
        r = self.geom.check(ROOT / "fixtures" / "REFITCaseA")
        if not r.get("available"):
            self.assertIn("why", r)
        else:
            self.assertIn("count", r)


class TestBand(unittest.TestCase):
    def test_live_not_collected_is_written_down_not_left_blank(self):
        from src.verify import review
        # 没有 .eprj3 的目录：活会话必须报「未采集」+ 原因，不能报 0 条
        r = review.live_drc(ROOT / "docs")
        self.assertEqual(r["status"], "未采集")
        self.assertTrue(r.get("why"))

    def test_band_keeps_the_two_sources_separate(self):
        from src.verify import review
        r = review.band(FOUR, with_live=False)
        self.assertEqual(r["live"]["status"], "未采集")
        self.assertTrue(r["self"].get("available"))
        txt = "\n".join(review.report(r))
        self.assertIn("未采集", txt)
        self.assertIn("未采集不是「没问题」", txt)
