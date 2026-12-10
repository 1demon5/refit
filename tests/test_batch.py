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
from src.decide import edit, selector, functional  # noqa: E402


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

    def test_net_list_is_a_union(self):
        # 「SIG、SIG2 上的电阻」= 挂在任意一条上就算。并集不是猜：两条都是他说的。
        r = selector.select(self.g, {"kind": "resistor", "net": ["SIG", "SIG2"]})
        self.assertEqual(r["targets"], ["R1", "R2"])
        rule = [x for x in r["rules"] if x["type"] == "net"][0]
        self.assertIn("SIG", rule["text"])
        self.assertIn("SIG2", rule["text"])

    def test_net_list_names_the_missing_one(self):
        r = selector.select(self.g, {"kind": "resistor", "net": ["SIG", "NOPE"]})
        self.assertTrue(any("NOPE" in v for v in r["vague"]),
                        "并列里有一条不存在，必须点名是哪条，不能拿剩下那条去圈")

    def test_a_protocol_name_finds_nothing_rather_than_everything(self):
        # 「I2C」是协议名，不是位号、不是网络名、也不是型号。工具认不出它 ——
        # 关键在于**认不出时绝不能退回按类型粗筛**：那会把全板电阻圈进来，
        # 用户看着一份 9 颗的清单点确认，改的却不是他说的那两颗。
        g = mk({"R1": ("X", 2, "R0402", "4.7kΩ"), "R2": ("X", 2, "R0402", "4.7kΩ"),
                "R3": ("X", 2, "R0402", "10kΩ")},
               {"SDA1": [("R1", 1)], "SCL1": [("R2", 1)], "V33": [("R3", 1)]})
        it = intent.parse("把 I2C 的上拉电阻都改成 4.7k")
        r = selector.select(g, it["scope"])
        self.assertFalse(r["ok"], "认不出 I2C 就直说圈不到，不能悄悄按类型粗筛")
        self.assertEqual(r["targets"], [], "不许把全板电阻当成「I2C 上拉」")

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

    def test_a_net_name_is_not_taken_as_a_designator(self):
        # SDA1 长得跟位号一模一样。不把它认成网络，就会回「工程里没有位号 SDA1」——
        # 他说的是「挂在这条网络上的器件」，不是「这颗器件」。
        r = intent.parse("把挂在 SDA1 上的电阻改成 3.3k")
        self.assertEqual(r["scope"]["netRaw"], "SDA1")
        self.assertEqual(r["designators"], [], "网络名不能落在待改位号里")

    def test_two_nets_in_one_sentence_are_both_kept(self):
        # 并列两条：「SCL1、SDA1 上的」。只留紧挨着「上的」那一个，会少圈一条网络的器件 ——
        # 少改一颗在板子上看不出来，所以两条都必须留着。
        r = intent.parse("把 SCL1、SDA1 上的电阻都改成 2.2k")
        self.assertEqual(r["scope"]["netRawAll"], ["SCL1", "SDA1"])
        self.assertEqual(r["designators"], [])


if __name__ == "__main__":
    unittest.main()


class TestBatchExpression(unittest.TestCase):
    """口语表达的第二轮：比较词、封装、口语强调词、数量核对。

    这一组全部来自「工程师真实怎么说」，每一条都对应一种**曾经静默出错**的写法 ——
    不改错，但改的不是他说的那一批。
    """

    def test_greater_than_is_not_equality(self):
        # 以前「大于 10k」被当成「10k」，恰好是 10k 的那几颗就被改了，
        # 理由里还写「从 10kΩ 改成 4.7kΩ」，读起来完全正确 —— 错得毫无痕迹。
        r = intent.parse("把大于 10k 的电阻都改成 4.7k")
        self.assertEqual(r["filterValue"]["cmp"], ">")
        self.assertIn("大于", r["filterValue"]["cmpWord"])
        self.assertEqual(r["valueLabel"], "4.7kΩ")

    def test_suffix_comparison_reads_from_tail(self):
        r = intent.parse("把 4.7k 以上的电阻都换成 10k")
        self.assertEqual(r["filterValue"]["cmp"], ">=")
        self.assertEqual(r["filterValue"]["cmpPos"], "after")
        self.assertEqual(edit.cmp_text(r["filterValue"]), "4.7kΩ 以上")

    def test_not_more_than_is_le(self):
        r = intent.parse("把不超过 100nF 的电容都换成 1uF")
        self.assertEqual(r["filterValue"]["cmp"], "<=")

    def test_comparison_changes_the_set(self):
        g = mk({"R1": ("X", 2, "R0402", "4.7kΩ"), "R2": ("X", 2, "R0402", "10kΩ"),
                "R3": ("X", 2, "R0402", "22kΩ")}, {})
        gt = selector.select(g, {"kind": "resistor",
                                 "value": {"label": "10kΩ", "cmp": ">"}})
        ge = selector.select(g, {"kind": "resistor",
                                 "value": {"label": "10kΩ", "cmp": ">="}})
        eq = selector.select(g, {"kind": "resistor", "value": {"label": "10kΩ"}})
        self.assertEqual(gt["targets"], ["R3"], "大于 10k 不含 10k 本身")
        self.assertEqual(ge["targets"], ["R2", "R3"], "以上含 10k 本身")
        self.assertEqual(eq["targets"], ["R2"])

    def test_package_is_a_real_condition(self):
        # 「0603 封装的电阻」不能退化成「按类型」粗筛：用户明明给了条件
        r = intent.parse("把 0603 封装的电阻都换成 10k")
        self.assertEqual(r["scope"]["pkg"]["code"], "0603")

    def test_mount_style_smd(self):
        r = intent.parse("所有贴片电容都换成 1uF")
        self.assertEqual(r["scope"]["pkg"]["mount"], "SMD")

    def test_smd_does_not_mean_name_contains_smd(self):
        # 芯片封装名（C0402 / R0603）里根本没有 SMD 三个字母。
        # 按「含 SMD」判，一句「所有贴片电容」会把整板 0402 电容全筛掉。
        g = mk({"C1": ("X", 2, "C0402", "100nF"), "C2": ("X", 2, "C0603", "100nF"),
                "J1": ("X", 4, "HDR-TH_4P-P2.54-V", "")},
               {})
        sel = selector.select(g, {"kind": "capacitor", "pkg": {"mount": "SMD"}})
        self.assertEqual(sel["targets"], ["C1", "C2"])
        th = selector.select(g, {"kind": "connector", "pkg": {"mount": "TH"}})
        self.assertEqual(th["targets"], ["J1"])

    def test_package_narrows_after_kind(self):
        # 顺序：类型先过、封装再收 —— 筛空时才说得出「板上没有 0603 的电阻」，
        # 而不是「电阻筛出 0 颗，上一步剩一个 0603 电容」。
        g = mk({"R1": ("X", 2, "R0402", "10kΩ"), "C1": ("X", 2, "C0603", "100nF")}, {})
        sel = selector.select(g, {"kind": "resistor", "pkg": {"code": "0603"}})
        self.assertEqual(sel["targets"], [])
        self.assertEqual([r["type"] for r in sel["rules"]], ["kind", "pkg"])

    def test_unified_verb_is_a_revalue(self):
        # 「统一成」是改值，不是换型 —— 少了它，一句很自然的话会被判成「没看懂」
        r = intent.parse("把 C1、C2、C3 统一成 100nF")
        self.assertEqual(r["action"], "revalue")
        self.assertEqual(r["valueLabel"], "100nF")

    def test_filler_words_still_make_a_batch(self):
        # 「全给我」是「都」的口语强调。少收一个，用户会说「我明明说得很清楚」
        for q in ("把 100nF 电容全给我换成 1uF", "把电容一律换成 1uF",
                  "10k 电阻改成 4.7k"):
            r = intent.parse(q)
            self.assertTrue(r["batch"], q)
            self.assertTrue(r["ok"], q)

    def test_bare_phrase_without_ba_and_dou(self):
        r = intent.parse("10k 电阻改成 4.7k")
        self.assertEqual(r["scope"]["kind"], "resistor")
        self.assertEqual(r["filterValue"]["label"], "10kΩ")

    def test_range_and_list_are_union_not_override(self):
        # 「C1 到 C4 再加 C9」是同一句话的两半。以前区间那半被丢了，只改了 C9。
        g = mk({f"C{i}": ("X", 2, "C0402", "100nF") for i in range(1, 6)}, {})
        sel = selector.select(g, {"range": ("C", 1, 4), "designators": ["C9", "C5"]})
        self.assertEqual(sel["targets"], ["C1", "C2", "C3", "C4", "C5"])

    def test_count_mismatch_asks_instead_of_picking(self):
        # 他说两颗，条件圈出三颗。替他挑两颗 = 赌一颗；默默改三颗 = 改多了。
        g = mk({"C1": ("X", 2, "C0402", "22uF"), "C2": ("X", 2, "C0402", "100nF"),
                "C3": ("X", 2, "C0402", "22uF"), "C4": ("X", 2, "C0402", "22uF")}, {})
        sel = selector.select(g, {"kind": "capacitor",
                                  "value": {"label": "22uF"}, "count": 2})
        self.assertIsNotNone(sel["countMismatch"])
        self.assertEqual(sel["countMismatch"]["want"], 2)
        self.assertEqual(sel["countMismatch"]["got"], 3)

    def test_count_match_is_silent(self):
        g = mk({"C1": ("X", 2, "C0402", "22uF"), "C2": ("X", 2, "C0402", "22uF")}, {})
        sel = selector.select(g, {"kind": "capacitor",
                                  "value": {"label": "22uF"}, "count": 2})
        self.assertIsNone(sel["countMismatch"])

    def test_mixed_from_values_are_reported(self):
        # 带比较符的一批，原值本来就是混的。还写「从 5.1k 改成 10k」就是错的，
        # 那只是清单第一颗的值。
        g = mk({"R1": ("X", 2, "R0402", "4.7kΩ"), "R2": ("X", 2, "R0402", "10kΩ"),
                "R3": ("X", 2, "R0402", "5.1kΩ")}, {})
        plan = edit.batch_revalue_plan(g, ["R1", "R2", "R3"],
                                       {"label": "1kΩ", "si": 1000.0})
        self.assertTrue(plan["fromMixed"])
        self.assertEqual(len(plan["fromSet"]), 3)
        from src.agent.pipeline import _mix_src
        self.assertEqual(_mix_src(plan["fromSet"]), "4.7kΩ、10kΩ、5.1kΩ")

    def test_same_value_batch_is_not_mixed(self):
        g = mk({"R1": ("X", 2, "R0402", "10kΩ"), "R2": ("X", 2, "R0402", "10kΩ")}, {})
        plan = edit.batch_revalue_plan(g, ["R1", "R2"], {"label": "4.7kΩ", "si": 4700.0})
        self.assertFalse(plan["fromMixed"])
        self.assertEqual(plan["fromOne"], "10kΩ")

    def test_already_at_target_is_skipped(self):
        # 「4.7k 以上改成 10k」一定会圈进本来就是 10k 的那几颗。
        # 算进清单，界面会显示「10kΩ → 10kΩ 可改」，还要求 BOM 换 9 项料号 ——
        # 改它是空动作，说它可改就是假话。
        g = mk({"R1": ("X", 2, "R0402", "4.7kΩ"), "R2": ("X", 2, "R0402", "10kΩ"),
                "R3": ("X", 2, "R0402", "5.1kΩ")}, {})
        plan = edit.batch_revalue_plan(g, ["R1", "R2", "R3"],
                                       {"label": "10kΩ", "si": 10000.0})
        self.assertTrue(plan["ok"])
        self.assertEqual(plan["designators"], ["R1", "R3"])
        self.assertEqual(plan["noop"], ["R2"])

    def test_all_already_at_target_says_so(self):
        g = mk({"R1": ("X", 2, "R0402", "10kΩ"), "R2": ("X", 2, "R0402", "10kΩ")}, {})
        plan = edit.batch_revalue_plan(g, ["R1", "R2"],
                                       {"label": "10kΩ", "si": 10000.0})
        self.assertFalse(plan["ok"])
        self.assertIn("本来就已经是", plan["error"])

    def test_si_equivalence_is_not_a_noop_false_alarm(self):
        # 100nF 和 0.1uF 是同一个值 —— 不能因为写法不同就当成「要改」
        g = mk({"C1": ("X", 2, "C0402", "0.1uF")}, {})
        plan = edit.batch_revalue_plan(g, ["C1"], {"label": "100nF", "si": 1e-7})
        self.assertFalse(plan["ok"])
        self.assertIn("本来就已经是", plan["error"])


class TestFunctionalGuards(unittest.TestCase):
    """功能约束：网络成立，但电路会缺一整块 / 规格会被破坏。

    这一组全部是**会真的改坏板子**的场景（2026-12-08 自查补进判据）。
    以前这些改动判 GO，清单照出，用户照着改，板子就坏了。
    """

    def setUp(self):
        # R1/R2 = Type-C CC1/CC2 的 5.1k sink 下拉（J1 = TYPE-C）
        # C7/C8 = 晶振负载电容（挂 XTAL，另一端地）
        # SW1 = 复位键（NRST），SW2 = BOOT 选择键（BOOT0）
        self.g = mk(
            {"R1": ("0402WGF5101TCE", 2, "R0402", "5.1kΩ"),
             "R2": ("0402WGF5101TCE", 2, "R0402", "5.1kΩ"),
             "R3": ("0402WGF4701TCE", 2, "R0402", "4.7kΩ"),
             "C1": ("CL05B104KO5NNNC", 2, "C0402", "100nF"),
             "C7": ("CL05C220JB5NNNC", 2, "C0402", "20pF"),
             "C8": ("CL05C220JB5NNNC", 2, "C0402", "20pF"),
             "SW1": ("TS-1088", 2, "SW"),
             "SW2": ("TS-1088", 2, "SW"),
             "R9": ("0402WGF1002TCE", 2, "R0402", "10kΩ"),
             "R10": ("0402WGF1002TCE", 2, "R0402", "10kΩ"),
             "Y1": ("X322524MSB4SI", 2, "X3225"),
             "J1": ("TYPE-C-31-M-12", 12, "TYPE-C"),
             "U1": ("STM32F103C8T6", 48, "LQFP-48")},
            {"CC1": [("J1", "5"), ("R1", "1")],
             "CC2": [("J1", "10"), ("R2", "1")],
             "XTAL_IN": [("Y1", "1"), ("C7", "1"), ("U1", "5")],
             "XTAL_OUT": [("Y1", "2"), ("C8", "1"), ("U1", "6")],
             "NRST": [("SW1", "1"), ("U1", "7"), ("R9", "1")],
             "BOOT0": [("SW2", "1"), ("U1", "44"), ("R10", "1")]})

    # ---- 晶振负载电容 ----
    def test_crystal_load_caps_excluded_from_rows(self):
        # 以前 C7/C8 会出现在 rows 里标「可改」，manual 里写「Value 改成 1uF」。
        # 用户真正照着执行的是清单，不是顶部警告 —— 清单里绝不能有它们。
        plan = edit.batch_revalue_plan(
            self.g, ["C1", "C7", "C8"], edit.parse_value("1uF", "capacitor"))
        self.assertTrue(plan["ok"])
        self.assertEqual(plan["designators"], ["C1"])
        self.assertEqual([b["designator"] for b in plan["blocked"]], ["C7", "C8"])
        self.assertNotIn("C7", [r["designator"] for r in plan["rows"]])
        self.assertNotIn("C8", [r["designator"] for r in plan["rows"]])

    def test_single_load_cap_revalue_is_blocked(self):
        # 单独说「把 C7 改成 1uF」也不给可执行清单
        p = edit.revalue_plan(self.g, "C7", edit.parse_value("1uF", "capacitor"))
        self.assertFalse(p["ok"])
        self.assertTrue(p.get("guard"))
        self.assertIn("晶振", p["error"])

    def test_load_cap_not_in_manual(self):
        # manual 是「需要你动手」的步骤 —— 那里更不能出现 C7/C8。
        # manual 是从 plan["designators"] 生成的，所以只要 blocked 不进 designators，
        # manual 就不会有它们；这条钉住「设计」而不是钉某一次输出。
        plan = edit.batch_revalue_plan(
            self.g, ["C1", "C7", "C8"], edit.parse_value("1uF", "capacitor"))
        manual_src = "、".join(plan["designators"])
        self.assertNotIn("C7", manual_src)
        self.assertNotIn("C8", manual_src)
        self.assertEqual(plan["loadCaps"], ["C7", "C8"])

    # ---- Type-C CC 下拉 ----
    def test_cc_pulldown_batch_blocked(self):
        # 5.1k 是 USB Type-C sink Rd 的规格值，改成 10k 破坏受电识别
        plan = edit.batch_revalue_plan(
            self.g, ["R1", "R2", "R3"], edit.parse_value("10k", "resistor"))
        self.assertTrue(plan["ok"])
        self.assertEqual(plan["designators"], ["R3"])
        kinds = {b["designator"]: b["kind"] for b in plan["blocked"]}
        self.assertEqual(kinds.get("R1"), "cc_value")
        self.assertEqual(kinds.get("R2"), "cc_value")

    def test_cc_delete_says_do_not_reroute(self):
        # 删 CC 下拉时，「改接别的网络」是错误建议 —— 那是改了端口角色
        from src.decide import functional as fn
        g = fn.cc_guard(self.g, "R1")
        self.assertIsNotNone(g)
        self.assertEqual(g["kind"], "cc_delete")
        self.assertIn("不要", g["reason"])
        self.assertIn("不要改接别的网络", g["reason"])   # 必须是禁止，不是建议改接

    def test_normal_resistor_value_change_not_blocked(self):
        plan = edit.batch_revalue_plan(
            self.g, ["R3"], edit.parse_value("10k", "resistor"))
        self.assertEqual(plan["designators"], ["R3"])
        self.assertEqual(plan["blocked"], [])

    # ---- 复位 / BOOT 按键 ----
    def test_reset_button_function_loss(self):
        from src.decide import functional as fn
        losses = fn.function_loss(self.g, "SW1", "remove")
        self.assertTrue(losses)
        self.assertEqual(losses[0]["tag"], "复位")
        self.assertEqual(losses[0]["level"], "HOLD")
        self.assertIn("复位", losses[0]["reason"])

    def test_boot_button_function_loss(self):
        from src.decide import functional as fn
        losses = fn.function_loss(self.g, "SW2", "remove")
        self.assertTrue(losses)
        self.assertEqual(losses[0]["tag"], "启动选择")
        self.assertIn("启动选择", losses[0]["reason"])

    def test_plain_resistor_on_function_net_is_note_only(self):
        # R9 挂在 NRST 上（上拉）。删它有影响，但和「复位按键丢失」不是一个量级 ——
        # 只提示，不逼停。多数 MCU 内部自带上拉。
        from src.decide import functional as fn
        losses = fn.function_loss(self.g, "R9", "remove")
        self.assertTrue(losses)
        self.assertEqual(losses[0]["level"], "note")

    # ---- RC 伙伴 ----
    def test_rc_partner_excludes_rails(self):
        # 共享 GND / 电源轨不算 RC 伙伴：板上所有电容都下地，
        # 按「共享任意网络」算，每批电容都会配一堆不相干的电阻
        g = mk({"C1": ("X", 2, "C0402", "100nF"), "C2": ("X", 2, "C0402", "100nF"),
                "R1": ("X", 2, "R0402", "10kΩ")},
               {"3V3": [("C1", "1"), ("R1", "1")],
                "GND": [("C1", "2"), ("C2", "2"), ("R1", "2")],
                "SIG": [("C2", "1")]})
        plan = edit.batch_revalue_plan(g, ["C1", "C2"],
                                       edit.parse_value("1uF", "capacitor"))
        joined = " ".join(plan["notes"])
        self.assertNotIn("R1", joined, "共享电源轨/地的 R1 不该被算成 RC 伙伴")

    def test_single_rc_partner_also_excludes_rails(self):
        # 单颗路径以前没做这个过滤：把 R5 改成 10k 会说「同一网络还挂着 C1、C2、C3、C15」，
        # 可那几颗是 5V 去耦，根本不在这条信号的 RC 里 —— 26 个预演句之一，明显错话。
        g = mk({"R5": ("X", 2, "R0402", "4.7kΩ"),
                "C1": ("X", 2, "C0402", "100nF"),
                "C2": ("X", 2, "C0402", "22uF")},
               {"5V": [("R5", "1"), ("C1", "1"), ("C2", "1")],
                "GND": [("C1", "2"), ("C2", "2"), ("R5", "2")],
                "SCL2": [("R5", "2")]})
        p = edit.revalue_plan(g, "R5", edit.parse_value("10k", "resistor"))
        self.assertTrue(p["ok"])
        joined = " ".join(p["notes"])
        self.assertNotIn("同一网络还挂着", joined,
                         "电源/地上的去耦电容被当成 R5 的 RC 伙伴了")

    # ---- 储能电容 ----
    def test_bulk_cap_reduced_to_hf_is_blocked(self):
        # 22µF 换成 1µF：网络全对，但 LDO/DC-DC 的输入输出储能被抽掉了。
        # 以前这条判 GO，清单照出 —— 「所有电容改 1uF」里最容易被连带改坏的一类。
        g = mk({"C1": ("X", 2, "C0402", "22uF"), "C2": ("X", 2, "C0402", "100nF"),
                "U1": ("X", 8, "SOP-8")},
               {"5V": [("C1", "1"), ("C2", "1"), ("U1", "1")],
                "GND": [("C1", "2"), ("C2", "2"), ("U1", "2")]})
        p = edit.revalue_plan(g, "C1", edit.parse_value("1uF", "capacitor"))
        self.assertFalse(p["ok"])
        self.assertEqual(p["guard"]["kind"], "bulk_cap")
        self.assertIn("储能", p["error"])
        # 100nF 换成 1µF 是正常微调，不能被这条误伤
        ok = edit.revalue_plan(g, "C2", edit.parse_value("1uF", "capacitor"))
        self.assertTrue(ok["ok"])

    def test_bulk_cap_in_batch_is_blocked_not_listed(self):
        g = mk({"C1": ("X", 2, "C0402", "22uF"), "C2": ("X", 2, "C0402", "4.7uF"),
                "C3": ("X", 2, "C0402", "100nF")},
               {"5V": [("C1", "1"), ("C2", "1"), ("C3", "1")],
                "GND": [("C1", "2"), ("C2", "2"), ("C3", "2")]})
        plan = edit.batch_revalue_plan(g, ["C1", "C2", "C3"],
                                       edit.parse_value("1uF", "capacitor"))
        self.assertTrue(plan["ok"])
        self.assertEqual(plan["designators"], ["C3"])
        self.assertEqual({b["designator"] for b in plan["blocked"]}, {"C1", "C2"})

    # ---- 晶振负载电容 ----
    def _xtal_graph(self, extra_cap_on_in: bool = False):
        comps = {"Y1": ("X3225", 4, "XTAL", ""),
                 "C1": ("X", 2, "C0402", "20pF"),
                 "C2": ("X", 2, "C0402", "20pF"),
                 "U1": ("MCU", 8, "QFN")}
        nets = {"OSC_IN": [("C1", "1"), ("Y1", "1"), ("U1", "1")],
                "OSC_OUT": [("C2", "1"), ("Y1", "3"), ("U1", "2")],
                "GND": [("C1", "2"), ("C2", "2"), ("Y1", "2"), ("Y1", "4")]}
        if extra_cap_on_in:
            comps["C3"] = ("X", 2, "C0402", "20pF")
            nets["OSC_IN"].append(("C3", "1"))
            nets["GND"].append(("C3", "2"))
        return mk(comps, nets)

    def test_last_load_cap_on_a_crystal_net_is_hold(self):
        # 负载电容是按两颗串联折算的。删掉 OSC_IN 上唯一那颗，
        # 剩下的 C2 独自承受整个 CL —— 频率偏、起振余量掉，板上看不出来。
        # 以前这条判 GO 只附一句提示，等于放行。
        g = self._xtal_graph()
        gs = functional.function_loss(g, "C1", "remove")
        hard = [x for x in gs if x.get("level") == "HOLD"]
        self.assertEqual(len(hard), 1, gs)
        self.assertEqual(hard[0]["kind"], "crystal_load_cap")
        self.assertIn("唯一的负载电容", hard[0]["reason"])

    def test_a_second_cap_on_the_same_net_keeps_it_a_note(self):
        # 同一条网络上还有另一颗 C：这是正常改值，不是拆掉一半，不应逼停
        g = self._xtal_graph(extra_cap_on_in=True)
        gs = functional.function_loss(g, "C1", "remove")
        self.assertFalse([x for x in gs if x.get("level") == "HOLD"], gs)

    def test_deleting_both_load_caps_says_so_in_one_sentence(self):
        # 两颗一起删：措辞必须是「晶振没有负载电容了」，不能沿用
        # 「剩下那颗独自承受 CL」——那句话在此时已经不成立。
        g = self._xtal_graph()
        gs = functional.function_loss(g, "C1", "remove", also_removing={"C2"})
        hard = [x for x in gs if x.get("level") == "HOLD"]
        self.assertEqual(len(hard), 1, gs)
        self.assertIn("一起删了", hard[0]["reason"])
        self.assertNotIn("剩下的那颗", hard[0]["reason"])

    def test_crystal_body_loss_is_hold_on_every_net(self):
        # 删晶振本体（Y）是「功能没了」，不是「少一颗电容」。它挂在两条网络上，
        # 两条都要报，不能只报一条 —— 只报一条会让人以为另一条没事。
        g = self._xtal_graph()
        gs = functional.function_loss(g, "Y1", "remove")
        hard = [x for x in gs if x.get("kind") == "function_loss"]
        self.assertEqual(len(hard), 2, gs)
        self.assertEqual({x["net"] for x in hard}, {"OSC_IN", "OSC_OUT"})
        self.assertTrue(all(x["level"] == "HOLD" for x in hard))
        self.assertIn("晶振功能就没了", hard[0]["reason"])


class TestSemanticGuards(unittest.TestCase):
    """三件「网络全都成立、电路已经不成立」的事（2026-12-10 实测报告补进判据）。

    共同点：拓扑判据一律说「没事」，因为它们看的是成员数和悬空。
    这三条分别管 **RC 支路拆一半 / I2C 没人拉高 / 矩阵少一个像素**。
    """

    def setUp(self):
        self.g = mk(
            {"U1": ("STM32F103C8T6", 8, "LQFP-8"),
             "C1": ("CL21A106KAYNNNE", 2, "C0805", "10uF"),
             "R2": ("0402WGF4701TCE", 2, "R0402", "4.7kΩ"),
             "C2": ("CL05B104KO5NNNC", 2, "C0402", "100nF"),
             "R5": ("0402WGF4701TCE", 2, "R0402", "4.7kΩ"),
             "R6": ("0402WGF4701TCE", 2, "R0402", "4.7kΩ"),
             "LED1": ("NCD0402R1", 2, "LED0402"),
             "LED2": ("NCD0402R1", 2, "LED0402"),
             "LED9": ("NCD0402R1", 2, "LED0402"),
             "C9": ("CL05A105KA5NQNC", 2, "C0402", "1uF")},
            {"N_TIM": [("C1", "1"), ("R2", "1"), ("U1", "2")],
             "GND": [("C1", "2"), ("C2", "2"), ("LED9", "2")],
             "3V3": [("C2", "1"), ("R2", "2"), ("R5", "2"), ("R6", "2"), ("U1", "1")],
             "SDA1": [("R5", "1"), ("U1", "3")],
             "SCL1": [("R6", "1"), ("U1", "4")],
             "LROW0": [("LED1", "1"), ("LED2", "1")],
             "COL0": [("LED1", "2")],
             "COL1": [("LED2", "2")],
             "LED_A": [("LED9", "1")],
             "N_BULK": [("C9", "1"), ("U1", "5")]})

    # ---- RC 支路的两半 ----
    def test_deleting_half_of_an_rc_branch_is_hold(self):
        # 555 板上最硬的一次误判：删 C1（10µF）判 GO，可 N_TIM 的定时没了。
        rc = functional.rc_partner_loss(self.g, "C1", "remove")
        self.assertIsNotNone(rc, "删 RC 支路的一半必须命中断电")
        self.assertEqual(rc["level"], "HOLD")
        self.assertEqual(rc["net"], "N_TIM")
        self.assertIn("R2", rc["reason"])
        self.assertIn("RC 支路", rc["reason"])

    def test_rc_guard_works_from_the_resistor_side_too(self):
        # 拆另一半（删电阻）是同一件事，不能只从电容那侧判
        rc = functional.rc_partner_loss(self.g, "R2", "remove")
        self.assertIsNotNone(rc)
        self.assertEqual(rc["level"], "HOLD")
        self.assertIn("C1", rc["reason"])

    def test_power_rail_caps_are_not_rc_partners(self):
        # 电源/地上的电容不是「RC 支路」：整板电容都下地，按共享网络算会把
        # 每一颗电容配上一堆不相干的电阻，真正的 RC 反而被淹掉。
        self.assertIsNone(functional.rc_partner_loss(self.g, "C2", "remove"))

    def test_deleting_the_whole_branch_says_both_names(self):
        rc = functional.rc_partner_loss(self.g, "C1", "remove", also_removing={"R2"})
        self.assertIsNotNone(rc)
        self.assertIn("R2", rc["reason"])
        self.assertIn("整条 RC 支路消失", rc["reason"])

    # ---- I2C 上拉 ----
    def test_deleting_the_only_i2c_pullup_is_hold(self):
        g = functional.i2c_guard(self.g, "R5", "remove")
        self.assertIsNotNone(g)
        self.assertEqual(g["level"], "HOLD")
        self.assertIn("唯一", g["reason"])
        self.assertIn("SDA1", g["reason"])

    def test_i2c_pullup_growing_is_hold_but_shrinking_is_only_a_note(self):
        # 方向很重要：变大才让上升沿变慢。一律拦会让人以为工具只会喊「别动」。
        up = functional.i2c_guard(self.g, "R5", "revalue",
                                 edit.parse_value("10k", "resistor"))
        down = functional.i2c_guard(self.g, "R5", "revalue",
                                   edit.parse_value("3.3k", "resistor"))
        self.assertEqual(up["level"], "HOLD")
        self.assertIn("上升", up["reason"])
        self.assertEqual(down["level"], "note", down)

    def test_second_pullup_makes_deletion_only_a_note(self):
        # 同一对网络上还有别的上拉顶着 —— 删一条只是变慢，不是不通
        g = mk({"U1": ("STM32F103C8T6", 8, "LQFP-8"),
                "R5": ("0402WGF4701TCE", 2, "R0402", "4.7kΩ"),
                "R7": ("0402WGF4701TCE", 2, "R0402", "4.7kΩ")},
               {"SDA1": [("R5", "1"), ("R7", "1"), ("U1", "3")],
                "3V3": [("R5", "2"), ("R7", "2")]})
        got = functional.i2c_guard(g, "R5", "remove")
        self.assertEqual(got["level"], "note", got)
        self.assertIn("R7", got["reason"])

    # ---- LED 矩阵 ----
    def test_deleting_a_matrix_pixel_is_hold(self):
        g = functional.matrix_guard(self.g, "LED1", "remove")
        self.assertIsNotNone(g)
        self.assertEqual(g["level"], "HOLD")
        self.assertIn("LED 矩阵", g["reason"])
        self.assertIn("固件", g["reason"])

    def test_plain_indicator_led_is_not_a_matrix_pixel(self):
        # 单颗指示灯（网名 LED_A）不是矩阵：把它当矩阵拦，等于所有 LED 都不能删
        self.assertIsNone(functional.matrix_guard(self.g, "LED9", "remove"))

    # ---- 中间档容值：1µF → 100nF ----
    def test_1uf_down_to_100n_down_an_order_of_magnitude_gets_a_note(self):
        # 1µF 常是 LDO 输出电容，正好卡在「储能 ≥4.7µF」阈值下面，以前一声不吭
        plan = edit.batch_revalue_plan(
            self.g, ["C9"], edit.parse_value("100nF", "capacitor"))
        self.assertTrue(plan["ok"])
        self.assertTrue(any("数量级" in n for n in plan["notes"]), plan["notes"])

    # ---- 单颗被拦的形状 ----
    def test_single_blocked_reason_is_a_list_with_before_and_after(self):
        # 以前单颗返回 blocked: True（布尔），界面按数组渲染 → 拦下卡片是空的、
        # 改前改后都是「—」，看着像工具坏了。现在和批量同一个形状。
        g = mk({"U1": ("STM32F103C8T6", 8, "LQFP-8"),
                "C1": ("CL21A226MAQNNNE", 2, "C0805", "22uF")},
               {"3V3": [("C1", "1"), ("U1", "1")], "GND": [("C1", "2")]})
        plan = edit.revalue_plan(g, "C1", edit.parse_value("1uF", "capacitor"))
        self.assertFalse(plan["ok"])
        self.assertIsInstance(plan["blocked"], list, "blocked 必须是数组")
        b = plan["blocked"][0]
        self.assertEqual(b["designator"], "C1")
        self.assertEqual(b["from"], "22uF")
        self.assertEqual(b["to"], "1uF")
        self.assertEqual(b["kind"], "bulk_cap")
        self.assertTrue(b["reason"])


class TestDecouplingCounts(unittest.TestCase):
    """去耦按「就近还剩几颗高频去耦」判，不是「这条轨上还有没有电容」。

    22µF 大电容会把 100nF 的缺失完全掩盖：轨上还有电容，判据就过，
    但 IC 电源脚边上只剩储能电容，纹波和瞬态响应已经变差了。
    """

    def _g(self, *caps):
        comps = {"U1": ("MCU", 2, "QFN")}
        nets = {"3V3": [("U1", "1")], "GND": [("U1", "2")]}
        for des, val in caps:
            comps[des] = ("C", 2, "C0402", val)
            nets["3V3"].append((des, "1"))
            nets["GND"].append((des, "2"))
        return mk(comps, nets)

    def test_bulk_cap_does_not_count_as_hf(self):
        from src.decide import functional as fn
        g = self._g(("C1", "100nF"), ("C2", "22uF"), ("C3", "100nF"))
        r = fn.decoupling_loss(g, "C1")
        self.assertEqual(r["hf_left"], ["C3"], "22µF 不该被算成高频去耦")
        self.assertEqual(r["level"], "HOLD")

    def test_last_hf_cap_says_none_left(self):
        from src.decide import functional as fn
        g = self._g(("C1", "100nF"), ("C2", "22uF"))
        r = fn.decoupling_loss(g, "C1")
        self.assertEqual(r["hf_left"], [])
        self.assertIn("一颗高频去耦都不剩", r["reason"])

    def test_removing_bulk_cap_is_not_a_decoupling_loss(self):
        # 删 22µF 是储能问题，不是「高频去耦少了」—— 不套用这条判据
        from src.decide import functional as fn
        g = self._g(("C1", "100nF"), ("C2", "22uF"))
        self.assertIsNone(fn.decoupling_loss(g, "C2"))


class TestDecouplingRadius(unittest.TestCase):
    """「就近」是距离，不是「同一条轨」。

    这一条最容易写成「这条轨上还有没有电容」——那样 22µF 一挂，
    删掉 IC 脚边唯一一颗 100nF 也判「还有电容，没事」。
    这里用显式坐标把三种情况钉住：门口一颗不剩 / 门口还有 / 本来就不在谁门口。
    """

    MIL = 39.3701          # 1 mm

    def _g(self):
        comps = {"U1": ("MCU", 2, "LQFP-48", ""), "U2": ("MCU", 2, "LQFP-48", ""),
                 "C1": ("C", 2, "C0402", "100nF"), "C2": ("C", 2, "C0402", "100nF"),
                 "C3": ("C", 2, "C0402", "22uF")}
        nets = {"3V3": [("U1", "1"), ("U2", "1"), ("C1", "1"), ("C2", "1"), ("C3", "1")],
                "GND": [("U1", "2"), ("U2", "2"), ("C1", "2"), ("C2", "2"), ("C3", "2")]}
        return mk(comps, nets)

    def test_last_cap_at_the_pin_is_reported(self):
        from src.decide import functional as fn
        g = self._g()
        # C1 贴在 U1.1 门口（1mm），C2 离 20mm，C3 是储能电容
        pos = {"U1": (0.0, 0.0), "U2": (1000.0, 0.0),
               "C1": (1 * self.MIL, 0.0), "C2": (20 * self.MIL, 0.0),
               "C3": (2 * self.MIL, 0.0)}
        r = fn.decoupling_loss(g, "C1", placements=pos)
        self.assertEqual(r["by"], "distance")
        self.assertIn("U1", r["lostFor"])
        self.assertIn("一颗高频去耦都不剩", r["reason"])
        self.assertIn("20 mm", r["reason"], "要说出最近的同类电容有多远，不能只说「不剩」")

    def test_cap_still_nearby_is_only_a_note(self):
        from src.decide import functional as fn
        g = self._g()
        pos = {"U1": (0.0, 0.0), "U2": (1000.0, 0.0),
               "C1": (1 * self.MIL, 0.0), "C2": (3 * self.MIL, 0.0),
               "C3": (2 * self.MIL, 0.0)}
        r = fn.decoupling_loss(g, "C1", placements=pos)
        self.assertNotIn("lostFor", r)
        self.assertEqual(r["leftNear"], ["C2"])
        self.assertIn("还剩", r["reason"])

    def test_far_away_cap_is_not_called_near_decoupling(self):
        from src.decide import functional as fn
        g = self._g()
        # 三颗都挤在远离两颗芯片的一角（U2 放到 127mm 外）
        pos = {"U1": (0.0, 0.0), "U2": (5000.0, 0.0),
               "C1": (30 * self.MIL, 0.0), "C2": (31 * self.MIL, 0.0),
               "C3": (32 * self.MIL, 0.0)}
        r = fn.decoupling_loss(g, "C1", placements=pos)
        self.assertNotIn("lostFor", r)
        self.assertIn("不算哪颗芯片的「就近」去耦", r["reason"])

    def test_without_pcb_coordinates_it_says_rail_not_distance(self):
        from src.decide import functional as fn
        g = self._g()
        r = fn.decoupling_loss(g, "C1", placements={})
        self.assertEqual(r["by"], "rail", "没有坐标时必须说清是按轨判的，不能假装算了距离")

    def test_batch_excludes_the_other_caps_being_deleted(self):
        from src.decide import functional as fn
        g = self._g()
        pos = {"U1": (0.0, 0.0), "U2": (1000.0, 0.0),
               "C1": (1 * self.MIL, 0.0), "C2": (2 * self.MIL, 0.0),
               "C3": (3 * self.MIL, 0.0)}
        # 同批删 C1 和 C2：C2 不能算成 C1 的备份
        r = fn.decoupling_loss(g, "C1", placements=pos, exclude={"C2"})
        self.assertIn("U1", r.get("lostFor") or [],
                      "同批要删的 C2 被当成余量了 —— 两颗互相当备份")


class TestDecouplingPadBasis(unittest.TestCase):
    """距离要按**焊盘最近边**算，不能按器件中心。

    LQFP-48 半宽就有 6 mm：贴在第 1 脚旁的 0402，中心到芯片中心已经 8~9 mm。
    按中心算会说「它本来就不在谁门口」，其实是这颗芯片唯一的就近去耦 ——
    这一条差的就是「删了没事」和「删了会抖」。
    """

    MIL = 39.3701

    def _g(self):
        comps = {"U1": ("MCU", 2, "LQFP-48", ""),
                 "C1": ("C", 2, "C0402", "100nF"),
                 "C2": ("C", 2, "C0402", "100nF")}
        nets = {"3V3": [("U1", "1"), ("C1", "1"), ("C2", "1")],
                "GND": [("U1", "2"), ("C1", "2"), ("C2", "2")]}
        return mk(comps, nets)

    def _pads(self):
        # U1 的 1 脚焊盘在原点、封装 500 mil 宽（≈12.7 mm）；
        # C1 的电源焊盘贴在它右边 2.3 mm 处 —— 中心距离却是 8.9 mm
        return {
            "U1": [{"num": "1", "x": 0.0, "y": 0.0, "w": 500.0, "h": 500.0, "net": "3V3"},
                   {"num": "2", "x": 0.0, "y": 600.0, "w": 500.0, "h": 500.0, "net": "GND"}],
            "C1": [{"num": "1", "x": 350.0, "y": 0.0, "w": 20.0, "h": 20.0, "net": "3V3"},
                   {"num": "2", "x": 350.0, "y": 50.0, "w": 20.0, "h": 20.0, "net": "GND"}],
            "C2": [{"num": "1", "x": 600.0, "y": 0.0, "w": 20.0, "h": 20.0, "net": "3V3"},
                   {"num": "2", "x": 600.0, "y": 50.0, "w": 20.0, "h": 20.0, "net": "GND"}],
        }

    def test_cap_at_pin_one_of_a_big_package_is_near(self):
        from src.decide import functional as fn
        r = fn.decoupling_loss(self._g(), "C1", pads=self._pads())
        self.assertEqual(r["basis"], "pad", "有焊盘时不该退回器件中心")
        self.assertIn("U1", r.get("lostFor") or [],
                      "贴在 1 脚旁 2.3 mm 的电容被当成「不在门口」—— 又按中心算了")
        self.assertIn("8.6 mm", r["reason"], "最近的同类电容 8.6 mm，要如实报出来")

    def test_same_layout_by_center_is_not_called_near(self):
        from src.decide import functional as fn
        # 同一套坐标、只给器件中心：中心 8.9 mm > 8 mm，只能说「不算谁的」
        pos = {"U1": (0.0, 0.0), "C1": (350.0, 0.0), "C2": (600.0, 0.0)}
        r = fn.decoupling_loss(self._g(), "C1", placements=pos)
        self.assertEqual(r["basis"], "center", "没有焊盘要写清是按中心算的")
        self.assertIn("不算哪颗芯片的「就近」去耦", r["reason"])
        self.assertIn("器件到器件", r["reason"], "按中心算就得说清是器件中心到中心")

    def test_pads_missing_for_the_part_falls_back_to_center(self):
        from src.decide import functional as fn
        pads = self._pads()
        pads.pop("C1")                      # 这颗焊盘没解析出来
        pos = {"U1": (0.0, 0.0), "C1": (1 * self.MIL, 0.0), "C2": (2 * self.MIL, 0.0)}
        r = fn.decoupling_loss(self._g(), "C1", pads=pads, placements=pos)
        self.assertEqual(r["basis"], "center", "焊盘缺一颗时不能拿别的口径冒充")
        self.assertEqual(r["by"], "distance")


class TestOddFootprint(unittest.TestCase):
    """异形封装只能按「贴片 / 插件」粗判 —— 但粗判本身不能判错。

    连接器的封装名五花八门（USB-C-SMD_TYPE-C-16PIN、HDR-TH_4P-P2.54-V），
    判反了就会出现「说所有贴片电容，圈出一排排针」这种一眼假的结果。
    """

    def test_usb_c_smd_counts_as_smd(self):
        from src.decide.selector import _pkg_match
        self.assertTrue(_pkg_match("USB-C-SMD_TYPE-C-16PIN", {"mount": "SMD"}))
        self.assertFalse(_pkg_match("USB-C-SMD_TYPE-C-16PIN", {"mount": "TH"}))

    def test_header_th_counts_as_th(self):
        from src.decide.selector import _pkg_match
        self.assertTrue(_pkg_match("HDR-TH_4P-P2.54-V", {"mount": "TH"}))
        self.assertFalse(_pkg_match("HDR-TH_4P-P2.54-V", {"mount": "SMD"}))

    def test_dip_counts_as_through_hole(self):
        from src.decide.selector import _pkg_match
        self.assertTrue(_pkg_match("DIP-8_L9.4-W6.4-P2.54", {"mount": "TH"}))

    def test_chip_package_without_smd_letters_is_still_smd(self):
        # C0402 / LQFP-48 名字里没有 SMD，但都是贴片 —— 反判会导致筛空
        from src.decide.selector import _pkg_match
        for fp in ("C0402", "R0603", "LQFP-48_L7.0-W7.0-P0.50-LS9.0-BL"):
            self.assertTrue(_pkg_match(fp, {"mount": "SMD"}), fp)

    def test_unknown_footprint_is_not_counted_in(self):
        # 封装名读不出来时按不匹配 —— 宁可少圈，不能把没核过的算进来
        from src.decide.selector import _pkg_match
        self.assertFalse(_pkg_match("", {"mount": "SMD"}))
        self.assertFalse(_pkg_match("UNKNOWN", {"mount": "TH"}))
