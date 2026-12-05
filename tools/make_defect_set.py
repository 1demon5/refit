"""缺陷注入集：在一块已知正常的网表上，逐个植入 12 个「现实中真会发生」的错误。

为什么要注入而不是找现成的坏板：
    公开工程里能直接拿来当反例的极少，而且缺陷类型不可控。注入法可以对每个缺陷
    精确标注「应该由哪条规则抓到、在哪个器件上」，这样检出率/误报率才是可算的。

诚实声明（写进报告里）：
    缺陷集是按**已实现规则的判定模式**构造的，因此衡量的是「规则是否按设计触发」，
    不是「规则覆盖真实世界的全部缺陷」。后者需要更大规模的第三方缺陷语料。

用法：
    python tools/make_defect_set.py --graph evidence/health/graph_clean.json \
                                    --out evidence/health/defects
"""

from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path

# 每条：id、期望被哪条规则抓到、目标器件、人类描述、变异操作
DEFECTS = [
    ("D01", "CAP_VOLTAGE_DERATING", "C3", "VBUS(5V) 上的 10uF 用了 4V 耐压",
     {"op": "set_prop", "ref": "C3", "prop": "Voltage Rating", "value": "4V"}),
    ("D02", "CAP_VOLTAGE_DERATING", "C3", "VBUS(5V) 上用 5V 耐压，无降额",
     {"op": "set_prop", "ref": "C3", "prop": "Voltage Rating", "value": "5V"}),
    ("D03", "CAP_VOLTAGE_DERATING", "C4", "VBAT(3.7V) 上的 1uF 用了 2.5V 耐压",
     {"op": "set_prop", "ref": "C4", "prop": "Voltage Rating", "value": "2.5V"}),
    ("D04", "CAP_VOLTAGE_DERATING", "C4", "VBAT(3.7V) 上用 4V 耐压，降额不足",
     {"op": "set_prop", "ref": "C4", "prop": "Voltage Rating", "value": "4V"}),

    ("D05", "SUPPLY_OUT_OF_RANGE", "U2", "3.3V 专用型号代 3.7V 锂电（上限 3.6V）",
     {"op": "set_prop", "ref": "U2", "prop": "Voltage - Supply", "value": "3V~3.6V"}),
    ("D06", "SUPPLY_OUT_OF_RANGE", "U2", "5V 型号代 3.7V 锂电（下限 4V，欠压）",
     {"op": "set_prop", "ref": "U2", "prop": "Voltage - Supply", "value": "4V~15V"}),
    ("D07", "SUPPLY_OUT_OF_RANGE", "U2", "低压型号代 3.7V 锂电（上限 3V）",
     {"op": "set_prop", "ref": "U2", "prop": "Voltage - Supply", "value": "2V~3V"}),

    ("D08", "MISSING_DECOUPLING", "U2", "删掉 555 的 VBAT 去耦电容 C4",
     {"op": "del_component", "ref": "C4"}),
    ("D09", "MISSING_DECOUPLING", "U3", "删掉充电 IC 的 VBUS 去耦电容 C3",
     {"op": "del_component", "ref": "C3"}),
    ("D10", "MISSING_DECOUPLING", "U2", "去耦电容容值降到 47nF",
     {"op": "set_prop", "ref": "C4", "prop": "Value", "value": "47nF"}),

    ("D11", "PULLUP_DOMAIN_MISMATCH", "R1", "R1 上拉改到 VBUS(5V)，超过 555 输入耐压 4.5V",
     {"op": "move_pin_then_set", "ref": "R1", "pin": "1", "to_net": "VBUS",
      "target": "U2", "prop": "Voltage - Supply", "value": "3V~4.5V"}),
    ("D12", "PULLUP_DOMAIN_MISMATCH", "R2", "R2 上拉改到 VBUS(5V)，超过 555 输入耐压 4.5V",
     {"op": "move_pin_then_set", "ref": "R2", "pin": "1", "to_net": "VBUS",
      "target": "U2", "prop": "Voltage - Supply", "value": "3V~4.5V"}),
]


def find_component(netlist: dict, designator: str):
    for cid, c in netlist["components"].items():
        if c["props"].get("Designator") == designator:
            return cid, c
    return None, None


def apply(netlist: dict, mut: dict) -> bool:
    op = mut["op"]
    cid, comp = find_component(netlist, mut["ref"])
    if op == "set_prop":
        if not cid:
            return False
        comp["props"][mut["prop"]] = mut["value"]
        return True
    if op == "del_component":
        if not cid:
            return False
        netlist["components"].pop(cid)
        return True
    if op == "move_pin_then_set":
        if not cid:
            return False
        pim = comp.get("pinInfoMap") or {}
        if mut["pin"] not in pim:
            return False
        pim[mut["pin"]]["net"] = mut["to_net"]
        tcid, tcomp = find_component(netlist, mut["target"])
        if not tcid:
            return False
        tcomp["props"][mut["prop"]] = mut["value"]
        return True
    return False


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--graph", default="evidence/health/graph_clean.json")
    ap.add_argument("--netlist", default="evidence/case-a/netlist_before.raw",
                    help="原始网表（注入在网表层做，图由 build_graph 重新生成）")
    ap.add_argument("--out", default="evidence/health/defects")
    a = ap.parse_args(argv)

    src = json.loads(Path(a.netlist).read_text(encoding="utf-8"))
    out_dir = Path(a.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = []
    for did, rule, ref, desc, mut in DEFECTS:
        nl = copy.deepcopy(src)
        ok = apply(nl, mut)
        p = out_dir / f"{did}.raw"
        p.write_text(json.dumps(nl, ensure_ascii=False), encoding="utf-8")
        manifest.append({"id": did, "expect_rule": rule, "target": ref,
                         "desc": desc, "applied": ok, "file": str(p)})
        print(f"{did} [{rule:<24}] {ref:<4} {'OK ' if ok else 'FAIL'} {desc}")
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n共 {len(manifest)} 个缺陷 → {out_dir}")
    return 0 if all(m["applied"] for m in manifest) else 1


if __name__ == "__main__":
    raise SystemExit(main())
