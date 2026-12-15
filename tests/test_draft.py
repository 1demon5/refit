"""局部重布草稿（tools/draft-route.py）的钉子。

这些测试存在的理由：布线草稿最容易被当成「画出来就行」。
实际上它必须做到两件可验证的事 —— **先说出布不通**，以及
**自己算的间距复核要能推翻自己**（栅格说通了，解析几何说压线，就以解析几何为准）。

跑：python -m unittest tests.test_draft
"""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FOUR = ROOT / "samples" / "official-4layer" / "board" / "rev3-4layer"

_spec = importlib.util.spec_from_file_location("draft_route", ROOT / "tools" / "draft-route.py")
dr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dr)


@unittest.skipUnless(FOUR.exists(), "缺四层样本工程")
class TestDraftRoute(unittest.TestCase):
    def test_a_normal_net_is_routed_and_checked_clean(self):
        # IMU_SCK：U1.26 → U5.13，两脚都在顶层，原走线 9 段。
        r = dr.draft(str(FOUR), "IMU_SCK")
        self.assertTrue(r["ok"], r.get("error"))
        self.assertGreaterEqual(len(r["segments"]), 2)
        self.assertEqual(r["check"]["violationCount"], 0, r["check"])
        # 最小间距必须真的不小于规则；差 0.01 mil 是浮点余量，不是放宽
        self.assertGreaterEqual(r["check"]["minGapMil"], r["check"]["clearanceMil"] - 0.01)

    def test_it_says_blocked_instead_of_drawing_a_violating_line(self):
        # IMU_CS 出线口被过孔和 VBUS 挤着：8/8 勉强走得通；把规则放到 20/20
        # （线宽 20 mil、间距 20 mil）就**布不通**。
        # 宁可报布不通，也不许画一条压着别家铜的线交差。
        # 注：以前这条用的是 8/8 —— 那时焊盘的通孔判定有错（见 tests/test_geom 与
        # ingest 的 through 注释），把贴片焊盘当成贯穿所有层，8/8 才"布不通"。
        r = dr.draft(str(FOUR), "IMU_CS", width=20.0, clearance=20.0)
        self.assertFalse(r["ok"])
        self.assertIn("布不通", r["error"])
        self.assertTrue(r.get("blockers"), "布不通要说清是谁挡路，不能只报一个失败")

    def test_relaxing_the_rule_makes_the_same_net_routable(self):
        # 同一颗 QFN，0.5mm 间距：6/6 能出来（8/8 现在也能）。
        # 这条钉住的是：规则是可以被有依据地放宽的，而不是一条死结论。
        r = dr.draft(str(FOUR), "IMU_CS", width=6.0, clearance=6.0)
        self.assertTrue(r["ok"], r.get("error"))
        self.assertEqual(r["check"]["violationCount"], 0, r["check"])

    def test_incremental_reconnect_reuses_existing_copper(self):
        # 引脚重映射把 U1.25 挪了 +40/-30 mil：只该补「挪过去那一小段」，
        # 不该把整条线拆了重布 —— 拆了重布就破坏「改动之外零差异」。
        full = dr.draft(str(FOUR), "IMU_CS", width=6.0, clearance=6.0)
        inc = dr.draft(str(FOUR), "IMU_CS", width=6.0, clearance=6.0,
                       move={"U1.25": (40.0, -30.0)})
        self.assertTrue(inc["ok"], inc.get("error"))
        self.assertEqual(inc["mode"], "增量重连")
        self.assertGreater(inc["reusedCopperPoints"], 0)
        self.assertLess(inc["lengthMil"], full["lengthMil"])


if __name__ == "__main__":
    unittest.main()
