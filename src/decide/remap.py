"""异引脚重映射：目标器件脚位与源器件不一致时，重新计算「每个网络该接目标哪些脚」。

与 pinmap.py 的分工：
    pinmap  回答「两个型号能不能换」——逐脚比对，给出 CONFLICT / REFUSE
    remap   回答「换了以后线怎么走」——产出 net → [目标脚号] 的计划，可直接喂给 replace.js

两条分配规则（刻意不同）：

    电源网（VDD 家族 / VSS 家族）
        不看源脚号，直接连到目标**全部**同角色电源脚。
        理由：电源脚是冗余的，位置本来就因厂家而异；按源脚号硬搬会把 VDD 接到目标的 GPIO 上。

    信号网（NRST / PAx / BOOT0 …）
        按主信号名匹配目标脚号。匹配不上就是硬冲突，拒绝执行。

输出：plan.json（net → 目标脚号列表）+ ECO 列表（新增/移除/保持）+ 冲突。

用法：
    python -m src.decide.remap --graph evidence/health/graph_caseb_before.json \
        --mcu U1 --source CH32V203C8T6 --target GD32E230C8T6 \
        --mcu-json evidence/case-b/mcus.json --out evidence/case-c/plan.json

核心逻辑单独抽成 make_plan()，供 A9 多模型矩阵复用（矩阵需要一个不受模型影响的参照实现）。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.decide.pinmap import canon, func_role  # noqa: E402
from src.health.inspect import infer_rails, is_gnd  # noqa: E402

VDD_FAMILY = ("VDD", "VDDA", "VDDIO", "IOVDD")
VSS_FAMILY = ("VSS", "VSSA")

# 这几个功能的脚位是**唯一**的：一个脚只能干这件事，换了就是另一颗器件。
# 所以对它们先按功能对、再看名字 —— 名字里那些 `PD0` / `PF2` 只是同一脚上的
# 第二功能，不是这块板真正用的那个信号。
FIXED_ROLES = ("OSC_IN", "OSC_OUT", "OSC32_IN", "OSC32_OUT", "NRST", "BOOT0")


def role_of(name: str) -> str:
    m, kind = canon(name)
    if kind != "power":
        return "signal"
    if m in VSS_FAMILY:
        return "vss"
    if m in VDD_FAMILY or m == "VBAT":
        return "vdd"
    return "signal"


def target_pins_by_role(pins: list[dict]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {"vdd": [], "vss": []}

    def num(p):
        return int(p["n"]) if str(p["n"]).isdigit() else 9999

    for p in sorted(pins, key=num):
        r = role_of(p["name"])
        if r in out:
            out[r].append((p["n"], p["name"]))
    return out


def make_plan(graph: dict, mcu: str, target_pins: list[dict], *,
              source_footprint: str = "", target_footprint: str = "") -> dict:
    """给定图 + 目标主控引脚表，产出重映射计划。

    纯函数：不读写磁盘、不连 EDA。A9 矩阵用它做「参照实现」，与模型输出对照。
    """
    tgt_by_role = target_pins_by_role(target_pins)

    # 目标脚号 → 主信号
    tgt_sig: dict[str, str] = {}
    tgt_name: dict[str, str] = {}
    for p in target_pins:
        m, _ = canon(p["name"])
        tgt_sig.setdefault(m, p["n"])
        tgt_name[p["n"]] = p["name"]

    # 目标脚 → 功能角色（晶振/复位/调试口这些「名字各异、用途固定」的脚）
    tgt_by_func: dict[str, list[str]] = {}
    for p in sorted(target_pins, key=lambda x: int(x["n"]) if str(x["n"]).isdigit() else 999):
        r = func_role(p["name"])
        if r:
            tgt_by_func.setdefault(r, []).append(p["n"])

    # 源器件：每个网络的引脚
    mcu_pins = [p for p in graph["pins"].values() if p["designator"] == mcu]
    nets: dict[str, list[dict]] = {}
    for p in mcu_pins:
        if p.get("net"):
            nets.setdefault(p["net"], []).append(p)

    plan: dict[str, list[dict]] = {}
    conflicts: list[dict] = []
    eco: list[dict] = []

    # 判定每个网络属于电源网还是信号网：看源引脚的角色
    for net, pins in nets.items():
        roles = {role_of(p["pinName"]) for p in pins}
        if roles == {"vdd"} or roles == {"vss"}:
            role = roles.pop()
            tps = tgt_by_role[role]
            if not tps:
                conflicts.append({"net": net, "reason": f"目标没有 {role.upper()} 脚"})
                continue
            plan[net] = [{"number": n, "name": nm, "net": net} for n, nm in tps]
            src_roles = sorted({p["pinName"] for p in pins})
            eco.append({"net": net, "action": "reallocate_power",
                        "from": [f"{p['pinNumber']}({p['pinName']})" for p in pins],
                        "to": [f"{n}({nm})" for n, nm in tps],
                        "note": f"按目标电源脚重新分配（源为 {'/'.join(src_roles)}）"})
        else:
            for p in pins:
                m, _ = canon(p["pinName"])
                fr = func_role(p["pinName"])
                tn, by_func = None, False
                # 晶振脚这类「功能固定」的脚，**必须先按功能对**，再按名字对。
                # 实测踩过：源脚名 `OSC_IN/PD0`，canon 认的是 PD0；目标 STM32G0B1
                # 的 PD0 在 38 脚、那里只是普通 GPIO，真正的晶振脚是 8 脚的
                # `PF0-OSC_IN`。按名字配会把晶振接到一个没有振荡器的脚上 ——
                # 计划看起来成立，板子一定是死的。
                if fr in FIXED_ROLES:
                    cand = tgt_by_func.get(fr, [])
                    if len(cand) == 1:
                        tn = cand[0]
                        # 名字对不上才算「按用途将就」。同一个脚位、同一个主信号
                        # （如源 `OSC_IN/PD0` 对目标 `PD0-OSC_IN`）就是原样不动，
                        # 不该报成「需人工确认外围」—— 那会把同脚位换料误判成 HOLD。
                        m_tgt, _ = canon(tgt_name.get(tn, ""))
                        by_func = m_tgt != m
                if tn is None:
                    tn = tgt_sig.get(m)
                if tn is None and fr:
                    # 名字对不上，退一步按功能角色对（晶振/复位/调试口）。
                    # 目标同功能脚**必须唯一**，否则不猜——宁可拒绝。
                    cand = tgt_by_func.get(fr, [])
                    if len(cand) == 1:
                        tn, by_func = cand[0], True
                if tn is None:
                    conflicts.append({"net": net, "pin": p["pinNumber"],
                                      "signal": m, "reason": f"目标无同信号脚（源 {p['pinName']}）"})
                    continue
                plan.setdefault(net, []).append({"number": tn, "name": tgt_name[tn], "net": net})
                note = ("按功能角色匹配（非同名），需人工确认外围取值" if by_func
                        else ("同信号不同脚号" if tn != p["pinNumber"] else "同信号同脚号"))
                eco.append({"net": net,
                            "action": "func_match" if by_func else
                                      ("move" if tn != p["pinNumber"] else "keep"),
                            "from": f"{p['pinNumber']}({p['pinName']})",
                            "to": f"{tn}({tgt_name[tn]})", "note": note})

    # 掉队的源电源脚：目标在那些脚上是 GPIO，连接必须撤掉
    dropped = []
    for net, pins in nets.items():
        for p in pins:
            if role_of(p["pinName"]) in ("vdd", "vss"):
                if p["pinNumber"] not in [x["number"] for x in plan.get(net, [])]:
                    dropped.append({"net": net, "pin": p["pinNumber"], "name": p["pinName"],
                                    "targetThatPin": tgt_name.get(p["pinNumber"], "?"),
                                    "why": "目标该脚位不是电源脚，连接撤销后由其它电源脚承接"})

    # 目标脚占用：两条不同的网络被排到同一个脚上 → 计划不成立。
    # 实测：G0B1 的 36 脚是 `PA14-BOOT0`，SWCLK 按名字对上、BOOT0 按功能对上，
    # 两条网络同时要 36 脚。以前的计划会把两条都塞进去，沙盘照样「越界零变化」，
    # 一直到焊盘上才炸。这里不替人挑赢家：两条都撤出计划，标「未定」交给人。
    pin_clash: list[dict] = []
    used: dict[str, list[str]] = {}
    for net, items in plan.items():
        for x in items:
            used.setdefault(str(x["number"]), []).append(net)
    for num, owners in sorted(used.items(), key=lambda t: int(t[0]) if t[0].isdigit() else 9999):
        if len(owners) < 2:
            continue
        pin_clash.append({"pin": num, "nets": sorted(owners),
                          "targetPinName": tgt_name.get(num, "?"),
                          "why": (f"目标把 {tgt_name.get(num, '?')} 上的几个功能并到一个脚上，"
                                  f"{len(owners)} 条网络要抢这一个脚；"
                                  "要么改电路（去掉其中一条，如 strapping 脚改由电阻固定），"
                                  "要么换一个把这些功能分开的型号")})
        for net in owners:
            plan.pop(net, None)
            for e in eco:
                if e["net"] == net:
                    e["action"] = "pin_clash"
                    e["note"] = (f"与 {'、'.join(x for x in owners if x != net)} "
                                 f"抢 {num} 脚（{tgt_name.get(num, '?')}），未定")

    # 外围核对：每颗 VDD 脚一颗 ≥100nF 去耦
    vdd_pins = [n for n, nm in tgt_by_role["vdd"] if role_of(nm) == "vdd" and canon(nm)[0] in VDD_FAMILY]
    # 统计「一端接电源网、另一端接地」的电容颗数（去耦电容）。
    # 注意：电源网要按电压域账本判，不能拿 role_of 去判网络名——那只对引脚名有效。
    rails = infer_rails(list(graph["nets"]))
    caps = 0
    for d, c in graph["components"].items():
        if not re.search(r"(nF|uF|µF|pF)", str(c.get("value") or "")):
            continue
        cnets = {p["net"] for p in graph["pins"].values()
                 if p["designator"] == d and p.get("net")}
        if any(is_gnd(n) for n in cnets) and any(n in rails for n in cnets):
            caps += 1
    peripheral = {
        "target_vdd_pins": vdd_pins,
        "decoupling_needed": len(vdd_pins),
        "decoupling_present": caps,
        "verdict": "足够" if caps >= len(vdd_pins) else f"少 {len(vdd_pins)-caps} 颗",
    }

    from src.decide import footprint as fp_mod
    footprint_same = fp_mod.same(source_footprint, target_footprint)
    return {
        "mcu": mcu,
        "target_footprint": target_footprint,
        "footprint_same": footprint_same,
        "plan": plan,
        "eco": eco, "dropped": dropped, "conflicts": conflicts,
        "pinClash": pin_clash,
        "peripheral": peripheral,
        "refused": bool(conflicts) or not footprint_same,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="异引脚重映射计划")
    ap.add_argument("--graph", required=True)
    ap.add_argument("--mcu", default="U1")
    ap.add_argument("--source", required=True)
    ap.add_argument("--target", required=True)
    ap.add_argument("--mcu-json", required=True, help="型号→引脚表 的 JSON（含 name/pins）")
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)

    graph = json.loads(Path(a.graph).read_text(encoding="utf-8"))
    mcus = json.loads(Path(a.mcu_json).read_text(encoding="utf-8"))
    src = mcus[a.source]
    tgt = mcus[a.target]

    result = make_plan(
        graph, a.mcu, tgt["pins"],
        source_footprint=(src.get("fp") or src.get("footprint") or ""),
        target_footprint=(tgt.get("fp") or tgt.get("footprint") or ""),
    )
    result["source"] = a.source
    result["target"] = a.target
    plan, eco = result["plan"], result["eco"]

    nets = {p["net"] for p in graph["pins"].values()
            if p["designator"] == a.mcu and p.get("net")}

    print(f"{a.source} → {a.target}　封装：{'同' if result['footprint_same'] else '异'}")
    print(f"网络 {len(nets)} 个，计划 {len(plan)} 个，冲突 {len(result['conflicts'])}")
    print()
    for item in eco:
        mark = {"reallocate_power": "⟳", "move": "→", "keep": "="}[item["action"]]
        print(f"  {mark} {item['net']:<8} {item['from'] if isinstance(item['from'], str) else ','.join(item['from'])}"
              f"  ⇒  {item['to'] if isinstance(item['to'], str) else ','.join(item['to'])}")
    if result["dropped"]:
        print("\n  撤销的源电源脚（目标该脚位是 GPIO）：")
        for d in result["dropped"]:
            print(f"    - {d['net']} 的 {d['pin']}({d['name']})　目标该脚是 {d['targetThatPin']}")
    if result["conflicts"]:
        print("\n  硬冲突：")
        for c in result["conflicts"]:
            print(f"    ! {c}")
    pf = result["peripheral"]
    print(f"\n  外围：目标 VDD 脚 {len(pf['target_vdd_pins'])} 个，去耦需求 {pf['decoupling_needed']} 颗，"
          f"现有 {pf['decoupling_present']} 颗 → {pf['verdict']}")

    print("\n" + "=" * 52)
    if result["refused"]:
        print("判定：REFUSE　存在硬冲突，拒绝执行")
        rc = 2
    else:
        print("判定：GO　可执行重映射")
        rc = 0

    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"已写出 {a.out}")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
