"""A9 多模型矩阵：任务定义与评分。

核心主张：**模型只出候选，正确性由程序裁决。**
所以矩阵衡量的不是"模型说得像不像"，而是"它给的计划电气上成不成立"。

评分四条，全部程序化，不依赖任何标准答案：

    G1 覆盖    源器件每个已连接网络都必须出现在计划里（不许漏网）
    G2 存在    计划里的每个脚号必须是目标器件真实存在的脚（防幻觉）
    G3 互斥    同一脚号不得被分给两个不同的网络（防短路）
    G4 功能    电源网 → 目标脚必须是同角色电源脚；
               信号网 → 目标脚的主信号必须是源网络里出现过的主信号（防错位）

G2/G3 是"物理不可能"，G4 是"功能不成立"，G1 是"漏做"。
四类错误性质不同，所以要分开报，而不是笼统给一个分。

用法（矩阵入口见 src/compat/matrix.py）：
    from src.compat.grade import build_task, grade
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.decide.pinmap import canon  # noqa: E402
from src.decide.remap import role_of  # noqa: E402

OUTPUT_SCHEMA = """{
  "plan": {
    "<网络名>": [{"number": "<目标脚号>", "name": "<该脚在目标器件上的名字>"}, ...],
    ...
  },
  "reasoning": "一句话说明你的分配策略"
}"""


def build_task(graph: dict, mcu: str, source_model: str, target_model: str,
               source_pins: list[dict], target_pins: list[dict]) -> dict:
    """构造给模型的任务。返回 {prompt, payload}。

    prompt 是可直接发给任意 chat 模型的文本；payload 是同一份数据的结构化形式，
    便于程序化调用时按 JSON 传参。
    """
    mcu_pins = [p for p in graph["pins"].values()
                if p["designator"] == mcu and p.get("net")]
    nets: dict[str, list[dict]] = {}
    for p in mcu_pins:
        nets.setdefault(p["net"], []).append(p)

    def fmt(pins):
        def num(x):
            return int(x["n"]) if str(x["n"]).isdigit() else 9999
        return "\n".join(f"  {x['n']:>3}  {x['name']}" for x in sorted(pins, key=num))

    net_lines = []
    for net, ps in sorted(nets.items()):
        desc = ", ".join(f"脚{p['pinNumber']}({p['pinName']})" for p in ps)
        net_lines.append(f"  {net:<12} 现接 {desc}")

    prompt = f"""你是硬件工程师。要把一块已画好的原理图上的主控从 {source_model} 换成 {target_model}，
其余器件与网络名都不能动。请给出**引脚重映射计划**。

## 当前主控（{mcu}，{source_model}）的引脚
{fmt(source_pins)}

## 它现在连接的网络
{chr(10).join(net_lines)}

## 目标主控（{target_model}）的引脚
{fmt(target_pins)}

## 要求
1. 电源类网络（VDD/VSS 家族）：连到目标器件**全部**同角色电源脚（电源脚位置因厂家而异，不要按源脚号硬搬）。
2. 信号类网络：按**主信号名**匹配目标脚（如源 PA0 对应目标 PA0），不要按脚号硬搬。
3. 不得把同一脚号分给两个不同网络。
4. 只能使用目标器件真实存在的脚号。
5. 每个网络都必须给出，不许遗漏。

## 输出格式（严格 JSON，不要多余文字）
{OUTPUT_SCHEMA}
"""
    payload = {
        "mcu": mcu,
        "source_model": source_model,
        "target_model": target_model,
        "source_pins": source_pins,
        "target_pins": target_pins,
        "nets": {n: [f"{p['pinNumber']}({p['pinName']})" for p in ps]
                 for n, ps in sorted(nets.items())},
    }
    return {"prompt": prompt, "payload": payload, "nets": nets,
            "source_pins": source_pins, "target_pins": target_pins}


def grade(plan: dict, task: dict) -> dict:
    """按 G1–G4 判模型的计划。返回 {ok, violations, stats}。

    plan 的形态：{"plan": {net: [{number, name}, ...]}, "reasoning": "..."}
    """
    task = task if "nets" in task else build_task(**task)
    nets: dict[str, list[dict]] = task["nets"]
    target_pins = {str(p["n"]): p["name"] for p in task["target_pins"]}

    # 容错：模型可能直接给 {net: [...]} 而不包一层 plan
    p = plan.get("plan") if isinstance(plan, dict) else None
    if not isinstance(p, dict):
        p = plan if isinstance(plan, dict) else {}
    p = {str(k): (v or []) for k, v in p.items()}

    violations: list[dict] = []

    # G1 覆盖
    missing = sorted(set(nets) - set(p))
    for n in missing:
        violations.append({"rule": "G1", "net": n, "detail": "网络未出现在计划里（漏做）"})
    extra_nets = sorted(set(p) - set(nets))
    for n in extra_nets:
        violations.append({"rule": "G1", "net": n, "detail": "计划里出现源器件没有的网络（越权）"})

    # G2 存在 + G3 互斥
    owner: dict[str, str] = {}
    for net, items in p.items():
        for it in items:
            num = str(it.get("number", "")).strip()
            if not num:
                violations.append({"rule": "G2", "net": net, "detail": "脚号为空"})
                continue
            if num not in target_pins:
                violations.append({"rule": "G2", "net": net,
                                   "detail": f"目标器件没有脚 {num}（幻觉）"})
            if num in owner and owner[num] != net:
                violations.append({"rule": "G3", "net": net,
                                   "detail": f"脚 {num} 已被 {owner[num]} 占用（短路）"})
            else:
                owner[num] = net

    # G4 功能
    for net, src_pins in nets.items():
        if net not in p:
            continue
        src_roles = {role_of(x["pinName"]) for x in src_pins}
        src_sigs = set()
        for x in src_pins:
            m, _ = canon(x["pinName"])
            src_sigs.add(m)
        is_power = src_roles <= {"vdd", "vss"} and src_roles
        want_role = next(iter(src_roles)) if is_power else None

        for it in p[net]:
            num = str(it.get("number", "")).strip()
            tname = target_pins.get(num)
            if tname is None:
                continue                      # G2 已报，不重复
            if is_power:
                if role_of(tname) != want_role:
                    violations.append({
                        "rule": "G4", "net": net,
                        "detail": f"脚{num}({tname}) 不是 {want_role.upper()} 脚（电源接到非电源脚）"})
            else:
                m, _ = canon(tname)
                if m not in src_sigs:
                    violations.append({
                        "rule": "G4", "net": net,
                        "detail": f"脚{num}({tname}) 主信号 {m} 不在源网络信号 {sorted(src_sigs)} 中"})
                # 信号网不应吃掉电源脚
                if role_of(tname) in ("vdd", "vss"):
                    violations.append({
                        "rule": "G4", "net": net,
                        "detail": f"脚{num}({tname}) 是电源脚，却接到了信号网"})

    by_rule: dict[str, int] = {}
    for v in violations:
        by_rule[v["rule"]] = by_rule.get(v["rule"], 0) + 1

    return {
        "ok": not violations,
        "violations": violations,
        "stats": {
            "nets_expected": len(nets),
            "nets_planned": len([n for n in p if n in nets]),
            "by_rule": by_rule,
        },
    }


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="按 G1–G4 判一份重映射计划")
    ap.add_argument("--graph", required=True, help="改版前 design.graph.json")
    ap.add_argument("--mcu", default="U1")
    ap.add_argument("--source-model", required=True)
    ap.add_argument("--target-model", required=True)
    ap.add_argument("--mcu-json", required=True)
    ap.add_argument("--plan", required=True, help="待判的计划 JSON")
    ap.add_argument("--show-task", action="store_true", help="只打印给模型的 prompt")
    a = ap.parse_args()

    g = json.loads((ROOT / a.graph).read_text(encoding="utf-8"))
    mcus = json.loads((ROOT / a.mcu_json).read_text(encoding="utf-8"))
    task = build_task(g, a.mcu, a.source_model, a.target_model,
                      mcus[a.source_model]["pins"], mcus[a.target_model]["pins"])
    if a.show_task:
        print(task["prompt"])
        raise SystemExit(0)

    plan = json.loads((ROOT / a.plan).read_text(encoding="utf-8"))
    r = grade(plan, task)
    print(f"网络 {r['stats']['nets_planned']}/{r['stats']['nets_expected']}　"
          f"违规 {len(r['violations'])}　{r['stats']['by_rule'] or ''}")
    for v in r["violations"][:12]:
        print(f"  [{v['rule']}] {v['net']:<10} {v['detail']}")
    print(f"\n判定：{'PASS' if r['ok'] else 'FAIL'}")
    sys.exit(0 if r["ok"] else 2)
