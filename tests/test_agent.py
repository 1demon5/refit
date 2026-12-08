"""src/agent 的单元测试（标准库 unittest，零第三方依赖）。

    python -m unittest discover -s tests -v

不要求 EDA 客户端，不要求本机 LCEDA 工程目录：
用的都是仓库自带的证据图与夹具工程，克隆下来就能跑。
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.agent import intent, parts, sandbox  # noqa: E402
from src.agent import pipeline  # noqa: E402

GRAPH_C = ROOT / "evidence" / "case-c" / "g_before.json"
CASE_E = ROOT / "fixtures" / "REFITCaseE"


class TestIntent(unittest.TestCase):
    def test_swap_basic(self):
        r = intent.parse("把 U3 换成 TP4056")
        self.assertTrue(r["ok"])
        self.assertEqual(r["action"], "swap")
        self.assertEqual(r["designator"], "U3")
        self.assertEqual(r["target"], "TP4056")

    def test_swap_with_source_hint(self):
        r = intent.parse("U1 从 CH32V203C8T6 换成 GD32E230C8T6")
        self.assertTrue(r["ok"])
        self.assertEqual(r["target"], "GD32E230C8T6")
        self.assertEqual(r["source_hint"], "CH32V203C8T6")

    def test_role_word_needs_no_designator(self):
        r = intent.parse("帮我把主控换成 GD32F303")
        self.assertTrue(r["ok"])
        self.assertIsNone(r["designator"])
        self.assertEqual(r["role"], "mcu")

    def test_lock_clause(self):
        r = intent.parse("把主控换成 GD32F303，别动调试口")
        self.assertIn("调试口", r["locks"])

    def test_missing_target_is_reported_not_guessed(self):
        r = intent.parse("把 U3 换掉")
        self.assertFalse(r["ok"])
        self.assertTrue(any("型号" in m for m in r["missing"]))
        self.assertIsNone(r["target"])

    def test_unknown_action(self):
        r = intent.parse("这块板怎么样")
        self.assertFalse(r["ok"])
        self.assertEqual(r["action"], "unknown")

    def test_audit_needs_no_designator(self):
        r = intent.parse("检查一下这块板")
        self.assertTrue(r["ok"])
        self.assertEqual(r["action"], "audit")

    def test_resolve_locks_maps_words_to_nets(self):
        nets = ["N_SWDIO", "N_SWCLK", "N_RST", "N_LED", "V33", "GND"]
        out = intent.resolve_locks(["调试口"], nets)
        self.assertIn("N_SWDIO", out)
        self.assertIn("N_SWCLK", out)
        self.assertNotIn("N_LED", out)


class TestParts(unittest.TestCase):
    def test_lookup_ignores_case_and_parens(self):
        db = parts.load()
        self.assertIsNotNone(parts.lookup(db, "gd32e230c8t6"))
        self.assertIsNotNone(parts.lookup(db, "GD32E230C8T6(TR)"))

    def test_unknown_part_returns_none(self):
        db = parts.load()
        self.assertIsNone(parts.lookup(db, "NOT-A-REAL-PART-99"))

    def test_suggest_only_same_footprint(self):
        db = parts.load()
        cands = parts.suggest(db, "LQFP-48_L7.0-W7.0-P0.50-LS9.0-BL")
        self.assertGreaterEqual(len(cands), 3)
        for c in cands:
            self.assertEqual(c["footprint"], "LQFP-48_L7.0-W7.0-P0.50-LS9.0-BL")

    def test_pins_file_csv(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "p.csv"
            f.write_text("脚号,脚名\n1,VDD\n2,GND\n3,PA0\n", encoding="utf-8")
            e = parts.from_pins_file(f, "X1")
            self.assertEqual(len(e["pins"]), 3)
            self.assertEqual(e["pins"][0], {"n": "1", "name": "VDD"})
            self.assertTrue(e["verified"])

    def test_pins_file_json_map(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "p.json"
            f.write_text(json.dumps({"1": "VDD", "2": "GND"}), encoding="utf-8")
            e = parts.from_pins_file(f, "X1")
            self.assertEqual(len(e["pins"]), 2)

    def test_assume_same_is_marked_unverified(self):
        src = [{"n": "1", "name": "VDD"}, {"n": "2", "name": "GND"}]
        e = parts.assume_same(src, "X1", footprint="SOP-8")
        self.assertFalse(e["verified"])
        self.assertEqual(len(e["pins"]), 2)


class TestSandbox(unittest.TestCase):
    def setUp(self):
        self.graph = json.loads(GRAPH_C.read_text(encoding="utf-8"))
        self.db = parts.load()
        self.tgt = parts.lookup(self.db, "GD32E230C8T6")
        from src.decide import pinmap, remap
        src_pins = [{"n": str(p["pinNumber"]), "name": p.get("pinName") or ""}
                    for p in self.graph["pins"].values() if p["designator"] == "U1"]
        self.plan = remap.make_plan(
            self.graph, "U1", self.tgt["pins"],
            source_footprint=self.graph["components"]["U1"]["footprintName"],
            target_footprint=self.tgt["footprint"])
        self.after = sandbox.apply_plan(self.graph, "U1", self.plan["plan"], self.tgt)
        self._pinmap = pinmap

    def test_part_number_replaced(self):
        self.assertEqual(self.after["components"]["U1"]["manufacturerPart"], "GD32E230C8T6")

    def test_original_graph_not_mutated(self):
        self.assertEqual(self.graph["components"]["U1"]["manufacturerPart"], "CH32V203C8T6")
        self.assertNotIn("refit", self.graph["components"]["U1"])

    def test_power_pins_reallocated(self):
        v33 = [c for c in self.after["nets"]["V33"] if c["designator"] == "U1"]
        gnd = [c for c in self.after["nets"]["GND"] if c["designator"] == "U1"]
        self.assertEqual(len(v33), 4)   # 5 个 VDD 脚 → 4 个
        self.assertEqual(len(gnd), 3)   # 4 个 VSS 脚 → 3 个

    def test_dropped_pins_recorded(self):
        dropped = sorted(d["pin"] for d in self.plan["dropped"])
        self.assertEqual(dropped, ["35", "36"])

    def test_no_out_of_scope_change(self):
        d = sandbox.diff_outside(self.graph, self.after, "U1")
        self.assertTrue(d["ok"], d["changed"])

    def test_net_count_unchanged(self):
        self.assertEqual(len(self.after["nets"]), len(self.graph["nets"]))

    def test_dangling_ignores_preexisting_single_member_nets(self):
        # 造一个原设计就存在的单成员网：不是本次改版造成的，不许报
        g = json.loads(json.dumps(self.graph))
        g["nets"]["N_TESTPOINT"] = [{"designator": "U1", "pinNumber": "40", "pinName": "PA11"}]
        after = sandbox.apply_plan(g, "U1", self.plan["plan"], self.tgt)
        names = {d["net"] for d in sandbox.dangling(g, after)}
        self.assertNotIn("N_TESTPOINT", names)


class TestPipeline(unittest.TestCase):
    def test_swap_go_on_real_graph(self):
        r = pipeline.run("把 U1 换成 GD32E230C8T6", str(GRAPH_C))
        self.assertEqual(r.verdict, "GO", r.verdict_why)
        self.assertEqual(len(r.ctx["plan"]["plan"]), 7)
        # 非被换器件成员零变化，是 GO 的前提
        self.assertTrue(r.ctx["diff"]["ok"])

    def test_footprint_gate_refuses(self):
        r = pipeline.run("把 J1 换成 CH32V203C8T6", str(CASE_E))
        self.assertEqual(r.verdict, "REFUSE")
        self.assertTrue(any("封装不同" in w for w in r.verdict_why))

    def test_unknown_part_needs_info_not_guess(self):
        r = pipeline.run("把 U1 换成 STM32F407VGT6", str(GRAPH_C))
        self.assertEqual(r.verdict, "NEED_INFO")
        # 必须给出同封装候选，而不是自己编引脚表
        self.assertTrue(r.ctx.get("suggest"))

    def test_missing_target_needs_info(self):
        r = pipeline.run("把 U1 换掉", str(GRAPH_C))
        self.assertEqual(r.verdict, "NEED_INFO")

    def test_audit_mode_does_not_swap(self):
        r = pipeline.run("检查一下这块板", str(GRAPH_C))
        self.assertIn(r.verdict, {"GO", "HOLD"})
        keys = [s["key"] for s in r.steps]
        self.assertIn("ledger", keys)
        self.assertNotIn("plan", keys)

    def test_verified_target_goes_go(self):
        r = pipeline.run("把 U1 换成 GD32E230C8T6", str(GRAPH_C))
        self.assertNotEqual(r.verdict, "HOLD")

    def test_unverified_target_downgrades_to_hold(self):
        # 库外型号 + 用户自己断言脚位一致 → 只能出 HOLD，不能出 GO
        r = pipeline.run("把 U1 换成 ABC1234", str(GRAPH_C), assume_same=True)
        self.assertEqual(r.verdict, "HOLD")
        self.assertTrue(any("未核验" in w for w in r.verdict_why))

    def test_library_part_beats_assume_flag(self):
        # 库里有权威引脚表时，以库为准，不因为 --assume 降级
        r = pipeline.run("把 U1 换成 GD32E230C8T6", str(GRAPH_C), assume_same=True)
        self.assertEqual(r.verdict, "GO")


if __name__ == "__main__":
    unittest.main()
