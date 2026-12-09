"""引脚末端重合检测（原理图里的静默短路）。

为什么需要它
------------
原理图的电气连接由「引脚末端 + 导线端点」的位置决定。**两个器件的引脚末端落在
同一点时，EDA 会把它们当成连在一起** —— 于是两条本来无关的网络被无声地合并。

这比"少连一根线"危险得多：
  - 少连 → DRC 通常能报「引脚悬空」
  - 短接 → 只在**语义上错**，DRC 只可能报「某网络只剩一个引脚」这种间接症状，
           很容易被当成"标签没放好"忽略掉

实测（BREATH555caseA，2026-12-07）：

    J1 放在 (300,600)，右排引脚伸 +50 → 末端 x = 350
    U3 放在 (400,600)，左排引脚伸 -50 → 末端 x = 350

    三对引脚末端完全重合：
        J1.A5  (350,610)  ==  U3.1  (350,610)   ← N_CC1 与 GND 短接
        J1.A9  (350,600)  ==  U3.2  (350,600)   ← VBUS 与 N_PROG 短接
        J1.A12 (350,590)  ==  U3.3  (350,590)   ← GND 与 GND，无害

后果：EDA 导出的网表里 `U3.1 = N_CC1`、`U3.2 = VBUS`，而设计意图是
`U3.1 = GND`、`U3.2 = N_PROG`。**PCB 与原理图完全一致（客户端报「已匹配」也是对的），
但两边一起错。**

判据
----
同一坐标上出现 ≥2 个**不同器件**的引脚末端 → 高危。
若这些引脚本身属于同一网络，则只是"画得挤"，无害；否则就是短路。

用法
----
    python -m src.verify.pinshort <工程目录或 .eprj3>
    python -m src.verify.pinshort <工程> --json-out out.json
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

TOL = 1.0          # 引脚末端坐标容差（mil）。实测重合是精确相等，1 mil 足够


def _load(project: Path):
    from src.ingest.esch import load_design, project_to_graph, rotate  # noqa: F401

    if project.is_dir():
        eprj = next(iter(sorted(project.glob("*.eprj3"))), None)
        if eprj is None:
            raise SystemExit(f"{project} 下没有 .eprj3")
        project = eprj
    graph = project_to_graph(project)
    return project, graph


def judge_group(members: list[dict]) -> tuple[bool, str]:
    """同一坐标上的几个引脚：到底是不是短路？三态判定，宁可报风险也不报安全。

       全部有网络且相同        → 只是画得挤，无害
       全部有网络但有多个网络  → 确认短路
       有引脚网络未知          → **无法证明无害**，按风险处理

    单独抽出来是为了能被单测钉住 —— 这条判据的三种走向都要各有一条测试，
    否则「无法判定」那一支最容易在重构时被悄悄改成「无害」。
    """
    nets = {m["net"] for m in members if m["net"]}
    unresolved = [m for m in members if not m["net"]]
    if len(nets) > 1:
        return True, "短路：多个不同网络被引脚末端合并"
    if unresolved:
        return True, f"无法判定：{len(unresolved)} 个引脚网络未解析，重合可能是短路"
    return False, "同一网络，几何重合但电气无误"


def find_coincident(project: Path) -> dict:
    """返回所有「不同器件的引脚末端落在同一点」的位置。"""
    from src.ingest.esch import parse_sheet, rotate

    proj, graph = _load(project)
    pins = graph.get("pins") or {}

    # 收集每个页面上所有器件的引脚绝对坐标
    spots: dict[tuple, list] = defaultdict(list)
    sheets = sorted(proj.parent.glob("sch/*/*.esch2")) or sorted(proj.parent.glob("sch/**/*.esch2"))
    for sheet in sheets:
        s = parse_sheet(sheet)
        for c in s["comps"]:
            a = s["page_attrs"].get(c["id"]) or {}
            des = (a.get("Designator") or "").strip()
            if not des:
                continue
            for q in (s["pins"].get(c["ref"]) or []):
                rx, ry = rotate(q["x"], q["y"], c["rot"], c["mirror"])
                key = (round(c["x"] + rx / TOL) * int(TOL),
                       round(c["y"] + ry / TOL) * int(TOL))
                spots[key].append({
                    "designator": des,
                    "number": str(q["number"]),
                    "net": (pins.get(f"{des}.{q['number']}") or {}).get("net") or "",
                    "sheet": sheet.name,
                })

    groups = []
    for (x, y), members in spots.items():
        if len({m["designator"] for m in members}) < 2:
            continue
        harmful, note = judge_group(members)
        nets = {m["net"] for m in members if m["net"]}
        unresolved = [m for m in members if not m["net"]]
        groups.append({
            "x": x, "y": y, "pins": members,
            "nets": sorted(nets),
            "unresolved": len(unresolved),
            "harmful": harmful,
            "note": note,
        })

    groups.sort(key=lambda g: (not g["harmful"], g["x"], g["y"]))
    harmful = [g for g in groups if g["harmful"]]
    return {
        "project": str(proj),
        "coincidentGroups": len(groups),
        "harmfulGroups": len(harmful),
        "groups": groups,
        "ok": len(harmful) == 0,
        "note": ("未发现引脚末端重合" if not groups else
                 f"{len(harmful)} 处短路风险（不同网络共用引脚末端）" if harmful else
                 f"{len(groups)} 处几何重合，但都在同一网络内"),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="引脚末端重合（静默短路）检测")
    ap.add_argument("project", help="工程目录或 .eprj3")
    ap.add_argument("--json-out", default=None)
    a = ap.parse_args(argv)

    r = find_coincident(Path(a.project))
    print(f"工程：{Path(r['project']).stem}")
    print(f"引脚末端重合处 {r['coincidentGroups']}　其中短路风险 {r['harmfulGroups']}")
    print("-" * 66)
    for g in r["groups"]:
        if not g["harmful"]:
            tag = "· 同网络"
        elif g.get("unresolved"):
            tag = "? 疑短路"
        else:
            tag = "✘ 短路"
        pins = "　".join(f"{p['designator']}.{p['number']}"
                         + (f"({p['net']})" if p["net"] else "(?)")
                         for p in g["pins"])
        print(f"  {tag}  ({g['x']:.0f},{g['y']:.0f})  {pins}　{g['note']}")
    print("-" * 66)
    print("判定：" + ("PASS" if r["ok"] else "FAIL") + f"　{r['note']}")

    if a.json_out:
        Path(a.json_out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.json_out).write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"已写出 {a.json_out}")
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
