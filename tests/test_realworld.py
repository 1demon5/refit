"""真工程实测那份文档，不许比实跑更乐观。

这里的测试分两类：
  1. 扫描器本身能跑、表格列齐、`未布线` 不会被写成 `断路`
  2. 文档里引用的四层板数字与现场跑出来的一致（样本不在就跳过）

为什么不把 25 个工程写死进测试：那些工程在别人机器上不存在。
能钉住的只有 `samples/`——它可以用 `tools/fetch-4layer-sample.sh` 取回来。
"""

from __future__ import annotations

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

sys.path.insert(0, str(ROOT / "tools"))

DOC = ROOT / "docs" / "real-world"
FOUR_LAYER = ROOT / "samples" / "official-4layer"


class TestSweepTool(unittest.TestCase):
    def test_table_has_the_columns_that_matter(self):
        # 文件名带连字符，不能直接 import，按路径载
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "sweep_real", ROOT / "tools" / "sweep-real.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        md = mod.to_md([
            {"name": "A", "status": "ok", "devices": 3, "nets": 2, "pins": 5,
             "health": {"error": 0, "warn": 1},
             "conn": {"nets": 2, "broken": 0, "layers": 2, "vias": 1,
                      "pours": 0, "segs": 9, "ok": True, "note": "2 个网络全部连通"}},
            {"name": "B", "status": "ok", "devices": 3, "nets": 2, "pins": 5,
             "health": {"error": 0, "warn": 0},
             "conn": {"nets": 2, "broken": 0, "layers": 2, "vias": 0,
                      "pours": 0, "segs": 0, "ok": None, "note": "板子还没有走线"}},
            {"name": "C", "status": "无原理图（单文件壳或空目录）"},
        ])
        for col in ("器件", "网络", "体检", "连通", "备注"):
            self.assertIn(col, md)
        self.assertIn("0 / 1", md)
        # 未布线的板在表里必须写「未布线」，不能写 0/2 或 2/2
        line_b = next(x for x in md.splitlines() if x.startswith("| `B`"))
        self.assertIn("未布线", line_b)
        self.assertNotIn("0/2", line_b)
        # 读不进的工程要有原因，不能只是空白
        line_c = next(x for x in md.splitlines() if x.startswith("| `C`"))
        self.assertIn("无原理图", line_c)

    def test_sweep_is_read_only(self):
        """扫一个工程，文件一个字节都不许动。"""
        proj = next((p for p in (ROOT / "fixtures").rglob("*.eprj3")), None)
        if proj is None:
            self.skipTest("没有夹具工程")

        def snapshot():
            return {f: (f.stat().st_size, f.stat().st_mtime_ns)
                    for f in proj.parent.rglob("*") if f.is_file()}

        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "sweep_real", ROOT / "tools" / "sweep-real.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        before = snapshot()
        mod.one(proj.parent)
        self.assertEqual(before, snapshot(), "扫描改了工程文件 —— 它必须是只读的")


class TestRealWorldDoc(unittest.TestCase):
    def test_doc_dir_exists_with_both_files(self):
        self.assertTrue((DOC / "README.md").exists())
        self.assertTrue((DOC / "sweep-2026-12-10.md").exists())

    def test_it_says_we_have_never_made_a_real_board(self):
        """这份文档最要紧的一句：没有实物。

        哪天真的打样了，这句会自然变成假话 —— 那时应该改文档，而不是删测试。
        """
        s = (DOC / "README.md").read_text(encoding="utf-8")
        self.assertIn("没有一块自己打样的板子", s)

    @unittest.skipUnless(FOUR_LAYER.exists(),
                         "四层样本未下载：跑 tools/fetch-4layer-sample.sh")
    def test_four_layer_numbers_in_the_doc_match_a_fresh_run(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "sweep_real", ROOT / "tools" / "sweep-real.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        row = mod.one(FOUR_LAYER)
        self.assertEqual(row["devices"], 294)
        self.assertEqual(row["nets"], 74)
        self.assertEqual(row["conn"]["broken"], 0)

        s = (DOC / "sweep-2026-12-10.md").read_text(encoding="utf-8")
        line = next(x for x in s.splitlines() if x.startswith("| `official-4layer`"))
        self.assertIn("| 294 | 74 |", line)
        self.assertIn("0/74", line)
        # 体检 4 条 warn 也是文档里的数
        self.assertEqual(row["health"]["warn"], 4)
        self.assertIn("0 / 4", line)


if __name__ == "__main__":
    unittest.main()
