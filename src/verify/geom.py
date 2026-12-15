"""自算几何复核：自己量一遍铜间距，不靠 EDA 的 DRC。

为什么要自己算一遍
------------------
EDA 的 DRC 要开客户端会话（`src/verify/drc.py`），离线、无客户端、或沙箱里
根本起不来。但「板上有没有压线」这件事，几何上一直算得出来：

  · 规则不用猜 —— 工程文件里就写着（`src/verify/rules.py`：间距 6 mil、线宽 5/10）
  · 量什么：不同网络、同一层上的铜，两两之间**真实最小距离**是不是够
  · 量不到就说量不到：没有焊盘坐标 / 没有走线就报「没铜可量」，不报「通过」

与 EDA 的关系是**两份结果并列**（`src/verify/review.py`）：它说 0 条、我们说到 X 条，
或者它跑不了明写「未采集」，都不许拿空表冒充「通过」。

判据边界（写在代码里，也写进文档）
    · 只算走线 / 焊盘 / 过孔的铜间距；**不算铜皮（覆铜）**——覆铜形状在文件里是
      多边形点列，另有算法（`src/verify/connectivity.py` 的铜连通），这里不重复
    · 只按矩形焊盘算；异形焊盘按外接框，偏保守
    · 不算丝印、不加开窗、不判阻抗/等长/热
"""

from __future__ import annotations

import math
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

MULTI_LAYER = 12
LAYER_NAMES = {1: "Top", 2: "Bottom", 15: "Inner1", 16: "Inner2"}


# ------------------------------------------------------------ 距离（解析几何）

def _pt_seg(px, py, ax, ay, bx, by) -> float:
    dx, dy = bx - ax, by - ay
    if dx == 0 and dy == 0:
        return math.hypot(px - ax, py - ay)
    t = ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)
    t = max(0.0, min(1.0, t))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _cross(ox, oy, px, py, qx, qy) -> float:
    return (px - ox) * (qy - oy) - (py - oy) * (qx - ox)


def _seg_seg(a, b, c, d) -> float:
    ax, ay = a
    bx, by = b
    cx, cy = c
    dx, dy = d
    o1 = _cross(ax, ay, bx, by, cx, cy)
    o2 = _cross(ax, ay, bx, by, dx, dy)
    o3 = _cross(cx, cy, dx, dy, ax, ay)
    o4 = _cross(cx, cy, dx, dy, bx, by)
    if o1 * o2 < 0 and o3 * o4 < 0:
        return 0.0
    return min(_pt_seg(ax, ay, cx, cy, dx, dy), _pt_seg(bx, by, cx, cy, dx, dy),
               _pt_seg(cx, cy, ax, ay, bx, by), _pt_seg(dx, dy, ax, ay, bx, by))


def _pt_rect(px, py, r) -> float:
    dx = max(r[0] - px, 0.0, px - r[2])
    dy = max(r[1] - py, 0.0, py - r[3])
    return math.hypot(dx, dy)


def _seg_rect(a, b, r) -> float:
    """线段到矩形的距离。线段与矩形相交时返回 0。"""
    ax, ay = a
    bx, by = b
    x1, y1, x2, y2 = r
    # 端点有一个在框内 → 0
    if x1 <= ax <= x2 and y1 <= ay <= y2:
        return 0.0
    if x1 <= bx <= x2 and y1 <= by <= y2:
        return 0.0
    edges = [((x1, y1), (x2, y1)), ((x2, y1), (x2, y2)),
             ((x2, y2), (x1, y2)), ((x1, y2), (x1, y1))]
    d = min(_pt_rect(ax, ay, r), _pt_rect(bx, by, r))
    for c, e in edges:
        d = min(d, _seg_seg(a, b, c, e))
    return d


def _rect_rect(a, b) -> float:
    dx = max(a[0] - b[2], 0.0, b[0] - a[2])
    dy = max(a[1] - b[3], 0.0, b[1] - a[3])
    return math.hypot(dx, dy)


def _rect_of(pin: dict, angle: float = 0.0):
    """焊盘外接框（板坐标）。w/h 是封装坐标系下的长宽，转 90° 要换过来。"""
    x, y = pin["x"], pin["y"]
    w = pin.get("w") or 8.0
    h = pin.get("h") or 8.0
    if int(round(angle)) % 180 == 90:
        w, h = h, w
    return x - w / 2, y - h / 2, x + w / 2, y + h / 2


# ------------------------------------------------------------ 图元

def _items(board: dict, tracks: list[dict]) -> list[dict]:
    """把一块板摊平成「铜图元」列表。每个图元自带层集合与外接框。"""
    angles = {d: (c.get("angle") or 0) for d, c in (board.get("components") or {}).items()}
    copper = set(board.get("copperLayers") or [1, 2])
    out: list[dict] = []

    for k, p in (board.get("pins") or {}).items():
        if p.get("x") is None:
            continue
        rect = _rect_of(p, angles.get(p.get("designator") or "", 0))
        through = bool(p.get("through")) or p.get("layer") == MULTI_LAYER
        layers = copper if through else {p.get("layer")}
        out.append({"kind": "pad", "id": f"{p.get('designator')}.{p.get('pinNumber')}",
                    "net": p.get("net") or "", "layers": layers, "rect": rect,
                    "bbox": rect})

    for i, t in enumerate(tracks):
        w = float(t.get("w") or 0) or 6.0
        a, b = (float(t["x1"]), float(t["y1"])), (float(t["x2"]), float(t["y2"]))
        bbox = (min(a[0], b[0]) - w / 2, min(a[1], b[1]) - w / 2,
                max(a[0], b[0]) + w / 2, max(a[1], b[1]) + w / 2)
        out.append({"kind": "track", "id": f"line#{i}", "net": t.get("net") or "",
                    "layers": {t.get("layer")}, "seg": (a, b), "w": w, "bbox": bbox})

    for i, v in enumerate(board.get("vias") or []):
        if v.get("x") is None:
            continue
        r = float(v.get("diameter") or 24.0) / 2
        bbox = (v["x"] - r, v["y"] - r, v["x"] + r, v["y"] + r)
        out.append({"kind": "via", "id": f"via#{i}", "net": v.get("net") or "",
                    "layers": copper, "pt": (float(v["x"]), float(v["y"])), "r": r,
                    "bbox": bbox})
    return out


def _gap(a: dict, b: dict) -> float:
    """两块铜之间的边到边距离（已扣掉线宽/半径）。"""
    ka, kb = a["kind"], b["kind"]
    if ka == "pad" and kb == "pad":
        return _rect_rect(a["rect"], b["rect"])
    if ka == "track" and kb == "track":
        return _seg_seg(a["seg"][0], a["seg"][1], b["seg"][0], b["seg"][1]) - a["w"] / 2 - b["w"] / 2
    if ka == "track" and kb == "pad":
        return _seg_rect(a["seg"][0], a["seg"][1], b["rect"]) - a["w"] / 2
    if ka == "pad" and kb == "track":
        return _seg_rect(b["seg"][0], b["seg"][1], a["rect"]) - b["w"] / 2
    if ka == "track" and kb == "via":
        return _pt_seg(b["pt"][0], b["pt"][1], a["seg"][0][0], a["seg"][0][1],
                       a["seg"][1][0], a["seg"][1][1]) - a["w"] / 2 - b["r"]
    if ka == "via" and kb == "track":
        return _pt_seg(a["pt"][0], a["pt"][1], b["seg"][0][0], b["seg"][0][1],
                       b["seg"][1][0], b["seg"][1][1]) - b["w"] / 2 - a["r"]
    if ka == "via" and kb == "pad":
        return _pt_rect(a["pt"][0], a["pt"][1], b["rect"]) - a["r"]
    if ka == "pad" and kb == "via":
        return _pt_rect(b["pt"][0], b["pt"][1], a["rect"]) - b["r"]
    if ka == "via" and kb == "via":
        return math.hypot(a["pt"][0] - b["pt"][0], a["pt"][1] - b["pt"][1]) - a["r"] - b["r"]
    raise ValueError(f"未知图元组合 {ka}/{kb}")


def _pairs(items: list[dict], cell: float = 80.0):
    """空间分桶找候选对，避免 O(n²)。返回 (a, b) 组合（a 在前，不重复）。"""
    grid: dict[tuple[int, int], list[int]] = defaultdict(list)
    for i, it in enumerate(items):
        x1, y1, x2, y2 = it["bbox"]
        for gx in range(int(math.floor(x1 / cell)), int(math.floor(x2 / cell)) + 1):
            for gy in range(int(math.floor(y1 / cell)), int(math.floor(y2 / cell)) + 1):
                grid[(gx, gy)].append(i)
    seen: set[tuple[int, int]] = set()
    for idxs in grid.values():
        if len(idxs) < 2:
            continue
        for x in range(len(idxs)):
            for y in range(x + 1, len(idxs)):
                a, b = idxs[x], idxs[y]
                key = (a, b) if a < b else (b, a)
                if key in seen:
                    continue
                seen.add(key)
                yield key


def check(project: str | Path, *, clearance: float | None = None,
          rules: dict | None = None, max_findings: int = 20) -> dict:
    """量一块板的铜间距。返回结构化的结论；量不了就明说为什么。"""
    from src.ingest.epcb import project_boards
    from src.verify.connectivity import tracks_of
    from src.verify import rules as rules_mod

    boards = project_boards(Path(project))
    if not boards:
        return {"available": False, "why": "这个工程没有 PCB（只有原理图），没有铜可量"}
    board = boards[0]
    pcb_path = Path(board["source"]["path"])
    r = rules if rules is not None else rules_mod.read_rules(pcb_path)
    if clearance is None:
        clearance = float(r.get("clearance") or 0) or None
    if not clearance:
        return {"available": False,
                "why": "工程文件里没有设计规则记录，本工具不替你假设间距 —— 要给 --clearance"}
    tracks = tracks_of(pcb_path)
    items = _items(board, tracks)
    if not tracks and not (board.get("vias")):
        return {"available": False,
                "why": "板上没有走线也没有过孔（只有焊盘），没有铜间距可量"}

    # 只留带网络且层落在铜层上的图元（无网络 = 不参与电气间距）
    items = [it for it in items if it["layers"]]
    findings: list[dict] = []
    worst = None
    checked = 0
    for a, b in _pairs(items):
        ia, ib = items[a], items[b]
        if ia["net"] and ib["net"] and ia["net"] == ib["net"]:
            continue                      # 同网络的铜本来就要连在一起
        if not (ia["layers"] & ib["layers"]):
            continue
        checked += 1
        g = _gap(ia, ib)
        worst = g if worst is None else min(worst, g)
        if g < clearance - 1e-6:
            kind = "-".join(sorted((ia["kind"], ib["kind"])))
            findings.append({
                "kind": kind,
                "a": ia["id"], "b": ib["id"],
                "nets": [ia["net"], ib["net"]],
                "gapMil": round(g, 2),
                "layers": sorted(LAYER_NAMES.get(x, str(x)) for x in (ia["layers"] & ib["layers"])),
            })
    findings.sort(key=lambda f: f["gapMil"])
    by_kind = Counter(f["kind"] for f in findings)
    return {
        "available": True,
        "board": pcb_path.name,
        "clearance": clearance,
        "rules": rules_mod.summary(r),
        "checkedPairs": checked,
        "count": len(findings),
        "byKind": dict(by_kind),
        "minGapMil": round(worst, 2) if worst is not None else None,
        "worst": findings[:max_findings],
        "all": findings,
        "note": "自算：只算走线/焊盘/过孔（不算覆铜），矩形焊盘按外接框；"
                "不是 EDA 的 DRC，两份并列看",
    }


def _sig(f: dict) -> tuple:
    """一条违规的身份：组合 + 两条网络 + 间距 + 层。不认行号 —— 副本里删了段，
    走线的下标会整体前移，拿 `line#N` 比会把「同一处」认成「新增」。"""
    return (f["kind"], tuple(sorted(f["nets"])), round(f["gapMil"], 2), tuple(f["layers"]))


def new_findings(old: dict, new: dict) -> list[dict]:
    """副本相对源板**新增**的低于规则项（按多重集差）。"""
    from collections import Counter

    have = Counter(_sig(f) for f in (old.get("all") or []))
    out = []
    for f in (new.get("all") or []):
        k = _sig(f)
        if have.get(k, 0) > 0:
            have[k] -= 1
            continue
        out.append(f)
    return out


def report(res: dict) -> list[str]:
    if not res.get("available"):
        return [f"自算几何复核未采集：{res.get('why')}"]
    lines = [f"自算几何复核（{res['board']}）：间距规则 {res['clearance']:g} mil"
             f"（{res['rules']}）"]
    lines.append(f"  不同网络铜对 {res['checkedPairs']} 对 → 违规 {res['count']} 条，"
                 f"最小实测间距 {res['minGapMil']} mil")
    if res["byKind"]:
        lines.append("  按组合：" + "，".join(f"{k} {v}" for k, v in res["byKind"].items()))
    for f in res["worst"]:
        lines.append(f"    [{f['kind']}] {f['a']} ↔ {f['b']}　"
                     f"{'/'.join(n or '无网' for n in f['nets'])}　"
                     f"差 {f['gapMil']} mil（{'、'.join(f['layers'])}）")
    return lines


def main(argv=None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="自算几何复核（铜间距）")
    ap.add_argument("project")
    ap.add_argument("--clearance", type=float, default=None)
    a = ap.parse_args(argv)
    res = check(a.project, clearance=a.clearance)
    print("\n".join(report(res)))
    return 0 if res.get("available") else 2


if __name__ == "__main__":
    raise SystemExit(main())
