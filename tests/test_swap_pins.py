"""换脚位换型的真数据钉子。

这一组测试的数据来源是**真的**：`evidence/case-b/pins/STM32G0B1CBT6.LQFP48.json`
是按 ST DS13560 的 LQFP48 引脚图录进来的，不是为了让测试通过造的。

存在的理由：内置库里 8 颗 LQFP-48 全是 STM32F103 脚位系（互相移位 0），
`remap` 的 move 分支从来没被真实数据走到过。换一颗真·脚位不同的芯片，
立刻暴露出三个以前看不见的问题：

  1. 晶振脚按名字配，配到了目标上**没有振荡器的 GPIO**（PD0 在 38 脚）；
  2. 两条网络被排到同一个脚上（PA14-BOOT0），计划里没人发现；
  3. 0.5 mm 间距的 QFP，换一个焊盘位到底补不补得出线 —— 得真布一遍才知道。

跑：python -m unittest tests.test_swap_pins
"""

from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FOUR = ROOT / "samples" / "official-4layer" / "board" / "rev3-4layer"
PINS = ROOT / "evidence" / "case-b" / "pins" / "STM32G0B1CBT6.LQFP48.json"


def _run():
    from src.agent import pipeline
    return pipeline.run("把 U1 换成 STM32G0B1CBT6", str(FOUR), pins_file=str(PINS))


@unittest.skipUnless(FOUR.exists() and PINS.exists(), "缺四层样本或引脚表")
class TestRealPinTable(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = _run()
        cls.plan = cls.r.ctx["plan"]
        cls.eco = {e["net"]: e for e in cls.plan["eco"]}

    def test_a_real_relayout_gives_more_than_five_moves(self):
        moves = [e for e in self.plan["eco"] if e["action"] == "move"]
        self.assertGreaterEqual(len(moves), 5,
                                "这颗芯片脚位整体挪了一位，应该有一大片网络要挪")
        # 挪的必须指到具体脚号上，不能是空话
        for e in moves:
            self.assertRegex(e["to"], r"^\d+\(")

    def test_oscillator_goes_to_an_oscillator_pin_not_a_gpio(self):
        # 源脚叫 `OSC_IN/PD0`，canon 认的是 PD0。目标 G0B1 的 PD0 在 38 脚、
        # 那里只是普通 GPIO；真正的晶振脚是 8 脚的 `PF0-OSC_IN`。
        # 按名字配 = 把晶振接到一个没有振荡器的脚上，板子一定是死的。
        self.assertEqual(self.eco["OSC_IN"]["to"], "8(PF0-OSC_IN)")
        self.assertEqual(self.eco["OSC_OUT"]["to"], "9(PF1-OSC_OUT)")
        self.assertEqual(self.eco["OSC_IN"]["action"], "func_match")

    def test_two_nets_cannot_take_the_same_pin(self):
        # G0B1 的 36 脚是 PA14-BOOT0：SWCLK 按名字对上、BOOT0 按功能对上，
        # 两条都要这一个脚。计划不许自己挑一个赢家。
        self.assertEqual([c["pin"] for c in self.plan["pinClash"]], ["36"])
        clash = self.plan["pinClash"][0]
        self.assertEqual(sorted(clash["nets"]), ["BOOT0", "SWCLK"])
        # 两条都从计划里撤出，谁也没被悄悄留下
        self.assertNotIn("BOOT0", self.plan["plan"])
        self.assertNotIn("SWCLK", self.plan["plan"])
        self.assertEqual(self.eco["SWCLK"]["action"], "pin_clash")
        self.assertIn("36", self.eco["BOOT0"]["to"])

    def test_the_debug_port_losing_a_wire_is_caught_not_shrugged_off(self):
        # SWCLK 没了脚 → 约束账本 K02 应该报，判定必须 REFUSE（不是 HOLD）：
        # 少一条 SWD 线，板子烧不了程序，这不是"看一眼"能解决的。
        self.assertEqual(self.r.verdict, "REFUSE")
        why = " ".join(self.r.verdict_why)
        self.assertIn("36 脚", why)
        self.assertIn("SWCLK", why)


@unittest.skipUnless(FOUR.exists() and PINS.exists(), "缺四层样本或引脚表")
class TestReconnectDrafts(unittest.TestCase):
    """换脚之后，那条线到底补不补得出来。"""

    @classmethod
    def setUpClass(cls):
        cls.r = _run()
        cls.d = cls.r.ctx.get("drafts") or {}
        cls.rows = {x["net"]: x for x in (cls.d.get("rows") or [])}

    def test_b_segment_judge_at_least_five_drafts(self):
        # B 段判据：一次换主控跑出 ≥5 条网络草稿。这里 8/8 就有 10 条。
        self.assertGreaterEqual(self.d.get("ok8", 0), 5)
        self.assertGreaterEqual(self.d.get("ok6", 0), self.d.get("ok8", 0),
                                "放宽规则不该比严格规则更差")

    def test_a_pass_draft_is_longer_than_zero_and_says_where(self):
        ok = [x for x in self.rows.values() if (x.get("8") or {}).get("ok")]
        self.assertTrue(ok)
        for x in ok[:5]:
            self.assertGreater(x["8"]["lengthMil"], 0)
            self.assertNotEqual(x["from"], x["to"])

    def test_drafts_land_in_the_run_dir_as_svg_with_links(self):
        # B 段的「SVG + 明细进 RUN」：图落到 drafts/<网络>.svg，RUN.md 里点得开
        import json
        import tempfile

        from src.agent import report
        tmp = Path(tempfile.mkdtemp(prefix="refit-drafts-"))
        d = report.write_artifacts(self.r, tmp)
        svgs = sorted((d / "drafts").glob("*.svg"))
        self.assertGreaterEqual(len(svgs), 5, "至少 5 张草稿图 —— 和 B 段判据同一个数")
        for f in svgs:
            head = f.read_text(encoding="utf-8")[:80]
            self.assertIn("<svg", head, f"{f.name} 不像 SVG")
        meta = json.loads((d / "drafts.json").read_text(encoding="utf-8"))
        listed = [r for r in meta["rows"] if r.get("svg")]
        self.assertGreaterEqual(len(listed), 5)
        for r in listed:
            self.assertTrue((d / r["svg"]).is_file(), r)
        md = (d / "RUN.md").read_text(encoding="utf-8")
        self.assertIn("drafts/", md)
        self.assertIn("## 换脚后的重连草稿", md)

    def test_a_failed_draft_names_who_blocks_it(self):
        # 布不通/压线都必须说清是谁 —— 只报"失败"等于没说
        for x in self.rows.values():
            for tag in ("8", "6"):
                v = x.get(tag) or {}
                if v.get("ok"):
                    continue
                self.assertTrue(v.get("blockers") or v.get("violations"),
                                f"{x['net']} {tag}/8 失败了却没说挡路的是谁")


@unittest.skipUnless(FOUR.exists(), "缺四层样本工程")
class TestRerouteRule(unittest.TestCase):
    """换脚重连的两条底线：不许从旧焊盘上抄近路，被占焊盘要说清剪哪几段。"""

    @classmethod
    def setUpClass(cls):
        from src.draft import router
        cls.router = router
        cls.res = router.draft(str(FOUR), "IMU_SCK", width=8.0, clearance=8.0,
                               reroute={"from": "U1.26", "to": "U1.25"})

    def test_it_routes_and_reports_both_sides_that_must_be_cut(self):
        self.assertTrue(self.res["ok"], self.res.get("error"))
        self.assertEqual(self.res["mode"], "换脚重连")
        self.assertEqual(self.res["check"]["violationCount"], 0, self.res["check"])
        cut = self.res["reroute"]["cut"]
        ours = [c for c in cut if c["kind"] == "ours"]
        theirs = [c for c in cut if c["kind"] == "theirs"]
        self.assertEqual([c["pad"] for c in ours], ["U1.26"], "旧焊盘上本网络的铜要剪")
        self.assertEqual([c["pad"] for c in theirs], ["U1.25"], "被占焊盘上原来那家的铜也要剪")
        self.assertTrue(theirs[0]["net"])

    def test_the_draft_never_cuts_across_the_old_pad(self):
        # 换芯之后旧焊盘归别的网络了；草稿从它身上穿过去，落到板上就是短路。
        from src.ingest.epcb import project_boards
        board = project_boards(FOUR)[0]
        pad = board["pins"]["U1.26"]
        hw, hh = pad["w"] / 2, pad["h"] / 2          # 板上 w/h 已是板坐标
        x1, x2 = pad["x"] - hw + 0.5, pad["x"] + hw - 0.5
        y1, y2 = pad["y"] - hh + 0.5, pad["y"] + hh - 0.5
        for s in self.res["segments"]:
            if s.get("via"):
                continue
            for x, y in ((s["x1"], s["y1"]), (s["x2"], s["y2"])):
                inside = x1 <= x <= x2 and y1 <= y <= y2
                self.assertFalse(inside, f"草稿的端点落进了旧焊盘：{(x, y)}")

