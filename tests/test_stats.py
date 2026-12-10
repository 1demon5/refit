"""展示页上的数字必须是算出来的，不能是写死的。

为什么
    页面上原来写着 `46+2`。后来判项加到了 48，页面没跟上 —— 这种数字一旦落后，
    它就从「证据」变成「装修」：点开仓库一数对不上，整页别的话也就不用信了。

这个文件管两件事：
  1. `site/index.html` 里那三个数字只留占位（`data-stat`），不许出现写死的值；
  2. 统计口径本身可靠 —— `tools/make-stats.py` 数验收表时，13 行里 13 行都算 ✅。
"""

from __future__ import annotations

import importlib.util
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site" / "index.html"
STATS_TOOL = ROOT / "tools" / "make-stats.py"


def _load_tool():
    spec = importlib.util.spec_from_file_location("refit_make_stats", STATS_TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)            # type: ignore[union-attr]
    return mod


class TestSiteNumbersAreNotHardcoded(unittest.TestCase):
    def setUp(self):
        self.html = SITE.read_text(encoding="utf-8")

    def test_the_three_stats_have_placeholders(self):
        for key in ("criteria", "tests", "acceptance"):
            self.assertIn(f'data-stat="{key}"', self.html, f"缺 {key} 占位")

    def test_no_hardcoded_criteria_count_is_left(self):
        # 「46+2」这种写死的组合不许再出现在页面上
        self.assertIsNone(re.search(r">\s*\d{1,3}\s*\+\s*\d{1,3}\s*<", self.html),
                          "页面上还有写死的「A+B」判项数字")

    def test_the_page_fetches_stats_json(self):
        self.assertIn("stats.json", self.html)
        # 取不到就该说「未取到」，而不是留着旧数字装作没事
        self.assertIn("统计未取到", self.html)


class TestStatsTool(unittest.TestCase):
    def test_acceptance_count_matches_the_table(self):
        mod = _load_tool()
        ok, total = mod._acceptance()
        self.assertGreaterEqual(total, 10)
        self.assertEqual(ok, total, f"验收表里有 {total - ok} 行没通过，页面不该显示全绿")

    def test_build_returns_the_expected_shape(self):
        """不跑 demo、不跑单测，只验字段齐不齐 —— 真跑留给 make-stats 自己。"""
        mod = _load_tool()
        self.assertTrue(hasattr(mod, "build"))
        src = STATS_TOOL.read_text(encoding="utf-8")
        for key in ("criteria", "tests", "cases", "acceptance", "generated"):
            self.assertIn(f'"{key}"', src, f"stats.json 缺字段 {key}")


if __name__ == "__main__":
    unittest.main()
