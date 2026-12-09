"""判据覆盖地图的自检：表里写的「钉住它的测试」必须真的存在。

为什么要这个测试
----------------
`docs/COVERAGE.md` 是给用户看的承诺书：「绿档每条都有依据，可以复算」。
文档最容易烂的方式不是写错，是**代码改了、文档没跟上**——
判据被改软、测试被删，表里还写着「已覆盖」，这比没写更糟。

所以把表和测试绑死：
  1. 绿档每一行至少要有一个测试 ID（光写「有依据」不算数）；
  2. 表里每个 ID 都要能 import 到、能取到方法（改名/删除立刻红）；
  3. 一条测试只许钉一个判据（否则删了它，两行都还在假装有保障）。

它证明不了判据是对的，只能证明「判据还没被悄悄改软、测试还在」。
"""

from __future__ import annotations

import importlib
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "COVERAGE.md"

RE_TEST_ID = re.compile(r"tests\.test_[a-z_]+\.Test[A-Za-z0-9_]+\.test_[a-z0-9_]+")


def _rows(md: str, section: str) -> list[str]:
    """取出某一档里的表格数据行（跳过表头与分隔线）。"""
    m = re.search(rf"^## {section}.*?$(.*?)(?=^## |\Z)", md, re.S | re.M)
    if not m:
        raise AssertionError(f"COVERAGE.md 里找不到「## {section}」这一节")
    out = []
    for line in m.group(1).splitlines():
        s = line.strip()
        if not s.startswith("|") or set(s) <= set("|-: "):
            continue
        if s.startswith("| 判据") or s.startswith("| 不做"):
            continue
        out.append(s)
    return out


def _ids(row: str) -> list[str]:
    return RE_TEST_ID.findall(row)


class TestCoverageMap(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.md = DOC.read_text(encoding="utf-8")

    def test_every_green_row_is_pinned_by_a_test(self):
        rows = _rows(self.md, "绿")
        self.assertGreaterEqual(len(rows), 10, "绿档条目少得可疑，是不是被删了")
        bare = [r for r in rows if not _ids(r)]
        self.assertEqual(bare, [], "这些绿档判据没有测试钉住：" + "\n".join(bare))

    def test_every_test_id_resolves(self):
        missing = []
        for tid in sorted(set(RE_TEST_ID.findall(self.md))):
            parts = tid.split(".")
            mod_name, cls_name, meth_name = ".".join(parts[:2]), parts[2], parts[3]
            try:
                mod = importlib.import_module(mod_name)
                cls = getattr(mod, cls_name)
                getattr(cls, meth_name)
            except Exception as exc:                      # noqa: BLE001
                missing.append(f"{tid}  ({type(exc).__name__}: {exc})")
        self.assertEqual(missing, [], "表里引用的测试已经不存在了：\n" + "\n".join(missing))

    def test_one_test_pins_one_criterion(self):
        seen: dict[str, int] = {}
        for section in ("绿", "黄"):
            for row in _rows(self.md, section):
                for tid in _ids(row):
                    seen[tid] = seen.get(tid, 0) + 1
        dup = {k: v for k, v in seen.items() if v > 1}
        self.assertEqual(dup, {}, f"同一条测试被多行认领：{dup}")

    def test_doc_still_has_the_three_tiers(self):
        for name in ("绿 · 能信", "黄 · 粗判", "红 · 不做"):
            self.assertIn(name, self.md, f"覆盖地图少了「{name}」这一档")


if __name__ == "__main__":
    unittest.main()
