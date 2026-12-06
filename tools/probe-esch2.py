"""探针：直接从 .esch2 重建 (位号, 引脚号, 网络名)，与 CLI 导出的网表对拍。

目的只有一个：**证明「离线直读工程文件」能否替代「启动客户端导网表」**。
对不上就不改架构。

数据链路（实测确认）：
    1. 文件由若干 DOCHEAD 分段：SYMBOL / DEVICE / FOOTPRINT / SCH_PAGE / BLOB
       一个 .esch2 里内嵌了它用到的符号与器件定义，所以页面只有一个、定义有很多个
    2. SCH_PAGE 段的 COMPONENT：图元 id 在记录头（head.id），body.partId 是器件引用
       「型号_立创号.部件号」形式，含放置坐标与旋转
    3. ATTR（parentId = 图元 id）：Designator / Footprint / Supplier Part ...
    4. SYMBOL 段的 PIN：body.partId 与 COMPONENT.partId **直接相等**，给出引脚相对坐标
       引脚号与引脚名在引用该 PIN id 的 ATTR 里（Pin Number / Pin Name）
    5. WIRE 只是容器，坐标在 LINE（lineGroup = WIRE.id）
    6. 网络名是 ATTR key="NET"，parentId = WIRE.id
    7. 连接关系靠坐标：引线端点 == 器件坐标 + 引脚相对坐标（rot=0 时直接相加）

用法：
    python tools/probe-esch2.py <工程.eprj3> [--compare <design.graph.json>]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def split_records(path: Path):
    """逐行解析 {"type":...}||{...}|，并返回当前文档 (类型, uuid)。

    **关键坑**：记录头的 id 只在**单个文档内**唯一——不同符号里的 PIN 都可能叫 "e1"。
    所以任何 id 索引都必须带上文档 uuid，否则后一个符号的引脚属性会覆盖前一个。
    （实测：C1 的两个引脚都显示"脚2"，就是因为 LED/CAP 两个符号的 e1 撞了。）
    """
    doc_type, doc_uuid = None, ""
    for line in path.read_text(encoding="utf-8").splitlines():
        i = line.find("||")
        if i < 0:
            continue
        try:
            head = json.loads(line[:i])
            body = json.loads(line[i + 2:].rstrip().rstrip("|"))
        except json.JSONDecodeError:
            continue
        t = head.get("type")
        if t == "DOCHEAD":
            doc_type, doc_uuid = body.get("docType"), body.get("uuid") or ""
            continue
        yield doc_type, doc_uuid, t, head, body


def parse_sheet(path: Path) -> dict:
    comps, page_attrs = [], defaultdict(dict)
    pins = defaultdict(list)                 # partId -> [{x,y,rot,len, number, name}]
    pin_attrs = defaultdict(dict)            # pin 图元 id -> {Pin Number, Pin Name}
    lines, wire_net = [], {}                 # lineGroup(=WIRE.id) -> net

    for doc, duid, t, h, b in split_records(path):
        if doc == "SCH_PAGE":
            if t == "COMPONENT":
                comps.append({"id": h.get("id"), "ref": b.get("partId"),
                              "x": b.get("x"), "y": b.get("y"), "rot": b.get("rotation")})
            elif t == "ATTR":
                pid = b.get("parentId") or b.get("partId")
                if pid:
                    page_attrs[pid][b.get("key")] = b.get("value")
            elif t == "LINE":
                lines.append({"group": b.get("lineGroup"),
                              "x1": b.get("startX"), "y1": b.get("startY"),
                              "x2": b.get("endX"), "y2": b.get("endY")})
            elif t == "ATTR_NET":
                pass
        elif doc == "SYMBOL":
            if t == "PIN":
                pins[b.get("partId")].append({
                    "id": (duid, h.get("id")), "x": b.get("x"), "y": b.get("y"),
                    "rot": b.get("rotation"), "len": b.get("length")})
            elif t == "ATTR":
                pid = b.get("parentId") or b.get("partId")
                if pid:
                    pin_attrs[(duid, pid)][b.get("key")] = b.get("value")

    # NET 属性单独再扫一遍（key=NET 的 ATTR 在 SCH_PAGE 段）
    for doc, duid, t, h, b in split_records(path):
        if doc == "SCH_PAGE" and t == "ATTR" and b.get("key") == "NET":
            pid = b.get("parentId")
            if pid:
                wire_net[pid] = b.get("value")

    # 引脚模板补上号与名
    for ref, items in pins.items():
        for p in items:
            a = pin_attrs.get(p["id"]) or {}
            p["number"] = str(a.get("Pin Number") or "")
            p["name"] = str(a.get("Pin Name") or "")

    return {"comps": comps, "page_attrs": page_attrs,
            "pins": pins, "lines": lines, "wire_net": wire_net}


def rotate(x: float, y: float, deg: float) -> tuple[float, float]:
    d = int(round(deg or 0)) % 360
    if d == 0:
        return x, y
    if d == 90:
        return -y, x
    if d == 180:
        return -x, -y
    if d == 270:
        return y, -x
    raise ValueError(f"未处理的旋转角度 {deg}")


def build_graph(sheet: dict, tol: float = 0.6) -> dict:
    """坐标匹配重建 (位号, 引脚号) -> 网络名。"""
    # 1) 每条引线分组的网络名
    group_net = sheet["wire_net"]

    # 2) 每个引线线段 -> (网络名, 两个端点)
    seg_by_net = []
    for ln in sheet["lines"]:
        net = group_net.get(ln["group"])
        if not net:
            continue
        seg_by_net.append((net, (ln["x1"], ln["y1"]), (ln["x2"], ln["y2"])))

    # 3) 器件引脚绝对坐标索引
    pin_pos = []      # (x, y, 位号, 引脚号, 引脚名)
    unresolved = []
    for c in sheet["comps"]:
        attrs = sheet["page_attrs"].get(c["id"]) or {}
        des = attrs.get("Designator")
        if not des:
            continue
        tmpl = sheet["pins"].get(c["ref"]) or []
        if not tmpl:
            unresolved.append((des, c["ref"]))
            continue
        for p in tmpl:
            rx, ry = rotate(p["x"] or 0, p["y"] or 0, c["rot"] or 0)
            pin_pos.append((round(c["x"] + rx, 3), round(c["y"] + ry, 3),
                            des, p["number"], p["name"]))

    # 4) 端点匹配
    hits = defaultdict(set)      # (des, num) -> {net}
    matched_ends = 0
    for net, a, b in seg_by_net:
        for (x, y) in (a, b):
            for (px, py, des, num, _nm) in pin_pos:
                if abs(px - x) <= tol and abs(py - y) <= tol:
                    hits[(des, num)].add(net)
                    matched_ends += 1
                    break

    conflicts = {k: sorted(v) for k, v in hits.items() if len(v) > 1}
    graph = {f"{des}.{num}": {"designator": des, "pinNumber": num, "nets": sorted(v)}
             for (des, num), v in hits.items()}
    return {"pins": graph, "unresolved": unresolved, "conflicts": conflicts,
            "pinPositions": len(pin_pos), "segments": len(seg_by_net),
            "matchedEnds": matched_ends}


def compare(mine: dict, ref_graph: dict) -> dict:
    """与 CLI 网表建的 design.graph.json 对拍。"""
    ref = {}
    for p in ref_graph["pins"].values():
        if p.get("net"):
            ref[f"{p['designator']}.{p['pinNumber']}"] = p["net"]

    got = {k: v["nets"][0] for k, v in mine["pins"].items() if len(v["nets"]) == 1}

    only_ref = sorted(set(ref) - set(got))
    only_mine = sorted(set(got) - set(ref))
    wrong = [(k, ref[k], got[k]) for k in sorted(set(ref) & set(got)) if ref[k] != got[k]]

    return {"refPins": len(ref), "myPins": len(got),
            "onlyInNetlist": only_ref, "onlyInFile": only_mine,
            "mismatch": wrong,
            "pass": not only_ref and not only_mine and not wrong}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="从 .esch2 重建连接关系并与网表对拍")
    ap.add_argument("project", help=".eprj3 文件路径")
    ap.add_argument("--compare", default=None, help="design.graph.json 路径")
    ap.add_argument("--json-out", default=None)
    a = ap.parse_args(argv)

    proj = Path(a.project)
    base = proj.parent
    sheets = sorted((base / "sch").glob("*/*.esch2"))
    if not sheets:
        print(f"没找到 .esch2：{base / 'sch'}")
        return 2

    sheet_path = sheets[0]
    print(f"解析：{sheet_path.name}（{sheet_path.stat().st_size // 1024} KB）")
    sheet = parse_sheet(sheet_path)

    des_count = sum(1 for c in sheet["comps"] if (sheet["page_attrs"].get(c["id"]) or {}).get("Designator"))
    print(f"  器件 {des_count}｜引线线段 {len(sheet['lines'])}｜网络属性 {len(sheet['wire_net'])}"
          f"｜内嵌引脚定义 {sum(len(v) for v in sheet['pins'].values())}")

    mine = build_graph(sheet)
    print(f"\n重建：引脚位置 {mine['pinPositions']} 个｜引线段 {mine['segments']} 条"
          f"｜端点命中 {mine['matchedEnds']} 次｜连上网络的引脚 {len(mine['pins'])} 个")
    if mine["unresolved"]:
        print(f"  ** 无引脚定义的器件：{mine['unresolved']}")
    if mine["conflicts"]:
        print(f"  ** 一个引脚连到多个网络：{list(mine['conflicts'].items())[:3]}")

    rc = 0
    if a.compare:
        ref = json.loads((ROOT / a.compare).read_text(encoding="utf-8") if not Path(a.compare).is_absolute()
                         else Path(a.compare).read_text(encoding="utf-8"))
        cmp = compare(mine, ref)
        print(f"\n=== 与网表对拍 ===")
        print(f"  网表有网络的引脚 {cmp['refPins']}｜文件重建出 {cmp['myPins']}")
        print(f"  仅网表有：{cmp['onlyInNetlist'][:10] or '无'}")
        print(f"  仅文件有：{cmp['onlyInFile'][:10] or '无'}")
        print(f"  网络名不符：{cmp['mismatch'][:8] or '无'}")
        print(f"\n判定：{'PASS　离线直读与网表一致' if cmp['pass'] else 'FAIL'}")
        rc = 0 if cmp["pass"] else 2
        mine["compare"] = cmp

    if a.json_out:
        out = Path(a.json_out)
        if not out.is_absolute():
            out = ROOT / out
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(mine, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"已写出 {a.json_out}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
