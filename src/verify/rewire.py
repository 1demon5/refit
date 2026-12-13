"""换脚位之后，板上到底要动哪几根线。

为什么单开一层：换型被拒写的理由是「脚位变了、连线会悬空」。这句话对人**不构成
可执行的信息** —— 他要知道的是「哪几个焊盘上的铜要剪、剪多长、剪完会不会留下孤岛」。

这一层只回答这几问，**不画新线**（新线归 `tools/draft-route.py` 的草稿），
也**不改这块板**。所有数字都从 PCB 文件里读出来现算，不引用计划里的推断。

判据刻意保守：
  · 附着 = 走线的**端点**落在焊盘外接框（按线宽半幅外扩）内。
    线只是从焊盘上方路过不算 —— 路过的那段剪了会断别处的路。
  · 「远端是不是还连着」只认**同网络的过孔 / 走线端点 / 同层铜皮**三种，
    认不出来就写「未判」，不替人补一个「应该没事」。
"""

from __future__ import annotations

import math
from pathlib import Path

from src.ingest.epcb import project_boards
from src.verify.connectivity import tracks_of

# 走线端点落在焊盘外接框内的判定容差（mil）。焊盘框本身已按线宽半幅外扩，
# 这里再加一点只为了吃掉浮点抖动，不改判据方向。
_EPS = 1e-6


def pad_rect(pin: dict) -> tuple[float, float, float, float]:
    """焊盘外接矩形（板坐标）。

    epcb 里的 w/h 已经是**板上**的长宽（QFP 侧边焊盘 w 窄 h 长，顶边反过来），
    所以这里不转，转了反而错。
    """
    x, y = float(pin["x"]), float(pin["y"])
    w = float(pin.get("w") or 0.0)
    h = float(pin.get("h") or 0.0)
    return (x - w / 2, y - h / 2, x + w / 2, y + h / 2)


def _inside(rect, x: float, y: float, pad: float = 0.0) -> bool:
    return (rect[0] - pad - _EPS <= x <= rect[2] + pad + _EPS
            and rect[1] - pad - _EPS <= y <= rect[3] + pad + _EPS)


def _net_of(track: dict) -> str:
    return str(track.get("net") or "")


def stubs_at_pad(tracks: list[dict], net: str, rect) -> list[dict]:
    """贴在这个焊盘上的同网走线段。

    只要**端点**在框内；线路过不算。返回的每段都带 `padEnd`（哪一端在焊盘上）、
    `far`（另一端坐标）与 `index`（在 tracks 里的下标，后面算"别的走线"时要把
    自己排除掉——按对象身份排没用，这里返回的是拷贝）。
    """
    out = []
    for i, t in enumerate(tracks):
        if _net_of(t) != net:
            continue
        x1, y1 = float(t.get("x1") or 0), float(t.get("y1") or 0)
        x2, y2 = float(t.get("x2") or 0), float(t.get("y2") or 0)
        half = float(t.get("w") or 0) / 2
        if _inside(rect, x1, y1, half):
            out.append({**t, "padEnd": "start", "far": (x2, y2), "index": i})
        elif _inside(rect, x2, y2, half):
            out.append({**t, "padEnd": "end", "far": (x1, y1), "index": i})
    return out


def _far_support(far, net: str, tracks: list[dict], vias: list[dict],
                 pours: list[dict], skip_index: int) -> dict:
    """剪掉这一段之后，它的远端还接着什么。

    只认三种真实存在的铜：同网过孔、同网另一段走线的端点、同层同网铜皮。
    都认不出来就是 `unknown` —— 那种情况必须由人看图，不能替他猜。
    """
    fx, fy = float(far[0]), float(far[1])
    for v in vias:
        if _net_of(v) != net:
            continue
        r = float(v.get("diameter") or 0) / 2
        if math.hypot(float(v["x"]) - fx, float(v["y"]) - fy) <= r + _EPS:
            # 这个过孔上是否还有**别的**同网走线接着；为 0 就说明剪完它就成孤孔
            others = 0
            for i, t in enumerate(tracks):
                if i == skip_index or _net_of(t) != net:
                    continue
                for xx, yy in ((t.get("x1"), t.get("y1")), (t.get("x2"), t.get("y2"))):
                    if xx is None:
                        continue
                    if math.hypot(float(xx) - float(v["x"]), float(yy) - float(v["y"])) <= r + _EPS:
                        others += 1
                        break
            return {"kind": "via", "at": [float(v["x"]), float(v["y"])],
                    "otherSegments": others,
                    "orphanRisk": others == 0}
    for i, t in enumerate(tracks):
        if i == skip_index or _net_of(t) != net:
            continue
        half = float(t.get("w") or 0) / 2
        for xx, yy in ((t.get("x1"), t.get("y1")), (t.get("x2"), t.get("y2"))):
            if xx is None:
                continue
            if math.hypot(float(xx) - fx, float(yy) - fy) <= half + _EPS:
                return {"kind": "trace", "at": [float(xx), float(yy)], "orphanRisk": False}
    layer = str(tracks[skip_index].get("layer")) if 0 <= skip_index < len(tracks) else ""
    for p in pours:
        if _net_of(p) != net:
            continue
        if str(p.get("layer")) != layer:
            continue
        return {"kind": "pour", "layer": p.get("layer"), "orphanRisk": False}
    return {"kind": "unknown", "at": [fx, fy], "orphanRisk": None}


def cut_report(project, designator: str, dropped: list[dict]) -> dict:
    """掉脚清单 → 板上要剪的那几段铜。

    `dropped` 是重映射层给出的 `[{net, pin, name, targetThatPin, why}]`。
    没有 PCB / 焊盘对不上 / 读不了，一律 `available=False` 并写清是哪一条，
    不返回一张空表让人以为"板上不用动"。
    """
    project = Path(project)
    if not dropped:
        return {"available": True, "rows": [], "note": "这次换型没有掉脚"}

    boards = project_boards(project)
    if not boards:
        return {"available": False, "why": "工程里没有 PCB，板上无可动的线"}
    board = boards[0]
    src = ((board.get("source") or {}).get("path") or "")
    if not src:
        return {"available": False, "why": "PCB 文件路径没解析出来"}
    pcb_path = Path(src)
    if not pcb_path.is_absolute():
        pcb_path = project / pcb_path if not pcb_path.exists() else pcb_path

    pins = board.get("pins") or {}
    tracks = tracks_of(pcb_path)
    vias = board.get("vias") or []
    pours = board.get("pours") or []

    rows = []
    for d in dropped:
        key = f"{designator}.{d.get('pin')}"
        pin = pins.get(key)
        if not pin:
            rows.append({**d, "pad": key, "segments": None,
                         "note": "PCB 里找不到这个焊盘，这条只能看图"})
            continue
        rect = pad_rect(pin)
        if str(pin.get("net") or "") != str(d.get("net") or ""):
            rows.append({**d, "pad": key, "segments": None,
                         "note": f"PCB 上这个焊盘属于 `{pin.get('net')}`，"
                                 f"和计划里的 `{d.get('net')}` 对不上，先别动"})
            continue
        stubs = stubs_at_pad(tracks, str(d.get("net") or ""), rect)
        segs = []
        for t in stubs:
            length = math.hypot(float(t["x2"]) - float(t["x1"]),
                                float(t["y2"]) - float(t["y1"]))
            far = _far_support(t["far"], str(d.get("net") or ""), tracks, vias, pours,
                               t["index"])
            segs.append({"layer": t.get("layer"), "w": t.get("w"),
                         "lengthMil": round(length, 1),
                         "far": [round(float(t["far"][0]), 2), round(float(t["far"][1]), 2)],
                         "farSupport": far})
        rows.append({**d, "pad": key,
                     "padSize": [pin.get("w"), pin.get("h")],
                     "segments": segs,
                     "lengthMil": round(sum(s["lengthMil"] for s in segs), 1),
                     "layers": sorted({s["layer"] for s in segs}),
                     "orphanRisk": any((s["farSupport"] or {}).get("orphanRisk") for s in segs),
                     "unknown": [i for i, s in enumerate(segs)
                                 if (s["farSupport"] or {}).get("kind") == "unknown"]})
    return {"available": True, "rows": rows,
            "board": (board.get("source") or {}).get("board") or "（未命名）",
            "tracks": len(tracks),
            "note": "只算「剪掉贴着焊盘的那几段」，不算铜皮回流；改板仍由人在编辑器里做"}
