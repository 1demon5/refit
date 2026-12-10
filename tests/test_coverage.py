"""判据覆盖地图的自检：表里写的「钉住它的测试」必须真的存在。

为什么要这个测试
----------------
`docs/COVERAGE.md` 是给用户看的承诺书：「绿档每条都有依据，可以复算」。
文档最容易烂的方式不是写错，是**代码改了、文档没跟上**——
判据被改软、测试被删，表里还写着「已覆盖」，这比没写更糟。

所以把表和测试绑死：
  1. 绿档 / 黄档每一行至少要有一个测试 ID（光写「有依据」不算数）；
  2. 表里每个 ID 都要能 import 到、能取到方法（改名/删除立刻红）；
  3. 一条测试只许钉一个判据（否则删了它，两行都还在假装有保障）；
  4. 表里引用的 `src/...py` 必须还在（模块挪走了，说明也就过期了）；
  5. 界面里那张覆盖地图必须和文档同条目数（两处各写一份，最容易一边改一边忘）。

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
UI = ROOT / "src" / "web" / "index.html"

RE_TEST_ID = re.compile(r"tests\.test_[a-z_]+\.Test[A-Za-z0-9_]+\.test_[a-z0-9_]+")
RE_SRC = re.compile(r"`(src/[A-Za-z0-9_/]+\.py)`")
RE_UI_ID = re.compile(r"(Test[A-Za-z0-9_]+\.test_[a-z0-9_]+)")
RE_UI_TIER = re.compile(r"\b(green|yellow|red):\s*\[(.*?)\n  \]", re.S)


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

    def test_every_yellow_row_is_pinned_by_a_test(self):
        """黄档也得钉测试 —— 「我们知道这里只能粗判」同样是要被证伪的说法。

        黄档最容易烂成一句空话：删掉那条测试，HOLD 的理由没人守，
        下次有人把它悄悄改成 GO 也不会红。
        """
        rows = _rows(self.md, "黄")
        self.assertGreaterEqual(len(rows), 8, "黄档条目少得可疑，是不是被删了")
        bare = [r for r in rows if not _ids(r)]
        self.assertEqual(bare, [], "这些黄档判据没有测试钉住：" + "\n".join(bare))

    def test_red_tier_does_not_claim_any_test(self):
        """红档是「不做」—— 挂测试就等于暗示「有代码在管」，那是在装。"""
        rows = _rows(self.md, "红")
        self.assertGreaterEqual(len(rows), 8, "红档条目少得可疑，是不是被删了")
        claimed = [r for r in rows if _ids(r)]
        self.assertEqual(claimed, [], "红档不该挂测试（它本来就不做）：" + "\n".join(claimed))

    def test_referenced_source_files_still_exist(self):
        missing = [p for p in sorted(set(RE_SRC.findall(self.md))) if not (ROOT / p).is_file()]
        self.assertEqual(missing, [], "表里写的实现文件已经不在了：" + "、".join(missing))

    def test_ui_map_matches_the_doc(self):
        """界面里那张覆盖地图是文档的手抄本 —— 两份必须同条目数、同测试。

        这个项目所有承诺都靠「表不能比代码乐观」撑着；表抄了两份而只改一份，
        用户看到的就是另一份。所以这里把两份对齐，改一边忘一边立刻红。
        """
        html = UI.read_text(encoding="utf-8")
        tiers = dict(RE_UI_TIER.findall(html))
        self.assertEqual(set(tiers), {"green", "yellow", "red"}, "界面里的 COVER 结构变了")
        for tier, section in (("green", "绿"), ("yellow", "黄"), ("red", "红")):
            ui_rows = [ln for ln in tiers[tier].splitlines() if ln.strip().startswith('["')]
            doc_rows = _rows(self.md, section)
            self.assertEqual(len(ui_rows), len(doc_rows),
                             f"界面{tier} {len(ui_rows)} 条，文档 {len(doc_rows)} 条 —— 两份没同步")
        ui_ids = set(RE_UI_ID.findall(tiers["green"]))
        doc_ids = {t.rsplit(".", 2)[-2] + "." + t.rsplit(".", 1)[-1] for t in RE_TEST_ID.findall(self.md)}
        orphan = sorted(ui_ids - doc_ids)
        self.assertEqual(orphan, [], "界面绿档引用的测试文档里没有：" + "、".join(orphan))

    def test_doc_still_has_the_three_tiers(self):
        for name in ("绿 · 能信", "黄 · 粗判", "红 · 不做"):
            self.assertIn(name, self.md, f"覆盖地图少了「{name}」这一档")


PLAYBOOKS = ROOT / "docs" / "playbooks"


class TestPlaybookPins(unittest.TestCase):
    """playbook 里写的「钉住它的测试」也必须真的还在。

    为什么单独一条：playbook 是**给用户照着做的**，里面每个 `tests.xxx` 都是
    「这条规矩有人守」的凭据。测试改名或被删而 playbook 没跟，用户按它做的
    最后一层保障就是空的 —— 而且看不出来。

    这里只核「存在」，不核「够不够」—— 后者是覆盖地图的事。
    """

    def test_every_referenced_test_still_exists(self):
        self.assertTrue(PLAYBOOKS.is_dir(), "playbooks 目录没了，是不是被挪走了")
        missing = []
        for md in sorted(PLAYBOOKS.glob("*.md")):
            for tid in set(RE_TEST_ID.findall(md.read_text(encoding="utf-8"))):
                parts = tid.split(".")
                try:
                    mod = importlib.import_module(".".join(parts[:2]))
                    getattr(getattr(mod, parts[2]), parts[3])
                except Exception as exc:                  # noqa: BLE001
                    missing.append(f"{md.name}: {tid}  ({type(exc).__name__}: {exc})")
        self.assertEqual(missing, [], "playbook 引用的测试不存在了：\n" + "\n".join(missing))

    def test_every_playbook_has_a_test_section(self):
        """没有「钉住它的测试」的 playbook 是宣传材料，不是实测记录。"""
        bare = [p.name for p in sorted(PLAYBOOKS.glob("*.md"))
                if p.name != "README.md" and not RE_TEST_ID.findall(p.read_text(encoding="utf-8"))]
        self.assertEqual(bare, [], "这些 playbook 一条测试都没钉：" + "、".join(bare))


TRY_IT = ROOT / "docs" / "TRY-IT.md"
EXPORT = ROOT / "tools" / "export-static.py"
RE_CASE_LINK = re.compile(r"\?case=([A-Za-z0-9_-]+)")
RE_STATIC_ID = re.compile(r'"id":\s*"([A-Za-z0-9_-]+)"')


class TestTryItPins(unittest.TestCase):
    """「拿去试」这一页指向的每个用例，线上必须真的打得开。

    为什么单独一条：线上那页只认预演好的那些用例，链接里的 id 错一个字符，
    用户点进去看到的是第一个用例或空白 —— 他不会怀疑链接，只会觉得「这东西没货」。
    交付前被人按着试的那一页，链接写错等于把最贵的一次机会浪费在 404 上。
    """

    def test_every_case_link_points_at_a_real_case(self):
        self.assertTrue(TRY_IT.is_file(), "TRY-IT.md 没了，是不是被挪走了")
        ids = set(RE_STATIC_ID.findall(EXPORT.read_text(encoding="utf-8")))
        want = set(RE_CASE_LINK.findall(TRY_IT.read_text(encoding="utf-8")))
        self.assertTrue(want, "TRY-IT.md 里一个直达链接都没有，那它还怎么让人试")
        self.assertEqual(sorted(want - ids), [], "TRY-IT 指向了线上没有的用例")

    def test_try_it_is_reachable_from_readme(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("TRY-IT.md", readme, "README 里找不到「先验它一遍」的入口")

    def test_try_it_states_what_counts_as_wrong(self):
        """只写「试什么」不写「什么算错」，看完还是没法下判断。"""
        md = TRY_IT.read_text(encoding="utf-8")
        self.assertIn("什么算它错了", md)
        for v in ("GO", "HOLD", "REFUSE", "NEED_INFO"):
            self.assertIn(v, md, f"TRY-IT.md 没提 {v}，四种结论没教全")


if __name__ == "__main__":
    unittest.main()
