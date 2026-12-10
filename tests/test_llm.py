"""模型的接线方式：默认关闭、输出必须过 schema、位号必须在工程里。

为什么要这些测试
----------------
`compat/runs.md` 记录过：三家独立厂商在同一道重映射题上都把 `V33` 搬到脚 36（PF7），
错法一致。这说明模型在这类任务上**会自信地错**。

所以模型在这套系统里只被允许做一件事：补正则认不出的意图。
这个文件测的就是「这条窄路有没有守住」：
  1. 不显式打开就一次都不联网（离线判定必须确定）；
  2. 输出多个字段、位号大小写不对、action 不在词表里 —— 一律判不合格回退；
  3. 模型给的位号工程里没有 → 整句不采信，宁可回 NEED_INFO 也不猜；
  4. 只有 `action == "unknown"` 时才会去问它，正则认得的句子它插不上手。
"""

from __future__ import annotations

import os
import unittest
from unittest import mock

from src.agent import intent, llm

ON = {"REFIT_LLM_INTENT": "1", "REFIT_LLM_BASE": "https://example.invalid/v1",
      "REFIT_LLM_KEY": "test-key", "REFIT_LLM_MODEL": "fake-model"}


class TestSchema(unittest.TestCase):
    def test_minimal_good_output_passes(self):
        self.assertEqual(llm.validate({"action": "remove", "designators": ["C5"]}), [])

    def test_an_extra_field_is_rejected(self):
        """模型顺手写一句结论也不行 —— 判定不在这条链路上。"""
        errs = llm.validate({"action": "remove", "verdict": "GO"})
        self.assertTrue(errs)
        self.assertIn("verdict", errs[0])

    def test_designator_must_look_like_a_designator(self):
        errs = llm.validate({"action": "remove", "designators": ["c5"]})
        self.assertTrue(errs, "小写位号应该被判不合格")

    def test_action_must_be_in_the_vocabulary(self):
        errs = llm.validate({"action": "delete_everything"})
        self.assertTrue(errs)
        self.assertIn("不在枚举里", errs[0])

    def test_missing_action_is_rejected(self):
        self.assertTrue(llm.validate({"designators": ["C5"]}))


class TestTransportGuards(unittest.TestCase):
    def test_disabled_by_default(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(llm.enabled())
            got, note = llm.parse_intent("把 C5 改成 1uF")
            self.assertIsNone(got)
            self.assertIn("未启用", note)

    def test_enabled_only_with_key_and_flag(self):
        with mock.patch.dict(os.environ, {"REFIT_LLM_INTENT": "1", "REFIT_LLM_BASE": "x"}, clear=True):
            self.assertFalse(llm.enabled(), "没有 key 不该算启用")

    def test_fenced_json_is_accepted(self):
        fenced = '```json\n{"action":"remove","designators":["C5"]}\n```'
        with mock.patch.dict(os.environ, ON, clear=True), \
                mock.patch.object(llm, "_ask", return_value=fenced):
            got, note = llm.parse_intent("把 C5 拿掉")
            self.assertIsNotNone(got, note)
            self.assertEqual(got["action"], "remove")
            self.assertIn("_ms", got)

    def test_prose_around_json_is_tolerated(self):
        reply = '好的，下面是结果：{"action":"audit"} 希望有用'
        with mock.patch.dict(os.environ, ON, clear=True), \
                mock.patch.object(llm, "_ask", return_value=reply):
            got, note = llm.parse_intent("体检一下")
            self.assertIsNotNone(got, note)
            self.assertEqual(got["action"], "audit")

    def test_bad_output_falls_back_instead_of_raising(self):
        with mock.patch.dict(os.environ, ON, clear=True), \
                mock.patch.object(llm, "_ask", return_value='{"action":"remove","verdict":"GO"}'):
            got, note = llm.parse_intent("把 C5 拿掉")
            self.assertIsNone(got)
            self.assertIn("schema", note)

    def test_network_error_falls_back_instead_of_raising(self):
        with mock.patch.dict(os.environ, ON, clear=True), \
                mock.patch.object(llm, "_ask", side_effect=TimeoutError("timed out")):
            got, note = llm.parse_intent("把 C5 拿掉")
            self.assertIsNone(got)
            self.assertIn("调用失败", note)


class TestAugment(unittest.TestCase):
    GRAPH = {"components": {"C5": {}, "U1": {}}, "nets": {}, "pins": {}}

    def _unknown(self) -> dict:
        return intent.parse("右边那颗小电容别要了")

    def test_regex_result_is_never_touched_when_it_already_understood(self):
        res = intent.parse("删除 C5")
        with mock.patch.object(llm, "parse_intent") as spy:
            out = intent.augment(res, "删除 C5", graph=self.GRAPH)
            spy.assert_not_called()          # 正则认得，就不问模型
        self.assertEqual(out["action"], "remove")
        self.assertNotEqual(out.get("from"), "llm")

    def test_model_fills_the_gap_when_regex_is_lost(self):
        res = self._unknown()
        self.assertEqual(res["action"], "unknown")
        with mock.patch.object(llm, "parse_intent",
                               return_value=({"action": "remove", "designators": ["C5"], "_ms": 12},
                                             "ok 0.01s")):
            out = intent.augment(res, "右边那颗小电容别要了", graph=self.GRAPH)
        self.assertEqual(out["action"], "remove")
        self.assertEqual(out["designator"], "C5")
        self.assertEqual(out["from"], "llm")
        self.assertTrue(out["ok"])

    def test_a_designator_the_project_does_not_have_is_not_believed(self):
        res = self._unknown()
        with mock.patch.object(llm, "parse_intent",
                               return_value=({"action": "remove", "designators": ["Q99"]}, "ok")):
            out = intent.augment(res, "右边那颗小电容别要了", graph=self.GRAPH)
        self.assertEqual(out["action"], "unknown", "编出来的位号不能采信")
        self.assertIn("不采信", out["llmNote"])

    def test_model_action_still_needs_a_designator(self):
        res = self._unknown()
        with mock.patch.object(llm, "parse_intent",
                               return_value=({"action": "remove"}, "ok")):
            out = intent.augment(res, "右边那颗小电容别要了", graph=self.GRAPH)
        self.assertFalse(out["ok"])
        self.assertTrue(out["missing"])

    def test_revalue_from_the_model_gets_a_parsed_value(self):
        res = self._unknown()
        with mock.patch.object(llm, "parse_intent",
                               return_value=({"action": "revalue", "designators": ["C5"],
                                              "value": "1uF"}, "ok")):
            out = intent.augment(res, "那颗小电容换成 1uF", graph=self.GRAPH)
        self.assertEqual(out["action"], "revalue")
        self.assertAlmostEqual(out["value"]["si"], 1e-6)
        self.assertEqual(out["valueLabel"], "1uF")


if __name__ == "__main__":
    unittest.main()
