"""MCP 服务的测试：协议对不对、工具是不是真的只读、错输入会不会崩。

为什么要这个测试
----------------
MCP 是个「别人来调」的接口，出问题的代价比界面更大：
协议字段写错，宿主直接不理你；工具一不小心写盘，别人的工程就被动了；
参数错就抛栈，调用方只会看到一串 traceback。

所以这里不测「结果好不好」，只测三件硬事：
  1. 握手 / 列工具 / 通知不回 的协议行为；
  2. 每个工具都声明只读，且跑完工程文件字节数不变（真去数）；
  3. 错输入给 isError，不是崩。

需要官方四层样本的那条会 skip —— 样本没进仓库，这一点照实说。
"""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "samples" / "official-4layer" / "board" / "rev3-4layer"


def talk(messages: list) -> list[dict]:
    """把 messages 喂给 `python -m src.mcp`，收回它写出的所有 JSON 行。"""
    lines = []
    for m in messages:
        lines.append(m if isinstance(m, str) else json.dumps(m, ensure_ascii=False))
    proc = subprocess.run(
        [sys.executable, "-m", "src.mcp"],
        input="\n".join(lines) + "\n",
        capture_output=True, text=True, encoding="utf-8", cwd=str(ROOT), timeout=120,
    )
    out = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


def call(name: str, args: dict, req_id: int = 1) -> list[dict]:
    return talk([{"jsonrpc": "2.0", "id": req_id, "method": "tools/call",
                  "params": {"name": name, "arguments": args}}])


def payload(resp: dict) -> dict:
    return json.loads(resp["result"]["content"][0]["text"])


class TestHandshake(unittest.TestCase):
    def test_initialize_reports_protocol_and_server_info(self):
        out = talk([{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}])
        self.assertEqual(len(out), 1)
        res = out[0]["result"]
        self.assertTrue(res["protocolVersion"])
        self.assertIn("tools", res["capabilities"])
        self.assertEqual(res["serverInfo"]["name"], "refit")

    def test_tools_list_has_the_read_only_tools(self):
        out = talk([{"jsonrpc": "2.0", "id": 2, "method": "tools/list"}])
        tools = {t["name"]: t for t in out[0]["result"]["tools"]}
        for name in ("refit_run", "refit_health", "refit_query",
                     "refit_capabilities", "refit_list_cases", "refit_explain"):
            self.assertIn(name, tools, f"缺工具 {name}")
        # 每个工具都要有 inputSchema，否则宿主不知道该怎么传参
        for name, t in tools.items():
            self.assertEqual(t["inputSchema"]["type"], "object", name)

    def test_notification_gets_no_reply(self):
        out = talk([{"jsonrpc": "2.0", "method": "notifications/initialized"}])
        self.assertEqual(out, [])

    def test_unknown_method_is_an_error_not_a_crash(self):
        out = talk([{"jsonrpc": "2.0", "id": 3, "method": "does/not/exist"}])
        self.assertEqual(out[0]["error"]["code"], -32601)

    def test_broken_json_gets_parse_error(self):
        out = talk(["{not json}"])
        self.assertEqual(out[0]["error"]["code"], -32700)


class TestCapabilities(unittest.TestCase):
    def test_tiers_are_read_from_the_coverage_map(self):
        p = payload(call("refit_capabilities", {})[0])
        # 三档条目数与 docs/COVERAGE.md 对得上（绿 12 / 黄 8 / 红 8，随文档变动）
        self.assertGreaterEqual(p["counts"]["green"], 10)
        self.assertGreaterEqual(p["counts"]["yellow"], 5)
        self.assertGreaterEqual(p["counts"]["red"], 5)
        # 名字要干净：不能把 markdown 的 ** 带出来
        for tier in ("green", "yellow", "red"):
            for item in p["tiers"][tier]["items"]:
                self.assertNotIn("*", item)
        self.assertIn("GO", p["verdicts"])

    def test_explain_rejects_an_unknown_verdict(self):
        resp = call("refit_explain", {"verdict": "MAYBE"})[0]
        self.assertTrue(resp["result"]["isError"])

    def test_explain_answers_the_four_verdicts(self):
        for v in ("GO", "HOLD", "REFUSE", "NEED_INFO"):
            p = payload(call("refit_explain", {"verdict": v})[0])
            self.assertTrue(p["howto"])


class TestQuery(unittest.TestCase):
    def setUp(self):
        if not SAMPLE.exists():
            self.skipTest("没有官方四层样本（samples/ 未入库）")

    def test_component_query_lists_pins_and_nets(self):
        p = payload(call("refit_query", {"project": str(SAMPLE), "name": "C5"})[0])
        self.assertEqual(p["kind"], "component")
        self.assertEqual(len(p["pins"]), 2)
        self.assertIn("GND", p["nets"])

    def test_unknown_name_is_an_error_not_a_traceback(self):
        resp = call("refit_query", {"project": str(SAMPLE), "name": "Q99"})[0]
        self.assertTrue(resp["result"]["isError"])
        self.assertIn("Q99", resp["result"]["content"][0]["text"])

    def test_missing_project_is_reported_plainly(self):
        resp = call("refit_query", {"project": "no/such/dir", "name": "C5"})[0]
        self.assertTrue(resp["result"]["isError"])
        self.assertIn("工程不存在", resp["result"]["content"][0]["text"])


class TestHealthAndRunAreReadOnly(unittest.TestCase):
    def setUp(self):
        if not SAMPLE.exists():
            self.skipTest("没有官方四层样本（samples/ 未入库）")

    @staticmethod
    def _snapshot() -> dict[str, tuple[int, float]]:
        """工程目录下每个文件的 (字节数, mtime)：跑完必须一模一样。"""
        snap = {}
        for f in sorted(SAMPLE.rglob("*")):
            if f.is_file():
                st = f.stat()
                snap[str(f.relative_to(SAMPLE))] = (st.st_size, round(st.st_mtime, 6))
        return snap

    def test_health_reports_zero_error_and_lists_findings(self):
        p = payload(call("refit_health", {"project": str(SAMPLE)})[0])
        self.assertEqual(p["summary"]["error"], 0, "这块板不该有 error")
        self.assertEqual(p["summary"]["warn"], len(p["findings"]))
        self.assertTrue(p["readonly"])

    def test_run_returns_a_verdict_and_writes_nothing(self):
        before = self._snapshot()
        p = payload(call("refit_run", {"sentence": "删除 C5", "project": str(SAMPLE)})[0])
        after = self._snapshot()
        self.assertEqual(p["verdict"], "HOLD")          # C5 是 IC 脚边唯一的高频去耦
        self.assertTrue(p["readonly"])
        self.assertIn("不改工程", p["note"])
        self.assertEqual(before, after, "推演动了工程文件 —— 这与「一个字节都不写」矛盾")


if __name__ == "__main__":
    unittest.main()
