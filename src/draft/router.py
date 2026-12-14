"""改版后的局部重布草稿（原型 v2）。

只做一件事：**给定一块板 + 一条网络，把改动之后需要重连的那段线布出来**，
逐段给层、宽度、长度，然后**独立复核**（另一套解析几何，不复用栅格）它与别家铜的间距。

为什么只做「局部重布」而不是全板自动布线：
    改版真正需要的不是把整块板重新布一遍（那是 auto-router 的活），而是
    「换了器件 / 引脚重映射之后，原来那段线走不通了，给我一个能走通的草稿」。
    没被波及的铜一格不动，这正好接上我们已有的「除预期改动外零差异」。

三种模式：
    全重布   不给 --move：按原网络的焊盘，从头布一遍（验证布线能力本身）
    增量重连 给 --move：保留原网络的铜当作「已经连好的那一半」，
                        只把挪过的焊盘接回到最近的原有铜上
    布不通   就说布不通，并指出挡路最多的是哪几条网络

三条硬规矩：
  1. 草稿明确标注「草稿」：8 mil 线宽 / 8 mil 间距是本工具自己假设的规则，
     不是板厂 DRU，也不是 EDA 的 DRC 结果；
  2. 布不通就说布不通，不偷偷降规则、不硬画一条压线的；
  3. 间距复核用解析几何算，**不复用 BFS 的栅格结论** —— 栅格错了也能被抓出来。

用法：
    python tools/draft-route.py -p samples/official-4layer/board/rev3-4layer --net IMU_CS
    python tools/draft-route.py -p <工程> --net IMU_CS --move U1.25:+40:-30 --out build/draft
    python tools/draft-route.py -p <工程> --net IMU_CS --md
"""

from __future__ import annotations

import argparse
import heapq
import json
import math
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

MIL_PER_MM = 39.37
LAYER_TOP = 1
LAYER_BOTTOM = 16
MULTI_LAYER = 12


# ---------------------------------------------------------------- 几何基础

def _rect_of(pin: dict, angle: float = 0.0) -> tuple[float, float, float, float]:
    """焊盘外接矩形（板坐标）。

    w/h 是**封装坐标系**下的长宽：器件转 90° 后，板上看到的横条还是那个
    w=10.6/h=59 的竖条。不换过来，0.5mm 间距的 QFP 焊盘会在 y 方向互相吃掉，
    于是「线离隔壁焊盘 0.2 mil」这种误报就出来了（实测踩过）。
    """
    x, y = pin["x"], pin["y"]
    w = pin.get("w") or 8.0
    h = pin.get("h") or 8.0
    if int(round(angle)) % 180 == 90:
        w, h = h, w
    return x - w / 2, y - h / 2, x + w / 2, y + h / 2


def _seg_point_dist(ax, ay, bx, by, px, py) -> float:
    dx, dy = bx - ax, by - ay
    if dx == 0 and dy == 0:
        return math.hypot(px - ax, py - ay)
    t = ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)
    t = max(0.0, min(1.0, t))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _seg_seg_dist(a, b, c, d) -> float:
    def cross(ox, oy, px, py, qx, qy):
        return (px - ox) * (qy - oy) - (py - oy) * (qx - ox)

    o1 = cross(a[0], a[1], b[0], b[1], c[0], c[1])
    o2 = cross(a[0], a[1], b[0], b[1], d[0], d[1])
    o3 = cross(c[0], c[1], d[0], d[1], a[0], a[1])
    o4 = cross(c[0], c[1], d[0], d[1], b[0], b[1])
    if (o1 * o2 < 0) and (o3 * o4 < 0):
        return 0.0
    return min(_seg_point_dist(a[0], a[1], b[0], b[1], c[0], c[1]),
               _seg_point_dist(a[0], a[1], b[0], b[1], d[0], d[1]),
               _seg_point_dist(c[0], c[1], d[0], d[1], a[0], a[1]),
               _seg_point_dist(c[0], c[1], d[0], d[1], b[0], b[1]))


def _seg_rect_dist(seg, rect) -> float:
    x1, y1, x2, y2 = rect
    ax, ay, bx, by = seg
    if x1 <= ax <= x2 and y1 <= ay <= y2:
        return 0.0
    if x1 <= bx <= x2 and y1 <= by <= y2:
        return 0.0
    best = min(_seg_point_dist(ax, ay, bx, by, px, py)
               for px, py in ((x1, y1), (x2, y1), (x2, y2), (x1, y2)))
    best = min(best, _seg_point_dist(x1, y1, x2, y1, ax, ay),
               _seg_point_dist(x2, y1, x2, y2, ax, ay),
               _seg_point_dist(x2, y2, x1, y2, ax, ay),
               _seg_point_dist(x1, y2, x1, y1, ax, ay))
    return best


def _outside_own_pads(seg, rects, step=0.5):
    """切掉线段里落在「本网络自己焊盘」内的部分。

    不清这一步会误报：QFP 0.5mm 间距下，从焊盘正中引出的线离隔壁焊盘只有 9 mil，
    那 9 mil 是**原本就有的焊盘间距**，不是这条线压上去的。
    """
    ax, ay, bx, by = seg
    L = math.hypot(bx - ax, by - ay)
    if L == 0:
        return []
    n = max(1, int(L / step))
    runs, cur = [], None
    for i in range(n + 1):
        t = i / n
        x, y = ax + t * (bx - ax), ay + t * (by - ay)
        inside = any(r[0] - 0.01 <= x <= r[2] + 0.01 and r[1] - 0.01 <= y <= r[3] + 0.01
                     for r in rects)
        if inside:
            if cur:
                runs.append(cur)
                cur = None
        else:
            if cur is None:
                cur = [x, y, x, y]
            else:
                cur[2], cur[3] = x, y
    if cur:
        runs.append(cur)
    return [r for r in runs if math.hypot(r[2] - r[0], r[3] - r[1]) > 0.2]


# ---------------------------------------------------------------- 栅格

class Grid:
    def __init__(self, x1, y1, x2, y2, step):
        self.x1, self.y1, self.step = x1, y1, step
        self.w = max(1, int(math.ceil((x2 - x1) / step)) + 1)
        self.h = max(1, int(math.ceil((y2 - y1) / step)) + 1)
        self.cells = [0] * (self.w * self.h)
        self.blockers: dict[int, str] = {}

    def at(self, x, y):
        ix = int(round((x - self.x1) / self.step))
        iy = int(round((y - self.y1) / self.step))
        if 0 <= ix < self.w and 0 <= iy < self.h:
            return ix, iy
        return None

    def xy(self, ix, iy):
        return self.x1 + ix * self.step, self.y1 + iy * self.step

    def free(self, ix, iy) -> bool:
        return 0 <= ix < self.w and 0 <= iy < self.h and self.cells[iy * self.w + ix] == 0

    def tag_of(self, ix, iy):
        if not (0 <= ix < self.w and 0 <= iy < self.h):
            return "窗口外"
        v = self.cells[iy * self.w + ix]
        return self.blockers.get(v, str(v)) if v else ""

    def mark_rect(self, rect, tag, r):
        """按**真实距离**标注矩形外 r 以内的格。

        早先是「外扩 r 的方框整块填满」，那是切比雪夫距离，拐角处会多封
        整整 0.41r 的一圈。0.5mm 间距的 QFP 焊盘正是靠这个拐角出线的：
        方框一填，从焊盘端头出不来，12 条网络只布通 3 条（实测）。
        另外，外扩框越出窗口时必须裁剪，不能整块丢弃，否则贴边的焊盘被漏掉，
        草稿会直接从焊盘上穿过去。
        """
        x1, y1, x2, y2 = rect
        ix1 = max(0, int(math.floor((x1 - r - self.x1) / self.step)))
        ix2 = min(self.w - 1, int(math.ceil((x2 + r - self.x1) / self.step)))
        iy1 = max(0, int(math.floor((y1 - r - self.y1) / self.step)))
        iy2 = min(self.h - 1, int(math.ceil((y2 + r - self.y1) / self.step)))
        for iy in range(iy1, iy2 + 1):
            Y = self.y1 + iy * self.step
            dy = max(y1 - Y, 0.0, Y - y2)
            for ix in range(ix1, ix2 + 1):
                X = self.x1 + ix * self.step
                dx = max(x1 - X, 0.0, X - x2)
                if math.hypot(dx, dy) < r:
                    self.cells[iy * self.w + ix] = tag

    def clear_rect(self, rect):
        """把落在矩形内的格恢复为空 —— 本网络自己的焊盘是铜，不是障碍。

        顺序很要紧：先标完所有别家铜，再清自己的焊盘。反过来做，
        隔壁焊盘的外扩会把我们自己的焊盘一起吃掉，于是从焊盘上根本出不来。
        """
        x1, y1, x2, y2 = rect
        ix1 = max(0, int(math.floor((x1 - self.x1) / self.step)))
        ix2 = min(self.w - 1, int(math.ceil((x2 - self.x1) / self.step)))
        iy1 = max(0, int(math.floor((y1 - self.y1) / self.step)))
        iy2 = min(self.h - 1, int(math.ceil((y2 - self.y1) / self.step)))
        for iy in range(iy1, iy2 + 1):
            for ix in range(ix1, ix2 + 1):
                X, Y = self.xy(ix, iy)
                if x1 - 0.01 <= X <= x2 + 0.01 and y1 - 0.01 <= Y <= y2 + 0.01:
                    self.cells[iy * self.w + ix] = 0

    def mark_seg(self, seg, width, tag, r):
        """按真实距离标注线段外 r 以内的格（点线距，不是方框）。"""
        ax, ay, bx, by = seg
        rr = r + width / 2
        ix1 = max(0, int(math.floor((min(ax, bx) - rr - self.x1) / self.step)))
        ix2 = min(self.w - 1, int(math.ceil((max(ax, bx) + rr - self.x1) / self.step)))
        iy1 = max(0, int(math.floor((min(ay, by) - rr - self.y1) / self.step)))
        iy2 = min(self.h - 1, int(math.ceil((max(ay, by) + rr - self.y1) / self.step)))
        for iy in range(iy1, iy2 + 1):
            Y = self.y1 + iy * self.step
            for ix in range(ix1, ix2 + 1):
                X = self.x1 + ix * self.step
                if _seg_point_dist(ax, ay, bx, by, X, Y) < rr:
                    self.cells[iy * self.w + ix] = tag


# ---------------------------------------------------------------- 寻路

def _route(grids: dict, sources, targets, *, via_cost=14):
    """分层 Dijkstra。节点 = (layer, ix, iy)；换层要过孔，代价 via_cost。

    8 邻域，斜走时要求两个正交邻格都空 —— 不许贴着障碍拐角抄近路。
    """
    dist, prev = {}, {}
    pq = []
    for node in sources:
        dist[node] = 0.0
        prev[node] = None
        heapq.heappush(pq, (0.0, node))
    dirs = [(1, 0, 1.0), (-1, 0, 1.0), (0, 1, 1.0), (0, -1, 1.0),
            (1, 1, 1.4142), (1, -1, 1.4142), (-1, 1, 1.4142), (-1, -1, 1.4142)]
    hit = None
    while pq:
        d, node = heapq.heappop(pq)
        if d > dist.get(node, 1e30) + 1e-9:
            continue
        if node in targets:
            hit = node
            break
        L, ix, iy = node
        g = grids[L]
        for dx, dy, c in dirs:
            nx, ny = ix + dx, iy + dy
            if not g.free(nx, ny):
                continue
            if dx and dy and not (g.free(ix + dx, iy) and g.free(ix, iy + dy)):
                continue
            nd = d + c
            key = (L, nx, ny)
            if nd < dist.get(key, 1e30) - 1e-9:
                dist[key] = nd
                prev[key] = node
                heapq.heappush(pq, (nd, key))
        for other in grids:
            if other == L:
                continue
            if grids[other].free(ix, iy):
                key = (other, ix, iy)
                nd = d + via_cost
                if nd < dist.get(key, 1e30) - 1e-9:
                    dist[key] = nd
                    prev[key] = node
                    heapq.heappush(pq, (nd, key))
    if hit is None:
        return None
    path = []
    cur = hit
    while cur is not None:
        path.append(cur)
        cur = prev.get(cur)
    return path[::-1]


def _simplify(path):
    """把节点列压成直线段：同层同方向合并；换层处断成两段并记一个过孔。"""
    if not path:
        return []
    out = []
    start = path[0]
    layer = path[0][0]
    prev_dir = None
    last = path[0]
    for node in path[1:]:
        if node[0] != layer:
            out.append({"layer": layer, "a": (start[1], start[2]), "b": (last[1], last[2])})
            out.append({"via": True, "layer": layer, "at": (last[1], last[2])})
            start = node
            layer = node[0]
            prev_dir = None
            last = node
            continue
        d = (node[1] - last[1], node[2] - last[2])
        if prev_dir is not None and d != prev_dir:
            out.append({"layer": layer, "a": (start[1], start[2]), "b": (last[1], last[2])})
            start = last
        prev_dir = d
        last = node
    out.append({"layer": layer, "a": (start[1], start[2]), "b": (last[1], last[2])})
    return [s for s in out if s.get("via") or s["a"] != s["b"]]


# ---------------------------------------------------------------- 主流程

def draft(project: str, net: str, *, width=8.0, clearance=8.0, step=2.0,
          margin=60.0, move: dict | None = None, reroute: dict | None = None,
          layers=(LAYER_TOP, LAYER_BOTTOM)) -> dict:
    """布一条网络。

    move    {焊盘key: (dx, dy)}：焊盘被挪了，只把挪过去那一小段接回来
    reroute {"from": 焊盘key, "to": 焊盘key}：**换芯不换板**的常态 —— 焊盘一个没动，
            但这条网络在新器件上换了脚，要从旧焊盘改接到另一个焊盘上。
            `to` 那个焊盘现在是别家的网络，它的铜得先剪掉（这里只算、不删）。
    """
    from src.ingest.epcb import project_boards
    from src.verify import rewire as rewire_mod

    boards = project_boards(Path(project))
    if not boards:
        return {"ok": False, "error": "这个工程没有 PCB（只有原理图），没有可布的铜"}
    board = boards[0]
    pins = board["pins"]
    angles = {d: (c.get("angle") or 0) for d, c in (board.get("components") or {}).items()}

    def R(pin):
        return _rect_of(pin, angles.get(pin.get("designator") or "", 0))

    board_tracks = _tracks(Path(board["source"]["path"]))
    mine = [(k, p) for k, p in pins.items() if (p.get("net") or "") == net]
    if len(mine) < 2:
        return {"ok": False, "error": f"{net} 上只有 {len(mine)} 个焊盘，构不成需要布线的一条网"}

    def rotated(p):
        return int(round(angles.get(p.get("designator")) or 0)) % 180 == 90

    def end_of(k, p, dx=0.0, dy=0.0):
        w = p.get("w") or 8.0
        h = p.get("h") or 8.0
        if rotated(p):
            w, h = h, w
        return {"key": k, "x": p["x"] + dx, "y": p["y"] + dy, "w": w, "h": h}

    ends = []
    for k, p in mine:
        dx, dy = (move or {}).get(k, (0.0, 0.0))
        ends.append(end_of(k, p, dx, dy))
    ends.sort(key=lambda e: (e["x"], e["y"]))
    src, dst = ends[0], ends[-1]

    # 换脚重连：目标焊盘现在不属于这条网络，得单独拎出来当终点
    new_end, cut = None, []
    if reroute:
        to_key = str(reroute.get("to") or "")
        from_key = str(reroute.get("from") or "")
        tinfo = pins.get(to_key)
        if tinfo is None or tinfo.get("x") is None:
            return {"ok": False, "error": f"板子上没有焊盘 {to_key}，无法把 {net} 改接到那里"}
        if (tinfo.get("net") or "") == net:
            return {"ok": False, "error": f"{net} 本来就在 {to_key} 上，不用改接"}
        new_end = end_of(to_key, tinfo)
        # 要让出的那个旧焊盘：本网络的铜必须从它上面剪断
        finfo = pins.get(from_key)
        if finfo is not None and finfo.get("x") is not None:
            stubs = rewire_mod.stubs_at_pad(board_tracks, net, R(finfo))
            if stubs:
                cut.append({"kind": "ours", "pad": from_key, "net": net,
                            "segments": len(stubs),
                            "lengthMil": round(sum(math.hypot(t["far"][0] - t["x1"]
                                                             if t["padEnd"] == "start" else t["x2"] - t["x1"],
                                                             t["far"][1] - t["y1"]
                                                             if t["padEnd"] == "start" else t["y2"] - t["y1"])
                                                   for t in stubs), 1)})
        # 被占的那个焊盘：原来接在上面的铜也得剪掉
        other = tinfo.get("net") or ""
        if other:
            stubs = rewire_mod.stubs_at_pad(board_tracks, other, R(tinfo))
            if stubs:
                cut.append({"kind": "theirs", "pad": to_key, "net": other,
                            "segments": len(stubs),
                            "lengthMil": round(sum(math.hypot(t["far"][0] - t["x1"]
                                                             if t["padEnd"] == "start" else t["x2"] - t["x1"],
                                                             t["far"][1] - t["y1"]
                                                             if t["padEnd"] == "start" else t["y2"] - t["y1"])
                                                   for t in stubs), 1)})

    xs = [e["x"] for e in ends]
    ys = [e["y"] for e in ends]
    if new_end:
        # 窗口要按新焊盘的**外接框**算，不能只按中心加边距。
        # 只按中心算，从焊盘端头出去那几十 mil 正好落在窗口外 ——
        # 栅格把窗口外当成占用，于是每条换脚草稿都报「布不通」（实测 15 条全挂）。
        xs += [new_end["x"] - new_end["w"] / 2, new_end["x"] + new_end["w"] / 2]
        ys += [new_end["y"] - new_end["h"] / 2, new_end["y"] + new_end["h"] / 2]
    x1, x2 = min(xs) - margin, max(xs) + margin
    y1, y2 = min(ys) - margin, max(ys) + margin

    mode = "换脚重连" if reroute else ("增量重连" if move else "整条重布")
    out = {"ok": True, "net": net, "mode": mode,
           "window": [x1, y1, x2, y2],
           "assumed": {"widthMil": width, "clearanceMil": clearance,
                       "note": "8 mil 线宽 / 8 mil 间距是本工具自己假设的规则，"
                               "不是板厂 DRU，也不是 EDA 的 DRC 结果"},
           "moved": ({k: list(v) for k, v in move.items()} if move else {})}
    if reroute:
        out["reroute"] = {"from": str(reroute.get("from")), "to": str(reroute.get("to")),
                          "displacedNet": (pins.get(str(reroute.get("to"))) or {}).get("net") or "",
                          "cut": cut}

    # 换脚重连时，被占那个焊盘上「原来那家的铜」要剪掉才腾得出来。
    # 如果不把它从障碍里拿掉，草稿会从焊盘往外一步就撞死 —— 实测 15 条全报
    # 「布不通，挡路的是 VBUS/GND」，其实挡在门口的是那段马上要剪的铜。
    doomed = set()
    if reroute:
        tinfo = pins.get(str(reroute.get("to"))) or {}
        other = tinfo.get("net") or ""
        if other and tinfo.get("x") is not None:
            # stubs_at_pad 返回的是副本（带 padEnd/far），拿 id 比会永远对不上，
            # 按「层 + 两端坐标」认同一段铜。
            for t in rewire_mod.stubs_at_pad(board_tracks, other, R(tinfo)):
                doomed.add((t.get("layer"), round(float(t["x1"]), 3), round(float(t["y1"]), 3),
                            round(float(t["x2"]), 3), round(float(t["y2"]), 3)))

    # 栅格余量：+1 格。栅格点是离散的，线心最多偏 step/√2；
    # 不打这格余量，独立复核会抓到 0.5 mil 的差（实测）。
    grids = {}
    for layer in layers:
        g = Grid(x1, y1, x2, y2, step)
        tag = 0
        for k, p in pins.items():
            if (p.get("net") or "") == net or p.get("x") is None:
                continue
            if not (p.get("layer") == MULTI_LAYER or p.get("through") or p.get("layer") == layer):
                continue
            tag += 1
            g.blockers[tag] = f"{p.get('designator')}.{p.get('pinNumber')}（{p.get('net') or '未命名'}）"
            g.mark_rect(R(p), tag, clearance + width / 2)
        for t in board_tracks:
            if t["net"] == net or t.get("layer") != layer:
                continue
            if (t.get("layer"), round(float(t["x1"]), 3), round(float(t["y1"]), 3),
                    round(float(t["x2"]), 3), round(float(t["y2"]), 3)) in doomed:
                continue
            tag += 1
            g.blockers[tag] = t["net"]
            g.mark_seg((t["x1"], t["y1"], t["x2"], t["y2"]), t.get("w") or width, tag,
                       clearance + width / 2 + (t.get("w") or width) / 2)
        # 过孔也是铜，而且贯穿所有层。漏掉它，草稿会从别人的过孔上穿过去 ——
        # 这件事就是独立复核抓出来的（KEY 那条差了 1.15 mil）。
        for v in (board.get("vias") or []):
            if (v.get("net") or "") == net or v.get("x") is None:
                continue
            dia = v.get("diameter") or 24.0
            tag += 1
            g.blockers[tag] = f"过孔（{v.get('net') or '未命名'}）"
            g.mark_rect((v["x"] - dia / 2, v["y"] - dia / 2,
                         v["x"] + dia / 2, v["y"] + dia / 2), tag,
                        clearance + width / 2)
        # 自己的焊盘恢复为空（含 --move 之后的新位置）
        for _k, p in pins.items():
            if (p.get("net") or "") == net and p.get("x") is not None:
                g.clear_rect(R(p))
        for e in ends:
            g.clear_rect((e["x"] - e["w"] / 2, e["y"] - e["h"] / 2,
                          e["x"] + e["w"] / 2, e["y"] + e["h"] / 2))
        if new_end:
            # 目标焊盘是别人家的网络，栅格里本来被它自己的网络挡着；
            # 它是这条草稿的终点，必须让出来（它的铜要剪，不是要绕）。
            # 连它周围那圈「到它自己的间距」也要清 —— 那是别家焊盘的标注，
            # 对这条草稿来说这是自己的焊盘，不需要跟自己保持间距。
            # 不清这一圈，焊盘被自己的外扩环封死：实测 15 条换脚草稿全报布不通。
            rr = clearance + width / 2
            g.clear_rect((new_end["x"] - new_end["w"] / 2 - rr, new_end["y"] - new_end["h"] / 2 - rr,
                          new_end["x"] + new_end["w"] / 2 + rr, new_end["y"] + new_end["h"] / 2 + rr))
            # 旧焊盘反过来要封上：换芯之后它归别的网络了，草稿不许从它身上
            # 抄近路穿过去 —— 那样画出来的线一落地就是短接到隔壁网络。
            old_pad = pins.get(str(reroute.get("from")))
            if old_pad is not None and old_pad.get("x") is not None:
                g.blockers[-1] = f"{reroute.get('from')}（换芯后归别的网络）"
                g.mark_rect(R(old_pad), -1, 0.01)
        grids[layer] = g

    base = grids[layers[0]]

    def cells_of(e):
        a = base.at(e["x"] - e["w"] / 2, e["y"] - e["h"] / 2)
        b = base.at(e["x"] + e["w"] / 2, e["y"] + e["h"] / 2)
        got = set()
        if not a or not b:
            return got
        for iy in range(a[1], b[1] + 1):
            for ix in range(a[0], b[0] + 1):
                X, Y = base.xy(ix, iy)
                if abs(X - e["x"]) <= e["w"] / 2 and abs(Y - e["y"]) <= e["h"] / 2:
                    got.add((ix, iy))
        return got

    def layers_of(key):
        p = pins.get(key) or {}
        if p.get("layer") == MULTI_LAYER or p.get("through"):
            return list(layers)
        return [p.get("layer")] if p.get("layer") in grids else list(layers)

    sources = {(L, ix, iy) for ix, iy in cells_of(src) for L in layers_of(src["key"])}
    moved = [k for k in (move or {}) if k in dict(mine)]
    target_end = dst
    if moved:
        target_end = [e for e in ends if e["key"] == moved[0]][0]
    if new_end:
        # 换脚：终点是新焊盘，起点是原铜（不是 src 那个脚 —— 那个脚本来就通着）
        target_end = new_end
        sources = set()  # 起点只从「原铜 + 没挪的那一端」来
    targets = {(L, ix, iy) for ix, iy in cells_of(target_end) for L in layers_of(target_end["key"])}

    reused = 0
    if move or reroute:
        # 增量：原有同网络铜算「已经连好的那一半」，只把挪过的焊盘接回去
        for t in board_tracks:
            if t["net"] != net or t.get("layer") not in grids:
                continue
            n = max(1, int(math.hypot(t["x2"] - t["x1"], t["y2"] - t["y1"]) / (step / 2)))
            for k in range(n + 1):
                t_ = k / n
                p = grids[t["layer"]].at(t["x1"] + t_ * (t["x2"] - t["x1"]),
                                         t["y1"] + t_ * (t["y2"] - t["y1"]))
                if p and grids[t["layer"]].free(*p):
                    sources.add((t["layer"], p[0], p[1]))
                    reused += 1
        if not new_end:
            # move：本网络所有焊盘也算起点（挪过去的那颗才是终点）
            sources |= {(L, ix, iy) for e in ends for ix, iy in cells_of(e)
                        for L in layers_of(e["key"])}
        else:
            # reroute：本网络其它焊盘（没挪的那一端）依然通着，也算起点
            for e in ends:
                if e["key"] == str(reroute.get("from")):
                    continue
                sources |= {(L, ix, iy) for ix, iy in cells_of(e) for L in layers_of(e["key"])}
        sources = {s for s in sources if s not in targets}

    if not sources:
        return {"ok": False, "mode": mode, "net": net,
                "error": "这条网络在板上没有可复用的铜，也没有别的焊盘可当起点 —— 只能整条重布",
                "reroute": out.get("reroute")}

    path = _route(grids, sources, targets)
    if not path:
        busy = Counter()
        for L, g in grids.items():
            for iy in range(g.h):
                for ix in range(g.w):
                    t = g.tag_of(ix, iy)
                    if t and t != "窗口外":
                        busy[t] += 1
        out["ok"] = False
        out["error"] = ("窗口内布不通。窗口里被占得最多的是 "
                        + "、".join(n for n, _ in busy.most_common(3))
                        + "（粗筛，用来判断该放大窗口还是该换层）")
        out["blockers"] = [n for n, _ in busy.most_common(5)]
        return out

    segs = _simplify(path)
    pieces, vias, length = [], 0, 0.0
    for s in segs:
        if s.get("via"):
            vias += 1
            p = base.xy(*s["at"])
            pieces.append({"via": True, "at": [round(p[0], 2), round(p[1], 2)],
                           "layer": s["layer"]})
            continue
        a = base.xy(*s["a"])
        b = base.xy(*s["b"])
        length += math.hypot(b[0] - a[0], b[1] - a[1])
        pieces.append({"x1": round(a[0], 2), "y1": round(a[1], 2),
                       "x2": round(b[0], 2), "y2": round(b[1], 2),
                       "layer": s["layer"], "w": width})
    out["segments"] = pieces
    out["viaCount"] = vias
    out["lengthMil"] = round(length, 1)
    out["lengthMm"] = round(length / MIL_PER_MM, 2)
    out["reusedCopperPoints"] = reused

    old = [t for t in board_tracks if t["net"] == net]
    out["original"] = {"count": len(old),
                       "lengthMil": round(sum(math.hypot(t["x2"] - t["x1"], t["y2"] - t["y1"])
                                              for t in old), 1)}

    # ---------------- 独立复核（解析几何，不碰栅格）
    own_rects = [R(p) for _k, p in pins.items()
                 if (p.get("net") or "") == net and p.get("x") is not None]
    for e in ends:
        own_rects.append((e["x"] - e["w"] / 2, e["y"] - e["h"] / 2,
                          e["x"] + e["w"] / 2, e["y"] + e["h"] / 2))
    # 换脚时目标焊盘就是我们的落点，跟它贴在一起不算压线
    if new_end:
        own_rects.append((new_end["x"] - new_end["w"] / 2, new_end["y"] - new_end["h"] / 2,
                          new_end["x"] + new_end["w"] / 2, new_end["y"] + new_end["h"] / 2))
    taken = str((reroute or {}).get("to") or "")
    worst, viol = None, []
    for s in out["segments"]:
        if s.get("via"):
            continue
        seg = (s["x1"], s["y1"], s["x2"], s["y2"])
        sub = _outside_own_pads(seg, own_rects) or []
        if not sub:
            continue
        for t in board_tracks:
            if t["net"] == net or t.get("layer") != s["layer"]:
                continue
            if (t.get("layer"), round(float(t["x1"]), 3), round(float(t["y1"]), 3),
                    round(float(t["x2"]), 3), round(float(t["y2"]), 3)) in doomed:
                continue  # 这一段是要剪掉的，压它不算违规
            d = min(_seg_seg_dist(q[:2], q[2:], (t["x1"], t["y1"]), (t["x2"], t["y2"]))
                    for q in sub)
            free = d - width / 2 - (t.get("w") or width) / 2
            worst = free if worst is None else min(worst, free)
            if free < clearance - 1e-6:
                viol.append({"kind": "track", "net": t["net"], "gapMil": round(free, 2)})
        for k, p in pins.items():
            if (p.get("net") or "") == net or p.get("x") is None:
                continue
            if f"{p.get('designator')}.{p.get('pinNumber')}" == taken:
                continue  # 这就是我们要落到的焊盘
            if not (p.get("layer") == MULTI_LAYER or p.get("through") or p.get("layer") == s["layer"]):
                continue
            d = min(_seg_rect_dist(q, R(p)) for q in sub)
            free = d - width / 2
            worst = free if worst is None else min(worst, free)
            if free < clearance - 1e-6:
                viol.append({"kind": "pad",
                             "at": f"{p.get('designator')}.{p.get('pinNumber')}",
                             "net": p.get("net"), "gapMil": round(free, 2)})
        for v in (board.get("vias") or []):
            if (v.get("net") or "") == net or v.get("x") is None:
                continue
            dia = v.get("diameter") or 24.0
            rect = (v["x"] - dia / 2, v["y"] - dia / 2, v["x"] + dia / 2, v["y"] + dia / 2)
            d = min(_seg_rect_dist(q, rect) for q in sub)
            free = d - width / 2
            worst = free if worst is None else min(worst, free)
            if free < clearance - 1e-6:
                viol.append({"kind": "via", "net": v.get("net"),
                             "gapMil": round(free, 2)})
    out["check"] = {"minGapMil": round(worst, 2) if worst is not None else None,
                    "clearanceMil": clearance,
                    "violations": viol[:8], "violationCount": len(viol),
                    "note": "这一栏是工具自己按假设规则算的，不是官方 DRC"}
    return out


def _tracks(path: Path) -> list[dict]:
    from src.verify.connectivity import tracks_of
    return [t for t in tracks_of(path) if t.get("x1") is not None]


# ---------------------------------------------------------------- 输出

def svg_of(res: dict, project: str) -> str:
    from src.ingest.epcb import project_boards

    x1, y1, x2, y2 = res["window"]
    w, h = x2 - x1, y2 - y1
    S = 900.0
    k = S / max(w, h)
    W, H = w * k, h * k

    def X(x):
        return (x - x1) * k

    def Y(y):
        return (y - y1) * k

    b = project_boards(Path(project))[0]
    angles = {d: (c.get("angle") or 0) for d, c in (b.get("components") or {}).items()}
    tr = _tracks(Path(b["source"]["path"]))
    layers = sorted({s["layer"] for s in res["segments"] if not s.get("via")}) or [LAYER_TOP]

    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W:.1f} {H:.1f}" width="100%">',
             f'<rect x="0" y="0" width="{W:.1f}" height="{H:.1f}" fill="#0f1720"/>']

    for t in tr:
        if t.get("layer") not in layers or t["net"] == res["net"]:
            continue
        if max(t["x1"], t["x2"]) < x1 or min(t["x1"], t["x2"]) > x2:
            continue
        if max(t["y1"], t["y2"]) < y1 or min(t["y1"], t["y2"]) > y2:
            continue
        parts.append(f'<line x1="{X(t["x1"]):.1f}" y1="{Y(t["y1"]):.1f}" x2="{X(t["x2"]):.1f}" '
                     f'y2="{Y(t["y2"]):.1f}" stroke="#33465c" stroke-width="1.6"/>')

    for _k, p in b["pins"].items():
        if p.get("x") is None:
            continue
        if not (x1 - 40 <= p["x"] <= x2 + 40 and y1 - 40 <= p["y"] <= y2 + 40):
            continue
        rx = _rect_of(p, angles.get(p.get("designator") or "", 0))
        rw, rh = (rx[2] - rx[0]) * k, (rx[3] - rx[1]) * k
        if p.get("net") == res["net"]:
            parts.append(f'<rect x="{X(rx[0]):.1f}" y="{Y(rx[1]):.1f}" width="{rw:.1f}" '
                         f'height="{rh:.1f}" fill="#2b6cb0" stroke="#7cc4ff" stroke-width="1"/>')
        else:
            parts.append(f'<rect x="{X(rx[0]):.1f}" y="{Y(rx[1]):.1f}" width="{rw:.1f}" '
                         f'height="{rh:.1f}" fill="#243244" stroke="#3a4f68" stroke-width="0.8"/>')

    for t in tr:
        if t["net"] != res["net"] or t.get("layer") not in layers:
            continue
        parts.append(f'<line x1="{X(t["x1"]):.1f}" y1="{Y(t["y1"]):.1f}" x2="{X(t["x2"]):.1f}" '
                     f'y2="{Y(t["y2"]):.1f}" stroke="#3b82f6" stroke-width="2" opacity="0.6"/>')

    for s in res["segments"]:
        if s.get("via"):
            cx, cy = X(s["at"][0]), Y(s["at"][1])
            parts.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="3.6" fill="#ffd166" '
                         f'stroke="#0f1720" stroke-width="1"/>')
            continue
        parts.append(f'<line x1="{X(s["x1"]):.1f}" y1="{Y(s["y1"]):.1f}" x2="{X(s["x2"]):.1f}" '
                     f'y2="{Y(s["y2"]):.1f}" stroke="#ff6b6b" stroke-width="2.6" '
                     f'stroke-linecap="round"/>')

    c = res.get("check") or {}
    nseg = len([s for s in res["segments"] if not s.get("via")])
    parts.append(f'<text x="14" y="24" fill="#e6edf3" font-family="ui-sans-serif,system-ui" font-size="15">'
                 f'{res["net"]}　草稿 {res["lengthMm"]} mm · {nseg} 段 · {res.get("viaCount", 0)} 个过孔</text>')
    parts.append(f'<text x="14" y="46" fill="#8fa3b8" font-family="ui-sans-serif,system-ui" font-size="12">'
                 f'红线 = 草稿　蓝线 = 原走线　灰线 = 别家铜　黄点 = 过孔　'
                 f'最小间距 {c.get("minGapMil")} mil（假设规则 {c.get("clearanceMil")} mil）</text>')
    parts.append("</svg>")
    return "".join(parts)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="改版后的局部重布草稿（原型）")
    ap.add_argument("-p", "--project", required=True)
    ap.add_argument("--net", required=True)
    ap.add_argument("--move", default="", help="模拟引脚重映射：U1.25:+40:-30（mil）")
    ap.add_argument("--width", type=float, default=8.0)
    ap.add_argument("--clearance", type=float, default=8.0)
    ap.add_argument("--step", type=float, default=2.0)
    ap.add_argument("--out", default="")
    ap.add_argument("--md", action="store_true")
    a = ap.parse_args(argv)

    move = {}
    if a.move:
        for item in a.move.split(";"):
            if not item.strip():
                continue
            key, _, dxdy = item.partition(":")
            dx, dy = [float(v) for v in dxdy.split(":")]
            move[key.strip()] = (dx, dy)

    res = draft(a.project, a.net, width=a.width, clearance=a.clearance,
                step=a.step, move=move or None)
    if a.out and res.get("ok"):
        out = Path(a.out)
        out.mkdir(parents=True, exist_ok=True)
        (out / "draft.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        (out / "draft.svg").write_text(svg_of(res, a.project), encoding="utf-8")

    if a.md:
        if not res.get("ok"):
            print(f"| {res['net']} | 布不通 | — | — | — | {res.get('error', '')[:40]} |")
        else:
            print(f"| {res['net']} | {res['mode']} | {res.get('lengthMm')} mm | "
                  f"{res['check']['minGapMil']} / {res['check']['violationCount']} | "
                  f"{res.get('viaCount', 0)} |")
    else:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
