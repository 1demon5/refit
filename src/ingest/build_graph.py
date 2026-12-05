"""L1 摄取层：把 CLI 导出的网表 JSON 降维成「器件—引脚—网络」语义图。

输入：`lceda-pro` 的 `sch_Netlist.getNetlist()` 导出物（JSON 文本）
输出：`design.graph.json`，包含
    - components：位号 → 器件属性 / 引脚数
    - pins        ：(位号, 引脚号) → 引脚名 + 所属网络
    - nets        ：网络名 → 连接的引脚列表
    - stats       ：可核对的计数（器件数 / 网络数 / 引脚数 / 孤立引脚）

设计原则：
1. 只做确定性转换，不做任何猜测或补全。
2. 一切计数从数据算，不用外部预期值覆盖。
3. 无法解析的条目进 `problems`，不静默丢弃。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def load_netlist(path: str | Path) -> dict[str, Any]:
    """读取网表 JSON。文件可能含 BOM 或前后空白。"""
    text = Path(path).read_text(encoding="utf-8-sig").strip()
    if not text:
        raise ValueError("网表文件为空")
    return json.loads(text)


def build_graph(netlist: dict[str, Any]) -> dict[str, Any]:
    """网表 → 语义图。"""
    components_raw: dict[str, Any] = netlist.get("components") or {}
    problems: list[dict[str, str]] = []

    components: dict[str, dict[str, Any]] = {}
    pins: dict[str, dict[str, Any]] = {}
    nets: dict[str, list[dict[str, str]]] = {}

    for internal_id, comp in components_raw.items():
        props = comp.get("props") or {}
        designator = (props.get("Designator") or "").strip()
        if not designator:
            problems.append({"kind": "component_without_designator", "internalId": internal_id})
            continue

        pin_map: dict[str, Any] = comp.get("pinInfoMap") or {}
        components[designator] = {
            "internalId": internal_id,
            "designator": designator,
            "device": props.get("Device", ""),
            "footprint": props.get("Footprint", ""),
            "footprintName": props.get("FootprintName", ""),
            "supplierFootprint": props.get("Supplier Footprint", ""),
            "symbol": props.get("Symbol", ""),
            "manufacturerPart": props.get("Manufacturer Part", ""),
            "supplierPart": props.get("Supplier Part", ""),
            "description": props.get("Description", ""),
            "addIntoBom": props.get("Add into BOM", ""),
            "convertToPcb": props.get("Convert to PCB", ""),
            # 电气参数（体检层 R1–R4 的输入）。库里字段名不统一，这里统一成扁平键。
            "value": props.get("Value", ""),
            "voltageRating": props.get("Voltage Rating", ""),
            "voltageSupply": props.get("Voltage - Supply", ""),
            "powerWatts": props.get("Power(Watts)", ""),
            "manufacturer": props.get("Manufacturer", ""),
            "pinCount": len(pin_map),
            "pins": sorted(pin_map.keys(), key=_pin_sort_key),
        }

        for pin_number, pin in pin_map.items():
            pin_name = pin.get("name") or ""
            net = (pin.get("net") or "").strip()
            pins[f"{designator}.{pin_number}"] = {
                "designator": designator,
                "pinNumber": pin_number,
                "pinName": pin_name,
                "net": net,
                "pinClass": pin.get("pinClass") or "",
                "diffPairClass": pin.get("pinDifferentialPairClass") or "",
            }
            if net:
                nets.setdefault(net, []).append(
                    {"designator": designator, "pinNumber": pin_number, "pinName": pin_name}
                )

    # 网络内按位号 + 引脚号排序，便于 diff 稳定
    for net in nets.values():
        net.sort(key=lambda e: (_designator_sort_key(e["designator"]), _pin_sort_key(e["pinNumber"])))

    unconnected = [key for key, pin in pins.items() if not pin["net"]]
    single_pin_nets = {name: len(conns) for name, conns in nets.items() if len(conns) == 1}

    stats = {
        "componentCount": len(components),
        "netCount": len(nets),
        "pinCount": len(pins),
        "unconnectedPinCount": len(unconnected),
        "singlePinNetCount": len(single_pin_nets),
    }

    return {
        "schemaVersion": "1.0.0",
        "source": {
            "netlistVersion": netlist.get("version", ""),
            "projectId": netlist.get("projectId", ""),
        },
        "stats": stats,
        "components": components,
        "pins": pins,
        "nets": nets,
        "unconnectedPins": sorted(unconnected),
        "singlePinNets": single_pin_nets,
        "problems": problems,
    }


def _designator_sort_key(designator: str) -> tuple[str, int]:
    """R10 排在 R2 之后：按「前缀 + 数字」排序。"""
    head = designator.rstrip("0123456789")
    tail = designator[len(head):]
    return (head, int(tail) if tail.isdigit() else -1)


def _pin_sort_key(pin_number: str) -> tuple[int, str]:
    s = str(pin_number)
    return (int(s), "") if s.isdigit() else (10**6, s)


def verify(graph: dict[str, Any], expect_components: int | None, expect_nets: int | None) -> list[str]:
    """返回失败项列表；空列表 = 全部通过。"""
    failures: list[str] = []
    stats = graph["stats"]

    if stats["componentCount"] == 0:
        failures.append("器件数为 0：网表未导入或读取失败")
    if expect_components is not None and stats["componentCount"] != expect_components:
        failures.append(
            f"器件数不符：期望 {expect_components}，实际 {stats['componentCount']}"
        )
    if expect_nets is not None and stats["netCount"] != expect_nets:
        failures.append(f"网络数不符：期望 {expect_nets}，实际 {stats['netCount']}")
    if graph["problems"]:
        failures.append(f"解析问题 {len(graph['problems'])} 条，见 problems 字段")

    # 交叉校验：网络里的引脚总数 + 未连接引脚数 应等于引脚总数
    conn = sum(len(v) for v in graph["nets"].values())
    if conn + stats["unconnectedPinCount"] != stats["pinCount"]:
        failures.append(
            f"引脚守恒校验失败：已连接 {conn} + 未连接 {stats['unconnectedPinCount']} "
            f"≠ 引脚总数 {stats['pinCount']}"
        )
    return failures


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="网表 JSON → design.graph.json")
    ap.add_argument("netlist", help="CLI 导出的网表 JSON 路径")
    ap.add_argument("-o", "--out", default="design.graph.json", help="输出路径")
    ap.add_argument("--expect-components", type=int, default=None)
    ap.add_argument("--expect-nets", type=int, default=None)
    args = ap.parse_args(argv)

    graph = build_graph(load_netlist(args.netlist))
    Path(args.out).write_text(
        json.dumps(graph, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    s = graph["stats"]
    print(f"器件 {s['componentCount']} / 网络 {s['netCount']} / 引脚 {s['pinCount']}")
    print(f"未连接引脚 {s['unconnectedPinCount']} / 单网络 {s['singlePinNetCount']}")
    print(f"已写出 {args.out}")

    failures = verify(graph, args.expect_components, args.expect_nets)
    if failures:
        print("\n[FAIL]")
        for f in failures:
            print("  -", f)
        return 1
    print("\n[PASS] 全部校验通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
