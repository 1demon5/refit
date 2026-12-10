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


class TestDualVerdict(unittest.TestCase):
    """硬件 GO ≠ 整机 GO：换到另一颗内核时，固件必须重写，不能直接拿去打样。

    以前只有一个徽章，判 GO 但 manual 里写「固件必须重写」—— 用户看哪个都像错的。
    """

    def test_core_change_makes_system_hold(self):
        r = pipeline.run("把 U1 换成 GD32E230C8T6", str(GRAPH_C))
        self.assertEqual(r.verdict, "GO")          # 引脚接法是对的
        self.assertEqual(r.system_verdict, "HOLD")  # 但整机过不了固件这关
        self.assertTrue(any("固件" in w for w in r.system_why))

    def test_same_core_keeps_single_verdict(self):
        # 不涉及换芯的动作不挂第二个徽章：改值 / 删除没有固件这回事
        r = pipeline.run("删除 C2", str(GRAPH_C))
        self.assertEqual(r.system_verdict, r.verdict)
        self.assertEqual(r.system_why, [])

    def test_reported_in_dict(self):
        from src.agent.report import to_dict
        d = to_dict(pipeline.run("把 U1 换成 GD32E230C8T6", str(GRAPH_C)))
        self.assertEqual(d["verdict"], "GO")
        self.assertEqual(d["systemVerdict"], "HOLD")
        self.assertTrue(d["systemWhy"])


class TestFuncRole(unittest.TestCase):
    """晶振/复位这类「名字各异、用途固定」的脚，要能按功能对上。"""

    def test_osc_aliases(self):
        from src.decide.pinmap import func_role
        self.assertEqual(func_role("OSC_IN/PD0"), "OSC_IN")
        self.assertEqual(func_role("OSCIN"), "OSC_IN")
        self.assertEqual(func_role("PF0-OSCIN"), "OSC_IN")
        self.assertEqual(func_role("PF1-OSCOUT"), "OSC_OUT")

    def test_osc32_is_not_main_osc(self):
        from src.decide.pinmap import func_role
        # GD32E230 同时有 PC14-OSC32IN 和 PF0-OSCIN；混为一谈会让「同功能脚有两根」而误拒
        self.assertEqual(func_role("PC14-OSC32IN"), "OSC32_IN")
        self.assertEqual(func_role("PC15-OSC32OUT"), "OSC32_OUT")

    def test_plain_gpio_has_no_role(self):
        from src.decide.pinmap import func_role
        self.assertIsNone(func_role("PA1"))
        self.assertIsNone(func_role("VDD"))


class TestFuncMatchPlan(unittest.TestCase):
    def _plan(self, graph, target):
        from src.decide.remap import make_plan
        return make_plan(graph, "U1", target)

    def test_func_match_when_name_differs(self):
        g = {"components": {"U1": {"designator": "U1"}},
             "pins": {
                 "U1.5": {"designator": "U1", "pinNumber": "5", "pinName": "OSC_IN/PD0", "net": "OSC_IN"},
                 "U1.6": {"designator": "U1", "pinNumber": "6", "pinName": "OSC_OUT/PD1", "net": "OSC_OUT"},
             }, "nets": {"OSC_IN": [], "OSC_OUT": []}}
        tgt = [{"n": "5", "name": "PF0-OSCIN"}, {"n": "6", "name": "PF1-OSCOUT"}]
        res = self._plan(g, tgt)
        self.assertFalse(res["conflicts"], res["conflicts"])
        acts = {e["net"]: e["action"] for e in res["eco"]}
        self.assertEqual(acts["OSC_IN"], "func_match")
        self.assertEqual(acts["OSC_OUT"], "func_match")

    def test_ambiguous_func_refuses(self):
        # 目标有两根 OSC_IN（主晶振 + 32k 之外再来一根同名）→ 不猜，直接冲突
        g = {"components": {"U1": {"designator": "U1"}},
             "pins": {
                 "U1.5": {"designator": "U1", "pinNumber": "5", "pinName": "OSC_IN/PD0", "net": "OSC_IN"},
             }, "nets": {"OSC_IN": []}}
        tgt = [{"n": "5", "name": "PF0-OSCIN"}, {"n": "9", "name": "PB0-OSCIN"}]
        res = self._plan(g, tgt)
        self.assertTrue(res["conflicts"])
        self.assertEqual(res["conflicts"][0]["net"], "OSC_IN")


class TestConnectivityLayers(unittest.TestCase):
    """分层连通性：铜皮、过孔、线宽、坐标系。"""

    def test_in_pour_rect_and_circle(self):
        from src.verify.connectivity import in_pour
        self.assertTrue(in_pour([["R", 0, 0, 100, 50, 0, 0]], 50, 25))
        self.assertFalse(in_pour([["R", 0, 0, 100, 50, 0, 0]], 150, 25))
        self.assertTrue(in_pour([["C", 0, 0, 10, 0]], 3, 4))

    def test_in_pour_unknown_shape_is_none(self):
        # 没见过的形状参数 → 不猜，返回 None，调用方据此标「判不了」
        from src.verify.connectivity import in_pour
        self.assertIsNone(in_pour([["WEIRD", 1, 2, 3]], 0, 0))
        self.assertIsNone(in_pour([], 0, 0))

    def test_seg_dist(self):
        from src.verify.connectivity import _seg_dist
        self.assertAlmostEqual(_seg_dist(5, 5, 0, 0, 10, 0), 5.0)
        self.assertAlmostEqual(_seg_dist(-3, 4, 0, 0, 10, 0), 5.0)

    def test_two_layer_boards_unchanged(self):
        from src.verify import connectivity
        r = connectivity.analyse(CASE_E / "REFITCaseE.eprj3")
        self.assertEqual(r["nets_checked"], 7)
        self.assertEqual(r["nets_broken"], 0)

    def _board_without(self, drop: tuple[str, ...], extra_empty: bool = False) -> Path:
        """把 Case E 的板子拷一份，删掉某些记录，用来看「少东西时说不说实话」。

        drop 里给记录类型；`LINE` 只删带网络的（等于把走线全抽走，留下图形线）。
        """
        import json
        import shutil
        import tempfile

        td = tempfile.mkdtemp()
        dst = Path(td) / "case"
        shutil.copytree(CASE_E, dst)
        pcb = dst / "pcb" / "PCB1.epcb2"
        keep = []
        for line in pcb.read_text(encoding="utf-8", errors="replace").splitlines():
            kill = False
            if "||" in line and '"type"' in line:
                try:
                    head = json.loads(line.split("||")[0])
                    body = json.loads(line.split("||", 1)[1].rstrip("|") or "{}")
                    t = head.get("type")
                    if "LINE" in drop and t == "LINE" and isinstance(body, dict) \
                            and body.get("netName"):
                        kill = True
                    elif t in drop and "LINE" not in drop:
                        kill = True
                except Exception:                           # noqa: BLE001
                    kill = False
            if not kill:
                keep.append(line)
        pcb.write_text("\n".join(keep) + "\n", encoding="utf-8")
        return dst / "REFITCaseE.eprj3"

    def test_unrouted_board_is_not_called_broken(self):
        """0 条走线 / 0 块覆铜 = 还没布线，不能判成「全部断路」。

        真工程里常见：导入 PCB 后只画了飞线。以前这类板子会报
        「N 个网络铜未连通」，那是拿「没布」当「布错」。
        """
        from src.verify import connectivity
        eprj = self._board_without(("LINE",))
        r = connectivity.analyse(eprj)
        self.assertEqual(r["track_segments"], 0, "走线没删干净")
        self.assertEqual(r["nets_broken"], 0, "未布线的板不许报断路")
        self.assertIsNone(r["ok"])
        self.assertIn("没有走线", r["note"])

    def test_empty_board_says_empty_not_unsolvable(self):
        """焊盘都没了 → 说「空板」，不说「判不了」（后者听起来像我们不会算）。"""
        from src.verify import connectivity
        eprj = self._board_without(("PAD", "PAD_NET"))
        r = connectivity.analyse(eprj)
        self.assertEqual(r["pads"], 0)
        self.assertEqual(r["nets_checked"], 0)
        self.assertIn("空板", r["note"])


FOUR_LAYER = ROOT / "samples" / "official-4layer" / "board" / "rev3-4layer"


@unittest.skipUnless(FOUR_LAYER.exists(),
                     "四层样本未下载：跑 tools/fetch-4layer-sample.sh")
class TestFourLayer(unittest.TestCase):
    """官方四层参考板（294 器件 / 74 网络 / GND+5V 内层铜皮）。"""

    def test_layer_count(self):
        from src.ingest.epcb import project_boards
        b = project_boards(FOUR_LAYER)[0]
        self.assertEqual(b["copperLayers"], [1, 2, 15, 16])
        self.assertEqual(b["layerCount"], 4)

    def test_all_nets_connected(self):
        from src.verify import connectivity
        r = connectivity.analyse(FOUR_LAYER)
        self.assertEqual(r["nets_checked"], 74)
        self.assertEqual(r["nets_broken"], 0, r["broken"])

    def test_crystal_pins_match_by_function(self):
        r = pipeline.run("把 U1 换成 GD32E230C8T6", str(FOUR_LAYER))
        # 晶振脚靠功能角色对上，但这属于「要人看一眼」的变化
        self.assertEqual(r.verdict, "HOLD")
        self.assertTrue(any("功能角色" in w for w in r.verdict_why))

    def test_net_scope_picks_the_parts_on_that_net(self):
        # 板上 SDA1 只挂 R3（上拉到 5V）与 U1 —— 按网络圈 + 按类型筛，落点唯一，
        # 所以走「收窄为单颗」那条路（不是批量）。4.7k→3.3k 是上拉**变小**，
        # 上升沿更快，时序安全的一侧，只给 note 不抬 HOLD。
        r = pipeline.run("把挂在 SDA1 上的电阻改成 3.3k", str(FOUR_LAYER))
        self.assertEqual(r.verdict, "GO")
        e = r.ctx.get("edit") or {}
        self.assertEqual(e.get("designator"), "R3", e)
        self.assertEqual(e.get("from"), "4.7kΩ")
        self.assertEqual(e.get("to"), "3.3kΩ")

    def test_i2c_pullup_revalue_upwards_is_hold(self):
        # 同一颗、同一个方向词，只是改成变大：上升沿会变慢，这一侧必须停下来。
        r = pipeline.run("把 R5 改成 10k", str(FOUR_LAYER))
        self.assertEqual(r.verdict, "HOLD")
        self.assertTrue(any("I2C" in w and "上升" in w for w in r.verdict_why), r.verdict_why)

    def test_led_matrix_pixel_deletion_is_hold(self):
        # LED5 挂在 COL4 / LROW0 上：删了行/列网络照样成立，但矩阵少一个像素
        r = pipeline.run("删除 LED5", str(FOUR_LAYER))
        self.assertEqual(r.verdict, "HOLD")
        self.assertTrue(any("矩阵" in w for w in r.verdict_why), r.verdict_why)

    def test_swapping_to_the_same_part_is_a_noop(self):
        # 源 == 目标：这句没有任何改动。以前会跑完 22 条网络重映射再报「换成了」，
        # 看起来像做成了，实际一步都不用动。
        r = pipeline.run("把 U4 换成 ME6211C33M5G-N", str(FOUR_LAYER))
        self.assertEqual(r.verdict, "HOLD")
        self.assertTrue(any("本来就是" in w for w in r.verdict_why), r.verdict_why)
        steps = [s["key"] for s in r.steps]
        self.assertIn("noop", steps)
        self.assertNotIn("pinmap", steps, "同型号不该再跑引脚踏勘")

    def test_frequency_target_is_understood_as_frequency(self):
        # 「换成 16MHz」说的是频率不是型号。以前回 NEED_INFO「型号没写」——
        # 用户明明说清了，是我们的解析器只认型号。
        r = pipeline.run("把 Y1 换成 16MHz", str(FOUR_LAYER))
        self.assertEqual(r.verdict, "HOLD")
        self.assertTrue(any("频率" in w for w in r.verdict_why), r.verdict_why)
        self.assertFalse(any("型号没写" in w for w in r.verdict_why), r.verdict_why)

    def test_two_nets_in_one_sentence_are_unioned(self):
        r = pipeline.run("把 SCL1、SDA1 上的电阻都改成 2.2k", str(FOUR_LAYER))
        rows = (r.ctx.get("edit") or {}).get("rows") or []
        got = sorted(x.get("designator") for x in rows)
        self.assertEqual(got, ["R3", "R4"], f"两条网络的并集应是 R3/R4，实际 {got}")

    def test_a_missing_net_is_named_not_silently_dropped(self):
        # 并列里写错一条：不能拿剩下那条去圈（圈出来会比他以为的少），要点名说哪条没找到。
        r = pipeline.run("把 SCL1、NOPE 上的电阻都改成 2.2k", str(FOUR_LAYER))
        self.assertEqual(r.verdict, "NEED_INFO")
        self.assertTrue(any("NOPE" in w for w in r.verdict_why), r.verdict_why)


SIX_LAYER = ROOT / "samples" / "synthetic-6layer"


@unittest.skipUnless(SIX_LAYER.exists(),
                     "合成六层样本未生成：python tools/make-6layer-variant.py")
class TestSixLayerSynthetic(unittest.TestCase):
    """合成六层样本：只证明「层数不写死」，不代表真实六层板能力。"""

    def test_six_copper_layers(self):
        from src.ingest.epcb import project_boards
        b = project_boards(SIX_LAYER)[0]
        self.assertEqual(b["layerCount"], 6)
        self.assertEqual(b["copperLayers"], [1, 2, 15, 16, 17, 18])

    def test_connectivity_still_ok(self):
        from src.verify import connectivity
        r = connectivity.analyse(SIX_LAYER)
        self.assertEqual(r["nets_broken"], 0, r["broken"])


class TestCatalog(unittest.TestCase):
    """器件清单：界面靠它把「板上有哪些型号」摊开，不能漏也不能编。"""

    def setUp(self):
        from src.agent import catalog
        self.cat = catalog.load(GRAPH_C)

    def test_lists_every_component(self):
        g = json.loads(GRAPH_C.read_text(encoding="utf-8"))
        self.assertEqual(self.cat["total"], len(g["components"]))

    def test_part_names_read_from_project(self):
        by = {r["designator"]: r for r in self.cat["components"]}
        self.assertTrue(by["U1"]["part"], "U1 应该有型号，不能是空")
        self.assertGreater(by["U1"]["pins"], 0)
        self.assertGreater(by["U1"]["nets"], 0)

    def test_mcu_candidate_is_the_48pin(self):
        self.assertEqual(self.cat["mcuCandidates"], ["U1"])

    def test_swappable_are_library_entries_only(self):
        db = parts.load()
        names = set(db)
        by = {r["designator"]: r for r in self.cat["components"]}
        for n in by["U1"]["swappable"]:
            self.assertIn("".join(n.split()).upper(), names)

    def test_passives_have_no_fake_alternatives(self):
        """库里只有 MCU 引脚表，电阻电容不能编出「可换型号」。"""
        for r in self.cat["components"]:
            if r["pins"] <= 4:
                self.assertEqual(r["swapCount"], 0, r["designator"])


class TestSwapVerbVariants(unittest.TestCase):
    """换型的口语写法很多，认不出就会变成「没看懂」，等于把锅甩给用户。"""

    def test_short_verb(self):
        it = intent.parse("把 U1 换 GD32E230C8T6")
        self.assertEqual(it["action"], "swap")
        self.assertEqual(it["designator"], "U1")
        self.assertEqual(it["target"], "GD32E230C8T6")

    def test_past_tense_without_target(self):
        it = intent.parse("把芯片换了")
        self.assertEqual(it["action"], "swap")
        self.assertEqual(it["role"], "mcu")
        self.assertFalse(it["ok"], "没说换成什么，必须问，不能猜")
        self.assertIn("换成哪个型号没写", it["missing"])

    def test_role_sentence_resolves_by_pincount(self):
        r = pipeline.run("把主控换成 GD32E230C8T6", str(GRAPH_C))
        self.assertEqual(r.verdict, "GO")
        self.assertEqual(r.ctx["mcu"], "U1")


class TestRemoveIntent(unittest.TestCase):
    """删除器件：要认得出，并且真的算清删完网络还成不成立。"""

    def test_delete_verb_recognized(self):
        it = intent.parse("删除SC0603F3900F2BNRH")
        self.assertEqual(it["action"], "remove")
        self.assertTrue(it["ok"])

    def test_delete_without_target_asks(self):
        it = intent.parse("把这个删掉")
        self.assertEqual(it["action"], "remove")
        self.assertFalse(it["ok"])

    def test_delete_mcu_is_refused(self):
        r = pipeline.run("删除 U1", str(GRAPH_C))
        self.assertEqual(r.verdict, "REFUSE")
        self.assertIn("主控", "".join(r.verdict_why))
        # 不能退回「没看懂要做什么」——那会让用户以为是自己没说清
        self.assertFalse(any("没看懂" in s["detail"] for s in r.steps))

    def test_delete_small_part_goes_when_nets_survive(self):
        r = pipeline.run("删除 R1", str(GRAPH_C))
        self.assertEqual(r.verdict, "GO", r.verdict_why)
        self.assertEqual(r.ctx["after"]["components"].get("R1"), None)
        self.assertNotIn("R1.1", r.ctx["after"]["pins"])

    def test_delete_reports_dangling(self):
        # D1 是串在 R3 与地之间的 LED：删掉后它那一侧只剩 R3 一个焊盘
        r = pipeline.run("把 D1 去掉", str(GRAPH_C))
        self.assertIn(r.verdict, {"GO", "HOLD"})
        if r.verdict == "HOLD":
            self.assertTrue(any("悬空" in w or "只剩" in w for w in r.verdict_why))


class TestAddIntent(unittest.TestCase):
    """新增器件：接入点必须落到真实网络，缺一个就说不缺什么。"""

    def test_add_with_pin_and_rail(self):
        # U1.PA0 在 case-c 图里接的是 N_LED，写成「U1 的 PA0」要能落到那条网络
        r = pipeline.run("在 U1 的 PA0 上加一个 10k 上拉电阻到 V33", str(GRAPH_C))
        self.assertIn(r.verdict, {"GO", "HOLD"}, r.verdict_why)
        e = r.ctx["edit"]
        self.assertEqual(e["op"], "add")
        self.assertEqual([p["net"] for p in e["pins"]], ["N_LED", "V33"])
        self.assertIn("R4", r.ctx["after"]["components"], "位号应取当前最小空号")

    def test_add_without_second_anchor_asks(self):
        r = pipeline.run("加一个 100nF 电容", str(GRAPH_C))
        self.assertEqual(r.verdict, "NEED_INFO")
        self.assertTrue(any("接入点" in w for w in r.verdict_why))

    def test_add_unknown_kind_asks(self):
        it = intent.parse("加一个东西到 GND")
        self.assertFalse(it["ok"])

    def test_value_unit_is_enough_to_tell_the_kind(self):
        # 「加个 100nF」没说器件类型，nF 只可能是容值 —— 判成电容，并在理由里说这是按值判的
        r = pipeline.run("在 VCC 和 GND 之间加个 100nF", str(GRAPH_C))
        self.assertIn(r.verdict, {"GO", "HOLD"}, r.verdict_why)
        e = r.ctx["edit"]
        self.assertEqual(e["kind"], "capacitor")
        self.assertTrue(any("按值判的" in w for w in r.verdict_why), r.verdict_why)

    def test_rail_alias_is_written_down_not_silently_swapped(self):
        # 板上没有叫 VCC 的网络，只有 V33：落网可以，但必须写明「VCC→V33」
        r = pipeline.run("在 VCC 和 GND 之间加个 100nF", str(GRAPH_C))
        self.assertEqual([p["net"] for p in r.ctx["edit"]["pins"]], ["V33", "GND"])
        self.assertTrue(any("VCC→V33" in w for w in r.verdict_why), r.verdict_why)


class TestRevalueIntent(unittest.TestCase):
    def test_value_change_is_not_swap(self):
        it = intent.parse("把 R1 改成 22k")
        self.assertEqual(it["action"], "revalue")
        self.assertEqual(it["valueLabel"], "22kΩ")

    def test_ic_cannot_be_revalued(self):
        r = pipeline.run("把 U1 改成 10k", str(GRAPH_C))
        self.assertEqual(r.verdict, "REFUSE")

    def test_revalue_touches_no_net(self):
        r = pipeline.run("把 R1 改成 22k", str(GRAPH_C))
        self.assertIn(r.verdict, {"GO", "HOLD"}, r.verdict_why)
        self.assertEqual(r.ctx["after"]["components"]["R1"]["value"], "22kΩ")
        self.assertEqual(r.ctx["diff"]["changed"], [])


class TestQueryIntent(unittest.TestCase):
    def test_query_part_lists_nets(self):
        r = pipeline.run("查一下 U1", str(GRAPH_C))
        self.assertEqual(r.verdict, "GO")
        q = r.ctx["edit"]["part"]
        self.assertEqual(q["designator"], "U1")
        self.assertEqual(len(q["rows"]), q["pinCount"])

    def test_query_net_lists_parts(self):
        r = pipeline.run("V33 上挂了哪些器件", str(GRAPH_C))
        self.assertEqual(r.verdict, "GO")
        self.assertEqual(r.ctx["edit"]["net"]["net"], "V33")
        self.assertTrue(len(r.ctx["edit"]["net"]["parts"]) > 1)

    def test_query_without_target_asks(self):
        r = pipeline.run("查一下", str(GRAPH_C))
        self.assertEqual(r.verdict, "NEED_INFO")
        self.assertIn("查器件", "".join(r.verdict_why))


class TestWrongDesignatorHint(unittest.TestCase):
    def test_hint_lists_real_designators(self):
        r = pipeline.run("把 U9 换成 GD32E230C8T6", str(GRAPH_C))
        self.assertEqual(r.verdict, "NEED_INFO")
        joined = "".join(r.verdict_why)
        self.assertIn("U9", joined)
        self.assertIn("U1", joined, "应该告诉他板上真正的主控位号")


class TestPinRows(unittest.TestCase):
    """逐脚对照数据：界面画前后对比图靠它，错一个字段图就是错的。"""

    def setUp(self):
        self.r = pipeline.run("把 U1 换成 GD32E230C8T6", str(GRAPH_C))
        self.rows = self.r.ctx.get("mcuPins") or []

    def test_every_pin_listed(self):
        self.assertEqual(len(self.rows), 48)
        self.assertEqual([x["n"] for x in self.rows][:3], ["1", "2", "3"])

    def test_changed_flag_matches_nets(self):
        for x in self.rows:
            self.assertEqual(x["changed"], x["before"] != x["after"], x["n"])
        self.assertTrue(any(x["changed"] for x in self.rows))

    def test_power_pins_are_the_changed_ones(self):
        changed = {x["n"]: (x["before"], x["after"]) for x in self.rows if x["changed"]}
        # Case C：CH32 五电源脚 → GD32 四电源脚，多出来的两个改后悬空
        self.assertEqual(changed.get("35"), ("GND", ""))
        self.assertEqual(changed.get("36"), ("V33", ""))


class TestBoardview(unittest.TestCase):
    """画图这一层：不能画错，也不能画不出来还装作画了。"""

    @classmethod
    def setUpClass(cls):
        from src.web import boardview
        cls.bv = boardview
        cls.four = ROOT / "samples" / "official-4layer" / "board" / "rev3-4layer"

    def test_no_pcb_raises_instead_of_blank(self):
        with self.assertRaises(self.bv.NoPcb):
            self.bv.view(ROOT / "fixtures" / "REFITCaseB0")

    def test_layout_has_board_and_highlight(self):
        v = self.bv.view(self.four, with_tracks=False)
        self.assertEqual(v["layerCount"], 4)
        self.assertEqual(v["size"]["mmW"], 96.5)
        svg = self.bv.svg_layout(v, highlight="U1", label="U1 → GD32E230C8T6")
        self.assertIn("<svg", svg)
        self.assertIn("U1 → GD32E230C8T6", svg)
        self.assertIn('stroke-dasharray', svg)

    def test_layout_does_not_label_every_led(self):
        """294 个器件全标会糊成文字墙：放不下的小件不标，只留 title。"""
        v = self.bv.view(self.four, with_tracks=False)
        svg = self.bv.svg_layout(v, highlight="U1")
        self.assertLess(svg.count("<text"), 120, "标签数量应该远少于器件数")
        self.assertGreater(svg.count("<title>"), 200, "每个器件都要有 hover 提示")

    def test_batch_highlight_labels_every_target(self):
        """批量圈了 9 颗时，图上 9 个框都要带位号 —— 只有框的话和清单对不上。"""
        v = self.bv.view(self.four, with_tracks=False)
        des = ["C2", "C4", "C5", "C9", "C10"]
        svg = self.bv.svg_layout(v, highlight=",".join(des))
        for d in des:
            self.assertIn(f'>{d}</text>', svg, f"{d} 的位号签没画出来")

    def test_displaced_tag_gets_a_leader_line(self):
        """位号签被别的签顶开之后，必须画一条引线指回它那个框。

        没有引线时，一排签飘在板上方，用户不知道该圈的是哪两颗 ——
        签越多越像一堆无关的浮字。
        """
        def comp(des, x, ytop, w=40, h=24):
            # 板坐标：y1 是上边、值更负，整块板都在 y <= 0 一侧
            return {"designator": des, "x1": x, "x2": x + w,
                    "y1": ytop, "y2": ytop + h, "pins": 2}

        # 三颗挤在同一点：第二、三颗的签必然被顶上去
        v = {"board": {"x": 0, "y": 0, "w": 2000, "h": 1200},
             "components": [comp("C1", 800, -600), comp("C2", 802, -602), comp("C3", 804, -604)],
             "size": {"mmW": 50.8, "mmH": 30.5}, "layerCount": 2, "pins": {}}
        svg = self.bv.svg_layout(v, highlight="C1,C2,C3")
        self.assertGreaterEqual(svg.count('stroke-opacity="0.75"'), 1,
                                "签被顶开后没画引线，和框对不上")
        self.assertIn("<circle", svg, "引线末端要有个锚点，不然线不知道连到哪")

    def test_pin_panels_mark_changed_pin(self):
        r = pipeline.run("把 U1 换成 GD32E230C8T6", str(self.four))
        rows = r.ctx["mcuPins"]
        before = self.bv.svg_pins(None, "U1", rows, side="before", title="改前")
        after = self.bv.svg_pins(None, "U1", rows, side="after", title="改后")
        self.assertIn("GND", before)
        self.assertIn("（悬空）", after, "改后要有明确的悬空标注，不能留白")
        self.assertNotIn("（悬空）", before)

    def test_tracks_colored_by_layer(self):
        v = self.bv.view(self.four)
        svg = self.bv.svg_tracks(v)
        used = {t["layer"] for t in v["tracks"]}
        self.assertTrue(used, "四层板应该有走线")
        for layer in used:
            self.assertIn(self.bv.LAYER[layer][0], svg, f"{layer} 层没上色")


if __name__ == "__main__":
    unittest.main()


class TestPinShortJudge(unittest.TestCase):
    """引脚末端重合的三态判定。绿档判据里最容易在重构时被改软的一条：
    把「无法判定」悄悄改成「无害」，等于放过一次静默短路。
    """

    def test_two_nets_is_a_short(self):
        from src.verify.pinshort import judge_group
        bad, note = judge_group([
            {"designator": "J1", "number": "A5", "net": "N_CC1"},
            {"designator": "U3", "number": "1", "net": "GND"}])
        self.assertTrue(bad)
        self.assertIn("短路", note)

    def test_same_net_is_only_crowded(self):
        from src.verify.pinshort import judge_group
        bad, note = judge_group([
            {"designator": "J1", "number": "A12", "net": "GND"},
            {"designator": "U3", "number": "3", "net": "GND"}])
        self.assertFalse(bad)
        self.assertIn("同一网络", note)

    def test_unknown_net_is_not_called_safe(self):
        from src.verify.pinshort import judge_group
        bad, note = judge_group([
            {"designator": "J1", "number": "A5", "net": ""},
            {"designator": "U3", "number": "1", "net": "GND"}])
        self.assertTrue(bad, "网络没解析出来时必须按风险报，不能当无害")
        self.assertIn("无法判定", note)

    def test_clean_fixture_has_no_coincidence(self):
        from src.verify.pinshort import find_coincident
        r = find_coincident(CASE_E)
        self.assertEqual(r["harmfulGroups"], 0, r["note"])


class TestBoardReport(unittest.TestCase):
    def test_outline_and_interfaces_are_read(self):
        from src.verify.board import board_report
        r = board_report(CASE_E / "REFITCaseE.eprj3")
        o = r["outline"]
        self.assertGreater(o["w_mm"], 0)
        self.assertGreater(o["h_mm"], 0)
        self.assertIn("has", r["holes"])
        self.assertTrue(r["interfaces"], "USB 口贴边必须被认出来，否则板框检查等于没跑")


class TestHealthBench(unittest.TestCase):
    def test_injected_defects_are_all_found(self):
        from src.health.bench import evaluate
        r = evaluate()
        self.assertEqual(r["hit"], r["total"], f"漏检 {r['total'] - r['hit']} 项")
        self.assertGreaterEqual(r["rate"], r["targets"]["rate_min"])
        self.assertLessEqual(r["false_errors"], r["targets"]["false_positive_max"])


class TestHealthFalsePositives(unittest.TestCase):
    """电气体检在官方四层样本上的三条误报（2026-12-09 核验报告 2.2-A）。

    误报比漏检更伤：评委点开「检查一下这块板」看到 error 5，第一反应是这工具不准。
    这一组把三条各自钉住：单值规格被当成区间、上拉耐压被当成供电上限、明细被丢掉。
    """

    def _g(self, supply: str, rail: float = 5.0):
        return {
            "components": {"U4": {"designator": "U4", "voltageSupply": supply,
                                  "value": "", "footprintName": "SOT-23-5"}},
            "pins": {"U4.1": {"designator": "U4", "pinNumber": "1",
                              "pinName": "VIN", "net": "5V"},
                     "U4.2": {"designator": "U4", "pinNumber": "2",
                              "pinName": "GND", "net": "GND"}},
            "nets": {"5V": {}, "GND": {}},
        }

    def test_single_value_supply_is_an_upper_limit_only(self):
        from src.health import inspect as hi
        self.assertEqual(hi.parse_supply("6V"), (None, 6.0),
                         "单值在料库里是最高供电电压，不是「下限 6V」")
        self.assertEqual(hi.parse_supply("3V~3.6V"), (3.0, 3.6))

    def test_five_volts_on_a_six_volt_part_is_not_an_error(self):
        from src.health import inspect as hi
        res = hi.inspect(self._g("6V"), {"5V": 5.0})
        self.assertEqual(res["summary"]["error"], 0,
                         "5V 接「6V」器件被判成「低于下限」—— 这就是 U4 那条误报")

    def test_a_real_upper_limit_violation_is_still_caught(self):
        from src.health import inspect as hi
        res = hi.inspect(self._g("3V~3.6V"), {"5V": 5.0})
        self.assertEqual([f["rule"] for f in res["findings"] if f["severity"] == "error"],
                         ["SUPPLY_OUT_OF_RANGE"])

    def test_pullup_above_supply_is_a_warning_not_an_error(self):
        # R3 把 SDA1 上拉到 5V，U1 供电上限 3.3V：引脚是否 5V 耐受要查手册，
        # 按供电上限直接判 error 会把正常设计（I2C 5V 上拉）打成缺陷。
        from src.health import inspect as hi
        g = {
            "components": {
                "R3": {"designator": "R3", "value": "4.7kΩ", "voltageSupply": ""},
                "U1": {"designator": "U1", "value": "", "voltageSupply": "3.3V"},
            },
            "pins": {"R3.1": {"designator": "R3", "pinNumber": "1", "pinName": "", "net": "5V"},
                     "R3.2": {"designator": "R3", "pinNumber": "2", "pinName": "", "net": "SDA1"},
                     "U1.1": {"designator": "U1", "pinNumber": "1", "pinName": "", "net": "SDA1"}},
            "nets": {"5V": {}, "SDA1": {}},
        }
        res = hi.inspect(g, {"5V": 5.0})
        hit = [f for f in res["findings"] if f["rule"] == "PULLUP_DOMAIN_MISMATCH"]
        self.assertTrue(hit, "上拉超供电上限仍要提示，只是不能判 error")
        self.assertEqual(hit[0]["severity"], "warn")
        self.assertIn("手册", hit[0]["detail"])

    def test_audit_keeps_findings_detail(self):
        # 只存 summary 的话，界面只剩「error 5」，看不到是哪 5 条 —— 等于让人相信一个数字。
        from src.agent import pipeline as pl
        r = pl.run("检查一下这块板", str(GRAPH_C))
        self.assertIn("findings", r.ctx["health"])
        self.assertTrue(all("detail" in f for f in r.ctx["health"]["findings"]))
