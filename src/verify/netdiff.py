"""通用网表比对：任意两份导出的网表，逐网络比引脚成员。

与 case_a.py 的区别：不连 EDA，只吃两份已导出的网表文件，因此可以比较
「同一工程在不同时刻」的两份快照（换芯前后都在一个工程里完成的情况）。

用法：
    python -m src.verify.netdiff --before a.raw --after b.raw --target U1
    python -m src.verify.netdiff --before a.raw --after b.raw --target U1 --allow-extra
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.ingest.build_graph import build_graph  # noqa: E402


def sig(graph: dict) -> dict[str, frozenset[str]]:
    return {n: frozenset(f"{c['designator']}.{c['pinNumber']}" for c in v)
            for n, v in graph["nets"].items()}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="两份网表逐网络比对")
    ap.add_argument("--before", required=True)
    ap.add_argument("--after", required=True)
    ap.add_argument("--target", default=None, help="被换掉的位号，如 U1")
    ap.add_argument("--label", default="", help="标题，如 Case B")
    a = ap.parse_args(argv)

    gb = build_graph(json.loads(Path(a.before).read_text(encoding="utf-8")))
    ga = build_graph(json.loads(Path(a.after).read_text(encoding="utf-8")))
    sb, sa = sig(gb), sig(ga)

    fails = []
    print(f"{a.label}　网表比对")
    print(f"器件数　　{len(gb['components'])} / {len(ga['components'])}")
    if len(gb["components"]) != len(ga["components"]):
        fails.append("器件数变化")
    print(f"网络数　　{len(sb)} / {len(sa)}")
    if set(sb) != set(sa):
        fails.append(f"网络名集合不同：仅前有 {sorted(set(sb)-set(sa))} 仅后有 {sorted(set(sa)-set(sb))}")

    diff = [n for n in sorted(set(sb) & set(sa)) if sb[n] != sa[n]]
    print(f"差异网络　{len(diff)} 个" + (f"：{diff}" if diff else "（无）"))
    for n in diff:
        print(f"    {n}: 缺 {sorted(sb[n]-sa[n])} 多 {sorted(sa[n]-sb[n])}")
    if diff:
        fails.append(f"{len(diff)} 个网络成员变化")

    if ga["singlePinNets"]:
        fails.append(f"单引脚网络 {list(ga['singlePinNets'])}")

    if a.target:
        cb, ca = gb["components"].get(a.target), ga["components"].get(a.target)
        if not cb or not ca:
            fails.append(f"找不到目标器件 {a.target}")
        else:
            print(f"\n目标器件 {a.target}")
            print(f"    换芯前：{cb['manufacturerPart']}　{cb['supplierPart']}　"
                  f"{cb['supplierFootprint']}　{cb['pinCount']} 脚")
            print(f"    换芯后：{ca['manufacturerPart']}　{ca['supplierPart']}　"
                  f"{ca['supplierFootprint']}　{ca['pinCount']} 脚")
            if cb["supplierPart"] == ca["supplierPart"]:
                fails.append("目标器件料号未变")
            if cb["supplierFootprint"] != ca["supplierFootprint"]:
                fails.append("目标器件封装变了")
            if cb["pinCount"] != ca["pinCount"]:
                fails.append("目标器件引脚数变了")
            bp = {p["pinNumber"]: p["pinName"] for p in gb["pins"].values() if p["designator"] == a.target}
            ap_ = {p["pinNumber"]: p["pinName"] for p in ga["pins"].values() if p["designator"] == a.target}
            named = {k: (bp[k], ap_[k]) for k in bp if ap_.get(k) != bp[k]}
            print(f"    引脚名变化 {len(named)} 处" + (f"，例：{dict(list(named.items())[:3])}" if named else ""))

    print(f"\n未连接（换芯后）{len(ga['unconnectedPins'])} 个")
    print("=" * 52)
    if fails:
        print("判定：FAIL")
        for f in fails:
            print("  · " + f)
        return 1
    print("判定：PASS　零意外差异")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
