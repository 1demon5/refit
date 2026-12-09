"""约束账本：把「不可动的东西」落盘，改版后逐条对。

为什么单独测这一层：账本是绿档里最容易被误读的一条判据 ——
「网表 diff 说没变」不等于「语义没问题」，账本管的正是后者。
这里钉住两件事：**该建的条目建出来了**、**违反了必须报**。
"""

from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.constraints import ledger  # noqa: E402


def mk() -> dict:
    g = {"components": {}, "pins": {}, "nets": {}}
    comps = {"U1": 48, "C1": 2, "C2": 2, "R1": 2, "Y1": 2, "J1": 4}
    for des, n in comps.items():
        g["components"][des] = {"designator": des, "pinCount": n,
                                "pins": [str(i) for i in range(1, n + 1)]}
        for i in range(1, n + 1):
            g["pins"][f"{des}.{i}"] = {"designator": des, "pinNumber": str(i),
                                       "pinName": "", "net": ""}
    nets = {
        "3V3": [("U1", 1), ("R1", 1)],
        "GND": [("U1", 2), ("C1", 2), ("C2", 2), ("Y1", 2)],
        "N_RST": [("U1", 3), ("R1", 2)],
        "N_SWDIO": [("U1", 4)],
        "USB_DP": [("U1", 5), ("J1", 1)],
        "USB_DN": [("U1", 6), ("J1", 2)],
        "XTAL_IN": [("U1", 7), ("Y1", 1), ("C1", 1)],
        "XTAL_OUT": [("U1", 8), ("C2", 1)],
    }
    g["pins"]["U1.1"]["pinName"] = "VDD"
    g["pins"]["U1.2"]["pinName"] = "VSS"
    for net, ms in nets.items():
        g["nets"][net] = [{"designator": d, "pinNumber": str(p), "net": net} for d, p in ms]
        for d, p in ms:
            g["pins"][f"{d}.{p}"]["net"] = net
    return g


def _text(r: dict) -> str:
    """违规项是结构化 dict（id / kind / nets / reasons），比对时拼成一行看。"""
    return " ".join(" ".join(v["nets"]) + " " + " ".join(v["reasons"])
                    for v in r["violations"])


class TestLedger(unittest.TestCase):
    def test_builds_the_five_kinds(self):
        led = ledger.build(mk())
        kinds = {c["kind"] for c in led["constraints"]}
        self.assertTrue({"diff_pair", "debug_if", "crystal", "rail", "locked"} <= kinds, kinds)
        ids = [c["id"] for c in led["constraints"]]
        self.assertEqual(ids, sorted(set(ids)), "编号不能重复")

    def test_clean_graph_has_no_violation(self):
        g = mk()
        r = ledger.check(ledger.build(g), g, "U1")
        self.assertTrue(r["ok"], r["violations"])

    def test_losing_a_reset_pullup_is_caught(self):
        # 改完 N_RST 上少了 R1.2：网表 diff 只报「少一个成员」，账本报「锁定网被动了」
        g = mk()
        led = ledger.build(g)
        after = copy.deepcopy(g)
        after["nets"]["N_RST"] = [m for m in after["nets"]["N_RST"]
                                  if m["designator"] != "R1"]
        r = ledger.check(led, after, "U1")
        self.assertFalse(r["ok"])
        self.assertIn("N_RST", _text(r), r["violations"])

    def test_crystal_losing_its_cap_is_caught(self):
        g = mk()
        led = ledger.build(g)
        after = copy.deepcopy(g)
        after["nets"]["XTAL_IN"] = [m for m in after["nets"]["XTAL_IN"]
                                    if m["designator"] != "C1"]
        r = ledger.check(led, after, "U1")
        self.assertFalse(r["ok"])
        self.assertIn("XTAL_IN", _text(r), r["violations"])

    def test_net_disappearing_is_caught(self):
        g = mk()
        led = ledger.build(g)
        after = copy.deepcopy(g)
        del after["nets"]["N_SWDIO"]
        r = ledger.check(led, after, "U1")
        self.assertFalse(r["ok"])
        self.assertIn("N_SWDIO", _text(r), r["violations"])


if __name__ == "__main__":
    unittest.main()
