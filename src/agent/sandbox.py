"""改版沙盘：在内存里合成「改完之后」的图，一个字节都不写回工程。

为什么要沙盘
------------
约束账本、体检、零差异自证，三样都需要一张「改完之后的图」。
真去改工程再读回来：一是慢，二是中途失败会在用户工程里留下半成品
——A8 明确要求「拒绝时不留半成品」，沙盘从源头上满足这条。

所以顺序是：内存里推演 → 判据全部通过 → 才交给人去落地。

沙盘不假装做过的事
------------------
器件库 uuid（device / symbol）没有目标型号的信息，沙盘**不改**它，
只在图上标记 `refit.pending`，提示必须人工重新绑定器件库。
假装改过会让后续 DRC/导入拿错的符号去比对，比不改更糟。
"""

from __future__ import annotations

import copy


def apply_plan(graph: dict, mcu: str, plan: dict[str, list[dict]], target: dict) -> dict:
    """按重映射计划合成改版后的图。

    plan: {网络名: [{"number": "36", "name": "VDD_2", "net": "V33"}, ...]}
    target: 型号条目（name / fp / lcsc / pins）
    """
    g = copy.deepcopy(graph)
    comp = g["components"].get(mcu)
    if comp is None:
        raise KeyError(f"图里没有位号 {mcu}")

    before_pins = {k: v for k, v in g["pins"].items() if v["designator"] == mcu}
    before_nets = {n: [c for c in conns] for n, conns in g["nets"].items()}

    # 1. 器件属性：只改我们确实知道的字段
    comp["manufacturerPart"] = target.get("name", comp.get("manufacturerPart"))
    if target.get("fp") or target.get("footprint"):
        comp["footprintName"] = target.get("fp") or target.get("footprint")
    if target.get("lcsc"):
        comp["supplierPart"] = target["lcsc"]
    comp["pinCount"] = len(target.get("pins") or [])
    comp["refit"] = {
        "from": graph["components"][mcu].get("manufacturerPart", ""),
        "to": target.get("name", ""),
        "pending": ["device_uuid", "symbol_uuid"],
        "note": "器件库 uuid 与符号未替换，落地前必须在 EDA 里重新绑定（沙盘不猜）",
    }

    # 2. 清掉该器件原有引脚与它在各网络里的成员身份
    for key in list(g["pins"]):
        if g["pins"][key]["designator"] == mcu:
            del g["pins"][key]
    for n, conns in g["nets"].items():
        g["nets"][n] = [c for c in conns if c["designator"] != mcu]

    # 3. 按计划重建：目标脚号 + 目标脚名
    assigned: set[str] = set()
    for net, pins in plan.items():
        for p in pins:
            num = str(p["number"])
            name = p.get("name", "")
            assigned.add(num)
            g["pins"][f"{mcu}.{num}"] = {
                "designator": mcu,
                "pinNumber": num,
                "pinName": name,
                "net": net,
                "pinClass": "",
                "diffPairClass": "",
            }
            g["nets"].setdefault(net, []).append(
                {"designator": mcu, "pinNumber": num, "pinName": name}
            )

    # 4. 没被计划覆盖的脚：按目标器件补上，net 留空（悬空但存在）
    for p in target.get("pins") or []:
        num = str(p["n"])
        if num in assigned:
            continue
        g["pins"][f"{mcu}.{num}"] = {
            "designator": mcu,
            "pinNumber": num,
            "pinName": p.get("name", ""),
            "net": "",
            "pinClass": "",
            "diffPairClass": "",
        }

    # 5. 清掉变空的网络
    for n in [n for n, c in g["nets"].items() if not c]:
        del g["nets"][n]

    g["_refit"] = {
        "mcu": mcu,
        "before": {"nets": len(before_nets), "mcu_pins": len(before_pins)},
        "after": {"nets": len(g["nets"]), "mcu_pins": len(
            [1 for v in g["pins"].values() if v["designator"] == mcu])},
    }
    return g


def diff_outside(before: dict, after: dict, mcu: str) -> dict:
    """除被换器件外，网表有没有被动过。

    这是「零意外差异」在沙盘阶段的正确写法：把 mcu 从两侧成员里剔掉，
    剩下的必须逐网络完全相等。任何一处不等，都是计划越界了。
    """
    def strip(g):
        out = {}
        for n, conns in g["nets"].items():
            members = sorted({f"{c['designator']}.{c['pinNumber']}"
                              for c in conns if c["designator"] != mcu})
            out[n] = members
        return out

    b, a = strip(before), strip(after)
    changed = []
    for n in sorted(set(b) | set(a)):
        mb, ma = b.get(n), a.get(n)
        if mb is None:
            changed.append({"net": n, "kind": "新增网络", "before": [], "after": ma})
        elif ma is None:
            changed.append({"net": n, "kind": "网络消失", "before": mb, "after": []})
        elif mb != ma:
            changed.append({
                "net": n, "kind": "成员变化",
                "before": mb, "after": ma,
                "gone": sorted(set(mb) - set(ma)),
                "added": sorted(set(ma) - set(mb)),
            })
    return {"ok": not changed, "changed": changed,
            "nets_checked": len(set(b) | set(a)), "mcu": mcu}


def dangling(before: dict, after: dict) -> list[dict]:
    """改版**新产生**的悬空网：改完只剩一个成员，而改之前不是这样。

    注意不能直接看「只剩一个成员」——原设计里本来就有单成员网（测试点、
    只挂一个脚的标签网），那些不是本次改版造成的，报出来是误报。
    """
    def singles(g):
        return {n: [f"{c['designator']}.{c['pinNumber']}" for c in conns]
                for n, conns in g["nets"].items() if len(conns) < 2}

    b, a = singles(before), singles(after)
    return [{"net": n, "members": m} for n, m in a.items() if n not in b]
