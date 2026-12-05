"""改版前后体检对比（A11）：证明换芯/换主控没有引入新隐患。

用法：
    python -m src.health.delta --before rep_before.json --after rep_after.json

判定：新增隐患数 = 0（按 规则+器件+网络 三元组比较）。
消失的隐患单独列出——那是"改版顺手修好了"，不算问题但要看一眼。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def key(f: dict) -> tuple[str, str, str]:
    return (f["rule"], f.get("ref", ""), f.get("net", ""))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="改版前后体检对比")
    ap.add_argument("--before", required=True)
    ap.add_argument("--after", required=True)
    ap.add_argument("--label", default="")
    a = ap.parse_args(argv)

    rb = json.loads(Path(a.before).read_text(encoding="utf-8"))
    ra = json.loads(Path(a.after).read_text(encoding="utf-8"))
    kb = {key(f) for f in rb["findings"]}
    ka = {key(f) for f in ra["findings"]}

    new = sorted(ka - kb)
    gone = sorted(kb - ka)

    print(f"{a.label}　体检对比（改版前 → 改版后）")
    print(f"  条目　{rb['summary']['total']} → {ra['summary']['total']}"
          f"　（error {rb['summary']['error']}→{ra['summary']['error']}"
          f"　warn {rb['summary']['warn']}→{ra['summary']['warn']}）")
    print(f"  新增隐患　{len(new)}")
    for k in new:
        f = next(x for x in ra["findings"] if key(x) == k)
        print(f"      + [{f['severity']}] {k[0]} {k[1]} {k[2]}：{f['detail']}")
    if gone:
        print(f"  消失隐患　{len(gone)}")
        for k in gone:
            print(f"      - {k[0]} {k[1]} {k[2]}")
    print("=" * 52)
    if new:
        print("判定：FAIL　改版引入了新隐患")
        return 1
    print("判定：PASS　改版未引入新隐患")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
