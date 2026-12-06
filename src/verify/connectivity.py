"""铜的连通性：走线到底有没有把焊盘连起来。

**为什么需要这一层**
    A6 的 T3 只校验「焊盘上标的网络名一致」，它管不到铜。
    `REFITCaseE` 实测就撞上了这个盲区：J1 被上移 135 mil 之后，
    网表仍然完美（焊盘网络名没变），但**走线还连在旧位置，铜是断的**。
    这种板子做出来，通电能亮才怪。

**判法**
    1. 把每条走线的两个端点按坐标并成图的节点（容差 1 mil）；
    2. 焊盘挂到最近的同网络走线端点（容差 `PAD_TOL`）；
    3. 对每个网络，若它的焊盘落在**不同连通分量**里 → 该网络断开。

只依赖 `epcb.py` 已解析的焊盘坐标与走线端点，不引入新依赖。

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

from src.ingest.epcb import project_boards, split_records  # noqa: E402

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


def tracks_of(path: Path) -> list[dict]:
    """取出所有带网络的走线段（绝对坐标）。"""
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
        })
    return out


def analyse(eprj: Path) -> dict:
    boards = project_boards(eprj)
    if not boards:
        return {"ok": None, "note": "工程里没有 PCB"}
    b = boards[0]
    pcb = Path(b["source"]["path"])
    tracks = tracks_of(pcb)
    pins = {k: v for k, v in b["pins"].items() if v.get("x") is not None}

    # 每个网络一张独立图：走线端点做节点，线段做边
    by_net_nodes: dict[str, list] = defaultdict(list)
    by_net_edges: dict[str, list] = defaultdict(list)
    for tr in tracks:
        n1 = _snap(tr["x1"], tr["y1"])
        n2 = _snap(tr["x2"], tr["y2"])
        by_net_nodes[tr["net"]].extend([n1, n2])
        by_net_edges[tr["net"]].append((n1, n2))

    by_net_pads: dict[str, list] = defaultdict(list)
    for key, pv in pins.items():
        if pv.get("net"):
            by_net_pads[pv["net"]].append((key, pv["x"], pv["y"]))

    nets_report = []
    bad = []
    for net, pads in sorted(by_net_pads.items()):
        if len(pads) < MIN_PADS:
            continue
        nodes = list({n for n in by_net_nodes.get(net, [])})
        if not nodes:
            nets_report.append({"net": net, "pads": len(pads),
                                "status": "无走线", "unattached": [k for k, _, _ in pads]})
            bad.append(net)
            continue

        dsu = DSU()
        for n in nodes:
            dsu.find(n)
        for a, c in by_net_edges.get(net, []):
            dsu.union(a, c)

        roots = set()
        unattached = []
        for key, px, py in pads:
            best, bd = None, float("inf")
            for n in nodes:
                d = math.hypot(px - n[0], py - n[1])
                if d < bd:
                    best, bd = n, d
            if best is None or bd > PAD_TOL:
                unattached.append(f"{key}({bd:.1f}mil)" if best else key)
                continue
            roots.add(dsu.find(best))

        if unattached:
            status = "焊盘未搭上走线"
            bad.append(net)
        elif len(roots) > 1:
            status = f"断路（{len(roots)} 个孤立段）"
            bad.append(net)
        else:
            status = "连通"
        nets_report.append({"net": net, "pads": len(pads), "status": status,
                            "unattached": unattached})

    res = {
        "board": b["source"]["board"],
        "track_segments": len(tracks),
        "nets_checked": len(nets_report),
        "nets_broken": len(bad),
        "broken": bad,
        "detail": nets_report,
    }
    if res["nets_checked"] == 0:
        res["ok"] = None
        res["note"] = "没有可判的多焊盘网络（可能需要先布线）"
    elif bad:
        res["ok"] = False
        res["note"] = f"{len(bad)} 个网络铜未连通"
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
