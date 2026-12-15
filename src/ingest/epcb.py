"""L1 摄取层（离线直读 PCB）：`.epcb2` → 器件位号 / 焊盘 / 网络。

用途
----
1. **A6「三件套自洽」**：坐标位号 ⊂ BOM 位号 ⊂ PCB 器件位号
2. 交叉验证：PCB 焊盘所属网络 与 原理图网表 是否一致（证明 PCB 确实由该原理图导入）

此前把 PCB 侧判成「CLI 做不到」——`pcb_PrimitiveComponent.getAll()` 在这个版本报
`Cannot read properties of null`，`getManufactureData` 又只对私有化部署开放。
实测发现：**`.epcb2` 与 `.esch2` 同样是逐行 JSON**，source 层一直都在盘上，
我们一直读的是 canvas 层。这条路径不需要客户端、不需要 GUI。

记录结构（实测，BREATH555v3 的 PCB1.epcb2，2273 行 / 532 KB）
--------------------------------------------------------------
    COMPONENT   head.id = 器件 uuid；body 有 x/y/angle
                attrs.Unique ID 与原理图同一颗器件的 Unique ID 相同（可交叉锚定）
                ATTR(parentId) → Designator / Footprint / Device
    PAD         head.id = 焊盘 uuid；body.num = 焊盘号
                ATTR(parentId) → Pin Number / Pin Name
    PAD_NET     head.id = ["PAD_NET", 器件uuid, <序号>, 焊盘uuid]；body.padNet = 网络名
    NET         head.id = ["NET", 网络名]
    VIA         body.netName = 网络名，含坐标与孔径
    LINE        走线线段（lineGroup 归组）

用法
----
    python -m src.ingest.epcb <工程.eprj3>
    python -m src.ingest.epcb <工程.eprj3> --json-out evidence/pcb/v3.json
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]

# 铜层 id 约定（实测 LCEDA Pro 4.1.x）
#   1 = Top，2 = Bottom，15..46 = Inner1..Inner32
#   `LAYER` 记录是固定模板（32 个内层永远都在），**数不出层数**；
#   真实叠层只看 `LAYER_PHYS` 里出现了哪些 id。
MULTI_LAYER = 12          # 通孔焊盘所在层（贯穿所有铜层）
OUTLINE_LAYER = 11        # 板框所在的绘图层
COPPER_LAYERS = {1, 2} | set(range(15, 47))
LAYER_NAMES = {1: "Top", 2: "Bottom", **{i: f"Inner{i - 14}" for i in range(15, 47)}}



def split_records(path: Path):
    """逐行产出 (doc_type, doc_uuid, type, head, body)。

    与 .esch2 相同的坑：记录头 id 只在单个文档内唯一，索引必须带 doc_uuid。
    """
    doc_type, doc_uuid = None, ""
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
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


def _as_list(v) -> list:
    """PCB 文件里有些记录的 head.id 是**字符串化的 JSON 数组**：

        "id": "[\"PAD_NET\",\"a89062dc...\",\"2\",\"e15\"]"

    而不是真正的数组。不二次解析就会得到一串字符串，后续所有匹配全部落空
    （实测：C1 明明有 PAD_NET 记录，过滤结果却是空）。
    """
    if isinstance(v, list):
        return v
    if isinstance(v, str) and v.lstrip().startswith("["):
        try:
            r = json.loads(v)
            return r if isinstance(r, list) else []
        except json.JSONDecodeError:
            return []
    return []


def _board_outline(b: dict) -> dict | None:
    """解析板框 POLY。

    实测 body.path 形如 ``["R", 50, -85, 1075, 715, 0, 0]``：
    首段 "R"（矩形）+ 左上角 x/y + 宽 + 高 + 旋转 + 圆角。
    有多种段时就说明板框被切成多段，**可能带开孔或异形**，这里如实记下来，
    不猜内环——宁可标「多段待人工确认」，也不假装判过了。
    """
    path = b.get("path") or []
    if not isinstance(path, list) or not path:
        return None
    seg = path[0]
    if not (isinstance(seg, str) and seg == "R" and len(path) >= 5):
        return {"kind": "poly", "segments": len(path), "raw": path[:8],
                "hasHole": None, "note": "非单矩形板框，需人工确认"}
    x, y, w, h = path[1], path[2], path[3], path[4]
    try:
        x, y, w, h = float(x), float(y), float(w), float(h)
    except (TypeError, ValueError):
        return None
    # 实测 y 轴向下为负：y=-85 是上边，向下延伸 h 到 y-h。
    # 用 y+h 会让 6 个器件的坐标全部落在框外，与渲染图矛盾——这条已核对过。
    return {
        "kind": "rect", "segments": 1,
        "x": x, "y": y, "w": w, "h": h,
        "x2": x + w, "y2": y - h,
        "yAxis": "down-negative",
        "layer": b.get("layerId"),
        "hasHole": False,
        "note": "单段矩形，无内环 → 无开孔",
    }


def _abs_pad(comp: dict, pad: dict) -> tuple[float, float]:
    """焊盘绝对坐标 = 器件位置 + 旋转后的焊盘相对坐标。

    实测两点必须注意：
      - y 轴向下为负（板框 y=-85 是上边），所以旋转矩阵按常规数学写、
        但 y 方向由数据本身决定，不额外取反；
      - 焊盘自带 padAngle，通常由器件旋转累加，这里只用器件的 angle。
    """
    import math

    px = pad.get("cx")
    py = pad.get("cy")
    if px is None or py is None:
        return None, None
    cx = comp.get("x") or 0.0
    cy = comp.get("y") or 0.0
    a = math.radians(float(comp.get("angle") or 0))
    c, s = math.cos(a), math.sin(a)
    # 方向已用实测校准：取 BREATH555v3 的 C1（angle=90，两焊盘相距 78.74），
    # N_TIM 的走线端点落在 (743.8, -1184.6)，而焊盘 1 才是 N_TIM 的 ——
    # 用旧的 (+s,-s) 写法会把这两个焊盘算反，79 mil 的偏差就是这么来的。
    return cx + (px * c - py * s), cy + (px * s + py * c)


def parse_board(path: Path) -> dict[str, Any]:
    """解析一个 .epcb2。"""
    comps: dict[str, dict] = {}          # 器件 uuid → {x,y,angle,uniqueId,designator}
    comp_attr: dict[tuple, dict] = {}    # (doc_uuid, comp_uuid) → 属性
    pads_by_doc: dict[tuple, dict] = defaultdict(dict)   # (封装uuid, 焊盘id) → {num, name}
    pad_attrs: dict[tuple, dict] = {}                    # (doc_uuid, 焊盘id) → 属性
    pad_net: list[tuple] = []            # (器件uuid, 焊盘id, 网络名)
    # 注意：不能用「焊盘 id → 网络名」的字典——同一封装被多个器件复用时，
    # 它们的 PAD_NET 引用的是同一批焊盘 id，字典会互相覆盖（实测只剩 25/97）。
    net_names: set[str] = set()
    vias: list[dict] = []
    pours: list[dict] = []
    phys_layers: set[int] = set()
    used_layers: set[int] = set()     # 走线/铜皮/焊盘真正落在哪些层上
    tracks = 0
    board: dict | None = None
    problems: list[dict] = []

    for doc, duid, t, h, b in split_records(path):
        if t == "COMPONENT":
            cid = h.get("id")
            comps[cid] = {"id": cid, "x": b.get("x"), "y": b.get("y"),
                          "angle": b.get("angle"),
                          "uniqueId": (b.get("attrs") or {}).get("Unique ID", "")}
        elif t == "ATTR":
            pid = b.get("parentId") or b.get("partId")
            if pid:
                comp_attr.setdefault((duid, pid), {})[b.get("key")] = b.get("value")
                pad_attrs.setdefault((duid, pid), {})[b.get("key")] = b.get("value")
        elif t == "PAD":
            if isinstance(b.get("layerId"), int):
                used_layers.add(b["layerId"])
            pads_by_doc[(duid, h.get("id"))] = {
                "num": b.get("num") or "",
                "netName": b.get("netName") or "",
                "layer": b.get("layerId"),
                # 焊盘几何是**相对封装原点**的，要配合器件位置与旋转才能变成板坐标
                "cx": b.get("centerX"), "cy": b.get("centerY"),
                "angle": b.get("padAngle") or 0,
                "w": (b.get("defaultPad") or {}).get("width"),
                "h": (b.get("defaultPad") or {}).get("height"),
                # 通孔焊盘（layerId=12 MULTI 或带孔）在所有铜层上都存在，贴片只在自己的层
                "plated": bool(b.get("plated")),
                "hole": (b.get("hole") or {}).get("width") or 0,
            }
        elif t == "PAD_NET":
            key = _as_list(h.get("id"))
            # head.id = ["PAD_NET", 器件uuid, <序号>, 焊盘id]
            if len(key) >= 4:
                pad_net.append((key[1], key[3], b.get("padNet") or ""))
        elif t == "NET":
            key = _as_list(h.get("id"))
            if len(key) >= 2:
                net_names.add(str(key[1]))
        elif t == "VIA":
            # 盲埋孔：不同版本可能有 startLayer/endLayer 之类的字段，实测的四层板里没有
            # （全是 NORMAL 通孔）。这里**只做有则取、无则留空**，绝不假设。
            pair = None
            for a, z in (("startLayer", "endLayer"), ("startLayerId", "endLayerId"),
                         ("fromLayer", "toLayer"), ("layerFrom", "layerTo")):
                if a in b and z in b:
                    pair = (b.get(a), b.get(z))
                    break
            vias.append({"net": b.get("netName") or "",
                         "x": b.get("centerX"), "y": b.get("centerY"),
                         "drill": b.get("holeDiameter"),
                         "diameter": b.get("viaDiameter"),
                         "type": b.get("viaType") or "NORMAL",
                         "layerRange": pair,
                         # 通孔过孔把「除这些内层以外」的所有铜层短接起来
                         "skipLayers": _as_list(b.get("unusedInnerLayers"))})
        elif t == "POUR":
            # 内层铜皮/覆铜：四层以上板的 GND/5V 平面就靠它连，不看它必误判断路
            pours.append({"net": b.get("netName") or "",
                          "layer": b.get("layerId"),
                          "name": b.get("name") or "",
                          "shapes": b.get("path") or [],
                          "pourType": (b.get("pourType") or {}).get("pourType", "")})
            if isinstance(b.get("layerId"), int):
                used_layers.add(b["layerId"])
        elif t == "LAYER_PHYS":
            # 物理叠层表：铜层 id 只在这里出现（LAYER 表是固定模板，数不出层数）
            key = _as_list(h.get("id"))
            if len(key) >= 2 and isinstance(key[1], int):
                phys_layers.add(key[1])
        elif t == "LINE":
            tracks += 1
            if isinstance(b.get("layerId"), int):
                used_layers.add(b["layerId"])
        elif t == "POLY" and doc == "PCB" and isinstance(b, dict):
            # 板框有两种存法：
            #   ① polyType = "BOARD_OUTLINE"（我们自己的工程）
            #   ② 就是画在 OUTLINE 层（layerId=11）上的普通 POLY（官方四层参考板就是这样，
            #      polyType 只是 "NORMAL"，path 为 ["R",0,0,3800,1950,0,130]）
            # 只认 ① 的话，别人的板子一律「没有板框」。
            if board is None and (b.get("polyType") == "BOARD_OUTLINE"
                                  or b.get("layerId") == OUTLINE_LAYER):
                board = _board_outline(b)

    # 器件位号
    by_des: dict[str, dict] = {}
    for cid, c in comps.items():
        a = None
        for (duid, pid), kv in comp_attr.items():
            if pid == cid:
                a = kv
                break
        if not a:
            problems.append({"kind": "component_without_attr", "id": cid})
            continue
        des = (a.get("Designator") or "").strip()
        if not des:
            problems.append({"kind": "component_without_designator", "id": cid})
            continue
        by_des[des] = {**c, "designator": des,
                       "footprint": a.get("Footprint", ""),
                       "device": a.get("Device", "")}

    # 焊盘归属要绕一个弯（实测）：
    #   PAD      在 FOOTPRINT 段（封装模板里的焊盘），id 跨封装会重复（如多个封装都有 e15）
    #   PAD_NET  在 PCB 段（板上焊盘绑定），head.id = ["PAD_NET", 器件uuid, <序号>, 焊盘id]
    # 所以必须先用器件的 Footprint 属性定位到**那一个** FOOTPRINT 段，再去里面查焊盘号。
    comp_id_to_des = {v["id"]: d for d, v in by_des.items()}
    des_footprint = {}
    for des, v in by_des.items():
        for (duid, pid), kv in comp_attr.items():
            if pid == v["id"]:
                des_footprint[des] = kv.get("Footprint", "")
                break

    pins: dict[str, dict] = {}
    nets: dict[str, list] = defaultdict(list)
    unresolved_pads = 0
    for doc, duid, t, h, b in split_records(path):
        if t != "PAD_NET":
            continue
        key = _as_list(h.get("id"))
        if len(key) < 4:
            continue
        comp_uid, pad_id = key[1], key[3]
        des = comp_id_to_des.get(comp_uid)
        if not des:
            unresolved_pads += 1
            continue
        fp_uuid = des_footprint.get(des, "")
        pad = pads_by_doc.get((fp_uuid, pad_id))
        if not pad:
            # 退化：拿任意封装段里同名焊盘（仅在 Footprint 属性缺失时）
            pad = next((m[pad_id] for (f, i), m in pads_by_doc.items() if pad_id in m), None)
        if not pad:
            unresolved_pads += 1
            continue
        net = b.get("padNet") or ""
        pin_num = pad["num"]
        pa = pad_attrs.get((fp_uuid, pad_id)) or {}
        pin_name = str(pa.get("Pin Name") or "")
        key_pin = f"{des}.{pin_num}"
        # 焊盘绝对坐标 = 器件位置 + 旋转后的焊盘相对坐标（板坐标，mil）
        comp = by_des.get(des) or {}
        ax, ay = _abs_pad(comp, pad)
        pins[key_pin] = {"designator": des, "pinNumber": str(pin_num),
                         "pinName": pin_name, "net": net, "x": ax, "y": ay,
                         "w": pad.get("w"), "h": pad.get("h"),
                         "layer": pad.get("layer"),
                         # 通孔 = layerId 是 MULTI(12) 或焊盘带孔（hole.width > 0）。
                         # 以前写的是 `plated` —— 实测**所有**焊盘都是 plated=True（贴片也是），
                         # 于是贴片焊盘被当成"贯穿所有层"，铜间距复核会拿底层走线去撞顶层焊盘。
                         "through": (pad.get("layer") == MULTI_LAYER) or bool(pad.get("hole"))}
        if net:
            nets[net].append({"designator": des, "pinNumber": str(pin_num),
                              "pinName": pin_name})

    if unresolved_pads:
        problems.append({"kind": "pad_without_footprint_match", "count": unresolved_pads})

    # 铜层 = 物理叠层里出现的 ∪ 实际被走线/铜皮/焊盘用到的
    # （只走铜皮的内层不会进 LAYER_PHYS，官方四层板就是这样：Inner1/Inner2 只在 POUR 里出现）
    copper_layers = sorted((phys_layers | used_layers) & COPPER_LAYERS)

    return {
        "source": {"kind": "epcb2", "path": str(path),
                   "sizeKB": round(path.stat().st_size / 1024, 1)},
        "stats": {
            "componentCount": len(by_des),
            "padCount": sum(len(v) for v in pads_by_doc.values()),
            "padNetCount": len(pad_net),
            "netCount": len({n for (_c, _p, n) in pad_net if n}),
            "netDefCount": len(net_names),
            "viaCount": len(vias),
            "pourCount": len(pours),
            "layerCount": len(copper_layers),
            "trackSegments": tracks,
            "hasBoardOutline": board is not None,
        },
        "board": board,
        "components": {d: {k: v[k] for k in ("designator", "uniqueId", "x", "y", "angle",
                                            "footprint", "device")}
                       for d, v in by_des.items()},
        "pins": pins,
        "nets": dict(nets),
        "vias": vias,
        "pours": pours,
        # 铜层清单：只认物理叠层里真正存在的
        "copperLayers": copper_layers,
        "layerCount": len(copper_layers),
        "problems": problems,
    }


def project_boards(eprj: Path) -> list[dict]:
    base = eprj.parent if eprj.is_file() else eprj
    out = []
    for p in sorted((base / "pcb").glob("*.epcb2")):
        r = parse_board(p)
        r["source"]["board"] = p.stem
        out.append(r)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="`.epcb2` → 器件/焊盘/网络（离线，不启动客户端）")
    ap.add_argument("project", help=".eprj3 文件或工程目录")
    ap.add_argument("--json-out", default=None)
    ap.add_argument("--expect-components", type=int, default=None)
    a = ap.parse_args(argv)

    boards = project_boards(Path(a.project))
    if not boards:
        print("没有找到 pcb/*.epcb2")
        return 2

    rc = 0
    for b in boards:
        s = b["stats"]
        print(f"PCB：{b['source']['board']}（{b['source']['sizeKB']} KB）")
        print(f"  器件 {s['componentCount']}｜焊盘 {s['padCount']}｜有网络的焊盘 {s['padNetCount']}"
              f"｜网络 {s['netCount']}｜过孔 {s['viaCount']}｜走线段 {s['trackSegments']}")
        if b["problems"]:
            print(f"  解析问题 {len(b['problems'])} 条：{b['problems'][:3]}")
        if a.expect_components is not None and s["componentCount"] != a.expect_components:
            print(f"  [FAIL] 器件数不符：期望 {a.expect_components}，实际 {s['componentCount']}")
            rc = 1

    if a.json_out:
        out = Path(a.json_out)
        if not out.is_absolute():
            out = ROOT / out
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(boards if len(boards) > 1 else boards[0],
                                  ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\n已写出 {a.json_out}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
