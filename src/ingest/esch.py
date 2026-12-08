"""L1 摄取层（离线直读）：把 `.eprj3` 工程的源文件直接降维成「器件—引脚—网络」语义图。

与 `build_graph.py` 的关系
--------------------------
    build_graph.py   输入 CLI 导出的网表 JSON       —— 需要启动客户端
    本模块            输入 `.eprj3` 工程目录本身     —— 不需要客户端

两者输出**完全相同的结构**，所以下游（体检 / 约束 / ECO / 校验）一行都不用改。
`load_design()` 是门面：默认走文件直读，读不了才回退网表。

格式依据（全部来自官方，无逆向）
------------------------------
1. 工程目录里的 `eprj3-intro.md`（客户端自动生成）：`.eprj3` 是「JSON 与纯文本文件的目录」，
   明确写着「便于脚本和 AI 工具读写」
2. `lceda-pro doc format`：官方格式 schema，描述原文「可用于快速、直接生成工程文件」
3. `github.com/easyeda/easyeda-eprj3-format`：官方格式说明仓库与完整 example

文件结构（实测）
----------------
- `.eprj3` 根文件：JSON 索引（name / profile / config），列出 boards / schematics / sheets / pcbs
- `sch/<原理图名>/<页名>.esch2`：**多文档容器**，按 `DOCHEAD` 分段：
  `SYMBOL`（符号定义，含 PIN）、`DEVICE`（器件定义，含供应商属性）、
  `FOOTPRINT`、`SCH_PAGE`（真正的原理图页，只有一个）、`BLOB`
  一个页文件里内嵌了它用到的全部符号与器件定义，所以 P1 可能 800KB 而空白页只有 78KB
- 每行格式：`{"type":"XXX",...}||{...}|`，角色由 `type` 决定

关键坑（实测，务必保留）
------------------------
**记录头的 `id` 只在单个文档内唯一，跨文档会重复。**
不同符号里的 PIN 都可能叫 `e1`，若用裸 id 做索引，后一个符号会覆盖前一个的引脚属性
——表现为「电容两个引脚都显示脚 2」「LED 引脚号变成 3」。
本模块所有 id 索引一律带 `(doc_uuid, id)` 前缀。

用法
----
    python -m src.ingest.esch <工程.eprj3> -o design.graph.json
    python -m src.ingest.esch <工程.eprj3> --compare evidence/w1/design.graph.json
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]

# 坐标匹配容差：引线端点与引脚连接点允许的偏差（原理图单位）
COORD_TOL = 0.6


# ------------------------------------------------------------------ 基础解析

def split_records(path: Path):
    """逐行产出 (doc_type, doc_uuid, type, head, body)。

    id 隔离靠 doc_uuid —— 见模块文档「关键坑」。
    """
    doc_type, doc_uuid = None, ""
    text = path.read_text(encoding="utf-8", errors="replace")
    for line in text.splitlines():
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


def _json_or_raw(v):
    """DEVICE 的 FootprintName / SymbolName 是「JSON 字符串」，取里面的 name。"""
    if not isinstance(v, str):
        return v or ""
    s = v.strip()
    if s.startswith("{"):
        try:
            return json.loads(s)
        except json.JSONDecodeError:
            return v
    return v


def _name_of(v) -> str:
    o = _json_or_raw(v)
    if isinstance(o, dict):
        return o.get("name") or ""
    return o if isinstance(o, str) else ""


# ------------------------------------------------------------------ 单页解析

def parse_sheet(path: Path) -> dict[str, Any]:
    """解析一个 .esch2，返回页面上的器件、引脚模板、引线与网络属性。"""
    comps: list[dict] = []
    page_attrs: dict[str, dict] = defaultdict(dict)
    pin_tmpl: dict[str, list] = defaultdict(list)      # partId → 引脚模板
    pin_attrs: dict[tuple, dict] = {}                  # (doc_uuid, id) → 属性
    lines: list[dict] = []
    wire_net: dict[str, str] = {}                      # WIRE id → 网络名
    dev_meta: dict[str, dict] = {}
    fp_meta: dict[str, dict] = {}

    for doc, duid, t, h, b in split_records(path):
        if doc == "SCH_PAGE":
            if t == "COMPONENT":
                comps.append({"id": h.get("id"), "ref": b.get("partId"),
                              "x": b.get("x") or 0, "y": b.get("y") or 0,
                              "rot": b.get("rotation") or 0,
                              "mirror": bool(b.get("isMirror"))})
            elif t == "ATTR":
                pid = b.get("parentId") or b.get("partId")
                if not pid:
                    continue
                if b.get("key") == "NET":
                    wire_net[pid] = b.get("value") or ""
                else:
                    page_attrs[pid][b.get("key")] = b.get("value")
            elif t == "LINE":
                lines.append({"group": b.get("lineGroup"),
                              "x1": b.get("startX"), "y1": b.get("startY"),
                              "x2": b.get("endX"), "y2": b.get("endY")})
        elif doc == "SYMBOL":
            if t == "PIN":
                pin_tmpl[b.get("partId")].append({
                    "key": (duid, h.get("id")),
                    "x": b.get("x") or 0, "y": b.get("y") or 0})
            elif t == "ATTR":
                pid = b.get("parentId") or b.get("partId")
                if pid:
                    pin_attrs.setdefault((duid, pid), {})[b.get("key")] = b.get("value")
        elif doc in ("DEVICE", "FOOTPRINT"):
            if t == "META":
                (dev_meta if doc == "DEVICE" else fp_meta)[duid] = b

    # 引脚模板补上号与名
    for ref, items in pin_tmpl.items():
        for p in items:
            a = pin_attrs.get(p["key"]) or {}
            p["number"] = str(a.get("Pin Number") or "")
            p["name"] = str(a.get("Pin Name") or "")

    # 电源 / 地符号：**没有位号、但有 Name** 的器件（5V / 3V3 / GND …）。
    # 它们不是器件，是「贴在这个坐标上的网络端口」。
    # 不认它们，电容这类「引脚出来接个电源符号」的画法就会整颗判成无网络 ——
    # 实测官方四层板上 14 颗电容全中，改值说「不影响电路」、删除说「本来就没接网络」，
    # 两句都是假话，而且没人会怀疑。
    ports = []
    for c in comps:
        a = page_attrs.get(c["id"]) or {}
        if (a.get("Designator") or "").strip():
            continue
        nm = (a.get("Name") or "").strip()
        if nm:
            ports.append({"x": c["x"] or 0, "y": c["y"] or 0, "name": nm})

    return {"path": str(path), "comps": comps, "page_attrs": page_attrs,
            "pins": pin_tmpl, "lines": lines, "wire_net": wire_net,
            "devices": dev_meta, "footprints": fp_meta, "ports": ports}


# ------------------------------------------------------------------ 几何

def rotate(x: float, y: float, deg: float, mirror: bool = False) -> tuple[float, float]:
    """符号坐标 → 页面相对坐标。mirror 先做 X 镜像再旋转。"""
    if mirror:
        x = -x
    d = int(round(deg or 0)) % 360
    if d == 0:
        return x, y
    if d == 90:
        return -y, x
    if d == 180:
        return -x, -y
    if d == 270:
        return y, -x
    # 非直角旋转：原理图里极少见，如实报错而不是静默算错
    raise ValueError(f"未支持的符号旋转角：{deg}")


# ------------------------------------------------------------------ 建图

def sheet_to_graph(sheet: dict, sheet_title: str = "") -> dict:
    """单页 → 局部连接表：{位号: {脚号: {引脚名, 网络}}}

    连通性按**几何连通**算，不是「线段有没有 NET 属性」：把引线端点、引脚、电源符号
    三者按坐标并成簇（并查集），一簇里只要有一个网络名，整簇都是这条网络。

    为什么必须这样：EasyEDA Pro 里「引脚出来接一个 GND 符号」是常规画法，
    那段引线本身**没有 NET 属性**（实测 value 为空串）。只认 NET 属性的话，
    这类器件会整颗判成「两个脚都没接网络」——官方四层板上 14 颗电容全部如此。
    后果不是少一条信息，而是把假话说成结论：「改它不影响电路」「删了也没留悬空网」。
    """
    # 引线：没有网络名的也留着 —— 它可能一头接引脚、另一头接电源符号
    segs = [((ln["x1"], ln["y1"]), (ln["x2"], ln["y2"]),
             (sheet["wire_net"].get(ln["group"]) or "").strip())
            for ln in sheet["lines"]]
    segs = [s for s in segs if s[0][0] is not None and s[1][0] is not None]

    pts: list[tuple[float, float]] = []
    def _add(x, y) -> int:
        pts.append((float(x or 0), float(y or 0)))
        return len(pts) - 1

    seg_ids = [(_add(*a), _add(*b)) for a, b, _n in segs]

    # 器件引脚绝对坐标
    pin_pos: list[tuple] = []
    unresolved: list[dict] = []
    for c in sheet["comps"]:
        a = sheet["page_attrs"].get(c["id"]) or {}
        des = (a.get("Designator") or "").strip()
        if not des:
            continue
        tmpl = sheet["pins"].get(c["ref"]) or []
        if not tmpl:
            unresolved.append({"designator": des, "ref": c["ref"],
                               "why": "工程里找不到该器件的符号引脚定义"})
            continue
        for p in tmpl:
            rx, ry = rotate(p["x"], p["y"], c["rot"], c["mirror"])
            pin_pos.append((round(c["x"] + rx, 3), round(c["y"] + ry, 3),
                            des, p["number"], p["name"]))

    pin_ids = [_add(x, y) for (x, y, *_rest) in pin_pos]

    # 电源 / 地符号：位置 + 网络名
    ports = sheet.get("ports") or []
    port_ids = [(_add(p["x"], p["y"]), p["name"]) for p in ports]

    # ---- 并查集：坐标重合即连通 ----
    parent = list(range(len(pts)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[ri] = rj

    for a, b in seg_ids:
        union(a, b)

    buckets: dict[tuple, list] = {}
    for i, (x, y) in enumerate(pts):
        buckets.setdefault((int(x // 1.0), int(y // 1.0)), []).append(i)
    for (gx, gy), ids in buckets.items():
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                other = buckets.get((gx + dx, gy + dy))
                if not other:
                    continue
                for i in ids:
                    xi, yi = pts[i]
                    for j in other:
                        if j <= i:
                            continue
                        if abs(xi - pts[j][0]) <= COORD_TOL and abs(yi - pts[j][1]) <= COORD_TOL:
                            union(i, j)

    # 一簇里出现过的网络名
    wire_names: dict[int, set] = defaultdict(set)
    for (a, b, net), (ia, ib) in zip(segs, seg_ids):
        if net:
            wire_names[find(ia)].add(net)
    port_names: dict[int, set] = defaultdict(set)
    for i, nm in port_ids:
        if nm:
            port_names[find(i)].add(nm)

    hits: dict[tuple, set] = defaultdict(set)
    for (px, py, des, num, _nm), i in zip(pin_pos, pin_ids):
        root = find(i)
        names = set(wire_names.get(root) or set())
        pnames = set(port_names.get(root) or set())
        if names and pnames and names != pnames:
            # 引线上的网络名与它接的电源符号不一致 —— 这在图上就是一处短路，
            # 两个都留着，让下游按「一脚多网」报警，不替它选一个。
            names |= pnames
        elif not names:
            names = pnames
        for n in names:
            hits[(des, num)].add(n)

    return {"hits": hits, "unresolved": unresolved,
            "pinPositions": len(pin_pos), "segments": len(segs),
            "ports": len(ports),
            "portPins": sum(1 for i, n in port_ids if n)}


def project_to_graph(eprj: Path, arbitrate: dict[str, str] | None = None) -> dict[str, Any]:
    """把整个工程读成引脚-网络图。

    `arbitrate` 是可选的「引脚 → 网络」仲裁表（通常来自 EDA 导出的网表）。
    只在**一脚多网**时使用：图形上两段不同网络的线端点恰好落在同一引脚上时，
    网表（EDA 自己导的）比图形推断更权威。
    """
    """整个工程 → design.graph.json 结构（与 build_graph.py 完全一致）。"""
    base = eprj.parent if eprj.is_file() else eprj
    root_meta = {}
    if eprj.is_file():
        try:
            root_meta = json.loads(eprj.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            root_meta = {}

    sheets = sorted(base.glob("sch/*/*.esch2"))
    if not sheets:
        raise FileNotFoundError(f"{base} 下没有 sch/*/*.esch2，不是 eprj3 文件夹工程")

    problems: list[dict] = []
    components: dict[str, dict] = {}
    pins: dict[str, dict] = {}
    nets: dict[str, list] = defaultdict(list)

    total_pos = total_seg = 0
    for sp in sheets:
        sheet = parse_sheet(sp)
        local = sheet_to_graph(sheet)
        total_pos += local["pinPositions"]
        total_seg += local["segments"]
        for u in local["unresolved"]:
            problems.append({"kind": "no_symbol_pins", "sheet": sp.name, **u})

        for c in sheet["comps"]:
            a = sheet["page_attrs"].get(c["id"]) or {}
            des = (a.get("Designator") or "").strip()
            if not des:
                continue
            dev_uuid = (a.get("Device") or "").strip()
            dev = sheet["devices"].get(dev_uuid) or {}
            da = dev.get("attributes") or {}
            fp_uuid = (a.get("Footprint") or da.get("Footprint") or "").strip()
            fp = sheet["footprints"].get(fp_uuid) or {}

            tmpl = sheet["pins"].get(c["ref"]) or []
            pin_nums = sorted({p["number"] for p in tmpl if p["number"]},
                              key=_pin_sort_key)
            # 位号 → 型号：从器件引用 `型号_立创号.部件号` 里取型号
            ref_name = _ref_model(c["ref"])

            components[des] = {
                "internalId": a.get("Unique ID") or "",
                "designator": des,
                "device": dev_uuid,
                "footprint": fp_uuid,
                "footprintName": _name_of(da.get("FootprintName")) or fp.get("title", ""),
                "supplierFootprint": da.get("Supplier Footprint", ""),
                "symbol": da.get("Symbol", ""),
                "manufacturerPart": da.get("Manufacturer Part", "") or ref_name,
                "supplierPart": da.get("Supplier Part", "") or _ref_lcsc(c["ref"]),
                "description": da.get("Description", ""),
                "addIntoBom": da.get("Add into BOM", ""),
                "convertToPcb": da.get("Convert to PCB", ""),
                "value": da.get("Value", ""),
                "voltageRating": da.get("Voltage Rating", ""),
                "voltageSupply": da.get("Voltage - Supply", ""),
                "powerWatts": da.get("Power(Watts)", ""),
                "manufacturer": da.get("Manufacturer", ""),
                "pinCount": len(pin_nums),
                "pins": pin_nums,
                "_sheet": sp.name,
            }

            for p in tmpl:
                if not p["number"]:
                    continue
                key = f"{des}.{p['number']}"
                found = local["hits"].get((des, p["number"])) or set()
                net = ""
                if len(found) == 1:
                    net = next(iter(found))
                elif len(found) > 1:
                    # 一脚多网：优先用网表仲裁，其次报警但仍按未连接处理（不猜）
                    arb = ((arbitrate or {}).get(key) or "").strip()
                    if arb and arb in found:
                        net = arb
                        problems.append({"kind": "pin_arbitrated", "pin": key,
                                         "chose": arb, "candidates": sorted(found)})
                    else:
                        problems.append({"kind": "pin_on_multiple_nets", "pin": key,
                                         "nets": sorted(found),
                                         "note": "无网表可仲裁，本脚按未连接处理"})
                pins[key] = {"designator": des, "pinNumber": p["number"],
                             "pinName": p["name"], "net": net,
                             "pinClass": "", "diffPairClass": ""}
                if net:
                    nets[net].append({"designator": des, "pinNumber": p["number"],
                                      "pinName": p["name"]})

    for net in nets.values():
        net.sort(key=lambda e: (_designator_sort_key(e["designator"]),
                                _pin_sort_key(e["pinNumber"])))

    unconnected = sorted(k for k, v in pins.items() if not v["net"])
    single = {n: len(v) for n, v in nets.items() if len(v) == 1}

    return {
        "schemaVersion": "1.0.0",
        "source": {
            "kind": "eprj3-folder",
            "projectName": root_meta.get("name", base.name),
            "sheets": [p.name for p in sheets],
            "note": "离线直读工程源文件，未启动客户端",
        },
        "stats": {
            "componentCount": len(components),
            "netCount": len(nets),
            "pinCount": len(pins),
            "unconnectedPinCount": len(unconnected),
            "singlePinNetCount": len(single),
            "pinPositions": total_pos,
            "wireSegments": total_seg,
        },
        "components": components,
        "pins": pins,
        "nets": dict(nets),
        "unconnectedPins": unconnected,
        "singlePinNets": single,
        "problems": problems,
    }


# ------------------------------------------------------------------ 小工具

def _ref_model(ref: str) -> str:
    """`TYPE-C_C9900012652.1` → `TYPE-C`；`GRM21BC8YA106ME11L.1` → 原名。"""
    if not ref:
        return ""
    s = ref.rsplit(".", 1)[0] if ref.rsplit(".", 1)[-1].isdigit() else ref
    i = s.rfind("_C")
    if i > 0 and s[i + 1:].lstrip("C").isdigit():
        return s[:i]
    return s


def _ref_lcsc(ref: str) -> str:
    """`TYPE-C_C9900012652.1` → `C9900012652`；没有则空串。"""
    if not ref:
        return ""
    s = ref.rsplit(".", 1)[0] if ref.rsplit(".", 1)[-1].isdigit() else ref
    i = s.rfind("_C")
    if i > 0:
        cand = s[i + 1:]
        if cand[1:].isdigit():
            return cand
    return ""


def _pin_sort_key(pin_number: str) -> tuple[int, str]:
    s = str(pin_number)
    return (int(s), "") if s.isdigit() else (10**6, s)


def _designator_sort_key(designator: str) -> tuple[str, int]:
    head = designator.rstrip("0123456789")
    tail = designator[len(head):]
    return (head, int(tail) if tail.isdigit() else -1)


# ------------------------------------------------------------------ 门面

def load_design(project_or_netlist: str | Path) -> dict:
    """统一入口：给 .eprj3 走文件直读，给网表 JSON 走 build_graph。"""
    p = Path(project_or_netlist)
    if p.is_dir() or p.suffix == ".eprj3":
        return project_to_graph(p)
    from src.ingest.build_graph import build_graph, load_netlist
    return build_graph(load_netlist(p))


# ------------------------------------------------------------------ CLI

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="`.eprj3` 源文件 → design.graph.json（离线，不启动客户端）")
    ap.add_argument("project", help=".eprj3 文件或工程目录")
    ap.add_argument("-o", "--out", default=None, help="输出路径")
    ap.add_argument("--compare", default=None, help="与另一份 design.graph.json 逐引脚对拍")
    ap.add_argument("--expect-components", type=int, default=None)
    ap.add_argument("--expect-nets", type=int, default=None)
    a = ap.parse_args(argv)

    graph = project_to_graph(Path(a.project))
    s = graph["stats"]
    print(f"离线解析（未启动客户端）：{Path(a.project).name}")
    print(f"  器件 {s['componentCount']}｜网络 {s['netCount']}｜引脚 {s['pinCount']}"
          f"｜未连接 {s['unconnectedPinCount']}｜单网络 {s['singlePinNetCount']}")
    print(f"  引脚坐标 {s['pinPositions']}｜引线段 {s['wireSegments']}")

    if graph["problems"]:
        print(f"\n  解析问题 {len(graph['problems'])} 条：")
        for p in graph["problems"][:6]:
            print("   -", json.dumps(p, ensure_ascii=False)[:120])

    if a.out:
        out = Path(a.out)
        if not out.is_absolute():
            out = Path.cwd() / out
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(graph, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n已写出 {out}")

    rc = 0
    if a.expect_components is not None and s["componentCount"] != a.expect_components:
        print(f"\n[FAIL] 器件数不符：期望 {a.expect_components}，实际 {s['componentCount']}")
        rc = 1
    if a.expect_nets is not None and s["netCount"] != a.expect_nets:
        print(f"[FAIL] 网络数不符：期望 {a.expect_nets}，实际 {s['netCount']}")
        rc = 1

    if a.compare:
        ref = json.loads(Path(a.compare).read_text(encoding="utf-8"))
        cmp = compare_with(ref, graph)
        print(f"\n=== 与「{Path(a.compare).name}」逐引脚对拍 ===")
        print(f"  参照有网络的引脚 {cmp['refPins']}｜本次重建 {cmp['myPins']}")
        print(f"  仅参照有：{cmp['onlyInNetlist'][:8] or '无'}")
        print(f"  仅本次有：{cmp['onlyInFile'][:8] or '无'}")
        print(f"  网络名不符：{cmp['mismatch'][:8] or '无'}")
        print(f"\n判定：{'PASS　离线直读与参照一致' if cmp['pass'] else 'FAIL'}")
        if not cmp["pass"]:
            rc = 2
    return rc


def compare_with(ref_graph: dict, mine: dict) -> dict:
    ref = {k: v["net"] for k, v in ref_graph["pins"].items() if v.get("net")}
    got = {k: v["net"] for k, v in mine["pins"].items() if v.get("net")}
    only_ref = sorted(set(ref) - set(got))
    only_mine = sorted(set(got) - set(ref))
    wrong = [(k, ref[k], got[k]) for k in sorted(set(ref) & set(got)) if ref[k] != got[k]]
    return {"refPins": len(ref), "myPins": len(got),
            "onlyInNetlist": only_ref, "onlyInFile": only_mine,
            "mismatch": wrong,
            "pass": not only_ref and not only_mine and not wrong}


if __name__ == "__main__":
    sys.exit(main())
