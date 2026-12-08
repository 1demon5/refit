"""批量操作：圈范围、整批一次性合成、整批电气账。

这一层测的是最容易写错、又最不容易被发现的那几件事：

    1. 逐颗判定再取与 ≠ 整批一次性合成（结论可能完全相反）；
    2. 排除项不能被当成待改项（「除了 C1」）；
    3. 「动词前的值」是筛选条件，「动词后的值」才是目标值；
    4. 粗筛出来的一批不能直接判 GO。

纯图推演，不读工程文件。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.agent import intent  # noqa: E402
from src.decide import edit, selector  # noqa: E402


def mk(components: dict, nets: dict) -> dict:
    """components: {位号: (型号, 脚数, 封装, 值)}"""
    g = {"components": {}, "pins": {}, "nets": {}}
    for des, spec in components.items():
        part, n, fp = spec[0], spec[1], spec[2]
        val = spec[3] if len(spec) > 3 else ""
        g["components"][des] = {
            "designator": des, "manufacturerPart": part, "footprintName": fp,
            "pinCount": n, "pins": [str(i) for i in range(1, n + 1)], "value": val,
        }
        for i in range(1, n + 1):
            g["pins"][f"{des}.{i}"] = {"designator": des, "pinNumber": str(i),
                                       "pinName": "", "net": "", "pinClass": "",
                                       "diffPairClass": ""}
    for net, members in nets.items():
        g["nets"][net] = []
        for des, num in members:
            g["nets"][net].append({"designator": des, "pinNumber": str(num),
                                   "pinName": "", "net": net})
            g["pins"][f"{des}.{num}"]["net"] = net
    return g


class TestBatchDeleteIsOneShot(unittest.TestCase):
    """批量删除必须在整批合成之后判，不能逐颗判完再取与。"""

    def test_two_private_members_kill_the_net(self):
        # NET_X 只有 R1.1 和 R2.1。逐颗看：删 R1 剩 R2（悬空），删 R2 剩 R1（悬空）；
        # 但两颗一起删，剩 0 —— 网络整条消失，处置方式是「删网络」而不是「标 NC」。
        g = mk({"R1": ("X", 2, "R0402"), "R2": ("X", 2, "R0402"),
                "U1": ("MCU", 4, "QFN")},
               {"NET_X": [("R1", 1), ("R2", 1)],
                "GND": [("R1", 2), ("R2", 2), ("U1", 1), ("U1", 3), ("U1", 4)]})

        single = edit.delete_plan(g, "R1")
        self.assertEqual(single["danglingNets"], ["NET_X"], "单颗删是悬空")

        both = edit.batch_delete_plan(g, ["R1", "R2"])
        self.assertTrue(both["ok"])
        self.assertEqual(both["goneNets"], ["NET_X"], "两颗一起删，网络整条消失")
        self.assertEqual(both["danglingNets"], [], "这时候不该再报悬空")

    def test_chain_nets_are_named(self):
        # NET_Y 有 3 个成员，本批删掉 2 个 → 只剩 1 个。单颗都不成问题，一起删才塌。
        g = mk({"R1": ("X", 2, "R0402"), "R2": ("X", 2, "R0402"),
                "U1": ("MCU", 4, "QFN")},
               {"NET_Y": [("R1", 1), ("R2", 1), ("U1", 1)],
                "GND": [("R1", 2), ("R2", 2), ("U1", 2), ("U1", 3), ("U1", 4)]})
        p = edit.batch_delete_plan(g, ["R1", "R2"])
        self.assertEqual(p["danglingNets"], ["NET_Y"])
        self.assertEqual(p["chainNets"], ["NET_Y"], "被本批删了两颗才塌的网络要单独点名")
        self.assertTrue(any("两颗以上" in n for n in p["notes"]), p["notes"])

    def test_blocked_part_does_not_take_the_batch_down(self):
        # 一批 3 颗里有 1 颗主控：其余 2 颗仍然给出可执行清单，主控单独挡住
        g = mk({"U1": ("MCU", 48, "LQFP48"), "R1": ("X", 2, "R0402"),
                "R2": ("X", 2, "R0402")},
               {"V33": [("U1", 1), ("R1", 1), ("R2", 1)],
                "GND": [("U1", 2), ("R1", 2), ("R2", 2)]})
        p = edit.batch_delete_plan(g, ["U1", "R1", "R2"])
        self.assertTrue(p["ok"])
        self.assertEqual(p["designators"], ["R1", "R2"])
        self.assertEqual([b["designator"] for b in p["blocked"]], ["U1"])
        self.assertIn("主控", p["blocked"][0]["reason"])

    def test_apply_delete_many_is_pure(self):
        g = mk({"R1": ("X", 2, "R0402"), "R2": ("X", 2, "R0402")},
               {"N": [("R1", 1), ("R2", 1)], "GND": [("R1", 2), ("R2", 2)]})
        a = edit.apply_delete_many(g, ["R1", "R2"])
        self.assertEqual(a["components"], {})
        self.assertNotIn("N", a["nets"])
        self.assertIn("R1", g["components"], "原图不能被改")


class TestBatchRevalue(unittest.TestCase):
    def setUp(self):
        self.g = mk({"C1": ("CL05", 2, "C0402", "100nF"),
                     "C2": ("CL05", 2, "C0402", "100nF"),
                     "C3": ("0402CG200", 2, "C0402", "22pF"),
                     "Y1": ("12MHz", 2, "XTAL"),
                     "U1": ("MCU", 4, "QFN")},
                    {"V33": [("C1", 1), ("C2", 1), ("U1", 1)],
                     "GND": [("C1", 2), ("C2", 2), ("C3", 2), ("Y1", 2),
                             ("U1", 2), ("U1", 3)],
                     "XTAL": [("C3", 1), ("Y1", 1), ("U1", 4)]})

    def test_all_members_revalued_and_total_reported(self):
        p = edit.batch_revalue_plan(self.g, ["C1", "C2"],
                                    edit.parse_value("1uF", "capacitor"))
        self.assertTrue(p["ok"])
        self.assertEqual(p["designators"], ["C1", "C2"])
        self.assertEqual(p["valueSumBefore"]["label"], "200nF")
        self.assertEqual(p["valueSumAfter"], "2µF")
        self.assertEqual(p["after"]["components"]["C1"]["value"], "1uF")

    def test_ic_in_batch_is_reported_not_swallowed(self):
        p = edit.batch_revalue_plan(self.g, ["C1", "U1"], edit.parse_value("1uF", "capacitor"))
        self.assertEqual(p["designators"], ["C1"])
        self.assertEqual([r["designator"] for r in p["refused"]], ["U1"])

    def test_crystal_load_cap_is_flagged(self):
        # C3 一端挂 XTAL、另一端下地 → 就是晶振负载电容，跟着去耦电容一起改会不起振
        loads = edit.load_caps(self.g)
        self.assertIn("C3", loads)
        self.assertNotIn("C1", loads)

    def test_load_cap_detected_even_if_other_pin_floating(self):
        # 真板上 C7/C8 的地脚在工程里是空的。按「另一端必须接地」判会漏掉最不能改的两颗。
        g = mk({"C7": ("0402CG200", 2, "C0402", "20pF"), "Y1": ("12MHz", 2, "XTAL"),
                "U1": ("MCU", 2, "QFN")},
               {"OSC_IN": [("C7", 1), ("Y1", 1), ("U1", 1)]})
        self.assertIn("C7", edit.load_caps(g))

    def test_unknown_value_counted_not_zeroed(self):
        g = mk({"R1": ("X", 2, "R0402", "10kΩ"), "R2": ("X", 2, "R0402", "")}, {})
        s = edit.value_sum(g, ["R1", "R2"], "resistor")
        self.assertEqual(s["n"], 1)
        self.assertEqual(s["unknown"], ["R2"])

    def test_from_one_differs_from_total(self):
        # 「4 颗一起从 4.7k 改成 5.1k」—— 单颗改前值和整批合计是两个数，混用会读成「从 18.8k 改成 5.1k」
        g = mk({"R1": ("X", 2, "R0402", "4.7kΩ"), "R2": ("X", 2, "R0402", "4.7kΩ")}, {})
        p = edit.batch_revalue_plan(g, ["R1", "R2"], edit.parse_value("5.1k", "resistor"))
        self.assertEqual(p["fromOne"], "4.7kΩ")
        self.assertEqual(p["from"], "9.4kΩ", "from 是整批合计")
        self.assertEqual(p["valueSumAfter"], "10.2kΩ")

    def test_all_refused_explains_why(self):
        # 按键没有「值」这一栏。一颗都改不了时要说清为什么，不能只回一句「改不了」
        g = mk({"SW1": ("TS-1088", 2, "SW"), "SW2": ("TS-1088", 2, "SW")}, {})
        p = edit.batch_revalue_plan(g, ["SW1", "SW2"], edit.parse_value("10k", "resistor"))
        self.assertFalse(p["ok"])
        self.assertIn("值", p["error"])
        self.assertEqual(len(p["refused"]), 2)


class TestBatchAdd(unittest.TestCase):
    def test_designators_are_consecutive_and_unique(self):
        # 每加一颗都以「加完之后」的图为基准取空号，否则 4 颗会全叫 C2
        g = mk({"C1": ("X", 2, "C0402", "100nF"), "U1": ("MCU", 2, "QFN")},
               {"3V3": [("C1", 1), ("U1", 1)], "GND": [("C1", 2), ("U1", 2)]})
        p = edit.batch_add_plan(g, {"kind": "capacitor",
                                    "value": edit.parse_value("100nF", "capacitor"),
                                    "anchors": [{"net": "3V3", "how": "网络名"},
                                                {"net": "GND", "how": "网络名"}]}, 4)
        self.assertTrue(p["ok"])
        self.assertEqual(p["designators"], ["C2", "C3", "C4", "C5"])
        self.assertEqual(len(p["after"]["components"]), 6, "4 颗都要出现在合成图里")
        self.assertTrue(any("并联" in n for n in p["notes"]), p["notes"])

    def test_single_add_still_works(self):
        g = mk({"R1": ("X", 2, "R0402"), "U1": ("MCU", 2, "QFN")},
               {"A": [("U1", 1)], "B": [("U1", 2)]})
        p = edit.batch_add_plan(g, {"kind": "resistor",
                                    "anchors": [{"net": "A", "how": "x"},
                                                {"net": "B", "how": "y"}]}, 1)
        self.assertEqual(p["designators"], ["R2"])


class TestSelector(unittest.TestCase):
    def setUp(self):
        self.g = mk({"C1": ("CL05", 2, "C0402", "100nF"),
                     "C2": ("CL05", 2, "C0402", "0.1uF"),
                     "C3": ("0402CG200", 2, "C0402", "22pF"),
                     "R1": ("0402WGF4701", 2, "R0402", "4.7kΩ"),
                     "R2": ("0402WGF4701", 2, "R0402", "4.7kΩ"),
                     "R3": ("0402WGF1002", 2, "R0402", "10kΩ"),
                     "U1": ("MCU", 4, "QFN")},
                    {"V33": [("C1", 1), ("R3", 1), ("U1", 1)],
                     "GND": [("C1", 2), ("C2", 2), ("C3", 2), ("R1", 2), ("R2", 2)],
                     "SIG": [("R1", 1)], "SIG2": [("R2", 1)], "XTAL": [("C3", 1)]})

    def test_explicit_list(self):
        r = selector.select(self.g, {"designators": ["R1", "R2"]})
        self.assertEqual(r["targets"], ["R1", "R2"])
        self.assertFalse(r["broad"], "给了具体位号不算粗筛")

    def test_range_skips_missing_numbers(self):
        r = selector.select(self.g, {"range": ("R", 1, 5)})
        self.assertEqual(r["targets"], ["R1", "R2", "R3"])
        self.assertEqual(r["missing"], ["R4", "R5"])

    def test_value_filter_ignores_notation(self):
        # 0.1uF 和 100nF 是同一个值，不能因为写法不同漏掉
        r = selector.select(self.g, {"value": {"label": "100nF"}})
        self.assertEqual(r["targets"], ["C1", "C2"])

    def test_kind_only_is_coarse(self):
        r = selector.select(self.g, {"kind": "capacitor"})
        self.assertEqual(len(r["targets"]), 3)
        self.assertTrue(r["broad"], "只按类型圈出来的必须标为粗筛")

    def test_value_plus_kind_is_not_coarse(self):
        r = selector.select(self.g, {"kind": "capacitor", "value": {"label": "100nF"}})
        self.assertFalse(r["broad"], "有具体值的条件可以核对，不算粗筛")

    def test_exclude_removes_member(self):
        r = selector.select(self.g, {"kind": "resistor", "exclude": ["R1"]})
        self.assertEqual(r["targets"], ["R2", "R3"])

    def test_exclude_non_member_says_no_effect(self):
        r = selector.select(self.g, {"value": {"label": "100nF"}, "exclude": ["R3"]})
        note = [x for x in r["rules"] if x["type"] == "exclude"][0]["note"]
        self.assertIn("本来就不在候选里", note, "排除没生效必须说出来，不能装作排掉了")

    def test_unknown_net_goes_to_vague(self):
        r = selector.select(self.g, {"kind": "capacitor", "net": "NOPE"})
        self.assertTrue(any("NOPE" in v for v in r["vague"]))

    def test_net_filter(self):
        r = selector.select(self.g, {"kind": "resistor", "net": "V33"})
        self.assertEqual(r["targets"], ["R3"])

    def test_empty_result_is_not_ok(self):
        r = selector.select(self.g, {"value": {"label": "47uF"}})
        self.assertFalse(r["ok"])
        self.assertEqual(r["targets"], [])

    def test_shrink_collapses_runs(self):
        self.assertEqual(selector.shrink(["C1", "C2", "C3", "C7"]), "C1–C3、C7")
        self.assertEqual(selector.shrink(["R1", "R3", "R5"]), "R1、R3、R5")


class TestBatchIntent(unittest.TestCase):
    """语言层：一句话圈一批的各种说法。"""

    def test_target_value_is_the_one_after_the_verb(self):
        # 「把 100nF 都改成 1uF」里两个值都在。取错就变成「改成它本来就是的值」，
        # 界面显示成功、实际一颗没改 —— 这是批量改值最隐蔽的错。
        r = intent.parse("把 100nF 的电容都改成 1uF")
        self.assertTrue(r["batch"])
        self.assertEqual(r["valueLabel"], "1uF")
        self.assertEqual(r["filterValue"]["label"], "100nF")

    def test_exclude_is_not_a_target(self):
        r = intent.parse("除了 C1，100nF 的电容都改成 1uF")
        self.assertEqual(r["exclude"], ["C1"])
        self.assertEqual(r["designators"], [], "排除项不能落在待改位号里")

    def test_delete_list_is_not_an_exclusion(self):
        # 「删除」里的「除」不是排除动词
        r = intent.parse("删除 R1、R2、R3")
        self.assertEqual(r["action"], "remove")
        self.assertEqual(r["exclude"], [])
        self.assertEqual(r["designators"], ["R1", "R2", "R3"])

    def test_range_is_parsed_as_range(self):
        r = intent.parse("把 SW1 到 SW3 都删掉")
        self.assertEqual(r["action"], "remove")
        self.assertEqual(r["scope"]["range"], ("SW", 1, 3))
        self.assertEqual(r["designators"], [], "区间两端不再当成两个散位号")

    def test_dangling_anaphora_asks(self):
        r = intent.parse("把这几颗电容都改成 100nF")
        self.assertFalse(r["ok"])
        self.assertTrue(any("这几颗" in m for m in r["missing"]))

    def test_count_drives_batch_add(self):
        r = intent.parse("加 4 颗 100nF 电容到 3V3 和 GND")
        self.assertEqual(r["action"], "add")
        self.assertTrue(r["batch"])
        self.assertEqual(r["count"], 4)

    def test_pin_name_is_not_a_second_designator(self):
        # PA0 长得像位号（PA + 0）。把它当成第二个位号，一句加器件就被读成「批量加」。
        r = intent.parse("在 U1 的 PA0 上加一个 10k 上拉电阻到 V33")
        self.assertFalse(r["batch"])
        self.assertEqual(r["count"], 1)

    def test_all_word_marks_coarse(self):
        r = intent.parse("所有电容都改成 1uF")
        self.assertTrue(r["scope"]["all"])

    def test_near_word_becomes_reference_not_target(self):
        r = intent.parse("把 U1 旁边的电容都改成 1uF")
        self.assertEqual(r["scope"]["near"], "U1")
        self.assertIsNone(r["scope"]["designators"])

    def test_single_part_is_not_batch(self):
        for q in ("把 R5 改成 10k", "删除 U1", "查一下 U1"):
            r = intent.parse(q)
            self.assertFalse(r["batch"], q)


if __name__ == "__main__":
    unittest.main()
