"""A7 拓扑语义等价：总线的挂载关系与上拉归属。

网表 diff 只能证明"引脚集合没变"，证明不了"这条总线还连着同样的一主一从、上拉还在同一电源域"。
本模块把总线读成结构：

    I2C1_SCL = { master: U1.PB6, slaves: [U2.SCL], pullups: [(R4, V33)] }

改版后逐项比对。判定规则（刻意不锁脚号）：

    - 总线名集合一致
    - 每条总线的主控位号一致        （脚号可以变，换芯必变）
    - 每条总线的从设备位号一致
    - 每条总线的上拉「位号 + 所属电源轨」一致   ← 上拉接到另一个电压域是典型的隐性错误

用法：
    python -m src.verify.buscheck --before evidence/case-f/g_before.json \
                                  --after  evidence/case-f/g_after.json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.health.inspect import infer_rails, is_gnd  # noqa: E402

# 总线信号的命名约定。只看「这一根线是什么信号」，不看它在哪个外设实例上。
BUS_SIGNALS = [
    ("SCL", re.compile(r"(?:^|_)SCL\d*$", re.I)),
    ("SDA", re.compile(r"(?:^|_)SDA\d*$", re.I)),
    ("SCK", re.compile(r"(?:^|_)(?:SCK|SCLK|SPI_CLK)\d*$", re.I)),
    ("MOSI", re.compile(r"(?:^|_)(?:MOSI|SPI_MOSI|TX)\d*$", re.I)),
    ("MISO", re.compile(r"(?:^|_)(?:MISO|SPI_MISO|RX)\d*$", re.I)),
]

MASTER_MIN_PINS = 16      # ≥16 脚视为主控级（与 constraints/ledger 的判据一致）
PASSIVE_MAX_PINS = 2      # ≤2 脚视为无源件（电阻/电容）


def bus_signal(net: str) -> str | None:
    """网络名 → 总线信号类型（SCL/SDA/SCK/MOSI/MISO），不是总线网则 None。"""
    for sig, pat in BUS_SIGNALS:
        if pat.search(net):
            return sig
    return None


def _pin_name(graph: dict, member: str) -> str:
    for p in graph["pins"].values():
        if p["designator"] == member.split(".")[0] and str(p["pinNumber"]) == member.split(".")[-1]:
            return p.get("pinName") or ""
    return ""


def _other_net_of_passive(graph: dict, designator: str, on_net: str) -> str | None:
    """两脚器件在 on_net 之外的另一端接哪个网络。"""
    others = [p["net"] for p in graph["pins"].values()
              if p["designator"] == designator and p.get("net") and p["net"] != on_net]
    return others[0] if len(others) == 1 else None


def describe(graph: dict, net: str) -> dict:
    """把一条总线网读成 {master, slaves, pullups, float_pullups}。"""
    rails = infer_rails(list(graph["nets"]))
    comps = graph["components"]
    members = [f"{c['designator']}.{c['pinNumber']}" for c in graph["nets"].get(net, [])]

    master, slaves, pullups, floating = [], [], [], []
    for m in members:
        d = m.split(".")[0]
        pins = int((comps.get(d) or {}).get("pinCount") or 0)
        item = {"ref": d, "pin": m.split(".")[-1], "pinName": _pin_name(graph, m)}
        if pins >= MASTER_MIN_PINS:
            master.append(item)
        elif pins <= PASSIVE_MAX_PINS:
            # 无源件：看另一端接哪。接电源轨 = 上拉/下拉；接 GND = 下拉
            other = _other_net_of_passive(graph, d, net)
            if other is None:
                floating.append({**item, "other": None, "why": "另一端不在单一网络"})
            elif is_gnd(other):
                pullups.append({**item, "rail": "GND", "kind": "pull-down"})
            elif other in rails:
                pullups.append({**item, "rail": other, "kind": "pull-up"})
            else:
                floating.append({**item, "other": other, "why": f"另一端接 {other}（非电源轨）"})
        else:
            slaves.append(item)

    return {"net": net, "signal": bus_signal(net),
            "master": master, "slaves": slaves, "pullups": pullups, "floating": floating,
            "members": len(members)}


def scan(graph: dict) -> dict:
    """扫出全部总线网，按「前缀 + 实例」聚成总线。"""
    out = {}
    for net in graph["nets"]:
        if bus_signal(net) is None:
            continue
        d = describe(graph, net)
        # 有主控或从设备才算总线（避免把「只有一个上拉和地」的网络误认成总线）
        if d["master"] or d["slaves"]:
            out[net] = d
    return out


def _sig_set(items, key) -> frozenset:
    return frozenset(key(i) for i in items)


def compare(before: dict, after: dict) -> tuple[bool, list[str], dict]:
    """逐总线比对。返回 (ok, 差异说明, 明细)。"""
    fb, fa = scan(before), scan(after)
    lines, fails, detail = [], [], {}

    only_b, only_a = sorted(set(fb) - set(fa)), sorted(set(fa) - set(fb))
    if only_b:
        fails.append(f"总线消失：{only_b}")
    if only_a:
        fails.append(f"出现未声明的总线：{only_a}")

    for net in sorted(set(fb) & set(fa)):
        b, a = fb[net], fa[net]
        mb = _sig_set(b["master"], lambda x: x["ref"])
        ma = _sig_set(a["master"], lambda x: x["ref"])
        sb = _sig_set(b["slaves"], lambda x: x["ref"])
        sa = _sig_set(a["slaves"], lambda x: x["ref"])
        pb = _sig_set(b["pullups"], lambda x: (x["ref"], x["rail"], x["kind"]))
        pa = _sig_set(a["pullups"], lambda x: (x["ref"], x["rail"], x["kind"]))

        row = {"net": net, "signal": b["signal"],
               "master": [sorted(mb), sorted(ma)],
               "slaves": [sorted(sb), sorted(sa)],
               "pullups": [sorted(f"{r}@{rail}" for r, rail, _ in pb),
                           sorted(f"{r}@{rail}" for r, rail, _ in pa)]}

        if mb != ma:
            fails.append(f"{net} 主控变化：{sorted(mb)} → {sorted(ma)}")
        if sb != sa:
            fails.append(f"{net} 从设备变化：{sorted(sb)} → {sorted(sa)}")
        if pb != pa:
            # 上拉换到另一个电源域是隐性错误，单列说明
            rb = {f"{r}@{rail}" for r, rail, _ in pb}
            ra = {f"{r}@{rail}" for r, rail, _ in pa}
            fails.append(f"{net} 上下拉归属变化：{sorted(rb)} → {sorted(ra)}")
        detail[net] = row

        # 主控脚号变了不算问题（换芯必变），但脚名/信号要能对上
        mb_pin = {x["ref"]: x["pin"] for x in b["master"]}
        ma_pin = {x["ref"]: x["pin"] for x in a["master"]}
        moved = {r: (mb_pin[r], ma_pin[r]) for r in mb_pin if r in ma_pin and mb_pin[r] != ma_pin[r]}
        if moved:
            row["master_pin_moved"] = moved      # 记录但不判失败

    return (not fails), fails, detail


def report(before: dict, after: dict, ok: bool, fails: list[str], detail: dict) -> list[str]:
    L = []
    L.append(f"总线数　改版前 {len(scan(before))}　改版后 {len(scan(after))}")
    L.append("")
    L.append(f"{'总线':<12}{'主控':<12}{'从设备':<14}{'上下拉':<18}变化")
    for net, row in sorted(detail.items()):
        m = ",".join(row["master"][1]) or "无"
        s = ",".join(row["slaves"][1]) or "无"
        p = ",".join(row["pullups"][1]) or "无"
        moved = row.get("master_pin_moved") or {}
        chg = "主控脚号 " + "；".join(f"{r}.{a}→{b}" for r, (a, b) in moved.items()) if moved else "无"
        L.append(f"{net:<12}{m:<12}{s:<14}{p:<18}{chg}")
    L.append("")
    if fails:
        L.append("差异：")
        for f in fails:
            L.append(f"  - {f}")
    else:
        L.append("差异：**0**（总线名 / 主控 / 从设备 / 上下拉归属 全部等价）")
    return L


def main(argv=None) -> int:
    from src.ingest.build_graph import build_graph

    ap = argparse.ArgumentParser(description="A7 总线挂载关系等价校验")
    ap.add_argument("--before", required=True, help="改版前 design.graph.json 或原始网表")
    ap.add_argument("--after", required=True, help="改版后 design.graph.json 或原始网表")
    ap.add_argument("--json-out", default=None)
    a = ap.parse_args(argv)

    def load(p):
        raw = json.loads((ROOT / p).read_text(encoding="utf-8") if not Path(p).is_absolute()
                         else Path(p).read_text(encoding="utf-8"))
        return raw if {"nets", "components", "pins"} <= set(raw) else build_graph(raw)

    gb, ga = load(a.before), load(a.after)
    ok, fails, detail = compare(gb, ga)
    print("\n".join(report(gb, ga, ok, fails, detail)))
    print("\n" + "=" * 56)
    print(f"判定：{'PASS' if ok else 'FAIL'}　总线语义{'等价' if ok else '已改变'}")

    if a.json_out:
        out = Path(a.json_out)
        if not out.is_absolute():
            out = ROOT / out
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({"ok": ok, "fails": fails, "buses": detail,
                                   "before": {k: {kk: vv for kk, vv in v.items() if kk != 'members'}
                                              for k, v in scan(gb).items()},
                                   "after": {k: {kk: vv for kk, vv in v.items() if kk != 'members'}
                                             for k, v in scan(ga).items()}},
                                  ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"已写出 {a.json_out}")
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
