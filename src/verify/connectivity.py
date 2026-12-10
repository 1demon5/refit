"""铜的连通性：走线到底有没有把焊盘连起来。

**为什么需要这一层**
    A6 的 T3 只校验「焊盘上标的网络名一致」，它管不到铜。
    `REFITCaseE` 实测就撞上了这个盲区：J1 被上移 135 mil 之后，
    网表仍然完美（焊盘网络名没变），但**走线还连在旧位置，铜是断的**。
    这种板子做出来，通电能亮才怪。

**判法（分层版）**
    1. 图的节点是 `(层, x, y)`，不是 `(x, y)` —— 不同层的铜不能凭空算通；
    2. 走线线段连它自己那一层上的两个端点；
    3. **过孔**把同一个 (x, y) 上的所有铜层短接（`unusedInnerLayers` 除外）；
    4. **铜皮（POUR）** 把落在它区域内的同层同网络节点连成一片 ——
       四层以上板的 GND/5V 平面全靠它，不看它必然误判断路；
    5. **通孔焊盘**在所有铜层上都有，**贴片焊盘**只在自己那一层；
    6. 对每个网络，若它的焊盘落在**不同连通分量**里 → 该网络断开。

> 2 层板实测不变：当年只按 (x, y) 判，靠的是「同一点上要么有铜要么有过孔」这个巧合；
> 4 层板一上来就崩 —— 官方四层参考板上 5V/GND 由 Inner1/Inner2 铜皮连通，
> 旧判据报 5 个假断路。分层之后才可能对。

只依赖 `epcb.py` 已解析的焊盘坐标 / 走线 / 过孔 / 铜皮，不引入新依赖。

    python -m src.verify.connectivity fixtures/REFITCaseE/REFITCaseE.eprj3
"""

from __future__ import annotations

import argparse
import math
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.ingest.epcb import (  # noqa: E402
    COPPER_LAYERS, LAYER_NAMES, MULTI_LAYER, project_boards, split_records,
)

NODE_TOL = 1.0      # 两个走线端点相距小于此值，视为同一点（mil）
# 焊盘挂靠走线端点的容差。
# 实测发现走线**从焊盘边缘**出发是常态，不是从中心：C1/D1 实测 10.6 mil、
# R4 28.1 mil、R3 31.6 mil —— 这些都在焊盘半径以内（常见焊盘 32~56 mil 宽）。
# 定成 1.0 会把"接在边缘"误判成"没接"。40 mil 覆盖绝大多数封装，
# 而真正没连的位置（如 D1.1 的 175.5 mil）依旧会被抓出来。
PAD_TOL = 40.0      # mil
MIN_PADS = 2        # 少于两个焊盘的网络无法判连通，跳过


class DSU:
    def __init__(self):
        self.p: dict = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[ra] = rb


def _snap(x: float, y: float) -> tuple[float, float]:
    """按容差把坐标吸附到整数格点，避免浮点抖动导致同一端点被当成两个。"""
    return (round(x / NODE_TOL) * NODE_TOL, round(y / NODE_TOL) * NODE_TOL)


def _seg_dist(px: float, py: float, x1: float, y1: float,
              x2: float, y2: float) -> float:
    """点到线段的距离。"""
    dx, dy = x2 - x1, y2 - y1
    L2 = dx * dx + dy * dy
    if L2 == 0:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / L2))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


class _SegIndex:
    """按层 + 网格给线段建索引，用于「某个点是否落在这条走线上」。

    只做端点对端点会漏掉 **T 型接头**（一条线的端点落在另一条线的中段）——
    实测官方四层板的 VBUS 就是这么连的，两个 Type-C 电源脚因此被判成两段。
    """

    CELL = 100.0     # mil

    def __init__(self):
        self.grid: dict[tuple, list] = defaultdict(list)

    def add(self, idx: int, layer, x1, y1, x2, y2):
        cx1, cx2 = sorted((int(math.floor(min(x1, x2) / self.CELL)),
                           int(math.floor(max(x1, x2) / self.CELL))))
        cy1, cy2 = sorted((int(math.floor(min(y1, y2) / self.CELL)),
                           int(math.floor(max(y1, y2) / self.CELL))))
        for cx in range(cx1 - 1, cx2 + 2):
            for cy in range(cy1 - 1, cy2 + 2):
                self.grid[(layer, cx, cy)].append(idx)

    def near(self, layer, x, y) -> list[int]:
        cx = int(math.floor(x / self.CELL))
        cy = int(math.floor(y / self.CELL))
        return self.grid.get((layer, cx, cy)) or []


def tracks_of(path: Path) -> list[dict]:
    """取出所有带网络的走线段（绝对坐标 + 所在层）。"""
    out = []
    for dt, du, t, h, b in split_records(path):
        if t != "LINE" or not isinstance(b, dict) or not b:
            continue
        if not b.get("netName"):
            continue
        out.append({
            "net": b["netName"],
            "x1": b.get("startX"), "y1": b.get("startY"),
            "x2": b.get("endX"), "y2": b.get("endY"),
            "layer": b.get("layerId"),
            # 走线有宽度。把线当零宽度的几何线段会漏判：
            # 官方四层板 VBUS 有两段中心线端点相距 3.937 mil（＝0.1 mm），
            # 而两条线各宽 8 mil（半宽 4 mil），铜其实已经压上了。
            "w": b.get("width") or 0,
        })
    return out


def _point_in_poly(pts: list[tuple[float, float]], x: float, y: float) -> bool:
    inside = False
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            xi = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x < xi:
                inside = not inside
    return inside


def in_pour(shapes, x: float, y: float):
    """点是否落在铜皮形状内。

    返回 True / False / **None**。None = 遇到没见过的形状参数，**不猜**，
    调用方据此把该网络标成「判不了」而不是硬给一个 PASS/FAIL。
    """
    if not shapes:
        return None
    for sh in shapes:
        if not isinstance(sh, (list, tuple)) or not sh:
            return None
        k = str(sh[0]).upper()
        if k == "R" and len(sh) >= 5:                 # ["R", x, y, w, h, ...]
            _, sx, sy, w, h = sh[:5]
            if sx <= x <= sx + w and sy <= y <= sy + h:
                return True
        elif k == "C" and len(sh) >= 4:               # ["C", cx, cy, r, ...]
            _, cx, cy, r = sh[:4]
            if math.hypot(x - cx, y - cy) <= r:
                return True
        elif k in ("PL", "PG", "POLY", "P"):
            raw = sh[1] if len(sh) > 1 else []
            pts = [(p[0], p[1]) for p in raw
                   if isinstance(p, (list, tuple)) and len(p) >= 2]
            if len(pts) >= 3 and _point_in_poly(pts, x, y):
                return True
        else:
            return None
    return False


def analyse(eprj: Path) -> dict:
    boards = project_boards(eprj)
    if not boards:
        return {"ok": None, "note": "工程里没有 PCB"}
    b = boards[0]
    pcb = Path(b["source"]["path"])
    copper = b.get("copperLayers") or [1, 2]
    tracks = tracks_of(pcb)
    pours = [p for p in (b.get("pours") or []) if p.get("net")]
    vias = [v for v in (b.get("vias") or []) if v.get("net") and v.get("x") is not None]
    pins = {k: v for k, v in b["pins"].items() if v.get("x") is not None}

    # 每个网络一张独立图，节点是 (层, x, y)
    dsu_by_net: dict[str, DSU] = defaultdict(DSU)

    def node(layer, x, y):
        return (int(layer), *_snap(x, y))

    for tr in tracks:
        if tr["layer"] is None:
            continue
        dsu_by_net[tr["net"]].union(node(tr["layer"], tr["x1"], tr["y1"]),
                                    node(tr["layer"], tr["x2"], tr["y2"]))

    # 过孔：把同一个 (x, y) 上的所有铜层短接
    #
    # 盲埋孔只连它自己跨的那几层，按通孔算会把不该连的连上。实测样本全是 NORMAL，
    # 所以这里对非通孔采取「认得出层范围就用，认不出就把该网络标成判不了」——
    # 宁可说不知道，也不能拿通孔逻辑硬算出一个 PASS。
    via_undecided: set[str] = set()
    for v in vias:
        skip = {int(s) for s in (v.get("skipLayers") or [])
                if isinstance(s, (int, float)) or str(s).isdigit()}
        vtype = (v.get("type") or "NORMAL").upper()
        rng = v.get("layerRange")
        if vtype == "NORMAL":
            layers = [l for l in copper if l not in skip] or list(copper)
        elif rng and all(isinstance(x, int) for x in rng):
            lo, hi = min(rng), max(rng)
            layers = [l for l in copper if lo <= l <= hi]
            if not layers:
                via_undecided.add(v["net"])
                continue
        else:
            via_undecided.add(v["net"])
            continue
        v["_layers"] = layers
        d = dsu_by_net[v["net"]]
        first = node(layers[0], v["x"], v["y"])
        for l in layers[1:]:
            d.union(first, node(l, v["x"], v["y"]))

    # 焊盘节点：通孔的在所有铜层上，贴片的只在自己那层
    pad_nodes: dict[str, list] = defaultdict(list)
    for key, pv in pins.items():
        if not pv.get("net"):
            continue
        lay = pv.get("layer")
        layers = list(copper) if (pv.get("through") or lay == MULTI_LAYER) \
            else ([int(lay)] if lay in COPPER_LAYERS else list(copper))
        d = dsu_by_net[pv["net"]]
        ks = []
        for l in layers:
            k = node(l, pv["x"], pv["y"])
            d.find(k)
            ks.append(k)
        if len(ks) > 1:
            for k in ks[1:]:
                d.union(ks[0], k)
        pad_nodes[pv["net"]].append({"key": key, "nodes": ks, "x": pv["x"], "y": pv["y"]})

    # 焊盘 → 附近同网络铜（走线端点 / 过孔点），同层且容差内
    for net, plist in pad_nodes.items():
        d = dsu_by_net[net]
        existing = list(d.p.keys())
        for pad in plist:
            for k in pad["nodes"]:
                for other in existing:
                    if other[0] != k[0]:
                        continue
                    if math.hypot(pad["x"] - other[1], pad["y"] - other[2]) <= PAD_TOL:
                        d.union(k, other)

    # —— 关键一步：把「落在走线中段」的过孔点与焊盘接上去（T 型接头） ——
    # 端点对端点不够：实测官方四层板的 VBUS 两个电源脚，一路是靠 T 型接头汇合的。
    seg_by_net: dict[str, list] = defaultdict(list)
    for tr in tracks:
        if tr["layer"] is not None:
            seg_by_net[tr["net"]].append(tr)

    for net, segs in seg_by_net.items():
        d = dsu_by_net[net]
        idx = _SegIndex()
        for i, s in enumerate(segs):
            idx.add(i, s["layer"], s["x1"], s["y1"], s["x2"], s["y2"])
        # 需要挂上去的点：过孔中心 + 焊盘中心
        pts = [(v["x"], v["y"], int(l), PAD_TOL)
               for v in vias if v["net"] == net
               for l in (v.get("_layers") or copper)]
        for pad in pad_nodes.get(net, []):
            for k in pad["nodes"]:
                pts.append((pad["x"], pad["y"], k[0], PAD_TOL))
        for px, py, layer, tol in pts:
            for i in idx.near(layer, px, py):
                s = segs[i]
                if _seg_dist(px, py, s["x1"], s["y1"], s["x2"], s["y2"]) <= tol:
                    d.union(node(layer, px, py), node(layer, s["x1"], s["y1"]))

        # 段对段：两条走线的铜是否压在一起 = 中心线距离 ≤ 半宽之和
        bb = [(min(s["x1"], s["x2"]), min(s["y1"], s["y2"]),
               max(s["x1"], s["x2"]), max(s["y1"], s["y2"])) for s in segs]
        for i in range(len(segs)):
            a = segs[i]
            for j in range(i + 1, len(segs)):
                c = segs[j]
                if a["layer"] != c["layer"]:
                    continue
                reach = (a.get("w") or 0) / 2 + (c.get("w") or 0) / 2 + NODE_TOL
                # 包围盒先粗筛，省掉大量距离计算
                ax1, ay1, ax2, ay2 = bb[i]
                cx1, cy1, cx2, cy2 = bb[j]
                if (ax1 - reach > cx2 or cx1 - reach > ax2 or
                        ay1 - reach > cy2 or cy1 - reach > ay2):
                    continue
                if _seg_dist(a["x1"], a["y1"], c["x1"], c["y1"], c["x2"], c["y2"]) <= reach or \
                   _seg_dist(a["x2"], a["y2"], c["x1"], c["y1"], c["x2"], c["y2"]) <= reach or \
                   _seg_dist(c["x1"], c["y1"], a["x1"], a["y1"], a["x2"], a["y2"]) <= reach or \
                   _seg_dist(c["x2"], c["y2"], a["x1"], a["y1"], a["x2"], a["y2"]) <= reach:
                    d.union(node(a["layer"], a["x1"], a["y1"]),
                            node(c["layer"], c["x1"], c["y1"]))

    # 铜皮：把区域内的同层同网络节点连成一片（GND/5V 平面就靠这个）
    #
    # 坐标系坑：.epcb2 里 POUR 的 y 与焊盘的 y **不同向** —— 官方四层板上
    # 焊盘 y 在 -1400..-1880，而覆铜矩形写的是 20..2010。不做变换就一个点都圈不住。
    # 所以这里试两种映射（原样 / 取反），**按「能圈住多少同网络节点」选**，
    # 并把选中的映射记进输出，便于复核；两种都圈不住才算判不了。
    pour_undecided: set[str] = set()
    pour_frame_used: dict[str, str] = {}
    for p in pours:
        lay = p.get("layer")
        if lay not in COPPER_LAYERS:
            continue
        d = dsu_by_net[p["net"]]
        cand = [k for k in list(d.p.keys()) if k[0] == int(lay)]
        if not cand:
            continue
        best_group: list = []
        best_name = ""
        for name, ymap in (("原坐标系", lambda y: y), ("y 取反", lambda y: -y)):
            group, unknown = [], False
            for k in cand:
                r = in_pour(p.get("shapes"), k[1], ymap(k[2]))
                if r is None:
                    unknown = True
                    break
                if r:
                    group.append(k)
            if unknown:
                continue
            if len(group) > len(best_group):
                best_group, best_name = group, name
        if not best_group:
            pour_undecided.add(p["net"])
            continue
        pour_frame_used[p["net"]] = best_name
        for k in best_group[1:]:
            d.union(best_group[0], k)

    nets_report = []
    bad = []
    soft = []

    # 一条走线都没有、也没有覆铜 —— 这板子还没布线。
    # 此时每个焊盘各自成岛，逐网络算会得出「全部断路」，而那是在骂一块空板。
    # 真工程里这种板子很常见（导入 PCB 后只画了飞线），所以这里直接不判。
    unrouted = not tracks and not pours

    for net, plist in sorted(pad_nodes.items()):
        if len(plist) < MIN_PADS:
            continue
        if unrouted:
            nets_report.append({"net": net, "pads": len(plist),
                                "status": "判不了（板子未布线）", "unattached": []})
            soft.append(net)
            continue
        d = dsu_by_net[net]
        roots = {d.find(p["nodes"][0]) for p in plist}
        if len(roots) > 1 and net in via_undecided:
            nets_report.append({"net": net, "pads": len(plist),
                                "status": "判不了（盲埋孔层范围未识别）", "unattached": []})
            soft.append(net)
            continue
        if len(roots) > 1 and net in pour_undecided:
            nets_report.append({"net": net, "pads": len(plist),
                                "status": "判不了（铜皮形状未识别）", "unattached": []})
            soft.append(net)
            continue
        if len(roots) > 1:
            # 找出没跟大多数人连在一起的焊盘
            counter: dict = defaultdict(int)
            for p in plist:
                counter[d.find(p["nodes"][0])] += 1
            main = max(counter, key=lambda k: counter[k])
            loose = [p["key"] for p in plist if d.find(p["nodes"][0]) != main]
            nets_report.append({"net": net, "pads": len(plist),
                                "status": f"断路（{len(roots)} 个孤立段）",
                                "unattached": loose})
            bad.append(net)
        else:
            nets_report.append({"net": net, "pads": len(plist),
                                "status": "连通", "unattached": []})

    pads_total = len(b["pins"])
    pads_with_net = sum(1 for v in b["pins"].values() if v.get("net"))

    res = {
        "board": b["source"]["board"],
        "layers": [LAYER_NAMES.get(l, f"L{l}") for l in copper],
        "vias": len(vias),
        "pours": len(pours),
        "track_segments": len(tracks),
        "pads": pads_total,
        "padsWithNet": pads_with_net,
        "nets_checked": len(nets_report),
        "nets_broken": len(bad),
        "broken": bad,
        "undecided": soft,
        "undecidedWhy": {
            "vias": sorted(n for n in via_undecided if n in soft),
            "pours": sorted(n for n in pour_undecided if n in soft),
        },
        "pourFrame": pour_frame_used,
        "detail": nets_report,
        "pourModel": "铜皮按区域包含判定；未做孤岛分割与热焊盘间距分析",
    }
    if res["nets_checked"] == 0:
        res["ok"] = None
        # 「0 个可判网络」有三种完全不同的原因，混成一句就会误导：
        #   板子是空的 / 焊盘没挂网络 / 挂了但每个网络都只有一颗焊盘
        if pads_total == 0:
            res["note"] = "PCB 里没有焊盘（空板，只有板框）"
        elif pads_with_net == 0:
            res["note"] = f"{pads_total} 个焊盘都没有网络归属（网表没同步到 PCB？）"
        else:
            res["note"] = f"{pads_total} 个焊盘里只有 {pads_with_net} 个挂了网络，没有可判的多焊盘网络"
    elif unrouted:
        res["ok"] = None
        res["note"] = (f"板子还没有走线（0 条走线 / 0 块覆铜），"
                       f"{len(soft)} 个网络连通性无从判断 —— 这不是断路，是没布")
    elif bad:
        res["ok"] = False
        res["note"] = f"{len(bad)} 个网络铜未连通"
    elif soft:
        res["ok"] = None
        res["note"] = f"{len(soft)} 个网络判不了（铜皮形状未识别）：" + "、".join(soft[:4])
    else:
        res["ok"] = True
        res["note"] = f"{res['nets_checked']} 个网络全部连通"
    return res


def summarise(eprj: Path) -> tuple[bool | None, str]:
    r = analyse(eprj)
    if r.get("ok") is None:
        return None, r.get("note", "未判")
    return r["ok"], (f"{r['nets_checked']} 个网络　走线 {r['track_segments']} 段　"
                     f"断路 {r['nets_broken']}　{r['note']}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="铜连通性：走线有没有把焊盘连起来")
    ap.add_argument("project")
    a = ap.parse_args(argv)

    p = Path(a.project)
    if not p.is_absolute():
        p = ROOT / p
    r = analyse(p)

    print(f"PCB：{r.get('board') or '-'}　走线 {r.get('track_segments')} 段")
    print(f"{'网络':<10}{'焊盘':>4}  状态")
    for n in r.get("detail", []):
        mark = "" if n["status"] == "连通" else "  ←"
        print(f"{n['net']:<10}{n['pads']:>4}  {n['status']}{mark}")
        if n.get("unattached"):
            print(f"            未搭上：{', '.join(n['unattached'][:6])}")
    print(f"\n判定　{'PASS' if r.get('ok') else ('未判' if r.get('ok') is None else 'FAIL')}"
          f"　{r.get('note','')}")
    return 0 if r.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
