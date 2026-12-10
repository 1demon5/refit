"""把「展示页上那几个数字」现场算出来，写成 stats.json。

为什么
    页面上写死的 `46+2` / `13/13` 不会自己更新：加了两条判项、改了两条验收，
    页面还是老数字。数字一旦落后，它就从「证据」变成「装修」。
    评审最会点这几个数——点开发现仓库里是 48、页面写着 44，整页的可信度就没了。

算什么（全部现场跑，不猜）
    判项        `src.demo` 的 json 输出：judged / total / failed
    单测        真的去 discover 一遍，数 test_ 方法
    用例        静态站导出的 run/*.json 条数
    验收        `ACCEPTANCE.md` 表里 ✅ 的行数 / 总行数
    规模        源码、测试、文档行数与份数

输出
    build/static-site/stats.json（跟着静态站一起发布，页面用 fetch 读）

    python tools/make-stats.py
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _demo_stats() -> dict:
    """跑一遍 48 判项（约 1.5 秒），拿它自己的 json 输出。"""
    out = ROOT / "build" / "demo-stats.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([sys.executable, "-m", "src.demo", "--json-out", str(out)],
                   cwd=str(ROOT), check=True, capture_output=True)
    d = json.loads(out.read_text(encoding="utf-8"))
    tiers = sum(1 for s in d.get("sections") or [])
    return {
        "judged": d.get("judged"),
        "total": sum(len(s.get("rows") or []) for s in d.get("sections") or []),
        "failed": len(d.get("failed") or []),
        "sections": tiers,
    }


def _test_count() -> int:
    """真去 discover 一遍再数方法 —— 不 grep 文件（参数化的会被数错）。

    `tests/` 没有 `__init__.py`（命名空间包），所以 discover 要拿 tests 目录当
    起点、并把它放进 sys.path，和 `python -m unittest discover -s tests` 一致。
    """
    tests_dir = str(ROOT / "tests")
    if tests_dir not in sys.path:
        sys.path.insert(0, tests_dir)
    suite = unittest.TestLoader().discover(tests_dir)
    seen: set[str] = set()

    def walk(s):
        for t in s:
            if isinstance(t, unittest.TestSuite):
                walk(t)
            else:
                seen.add(t.id())

    walk(suite)
    return len(seen)


def _acceptance() -> tuple[int, int]:
    """ACCEPTANCE.md 验收表里「通过」的行 / 数据行总数。

    表头是 `| 编号 | 验收项 | 通过判据 | 状态 | 证据 |`，状态在第 4 列；
    但也有几行把 ✅ 写进了判据列，所以第 3、4 列都看。
    """
    p = ROOT / "ACCEPTANCE.md"
    if not p.exists():
        return 0, 0
    ok = total = 0
    for line in p.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 4 or not re.fullmatch(r"A\d{1,2}", cells[0]):
            continue
        total += 1
        if any("✅" in c for c in cells[2:4]):
            ok += 1
    return ok, total


def _lines(paths) -> int:
    return sum(len(p.read_text(encoding="utf-8", errors="ignore").splitlines()) for p in paths)


def build() -> dict:
    demo = _demo_stats()
    ok, total_acc = _acceptance()
    cases_dir = ROOT / "build" / "static-site" / "run"
    cases = len(list(cases_dir.glob("*.json"))) if cases_dir.exists() else 0
    return {
        "generated": time.strftime("%Y-%m-%d %H:%M"),
        "criteria": {"judged": demo["judged"], "total": demo["total"],
                     "unjudged": (demo["total"] or 0) - (demo["judged"] or 0),
                     "failed": demo["failed"], "sections": demo["sections"]},
        "tests": {"count": _test_count()},
        "cases": {"count": cases},
        "acceptance": {"pass": ok, "total": total_acc},
        "size": {
            "src_lines": _lines((ROOT / "src").rglob("*.py")),
            "test_lines": _lines((ROOT / "tests").rglob("*.py")),
            "docs": len(list((ROOT / "docs").glob("*.md"))),
        },
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="算出展示页要用的数字，写 stats.json")
    ap.add_argument("-o", "--out", default=str(ROOT / "build" / "static-site" / "stats.json"))
    a = ap.parse_args(argv)
    stats = build()
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(stats, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"写入 {out}")
    print(f"  判项 {stats['criteria']['judged']}+{stats['criteria']['unjudged']}"
          f"（失败 {stats['criteria']['failed']}）")
    print(f"  单测 {stats['tests']['count']} 条　用例 {stats['cases']['count']} 个"
          f"　验收 {stats['acceptance']['pass']}/{stats['acceptance']['total']}")
    print(f"  规模 源码 {stats['size']['src_lines']:,} 行 / 测试 {stats['size']['test_lines']:,} 行"
          f" / 文档 {stats['size']['docs']} 份")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
