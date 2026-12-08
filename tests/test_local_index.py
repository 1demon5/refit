"""本机工程索引 + 内核识别 + ECO 摘要的单元测试。

重点不是覆盖率，是钉住几条纪律：
- 引脚表只从工程文件里抄，宁可没有也不猜
- 同名但引脚表对不上的型号整条剔掉
- 公开静态站不掺别人机器上的料
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.agent import libscan, parts
from src.decide import core

ROOT = Path(__file__).resolve().parents[1]
P4 = ROOT / "samples" / "official-4layer" / "board" / "rev3-4layer"


class TestFindProjects(unittest.TestCase):
    def test_finds_sample_projects(self):
        got = libscan.find_projects(ROOT / "samples")
        self.assertGreaterEqual(len(got), 2)
        names = " ".join(str(p) for p in got).lower()
        self.assertIn("4layer", names)

    def test_single_eprj_file(self):
        p = next((ROOT / "samples").rglob("*.eprj3"), None)
        self.assertIsNotNone(p, "样本里应该有 .eprj3")
        self.assertEqual(libscan.find_projects(p), [p])

    def test_missing_dir(self):
        self.assertEqual(libscan.find_projects("Z:/no/such/dir"), [])


class TestExtract(unittest.TestCase):
    def test_reads_real_mcu_pinout(self):
        got = libscan.extract_project(P4)
        hit = got.get("CH32V203C8T6")
        self.assertIsNotNone(hit, "官方四层板里的 U1 应该被收进来")
        self.assertEqual(len(hit["pins"]), 48)
        self.assertEqual(hit["pins"][0], {"n": "1", "name": "VBAT"})
        self.assertIn("LQFP-48", hit["footprint"])

    def test_rejects_two_pin_parts(self):
        rejected: dict = {}
        libscan.extract_project(P4, rejected)
        # 0402 电阻是 2 脚，换型没有意义，必须拒
        self.assertTrue(rejected, "应该有被拒的料")
        self.assertTrue(any("脚数太少" in v for v in rejected.values()))

    def test_usable_rules(self):
        # 返回空串 = 能用；返回非空 = 拒收理由
        self.assertEqual(libscan._usable(
            [{"n": "1", "name": "VDD"}, {"n": "2", "name": "GND"},
             {"n": "3", "name": "PA0"}, {"n": "4", "name": "PA1"}]), "")
        self.assertIn("脚数太少", libscan._usable([{"n": "1", "name": "A"},
                                                  {"n": "2", "name": "B"}]))
        self.assertIn("脚号重复", libscan._usable(
            [{"n": "1", "name": "A"}, {"n": "1", "name": "B"},
             {"n": "3", "name": "C"}, {"n": "4", "name": "D"}]))
        # 脚名就是脚号 → 符号里没填引脚名，拿不到功能信息
        self.assertIn("脚名不全", libscan._usable(
            [{"n": str(i), "name": str(i)} for i in range(1, 6)]))


class TestMerge(unittest.TestCase):
    def _e(self, name, pins, frm="a"):
        return {"name": name, "pins": pins, "footprint": "", "lcsc": "",
                "from": frm, "hits": 1}

    def test_hits_accumulate(self):
        db: dict = {}
        pins = [{"n": str(i), "name": f"P{i}"} for i in range(1, 5)]
        libscan.merge(db, self._e("X1", pins, "boardA"))
        libscan.merge(db, self._e("X1", pins, "boardB"))
        self.assertEqual(db["X1"]["hits"], 2)
        self.assertIn("conflict", db["X1"]) if False else None
        self.assertNotIn("conflict", db["X1"])

    def test_pin_count_mismatch_is_conflict(self):
        db: dict = {}
        libscan.merge(db, self._e("X1", [{"n": str(i), "name": f"P{i}"} for i in range(1, 5)]))
        libscan.merge(db, self._e("X1", [{"n": str(i), "name": f"P{i}"} for i in range(1, 6)], "b"))
        self.assertIn("脚数不一致", db["X1"]["conflict"])

    def test_pin_name_mismatch_is_conflict(self):
        db: dict = {}
        a = [{"n": "1", "name": "VDD"}, {"n": "2", "name": "GND"},
             {"n": "3", "name": "PA0"}, {"n": "4", "name": "PA1"}]
        b = [dict(p) for p in a]
        b[2]["name"] = "PB0"
        libscan.merge(db, self._e("X1", a, "boardA"))
        libscan.merge(db, self._e("X1", b, "boardB"))
        self.assertIn("名字不一致", db["X1"]["conflict"])

    def test_conflict_is_dropped_from_db(self):
        with tempfile.TemporaryDirectory() as td:
            idx = {"X1": {"name": "X1", "pins": [{"n": "1", "name": "A"}],
                          "conflict": "脚数不一致"}}
            db = libscan.as_db(idx)
            self.assertEqual(db, {}, "有冲突的型号不能进库")


class TestScanAndLoad(unittest.TestCase):
    def test_scan_writes_index(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "idx.json"
            res = libscan.scan([ROOT / "samples"], out=out)
            self.assertGreaterEqual(len(res["projects"]), 2)
            self.assertIn("CH32V203C8T6", res["parts"])
            payload = json.loads(out.read_text(encoding="utf-8"))
            self.assertIn("parts", payload)
            self.assertTrue(payload["scannedAt"])

    def test_parts_load_merges_local_index(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "idx.json"
            libscan.scan([ROOT / "samples"], out=out)
            with patch.object(libscan, "INDEX", out):
                db = parts.load()
            self.assertTrue(any(v.get("local") for v in db.values()))
            hit = parts.lookup(db, "HT16K33A-28SOP")
            self.assertIsNotNone(hit)
            self.assertEqual(len(hit["pins"]), 28)
            # 来源里只能有工程名，不能有完整本机路径
            self.assertNotIn(":\\", hit["source"])
            self.assertNotIn(":/", hit["source"])

    def test_local_index_can_be_disabled(self):
        """导出公网静态站时用 REFIT_LIB_LOCAL=0 关掉本机索引。"""
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "idx.json"
            libscan.scan([ROOT / "samples"], out=out)
            with patch.object(libscan, "INDEX", out), \
                 patch.dict(os.environ, {"REFIT_LIB_LOCAL": "0"}):
                db = parts.load()
            self.assertFalse(any(v.get("local") for v in db.values()))
            self.assertIsNone(parts.lookup(db, "HT16K33A-28SOP"))

    def test_builtin_wins_over_local(self):
        """内置库里有同一颗料时，用内置那份（有立创编号、经过核对）。"""
        with patch.object(libscan, "INDEX", Path(tempfile.gettempdir()) / "nope.json"):
            db = parts.load()
        hit = parts.lookup(db, "CH32V203C8T6")
        self.assertFalse(hit.get("local"))


class TestCore(unittest.TestCase):
    def test_known_families(self):
        self.assertEqual(core.core_of("CH32V203C8T6")["core"], "RISC-V")
        self.assertEqual(core.core_of("GD32F303CCT6")["core"], "Cortex-M4")
        self.assertEqual(core.core_of("STM32F103C8T6")["core"], "Cortex-M3")
        self.assertEqual(core.core_of("GD32E230C8T6")["core"], "Cortex-M23")

    def test_longest_prefix_wins(self):
        # GD32F450 不能被 GD32F4 之外的更短前缀吃掉，也不能被 GD32F30 误判
        self.assertEqual(core.core_of("GD32F450ZKT6")["core"], "Cortex-M4")

    def test_unknown_returns_none(self):
        self.assertIsNone(core.core_of("XQ-1234"))
        self.assertIsNone(core.core_of(""))

    def test_compare_status(self):
        self.assertEqual(core.compare("CH32V203C8T6", "GD32F303CCT6")["status"], "different")
        self.assertEqual(core.compare("STM32F103C8T6", "GD32F103C8T6")["status"], "same-vendor")
        self.assertEqual(core.compare("GD32F303CCT6", "GD32F303VCT6")["status"], "same")
        self.assertEqual(core.compare("CH32V203C8T6", "NOTACHIP")["status"], "unknown")

    def test_different_core_note_mentions_firmware(self):
        r = core.compare("CH32V203C8T6", "GD32F303CCT6")
        self.assertIn("固件", r["note"])


class TestEcoSummary(unittest.TestCase):
    def test_counts_unchanged_separately(self):
        from src.agent.report import _eco_summary
        eco = [
            {"net": "OSC_IN", "action": "keep", "from": "1", "to": "1"},
            {"net": "OSC_OUT", "action": "keep", "from": "2", "to": "2"},
            {"net": "3V3", "action": "reallocate_power", "from": ["5"], "to": ["6"]},
        ]
        s = _eco_summary(eco)
        self.assertEqual(s["nets"], 3)
        self.assertEqual(s["unchanged"], 2)
        self.assertEqual(s["changed"], 1)
        self.assertEqual(s["byAction"]["keep"], 2)

    def test_same_net_multiple_pins_grouped(self):
        from src.agent.report import _eco_summary
        eco = [
            {"net": "GND", "action": "keep", "from": "1", "to": "1"},
            {"net": "GND", "action": "keep", "from": "2", "to": "2"},
        ]
        self.assertEqual(_eco_summary(eco)["nets"], 1)

    def test_empty(self):
        from src.agent.report import _eco_summary
        self.assertEqual(_eco_summary([]), {})


class TestPipelineCoreWarn(unittest.TestCase):
    def test_pipeline_reports_core_difference(self):
        from src.agent import pipeline
        from src.agent.report import to_dict
        d = to_dict(pipeline.run("把 U1 换成 GD32E230C8T6", str(P4)))
        self.assertEqual((d.get("core") or {}).get("status"), "different")
        self.assertIn("固件", (d.get("why") or [""])[0])


if __name__ == "__main__":
    unittest.main()
