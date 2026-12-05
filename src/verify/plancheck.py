"""按计划校验：实际网表是否 == 基线网表 + 重映射计划。

这是「零意外差异」在异引脚场景下的正确写法：

    普通 diff 只能告诉你「这两个网络变了」；
    plancheck 能告诉你「变的这两处，是否正好是计划里写明的那两处」。

做三件事：
    1. 以基线网表为基础，按 plan 把目标器件在该网上的引脚**整组替换**为新脚号 → 期望网表
    2. 与实测网表逐网络比对
    3. 任何计划外的差异 → FAIL；计划内的连接缺失 → FAIL

用法：
    python -m src.verify.plancheck --before g_before.json --after g_after.json \
        --plan plan.json --mcu U1
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def sig(graph: dict, mcu: str) -> dict[str, set[str]]:
    """{网络: {成员}}，成员形如 U1.7。"""
    out: dict[str, set[str]] = {}
    for n, conns in graph["nets"].items():
        out[n] = {f"{c['designator']}.{c['pinNumber']}" for c in conns}
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="按重映射计划校验网表")
    ap.add_argument("--before", required=True)
    ap.add_argument("--after", required=True)
    ap.add_argument("--plan", required=True)
    ap.add_argument("--mcu", default="U1")
    ap.add_argument("--json-out", default=None)
    a = ap.parse_args(argv)

    gb = json.loads(Path(a.before).read_text(encoding="utf-8"))
    ga = json.loads(Path(a.after).read_text(encoding="utf-8"))
    plan = json.loads(Path(a.plan).read_text(encoding="utf-8"))

    sb = sig(gb, a.mcu)
    sa = sig(ga, a.mcu)

    # 期望：基线里该网络去掉目标器件的全部引脚，再按计划补上新脚号
    expected: dict[str, set[str]] = {}
    for net, members in sb.items():
        others = {m for m in members if not m.startswith(a.mcu + ".")}
        tgt = {f"{a.mcu}.{p['number']}" for p in plan["plan"].get(net, [])}
        expected[net] = others | tgt

    unexplained: list[str] = []
    missing: list[str] = []

    if set(expected) != set(sa):
        unexpl_net = sorted(set(sa) - set(expected))
        gone_net = sorted(set(expected) - set(sa))
        if unexpl_net:
            unexplained.append(f"出现计划外网络 {unexpl_net}")
        if gone_net:
            unexplained.append(f"网络消失 {gone_net}")

    for net in sorted(set(expected) & set(sa)):
        exp, act = expected[net], sa[net]
        extra = act - exp
        lack = exp - act
        if extra:
            unexplained.append(f"{net} 多出 {sorted(extra)}")
        if lack:
            missing.append(f"{net} 缺少计划内的 {sorted(lack)}")

    # 只统计目标器件引脚层面的差异，其他器件的差异一律算意外
    other_changes = []
    for net in sorted(set(sb) & set(sa)):
        ob = {m for m in sb[net] if not m.startswith(a.mcu + ".")}
        oa = {m for m in sa[net] if not m.startswith(a.mcu + ".")}
        if ob != oa:
            other_changes.append(f"{net}: 非目标器件变化 缺{sorted(ob-oa)} 多{sorted(oa-ob)}")

    # 报告
    print(f"重映射计划校验：{plan['source']} → {plan['target']}")
    print(f"网络 {len(expected)} 个，计划覆盖 {len(plan['plan'])} 个")
    print()
    print("计划内的变更（预期，不算问题）：")
    for net in sorted(expected):
        b_mcu = {m.split(".", 1)[1] for m in sb.get(net, set()) if m.startswith(a.mcu + ".")}
        a_mcu = {m.split(".", 1)[1] for m in sa.get(net, set()) if m.startswith(a.mcu + ".")}
        if b_mcu != a_mcu:
            print(f"  {net:<8} 旧脚 {sorted(b_mcu, key=int)} → 新脚 {sorted(a_mcu, key=int)}")

    if missing:
        print("\n计划内未落实：")
        for m in missing:
            print("  ! " + m)
    if other_changes:
        print("\n非目标器件的变化（严重）：")
        for m in other_changes:
            print("  ! " + m)
    if unexplained:
        print("\n计划外差异：")
        for m in unexplained:
            print("  ! " + m)

    ok = not unexplained and not missing and not other_changes
    print("\n" + "=" * 52)
    print(("判定：PASS　实际网表 == 基线 + 计划（零意外差异）" if ok
           else "判定：FAIL　存在计划外差异或未落实项"))

    if a.json_out:
        Path(a.json_out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.json_out).write_text(json.dumps({
            "ok": ok, "unexplained": unexplained, "missing": missing,
            "other_device_changes": other_changes,
        }, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
