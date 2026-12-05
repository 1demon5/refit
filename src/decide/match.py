"""L2 决策层：同封装替代料匹配（CLI 入口）。

用法：
    python -m src.decide.match --graph evidence/w1/design.graph.json --designator U3
    python -m src.decide.match --graph ... --designator U3 --apply   # 预留：落地替换

流程：
    1. 从 design.graph.json 取目标器件的封装与引脚功能表（数据来自真实网表，不臆造）
    2. 调 EDA 桥接执行 match_parts.js：按封装检索候选池 → 取符号几何 → 功能签名打分
    3. 输出排名表；引脚数不符的直接淘汰（硬约束）
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.config import project  # noqa: E402
from src.eda import bridge  # noqa: E402

DEFAULT_PROJECT_NAME = "BREATH555v10"


def target_signature(graph: dict, designator: str) -> dict:
    comp = graph["components"].get(designator)
    if not comp:
        raise KeyError(f"图中没有位号 {designator}")
    pins = [
        {"number": p["pinNumber"], "name": p["pinName"]}
        for key, p in graph["pins"].items()
        if p["designator"] == designator
    ]
    return {
        "designator": designator,
        "footprint": comp.get("footprintName") or comp.get("footprint", ""),
        "device": comp.get("device", ""),
        "manufacturerPart": comp.get("manufacturerPart", ""),
        "supplierPart": comp.get("supplierPart", ""),
        "pins": sorted(pins, key=lambda p: int(p["number"]) if p["number"].isdigit() else 999),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="同封装替代料匹配")
    ap.add_argument("--graph", default="evidence/w1/design.graph.json")
    ap.add_argument("--designator", required=True)
    ap.add_argument("--project", default=DEFAULT_PROJECT_NAME,
                    help="工程名（如 REFITCaseA）或 .eprj3 完整路径")
    ap.add_argument("--limit", type=int, default=10)
    ap.add_argument("--session", default="", help="复用已有 sessionId，不传则自动打开工程")
    args = ap.parse_args(argv)

    graph = json.loads(Path(args.graph).read_text(encoding="utf-8"))
    sig = target_signature(graph, args.designator)

    print(f"目标 {sig['designator']}  型号 {sig['manufacturerPart'] or sig['device']}")
    print(f"  封装 {sig['footprint']}")
    print(f"  引脚 {len(sig['pins'])} 个：" + " ".join(f"{p['number']}:{p['name']}" for p in sig["pins"]))

    proj_path = Path(args.project) if str(args.project).lower().endswith(".eprj3") \
        else project(args.project)
    session = args.session or bridge.open_project(str(proj_path))
    own = not args.session
    try:
        js = Path(__file__).with_name("match_parts.js").read_text(encoding="utf-8")
        # match_parts.js 自带 __CLI__.args 读取，不用 PRELUDE
        res = bridge.invoke(
            session, js,
            args={"keyword": sig["manufacturerPart"] or sig["device"], "targetFootprint": sig["footprint"], "targetPins": sig["pins"], "limit": args.limit},
            timeout_ms=600_000, with_prelude=False,
        )
    finally:
        if own:
            bridge.close_session(session)

    if not res.get("ok"):
        print("调用失败:", json.dumps(res.get("error"), ensure_ascii=False)[:300])
        return 1

    v = res.get("value") or {}
    if v.get("note"):
        print("提示:", v["note"])
    print("调试图:", v.get("debug")[:6])
    print(f"\n候选池（同封装）{v.get('poolSize', 0)} 个 → 合格 {len(v.get('candidates', []))} 个")
    if v.get("candidates"):
        print(f"{'排名':<4}{'型号':<26}{'立创号':<12}{'引脚':<5}{'功能吻合':<8}{'综合分':<7}{'封装/缺脚'}")
        for i, c in enumerate(v["candidates"], 1):
            print(f"{i:<4}{c['name'][:25]:<26}{(c['lcsc'] or '-'):<12}{c['pinCount']:<5}"
                  f"{c['funcScore']:<8}{c['score']:<7}{c['missing']}/{c.get('extra','-')}")
    if v.get("rejected"):
        print(f"\n硬淘汰 {len(v['rejected'])} 个：")
        for r in v["rejected"][:5]:
            print("  -", r["name"], "|", r["reason"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
