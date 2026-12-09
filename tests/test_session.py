"""会话承接：「这几颗」「刚才那批」接不接得上，接错了会怎样。

这一层要钉住的是**接错的成本**，不是「能接上」这件事：

    1. 承接必须来自**真实动过的那一批**，不是「他上一句说了什么」；
    2. 删掉的那批不能再承接，也不能往前穿透到更早的另一批（否则静默改成别的器件）；
    3. 被拦下（NEED_INFO / REFUSE）的一批不算既成事实；
    4. 承接后仍然要过一遍漏斗，位号要能摆出来给人核对。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.agent import intent, pipeline  # noqa: E402
from src.agent.session import Session  # noqa: E402

SAMPLE = "samples/official-4layer/board/rev3-4layer"
# samples/ 是 gitignore 的 —— fresh clone 没有样本工程，这几条应该是 skip 而不是 fail。
# 不说复现条件的「N 条全过」是误导 —— 样本缺失时这几条应该是 skip 而不是 fail。
import os as _os
HAVE_SAMPLES = _os.path.isdir(SAMPLE)


def _run(text, sess=None):
    return pipeline.run(text, SAMPLE, session=sess)


@unittest.skipUnless(HAVE_SAMPLES, "samples/ 样本工程未取，见 tools/fetch-4layer-sample.sh")
class TestNoSession(unittest.TestCase):
    def test_anaphora_without_session_still_asks(self):
        # 单句解析没有上下文，就该问，不能猜一个「差不多」的范围
        r = intent.parse("这几颗都改成 1uF")
        self.assertFalse(r["ok"])
        self.assertTrue(any("指哪几颗" in m or "指代" in m for m in r["missing"]))


@unittest.skipUnless(HAVE_SAMPLES, "samples/ 样本工程未取，见 tools/fetch-4layer-sample.sh")
class TestCarry(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = Session()
        cls.first = _run("把 100nF 的电容都改成 1uF", cls.s)
        cls.base = list((cls.first.ctx.get("edit") or {}).get("designators") or [])

    def test_first_turn_is_a_batch(self):
        self.assertEqual(self.first.verdict, "GO")
        self.assertGreater(len(self.base), 3)

    def test_same_batch_is_reused(self):
        s = Session()
        _run("把 100nF 的电容都改成 1uF", s)
        r = _run("这几颗都改成 2.2uF", s)
        self.assertEqual(r.verdict, "GO")
        self.assertEqual((r.ctx.get("edit") or {}).get("designators"), self.base)
        self.assertEqual((r.ctx.get("carried") or {}).get("mode"), "same")

    def test_carried_scope_is_visible_in_funnel(self):
        # 承接来的集合也要过漏斗：界面上得能看见「上一句的 N 颗」，不能是黑箱
        s = Session()
        _run("把 100nF 的电容都改成 1uF", s)
        r = _run("这几颗都改成 3.3uF", s)
        rules = (r.ctx.get("scope") or {}).get("rules") or []
        first = rules[0] if rules else {}
        self.assertEqual(first.get("type"), "explicit")
        self.assertIn("承接上一句", first.get("note") or "")

    def test_add_named_part(self):
        s = Session()
        _run("把 100nF 的电容都改成 1uF", s)
        extra = next(d for d in (s.digest()["last"]["targets"] or []) if d)
        r = _run(f"这几颗再加上 {extra}，都改成 2.2uF", s)
        c = r.ctx.get("carried") or {}
        self.assertEqual(c["mode"], "add")
        self.assertIn(extra, c["targets"])

    def test_drop_named_part(self):
        s = Session()
        _run("把 100nF 的电容都改成 1uF", s)
        drop = (s.digest()["last"]["targets"] or ["C1"])[0]
        r = _run(f"这几颗去掉 {drop}，都改成 2.2uF", s)
        got = (r.ctx.get("edit") or {}).get("designators") or []
        self.assertNotIn(drop, got)
        self.assertEqual(len(got), len(self.base) - 1)

    def test_drop_everything_asks(self):
        # 一整批被去掉光了：这不是可执行的一句，不能当成「改 0 颗」蒙过去
        s = Session()
        _run("把 100nF 的电容都改成 1uF", s)
        allof = "、".join(s.digest()["last"]["targets"])
        r = _run(f"这几颗去掉 {allof}，都改成 2.2uF", s)
        self.assertEqual(r.verdict, "NEED_INFO")
        self.assertIn("一颗不剩", (r.verdict_why or [""])[0])


@unittest.skipUnless(HAVE_SAMPLES, "samples/ 样本工程未取，见 tools/fetch-4layer-sample.sh")
class TestChainBreaks(unittest.TestCase):
    def test_deleted_batch_cannot_be_carried(self):
        # 删完再说「这几颗」，如果往前穿透到更早那批，改的就是另一批器件 ——
        # 判定照样 GO，结果却是错的。
        s = Session()
        _run("把 100nF 的电容都改成 1uF", s)
        gone = _run("这几颗都删了", s)
        # 删一批去耦电容本身可能判 HOLD（就近去耦没了）—— 这一步要钉的是
        # **链条断得干净**：删掉的这批不能再被下一句「这几颗」接走。
        self.assertNotEqual(gone.verdict, "REFUSE", "删除不该被判成「改法不成立」")
        r = _run("这几颗都改成 1uF", s)
        self.assertEqual(r.verdict, "NEED_INFO")
        self.assertIn("已经没有它们", " ".join(r.verdict_why))

    def test_blocked_batch_is_not_carryable(self):
        # 粗筛被拦下的一批不算既成事实，不能被「这几颗」接走。
        # 更糟的是洗白：接过去就成了「显式位号」，下一句顺理成章判 GO。
        s = Session()
        r0 = _run("所有电容都改成 1uF", s)
        self.assertEqual(r0.verdict, "HOLD")
        self.assertIsNone(s.last_carry())
        r = _run("这几颗都改成 2.2uF", s)
        self.assertEqual(r.verdict, "NEED_INFO")
        self.assertIn("粗筛", " ".join(r.verdict_why))

    def test_reset_clears(self):
        s = Session()
        _run("把 100nF 的电容都改成 1uF", s)
        s.reset()
        r = _run("这几颗都改成 2.2uF", s)
        self.assertEqual(r.verdict, "NEED_INFO")


if __name__ == "__main__":
    unittest.main()
