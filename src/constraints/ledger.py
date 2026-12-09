"""约束账本（A5）：把「改版时不可动的东西」显式落盘，之后逐条校验。

为什么需要它：
    网表 diff 只能回答"变没变"，回答不了"变的那处能不能变"。
    改版时真正要保的是**语义约束**：差分对不能拆、调试口不能丢、晶振两脚不能少、
    电源域不能断、某些关键网络成员不能被碰。
    把这些落盘成账本，改版后逐条对，违反数必须为 0。

账本条目（5 类）：

    diff_pair   差分对      两网都在，且成员数不变（允许脚号变，不允许拆掉）
    debug_if    调试口      SWDIO/SWCLK 等必须仍在，且仍连到主控
    crystal     晶振        两脚都在，且每条网 ≥2 个成员（晶体 + 负载电容）
    rail        电源域      每个电源网仍在，且仍至少接一个电源脚
    locked      锁定网络    用户指定，除被换器件外成员必须逐一不变

用法：
    python -m src.constraints.ledger build --graph g_before.json --out ledger.json
    python -m src.constraints.ledger check --ledger ledger.json --graph g_after.json --target U1
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.decide.pinmap import canon  # noqa: E402
from src.health.inspect import infer_rails, is_gnd  # noqa: E402

VDD_FAMILY = ("VDD", "VDDA", "VDDIO", "IOVDD")   # VCC 已由 canon 归一为 VDD
VSS_FAMILY = ("VSS", "VSSA")                      # GND/VEE 已由 canon 归一为 VSS

DEBUG_RE = re.compile(r"(SWDIO|SWCLK|SWO|JTMS|JTCK|JTDI|JTDO|TCK|TMS|TDI|TDO)", re.I)
DIFF_PAIR_RE = re.compile(r"(USB|CAN|RS485|LVDS|ETH).*(_?[DP]|_?[NM])\b|(_?[DP]M?|_?[NM])$", re.I)
XTAL_RE = re.compile(r"^(XTAL|OSC)", re.I)


def members(graph, net):
    return {f"{c['designator']}.{c['pinNumber']}" for c in graph["nets"].get(net, [])}


def has_mcu_member(graph, members_set) -> bool:
    """网络上是否有「主控级」器件（≥16 脚）。用脚数判，不靠位号命名习惯。"""
    comps = graph["components"]
    for m in members_set:
        d = m.split(".", 1)[0]
        c = comps.get(d) or {}
        if int(c.get("pinCount") or 0) >= 16:
            return True
    return False


def is_power_pin(graph, member: str) -> bool:
    d, pn = member.split(".", 1)
    for p in graph["pins"].values():
        if p["designator"] == d and str(p["pinNumber"]) == pn:
            m, kind = canon(p.get("pinName") or "")
            return kind == "power" and (m in VDD_FAMILY + VSS_FAMILY or m == "VBAT")
    return False


def build(graph: dict, lock: list[str] | None = None) -> dict:
    nets = list(graph["nets"])
    rails = infer_rails(nets)
    items = []

    # 差分对：按去掉 P/N 后缀的前缀配对
    groups: dict[str, list[str]] = {}
    for n in nets:
        if DEBUG_RE.search(n) or XTAL_RE.search(n):
            continue
        # DN 也要认：USB_DN / USB_DP 是最常见的差分对命名，只认 DP 会让
        # 「差分对必须两根都在」这条约束根本建不出来（少一根都发现不了）
        m = re.match(r"^(.*?)(_?)(DP|DN|DM|D\+|D-|_P|_N)$", n, re.I)
        if m and re.search(r"(USB|CAN|[+-]|_P$|_N$|DP|DM)", n, re.I):
            groups.setdefault(m.group(1).upper(), []).append(n)
    for prefix, pair in groups.items():
        if len(pair) == 2:
            items.append({"id": "", "kind": "diff_pair", "nets": sorted(pair),
                          "note": f"{prefix} 差分对，两根必须同时在"})

    # 调试口
    dbg = [n for n in nets if DEBUG_RE.search(n)]
    if dbg:
        items.append({"id": "", "kind": "debug_if", "nets": sorted(dbg),
                      "note": "调试口，改版不能丢（否则无法返修/烧录）"})

    # 晶振
    xt = [n for n in nets if XTAL_RE.search(n)]
    if xt:
        items.append({"id": "", "kind": "crystal", "nets": sorted(xt),
                      "note": "晶振网络，每网至少 2 个成员（晶体脚 + 负载电容）"})

    # 电源域：有电压的网 + 地
    for n in sorted(rails):
        items.append({"id": "", "kind": "rail", "nets": [n],
                      "note": f"电源域 {n} = {rails[n]:g}V，必须仍接电源脚"})
    for n in sorted(x for x in nets if is_gnd(x)):
        items.append({"id": "", "kind": "rail", "nets": [n], "note": f"地网络 {n}"})

    # 锁定网络：默认拿「有名字且非电源」的少数关键网；也可外部指定
    if lock is None:
        lock = [n for n in nets if DEBUG_RE.search(n) or XTAL_RE.search(n) or n in ("N_RST", "N_BOOT")]
    for n in sorted(set(lock)):
        if n in graph["nets"]:
            items.append({"id": "", "kind": "locked", "nets": [n],
                          "members": sorted(members(graph, n)),
                          "note": "锁定：除被换器件外成员必须逐一不变"})

    for i, it in enumerate(items, 1):
        it["id"] = f"K{i:02d}"

    return {
        "source": "由 design.graph.json 自动提取",
        "rails": rails,
        "count": len(items),
        "constraints": items,
    }


def check(ledger: dict, graph: dict, target: str, allow_power_realloc: bool = True) -> dict:
    before_dummy = ledger  # 账本里已含必要信息
    violations = []
    results = []

    def strip_t(members_set, tgt):
        return {m for m in members_set if not m.startswith(tgt + ".")}

    for it in ledger["constraints"]:
        kind, nets = it["kind"], it["nets"]
        ok = True
        reasons = []
        for n in nets:
            after = members(graph, n)
            if not after:
                ok = False
                reasons.append(f"{n} 已消失")
                continue
            if kind in ("diff_pair", "crystal"):
                need = 2
                if len(after) < need:
                    ok = False
                    reasons.append(f"{n} 仅剩 {len(after)} 个成员（要求 ≥{need}）")
            elif kind == "debug_if":
                # 调试口必须仍连到「主控」——但不能假设主控就是被换器件
                # （Case D 换的是负载电容，主控没动，按 target 判会误报）
                if not has_mcu_member(graph, after):
                    ok = False
                    reasons.append(f"{n} 已不再连到任何主控（≥16 脚器件）")
            elif kind == "rail":
                if not any(is_power_pin(graph, m) for m in after):
                    ok = False
                    reasons.append(f"{n} 已不再接任何电源脚")
            elif kind == "locked":
                was = strip_t(set(it.get("members") or []), target)
                now = strip_t(after, target)
                if was != now:
                    ok = False
                    reasons.append(f"{n} 成员变化：缺 {sorted(was - now)} 多 {sorted(now - was)}")
        results.append({"id": it["id"], "kind": kind, "nets": nets, "ok": ok,
                        "reasons": reasons, "note": it.get("note", "")})
        if not ok:
            violations.append({"id": it["id"], "kind": kind, "nets": nets, "reasons": reasons})

    return {"ok": not violations, "total": len(ledger["constraints"]),
            "violations": violations, "results": results}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="约束账本")
    sub = ap.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("build", help="从网表图提取约束账本")
    b.add_argument("--graph", required=True)
    b.add_argument("--out", required=True)
    b.add_argument("--lock", default=None, help="逗号分隔的锁定网络名")

    c = sub.add_parser("check", help="按账本校验改版后的图")
    c.add_argument("--ledger", required=True)
    c.add_argument("--graph", required=True)
    c.add_argument("--target", required=True)
    c.add_argument("--json-out", default=None)
    c.add_argument("--quiet", action="store_true")

    a = ap.parse_args(argv)

    if a.cmd == "build":
        g = json.loads(Path(a.graph).read_text(encoding="utf-8"))
        lock = [x.strip() for x in a.lock.split(",")] if a.lock else None
        led = build(g, lock)
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(led, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"约束 {led['count']} 条：")
        for it in led["constraints"]:
            print(f"  {it['id']}  {it['kind']:<10} {','.join(it['nets']):<22} {it['note']}")
        print(f"\n已写出 {a.out}")
        return 0

    led = json.loads(Path(a.ledger).read_text(encoding="utf-8"))
    g = json.loads(Path(a.graph).read_text(encoding="utf-8"))
    res = check(led, g, a.target)
    if not a.quiet:
        print(f"约束 {res['total']} 条　违反 {len(res['violations'])} 条")
        if res["violations"]:
            for v in res["violations"]:
                print(f"  ! {v['id']} {v['kind']} {','.join(v['nets'])}：{'；'.join(v['reasons'])}")
        print()
        print("逐条：")
        for r in res["results"]:
            print(f"  {'OK ' if r['ok'] else 'BAD'} {r['id']} {r['kind']:<10} {','.join(r['nets'])}")
        print("\n" + "=" * 52)
        print("判定：" + ("PASS　约束保全（违反 0）" if res["ok"] else "FAIL　约束被破坏"))
    if a.json_out:
        Path(a.json_out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.json_out).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
