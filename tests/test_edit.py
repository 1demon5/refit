"""增 / 删 / 改值 的纯图推演测试（不读工程文件，构造最小图）。

这一层不碰磁盘：判据是纯函数，输入一张图、输出一份计划与判定依据。
工程解析、PCB 走线、界面渲染都在别的层测，这里只钉住「算得对不对」。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.decide import edit  # noqa: E402


def mk(components: dict, nets: dict) -> dict:
    """按 (位号, 脚号) 拼一张最小图。components: {位号: (型号, 脚数, 封装)}"""
    g = {"components": {}, "pins": {}, "nets": {}}
    for des, (part, n, fp) in components.items():
        g["components"][des] = {
            "designator": des, "manufacturerPart": part, "footprintName": fp,
            "pinCount": n, "pins": [str(i) for i in range(1, n + 1)], "value": "",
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


class TestDelete(unittest.TestCase):
    def test_member_survives_go_case(self):
        # R1 挂在 V33 与 GND 上，两边删完都还剩 ≥2 个成员 → 干净删除，不留悬空
        g = mk({"R1": ("X", 2, "R0402"), "U1": ("MCU", 2, "QFN"), "U2": ("IC", 2, "SOP")},
               {"V33": [("R1", 1), ("U1", 1), ("U2", 1)],
                "GND": [("R1", 2), ("U1", 2), ("U2", 2)]})
        p = edit.delete_plan(g, "R1")
        self.assertTrue(p["ok"])
        self.assertEqual([a["kind"] for a in p["affected"]], ["ok", "ok"])
        self.assertEqual(p["danglingNets"], [])
        self.assertEqual(p["critical"], "")

    def test_series_part_suggests_short(self):
        # R5 串在 A 与 B 之间，两侧各只剩一个焊盘 → 应该建议短接，而不是只报两条悬空
        g = mk({"R5": ("X", 2, "R0402"), "J1": ("CONN", 2, "HDR"), "J2": ("CONN", 2, "HDR")},
               {"A": [("R5", 1), ("J1", 1)], "B": [("R5", 2), ("J2", 1)]})
        p = edit.delete_plan(g, "R5")
        self.assertEqual(p["danglingNets"], ["A", "B"])
        self.assertTrue(any("短接" in n for n in p["notes"]), p["notes"])

    def test_private_net_disappears(self):
        # LED 的阳极只接它自己 → 删掉后整条网络消失，不算悬空
        g = mk({"D1": ("LED", 2, "LED0603"), "R1": ("X", 2, "R0402"), "R2": ("X", 2, "R0402")},
               {"N_LED": [("D1", 1)], "GND": [("D1", 2), ("R1", 2), ("R2", 2)]})
        p = edit.delete_plan(g, "D1")
        self.assertEqual(p["goneNets"], ["N_LED"])
        self.assertEqual(p["danglingNets"], [])
        self.assertEqual(p["affected"][0]["kind"], "gone")

    def test_mcu_is_blocked(self):
        g = mk({"U1": ("MCU", 48, "LQFP48"), "R1": ("X", 2, "R0402")},
               {"V33": [("U1", 1), ("R1", 1)]})
        p = edit.delete_plan(g, "U1")
        self.assertTrue(p["blocks"])
        self.assertIn("主控", p["blocks"][0])

    def test_big_ic_below_mcu_is_not_blocked(self):
        # 48 脚主控在场时，28 脚的驱动 IC 不算主控：只能 HOLD，不能拒
        g = mk({"U1": ("MCU", 48, "LQFP48"), "U2": ("DRV", 28, "SOP28")},
               {"V33": [("U1", 1), ("U2", 1)], "GND": [("U1", 2), ("U2", 2)]})
        p = edit.delete_plan(g, "U2")
        self.assertFalse(p["blocks"])
        self.assertIn("IC", p["critical"])

    def test_missing_designator(self):
        g = mk({"R1": ("X", 2, "R0402")}, {})
        p = edit.delete_plan(g, "R9")
        self.assertFalse(p["ok"])
        self.assertIn("R9", p["error"])

    def test_apply_delete_removes_pins_and_empty_nets(self):
        g = mk({"D1": ("LED", 2, "LED0603"), "R1": ("X", 2, "R0402")},
               {"N_LED": [("D1", 1)], "GND": [("D1", 2), ("R1", 2)]})
        a = edit.apply_delete(g, "D1")
        self.assertNotIn("D1", a["components"])
        self.assertNotIn("D1.1", a["pins"])
        self.assertNotIn("N_LED", a["nets"], "只连它的网络应整条消失")
        self.assertEqual(len(a["nets"]["GND"]), 1)
        self.assertIn("GND", g["nets"], "原图不能被改")


class TestValueParse(unittest.TestCase):
    def test_footprint_is_not_a_value(self):
        self.assertIsNone(edit.parse_value("封装用 0402", "resistor"))

    def test_resistor_label_gets_ohm(self):
        self.assertEqual(edit.parse_value("10k", "resistor")["label"], "10kΩ")

    def test_infix_form(self):
        v = edit.parse_value("4k7", "resistor")
        self.assertAlmostEqual(v["si"], 4700)

    def test_capacitor_units(self):
        self.assertAlmostEqual(edit.parse_value("100nF", "capacitor")["si"], 1e-7)
        self.assertAlmostEqual(edit.parse_value("22pF", "capacitor")["si"], 22e-12)

    def test_kind_from_text(self):
        self.assertEqual(edit.kind_of("加一个去耦电容"), "capacitor")
        self.assertEqual(edit.kind_of("串一颗磁珠"), "inductor")
        self.assertIsNone(edit.kind_of("把 U1 换成 GD32"))


class TestAdd(unittest.TestCase):
    def setUp(self):
        self.g = mk({"U1": ("MCU", 4, "QFN"), "R1": ("X", 2, "R0402")},
                    {"PA0": [("U1", 1), ("R1", 1)], "V33": [("U1", 2), ("R1", 2)]})

    def test_designator_takes_smallest_free(self):
        p = edit.add_plan(self.g, {"kind": "resistor",
                                   "anchors": [{"net": "PA0", "how": "网络名"},
                                               {"net": "V33", "how": "网络名"}]})
        self.assertTrue(p["ok"])
        self.assertEqual(p["designator"], "R2")
        self.assertEqual(p["footprint"], "R0402", "封装沿用板上同类器件")

    def test_missing_anchor_asks(self):
        p = edit.add_plan(self.g, {"kind": "resistor",
                                   "anchors": [{"net": "PA0", "how": "网络名"}]})
        self.assertFalse(p["ok"])
        self.assertTrue(any("接入点" in m for m in p["missing"]))

    def test_unknown_net_is_rejected(self):
        p = edit.add_plan(self.g, {"kind": "resistor",
                                   "anchors": [{"net": "PA0", "how": "x"},
                                               {"net": "NOPE", "how": "y"}]})
        self.assertFalse(p["ok"])
        self.assertTrue(any("NOPE" in m for m in p["missing"]))

    def test_pullup_reports_leakage(self):
        p = edit.add_plan(self.g, {"kind": "resistor",
                                   "value": edit.parse_value("10k", "resistor"),
                                   "anchors": [{"net": "PA0", "how": "x"},
                                               {"net": "V33", "how": "y"}]})
        self.assertTrue(any("mA" in n for n in p["notes"]), p["notes"])

    def test_apply_add_writes_pins_and_nets(self):
        p = edit.add_plan(self.g, {"kind": "resistor",
                                   "anchors": [{"net": "PA0", "how": "x"},
                                               {"net": "V33", "how": "y"}]})
        a = edit.apply_add(self.g, p)
        self.assertIn(p["designator"], a["components"])
        self.assertEqual(len(a["nets"]["PA0"]), 3)   # 原有 2 个 + 新器件
        self.assertNotIn(p["designator"], self.g["components"])


class TestAddAnchors(unittest.TestCase):
    def setUp(self):
        self.g = mk({"U1": ("MCU", 4, "QFN")}, {"KEY": [("U1", 1)], "3V3": [("U1", 2), ("U1", 3)]})
        self.g["pins"]["U1.1"]["pinName"] = "PA0/WKUP"

    def test_pin_ref_beats_net_name(self):
        r = edit.resolve_anchors("在 U1 的 PA0 上加一个 10k 电阻到 3V3", self.g)
        self.assertEqual([a["net"] for a in r["anchors"]], ["KEY", "3V3"])
        self.assertEqual(r["anchors"][1]["how"], "网络名")

    def test_anchor_order_follows_text(self):
        # 「从 A 到 B」的第 1 脚应该是 A —— 顺序由句子决定，不是字典顺序
        r = edit.resolve_anchors("从 3V3 到 GND 加个电容", mk(
            {"U1": ("MCU", 2, "QFN")}, {"3V3": [("U1", 1)], "GND": [("U1", 2)]}))
        self.assertEqual([a["net"] for a in r["anchors"]], ["3V3", "GND"])

    def test_unknown_pin_is_reported(self):
        r = edit.resolve_anchors("在 U1 的 PB9 上加个电容", self.g)
        self.assertEqual(r["anchors"], [])
        self.assertIn("U1.PB9", r["unknown"])


class TestAnchorFallback(unittest.TestCase):
    """接入点的四种「话没说完」：电源别名、并接参照、去耦地端、类型推断。

    这一组钉的都是一件事：**猜出来的部分必须在理由里写清是猜的**，
    猜不出就列出来问，绝不闷头拿一个默认值把活干完。
    """

    def setUp(self):
        self.g = mk(
            {"U1": ("MCU", 4, "QFN"), "C2": ("CAP", 2, "C0402"), "R1": ("RES", 2, "R0402")},
            {"3V3": [("U1", 1), ("C2", 1)], "5V": [("U1", 2)],
             "GND": [("U1", 3), ("C2", 2), ("R1", 2)], "SIG": [("U1", 4), ("R1", 1)]})

    def test_rail_alias_lands_when_unique(self):
        # 说 VCC，板上叫 3V3：同类电源轨只有一条时才敢落，并写明「按 3V3 认」
        r = edit.resolve_anchors("在 VCC 和 GND 之间加个 100nF", self.g, "capacitor")
        self.assertEqual([a["net"] for a in r["anchors"]], ["3V3", "GND"])
        self.assertIn("VCC→3V3", r["anchors"][0]["how"])

    def test_rail_alias_does_not_pick_among_two(self):
        # 板上有 3V3 和 3V3A 两条同类轨：不猜，直接问接哪条
        g = mk({"U1": ("MCU", 3, "QFN")},
               {"3V3": [("U1", 1)], "3V3A": [("U1", 2)], "GND": [("U1", 3)]})
        r = edit.resolve_anchors("在 VCC 和 GND 之间加个 100nF", g, "capacitor")
        self.assertEqual([a["net"] for a in r["anchors"]], ["GND"])
        self.assertTrue(any("VCC" in u for u in r["unknown"]), r["unknown"])

    def test_near_reference_derives_its_two_nets(self):
        # 「在 C2 旁边」= 与 C2 并接，接入点就是 C2 的两条网络
        r = edit.resolve_anchors("在 C2 旁边加一个 100nF", self.g, "capacitor")
        self.assertEqual([a["net"] for a in r["anchors"]], ["3V3", "GND"])
        self.assertTrue(all(a["kind"] == "near" for a in r["anchors"]))

    def test_near_reference_only_for_same_kind(self):
        # 在电容旁边加电阻 = 另一个电路，不能按并接推
        r = edit.resolve_anchors("在 C2 旁边加一个 10k 电阻", self.g, "resistor")
        self.assertEqual(r["anchors"], [])

    def test_decoupling_fills_the_ground_end(self):
        r = edit.resolve_anchors("给 5V 加个 100nF", self.g, "capacitor")
        self.assertEqual([a["net"] for a in r["anchors"]], ["5V", "GND"])
        self.assertEqual(r["anchors"][1]["kind"], "gnd")

    def test_two_grounds_are_not_guessed(self):
        g = mk({"U1": ("MCU", 4, "QFN")},
               {"5V": [("U1", 1)], "GND": [("U1", 2)], "AGND": [("U1", 3)]})
        r = edit.resolve_anchors("给 5V 加个 100nF", g, "capacitor")
        self.assertEqual([a["net"] for a in r["anchors"]], ["5V"])
        self.assertTrue(any("AGND" in u and "GND" in u for u in r["unknown"]), r["unknown"])

    def test_kind_from_value(self):
        self.assertEqual(edit.kind_from_value(edit.parse_value("100nF")), "capacitor")
        self.assertEqual(edit.kind_from_value(edit.parse_value("4u7")), "capacitor")
        self.assertEqual(edit.kind_from_value(edit.parse_value("10k")), "resistor")
        self.assertEqual(edit.kind_from_value(edit.parse_value("10R")), "resistor")
        self.assertIsNone(edit.kind_from_value(edit.parse_value("0402")))

    def test_inferred_kind_is_marked_in_the_plan(self):
        p = edit.add_plan(self.g, {"kind": "capacitor", "value": edit.parse_value("100nF", "capacitor"),
                                   "anchors": edit.resolve_anchors("给 5V 加个 100nF", self.g,
                                                                   "capacitor")["anchors"]})
        self.assertTrue(p["ok"], p.get("missing"))
        self.assertTrue(any("去耦惯例" in n for n in p["notes"]), p["notes"])


class TestRevalue(unittest.TestCase):
    def test_resistor_value(self):
        g = mk({"R5": ("X", 2, "R0402")}, {})
        g["components"]["R5"]["value"] = "4.7kΩ"
        p = edit.revalue_plan(g, "R5", edit.parse_value("10k", "resistor"))
        self.assertTrue(p["ok"])
        self.assertEqual(p["to"], "10kΩ")
        self.assertEqual(p["eco"][0]["action"], "revalue")

    def test_same_value_is_a_noop_not_a_go(self):
        # 「把 C4 改成 1uF」而它本来就是 1uF：判定对、清单空 = 人照着做发现无事可做。
        # 这不是"改"，得当成空操作说清楚，而且写回时不许产出任何文件。
        g = mk({"C4": ("X", 2, "C0402")}, {})
        g["components"]["C4"]["value"] = "1uF"
        p = edit.revalue_plan(g, "C4", edit.parse_value("1uF", "capacitor"))
        self.assertFalse(p["ok"])
        self.assertTrue(p.get("noop"), p)
        self.assertIn("不用改", p["error"])

    def test_ic_refused(self):
        g = mk({"U1": ("CH32", 48, "LQFP48")}, {})
        p = edit.revalue_plan(g, "U1", edit.parse_value("10k", "resistor"))
        self.assertFalse(p["ok"])
        self.assertTrue(p.get("blocked"))


class TestQuery(unittest.TestCase):
    def setUp(self):
        self.g = mk({"U1": ("MCU", 2, "QFN"), "R1": ("X", 2, "R0402")},
                    {"KEY": [("U1", 1), ("R1", 1)], "GND": [("U1", 2), ("R1", 2)]})

    def test_query_part_lists_peers(self):
        q = edit.query_part(self.g, "U1")
        self.assertTrue(q["ok"])
        self.assertEqual(q["usedPins"], 2)
        self.assertEqual(q["rows"][0]["peers"], ["R1.1"])

    def test_query_net_lists_parts(self):
        q = edit.query_net(self.g, "KEY")
        self.assertTrue(q["ok"])
        self.assertEqual(q["count"], 2)
        self.assertEqual([p["designator"] for p in q["parts"]], ["R1", "U1"])

    def test_query_missing_net_suggests(self):
        q = edit.query_net(self.g, "KE")
        self.assertFalse(q["ok"])
        self.assertEqual(q["similar"], ["KEY"])


if __name__ == "__main__":
    unittest.main()


class TestPullupCurrentWording(unittest.TestCase):
    """上拉电流的措辞。说错一个词，电池板功耗会被夸大几个数量级：
    「持续灌 0.33mA」和「按下时才有 0.33mA」差着一整个待机预算。
    """

    def test_button_to_ground_makes_it_a_pressed_only_load(self):
        g = mk({"U1": ("MCU", 2, "QFN"), "SW1": ("TS-1088", 2, "SW")},
               {"3V3": [("U1", 1)], "GND": [("U1", 2), ("SW1", 2)],
                "KEY": [("U1", 1), ("SW1", 1)]})
        g["pins"]["U1.1"]["pinName"] = "PA0"
        p = edit.add_plan(g, {
            "kind": "resistor", "value": edit.parse_value("10k", "resistor"),
            "anchors": [{"net": "3V3", "how": "网络名", "kind": "net"},
                        {"net": "KEY", "how": "网络名", "kind": "net"}]})
        joined = " ".join(p["notes"])
        self.assertIn("按下时才有", joined)
        self.assertNotIn("静态功耗估", joined.replace("不要按静态功耗估", ""))

    def test_no_button_keeps_the_worst_case_wording(self):
        # 纯信号网（没有按键到地）：不能写「按下时才有」，那是把持续负载说小了
        g = mk({"U1": ("MCU", 2, "QFN"), "R9": ("X", 2, "R0402")},
               {"3V3": [("U1", 1)], "GND": [("U1", 2)], "SIG": [("U1", 1), ("R9", 1)]})
        p = edit.add_plan(g, {
            "kind": "resistor", "value": edit.parse_value("10k", "resistor"),
            "anchors": [{"net": "3V3", "how": "网络名", "kind": "net"},
                        {"net": "SIG", "how": "网络名", "kind": "net"}]})
        joined = " ".join(p["notes"])
        self.assertIn("最坏灌", joined)
        self.assertNotIn("按下时才有", joined)
