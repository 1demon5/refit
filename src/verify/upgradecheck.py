"""接口换代校验：新增的每一个引脚、每一条网络，都必须能被「换代计划」解释。

与 plancheck 的区别：
    plancheck 处理「换器件、拓扑结构不变」（Case C 的电源脚重分配）
    upgradecheck 处理「多了东西」——新连接器引脚更多、还新增了保护/下拉器件

判定四件事：
    1. 老网络不能消失
    2. 老成员不能丢（被换器件自身的引脚除外）
    3. 新增成员只能来自「计划声明的」被换器件新脚位，或声明新增器件的脚
    4. 新增网络只能是计划里声明的新网络

用法：
    python -m src.verify.upgradecheck --before g_before.json --after g_after.json --spec upgrade.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def sig(graph: dict) -> dict[str, set[str]]:
    return {n: {f"{c['designator']}.{c['pinNumber']}" for c in v} for n, v in graph["nets"].items()}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="接口换代校验")
    ap.add_argument("--before", required=True)
    ap.add_argument("--after", required=True)
    ap.add_argument("--spec", required=True, help="换代计划 JSON")
    ap.add_argument("--json-out", default=None)
    a = ap.parse_args(argv)

    sb = sig(json.loads(Path(a.before).read_text(encoding="utf-8")))
    sa = sig(json.loads(Path(a.after).read_text(encoding="utf-8")))
    spec = json.loads(Path(a.spec).read_text(encoding="utf-8"))

    # 计划：新脚位 → 网络；新增器件脚 → 网络
    planned_pins: dict[str, str] = {}          # "J1.A4B9" -> VBUS
    added_devices: dict[str, dict[str, str]] = {}
    for dev, d in (spec.get("replace") or {}).items():
        for pin, net in (d.get("map") or {}).items():
            planned_pins[f"{dev}.{pin}"] = net
    for dev, d in (spec.get("add") or {}).items():
        added_devices[dev] = d.get("pins") or {}
        for pin, net in added_devices[dev].items():
            planned_pins[f"{dev}.{pin}"] = net

    declared_new_nets = set(planned_pins.values()) - set(sb)

    fails: list[str] = []
    print(f"换代计划：替换 {list((spec.get('replace') or {}).keys())}，"
          f"新增 {list(added_devices.keys())}，声明新网络 {sorted(declared_new_nets)}")
    print()

    # 1. 老网络消失
    gone = sorted(set(sb) - set(sa))
    if gone:
        fails.append(f"老网络消失：{gone}")

    # 2. 老成员丢失（排除被换器件）
    for n in sorted(set(sb) & set(sa)):
        old = {m for m in sb[n] if m.split(".")[0] not in (spec.get("replace") or {})}
        lost = old - sa[n]
        if lost:
            fails.append(f"{n} 丢失原有成员 {sorted(lost)}")

    # 3. 新增成员必须有解释
    for n in sorted(set(sb) & set(sa)):
        new = sa[n] - sb[n]
        for m in sorted(new):
            if planned_pins.get(m) != n:
                fails.append(f"{n} 多出未声明的成员 {m}")

    # 4. 新增网络必须被声明
    for n in sorted(set(sa) - set(sb)):
        if n not in declared_new_nets:
            fails.append(f"出现未声明的新网络 {n}")
        else:
            print(f"  新增网络 {n}：{sorted(sa[n])}")

    # 报告
    print(f"器件网络数：{len(sb)} → {len(sa)}")
    print(f"声明连接点：{len(planned_pins)} 个")
    print()
    if fails:
        print("不通过项：")
        for f in fails:
            print("  ! " + f)
    else:
        print("全部变化均可由换代计划解释。")
    print("\n" + "=" * 52)
    print("判定：" + ("PASS　换代可解释（无计划外变化）" if not fails else "FAIL"))
    if a.json_out:
        Path(a.json_out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.json_out).write_text(json.dumps({"ok": not fails, "fails": fails}, ensure_ascii=False, indent=1),
                                    encoding="utf-8")
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(main())
