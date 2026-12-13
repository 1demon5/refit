"""封装名比对：同一个封装被写成两个名字时，不能当成"换封装"拒掉。

踩到的实例（真事）：工程里 U1 是

    LQFP-48_L7.0-W7.0-P0.50-LS9.0-BL

库里的 CH32V103C8T6 是

    LQFP-48_48P-L7.0-W7.0-P0.50-LS9.0-BL

只多一个 `48P`。按字符串比 → 「封装不同 → 换封装等于重做 PCB」→ REFUSE。
理由听起来很正当，实际是把一个能换的型号挡在门外。这就是假拒绝。

放宽的方向必须是**几何**（族/脚数/体长/体宽/脚距/跨距），且有边界：
解析不全就退回字符串全等 —— 错放的代价比错拒大得多。

跑：python -m unittest tests.test_footprint
"""

from __future__ import annotations

import unittest
from pathlib import Path

from src.decide import footprint as fp

ROOT = Path(__file__).resolve().parents[1]
FOUR = ROOT / "samples" / "official-4layer" / "board" / "rev3-4layer"

LQFP48 = "LQFP-48_L7.0-W7.0-P0.50-LS9.0-BL"
LQFP48_ALT = "LQFP-48_48P-L7.0-W7.0-P0.50-LS9.0-BL"


class TestParse(unittest.TestCase):
    def test_it_pulls_out_the_geometry(self):
        p = fp.parse(LQFP48)
        self.assertEqual(p["family"], "LQFP")
        self.assertEqual(p["pins"], 48)
        self.assertEqual((p["L"], p["W"], p["P"], p["LS"]), (7.0, 7.0, 0.5, 9.0))

    def test_a_repeated_pin_count_is_dropped_not_treated_as_a_flag(self):
        p = fp.parse(LQFP48_ALT)
        self.assertEqual(p["pins"], 48)
        self.assertEqual(p["flags"], {"BL"}, "48P 只是把脚数又写一遍，不该进标记")

    def test_a_family_name_with_digits_still_parses(self):
        p = fp.parse("SOT-23-5_L3.0-W1.7-P0.95-LS2.8-BL")
        self.assertEqual(p["family"], "SOT-23")
        self.assertEqual(p["pins"], 5)

    def test_a_name_without_geometry_returns_none(self):
        self.assertIsNone(fp.parse("USB-C-SMD_TYPE-C-16PIN-2MD-073"),
                          "没有 L/W/P/LS 就判不了，必须说判不了")
        self.assertIsNone(fp.parse(""))
        self.assertIsNone(fp.parse("LQFP-48"))


class TestSame(unittest.TestCase):
    def test_identical_names_are_the_same(self):
        self.assertTrue(fp.same(LQFP48, LQFP48))

    def test_the_48p_spelling_is_the_same_package(self):
        self.assertTrue(fp.same(LQFP48, LQFP48_ALT),
                        "这是本次修掉的假拒绝：只差一个 48P")

    def test_more_pins_is_a_different_package(self):
        self.assertFalse(fp.same(LQFP48, "LQFP-64_L10.0-W10.0-P0.50-LS12.0-BL"))

    def test_a_different_family_is_a_different_package(self):
        self.assertFalse(fp.same(LQFP48, "QFN-48_L7.0-W7.0-P0.50-LS9.0-BL"),
                         "脚数与尺寸一样也不能算同一个：QFN 没有外伸脚")

    def test_a_different_tail_flag_is_a_different_package(self):
        # ESOP 带散热焊盘、SOIC 没有 —— 尺寸一样也不能算同一个
        self.assertFalse(fp.same("SOIC-8_L4.9-W3.9-P1.27-LS6.0-BL",
                                 "ESOP-8_L4.9-W3.9-P1.27-LS6.0-BL-EP"))

    def test_unparsable_names_fall_back_to_exact_match(self):
        self.assertTrue(fp.same("USB-C-SMD_A", "USB-C-SMD_A"))
        self.assertFalse(fp.same("USB-C-SMD_A", "USB-C-SMD_B"),
                         "解析不了就只能按字符串，不许猜")

    def test_it_says_what_differs(self):
        why = fp.describe(LQFP48, "LQFP-64_L10.0-W10.0-P0.50-LS12.0-BL")
        self.assertIn("pins 48 ≠ 64", why)
        self.assertIn("LS 9.0 ≠ 12.0", why)


@unittest.skipUnless(FOUR.exists(), "缺四层样本工程")
class TestGateOnRealProject(unittest.TestCase):
    """封装闸的行为，在真工程上验一遍。"""

    def test_the_48p_variant_is_no_longer_refused(self):
        from src.agent import pipeline
        run = pipeline.run("把 U1 换成 CH32V103C8T6", str(FOUR))
        gate = next(s for s in run.steps if s["title"] == "封装闸")
        self.assertEqual(gate["status"], "PASS", gate)
        self.assertIn("几何相同", gate["detail"])
        self.assertNotEqual(run.verdict, "REFUSE", run.verdict_why)

    def test_a_really_different_package_is_still_refused(self):
        from src.agent import pipeline
        run = pipeline.run("把 U1 换成 X322512MSB4SI", str(FOUR))
        self.assertEqual(run.verdict, "REFUSE")
        why = " ".join(run.verdict_why)
        self.assertIn("封装不同", why)
        self.assertIn("差在", why, "拒绝时要说清差在哪，不能只丢两个名字")


if __name__ == "__main__":
    unittest.main()
