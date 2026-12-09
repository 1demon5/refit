"""把工程画出来 —— 板级布局图 / 那颗器件的焊盘图 / 走线图 / 换版前后对比。

**为什么要有这一层**
    十三阶段表格能证明判据走完了，但它不直观：工程师看不出"U1 现在是 48 个脚，
    哪几个脚换了网络"。一张图顶十行表格。

**画的是什么、不是什么（口径必须写清）**
    - 画的是**真实坐标**：器件框取该器件所有焊盘的外接矩形，位置来自 `.epcb2`；
    - 走线按层上色，宽度取记录里的实际线宽；
    - **不是 3D 渲染**，不含丝印文字、铜皮填充形状、阻焊与板边倒角；
    - 坐标单位是 mil（1 mil = 0.0254 mm），图上的比例尺就是实际尺寸。

    python -m src.web.boardview <工程目录> --out /tmp/board.svg
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

MIL2MM = 0.0254

# 铜层配色：Top 暖红、Bottom 冷蓝、内层绿/橙/紫/青
LAYER = {
    1: ("#c0392b", "Top"),
    2: ("#1f4fd8", "Bottom"),
    15: ("#0d8a5f", "Inner1"),
    16: ("#b0730f", "Inner2"),
    17: ("#7c3aed", "Inner3"),
    18: ("#0891b2", "Inner4"),
}

INK = "#1a2028"
DIM = "#8b96a3"
LINE = "#c3ceda"
PAD = "#c8d4e2"
PAD_NET = "#5b7fa6"
HOT = "#d94f2b"
AMBER = "#c4811a"   # 改前那栏用琥珀：同几个脚，但不该读成"原来就错"


class NoPcb(Exception):
    """工程里没有可画的 PCB（只有原理图，或 PCB 里没有器件）。"""


def _esc(s) -> str:
    return (str(s if s is not None else "")
            .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _num(x: float) -> str:
    """坐标取一位小数：20k 段走线时这一步能省掉近一半体积。"""
    return f"{x:.1f}".rstrip("0").rstrip(".")


# ---------------------------------------------------------------- 数据

def view(project: str | Path, with_tracks: bool = True) -> dict:
    """读一个工程的板级几何。没有 PCB 抛 NoPcb，不返回空图骗人。"""
    from src.ingest.epcb import project_boards

    p = Path(project)
    boards = project_boards(p)
    if not boards:
        raise NoPcb("这个工程没有 PCB 文件，只有原理图")
    b = boards[0]
    comps = b.get("components") or {}
    pins = b.get("pins") or {}
    if not comps:
        raise NoPcb("PCB 里没有器件（可能是只画了原理图、还没转 PCB）")

    by_des: dict[str, list] = {}
    for key, pv in pins.items():
        if pv.get("x") is None or pv.get("y") is None:
            continue
        # 焊盘的 w/h 是**封装坐标系**下的长宽：器件转了 90° 之后，
        # 板上看到的横条其实还是那个 w=10.6/h=59 的竖条。不换过来，
        # QFP 四边的焊盘会沿长度方向叠成一条黄带（0.5mm 间距 × 1.5mm 焊盘）。
        w_ = pv.get("w") or 20.0
        h_ = pv.get("h") or 20.0
        ang = (comps.get(pv["designator"]) or {}).get("angle") or 0
        if int(round(ang)) % 180 == 90:
            w_, h_ = h_, w_
        by_des.setdefault(pv["designator"], []).append({
            "key": key,
            "n": str(pv.get("pinNumber", "")),
            "net": pv.get("net") or "",
            "x": pv["x"], "y": pv["y"],
            "w": w_, "h": h_,
        })

    comp_list = []
    for des, c in comps.items():
        pl = by_des.get(des) or []
        if pl:
            x1 = min(q["x"] - q["w"] / 2 for q in pl)
            x2 = max(q["x"] + q["w"] / 2 for q in pl)
            y1 = min(q["y"] - q["h"] / 2 for q in pl)
            y2 = max(q["y"] + q["h"] / 2 for q in pl)
        else:
            x1, x2 = c["x"] - 20, c["x"] + 20
            y1, y2 = c["y"] - 20, c["y"] + 20
        comp_list.append({"designator": des, "x": c["x"], "y": c["y"],
                          "angle": c.get("angle") or 0,
                          "pins": len(pl),
                          "x1": x1, "x2": x2, "y1": y1, "y2": y2})

    outline = b.get("board") or {}
    if not outline:
        # 没有板框就用器件外接框兜底，并在输出里标明
        xs = [c["x1"] for c in comp_list] + [c["x2"] for c in comp_list]
        ys = [c["y1"] for c in comp_list] + [c["y2"] for c in comp_list]
        pad = 120
        outline = {"kind": "bbox", "x": min(xs) - pad, "y": max(ys) + pad,
                   "w": (max(xs) - min(xs)) + 2 * pad,
                   "h": (max(ys) - min(ys)) + 2 * pad,
                   "note": "无板框，按器件外接框 +120mil 兜底"}

    tracks = []
    if with_tracks:
        try:
            from src.verify.connectivity import tracks_of
            tracks = tracks_of(Path(b["source"]["path"]))
        except Exception:  # noqa: BLE001
            tracks = []

    return {
        "project": str(p),
        "board": outline,
        "components": sorted(comp_list, key=lambda c: c["designator"]),
        "pins": by_des,
        "vias": b.get("vias") or [],
        "tracks": tracks,
        "copperLayers": b.get("copperLayers") or [],
        "layerCount": b.get("layerCount") or 0,
        "size": {"w": outline["w"], "h": outline["h"],
                 "mmW": round(outline["w"] * MIL2MM, 1),
                 "mmH": round(outline["h"] * MIL2MM, 1)},
        "pcb": Path(b["source"]["path"]).name,
    }


# ---------------------------------------------------------------- 坐标

class Frame:
    """板坐标 → 画布坐标。板坐标 y 向下为负，画布 y 向下为正，所以整体翻一次。"""

    def __init__(self, board: dict, margin: float = 0):
        self.x0 = board["x"] - margin
        self.y0 = board["y"] + margin          # 上边（y 值更大）
        self.w = board["w"] + 2 * margin
        self.h = board["h"] + 2 * margin

    @classmethod
    def window(cls, cx: float, cy: float, w: float, h: float) -> "Frame":
        """按板坐标的一块矩形开窗（局部放大用）。"""
        o = cls.__new__(cls)
        o.x0 = cx - w / 2
        o.y0 = cy + h / 2
        o.w, o.h = w, h
        return o

    def x(self, v: float) -> float:
        return v - self.x0

    def y(self, v: float) -> float:
        return self.y0 - v


def _svg(w: float, h: float, body: str, extra: str = "") -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w:.0f} {h:.0f}" '
            f'width="100%" preserveAspectRatio="xMidYMid meet" {extra}>'
            f'<style>text{{font-family:"PingFang SC","Microsoft YaHei",sans-serif}}'
            f'.d{{font-family:Consolas,monospace}}</style>{body}</svg>')


# ---------------------------------------------------------------- 布局图

def svg_layout(v: dict, highlight: str | None = None, label: str = "",
               changed: set[str] | None = None, hot_pins: bool = True) -> str:
    """整板布局：板框 + 器件外接框 + 位号。highlight 那颗用暖色标出。

    highlight 支持逗号分隔的多颗（"C1,C2,C9"）—— 批量改一批时，
    只标一颗会让人以为只改那一颗。标全之后数量本身就是信息：
    一眼看出「这 9 颗散在板上哪几处」，比读一列位号直观。
    """
    hot_set = {x.strip() for x in (highlight or "").split(",") if x.strip()}
    b = v["board"]
    f = Frame(b, margin=max(60, b["w"] * 0.02))
    changed = changed or set()
    W, H = f.w, f.h
    fs = max(18, W / 95)

    parts = [f'<rect x="0" y="0" width="{_num(W)}" height="{_num(H)}" fill="#f7f9fc"/>',
             f'<rect x="{_num(f.x(b["x"]))}" y="{_num(f.y(b["y"]))}" '
             f'width="{_num(b["w"])}" height="{_num(b["h"])}" fill="#eef3f9" '
             f'stroke="{LINE}" stroke-width="{_num(max(2, W / 900))}"/>']

    for c in v["components"]:
        x1, x2 = f.x(c["x1"]), f.x(c["x2"])
        y1, y2 = f.y(c["y2"]), f.y(c["y1"])   # y2 是下边（值更小）→ 画布 y 更大
        w, h = max(x2 - x1, fs * 0.5), max(y2 - y1, fs * 0.5)
        hot = c["designator"] in hot_set
        fill = "#ffe9d6" if hot else ("#dbe6f4" if c["pins"] >= 8 else "#e6ecf4")
        stroke = HOT if hot else LINE
        sw = max(2, W / 500) if hot else max(1, W / 1100)
        parts.append(f'<rect x="{_num(x1)}" y="{_num(y1)}" width="{_num(w)}" '
                     f'height="{_num(h)}" rx="{_num(fs * 0.18)}" fill="{fill}" '
                     f'stroke="{stroke}" stroke-width="{_num(sw)}">'
                     f'<title>{_esc(c["designator"])}　{c["pins"]} 脚</title></rect>')
        # 标签放得下才标：294 个器件（256 颗 LED）全标会糊成一片文字墙。
        # 放不下的只留 title 提示，或等鼠标悬停。
        # 批量圈多颗时，热区统一挂「位号签」（下面那段），框里就不再重复写一遍。
        tw = len(c["designator"]) * fs * 0.62
        if (hot and len(hot_set) == 1) or (not hot and (
                (tw <= w * 0.96 and fs * 1.1 <= h * 1.4) or c["pins"] >= 8)):
            size = fs if tw <= w else max(fs * 0.55, w / max(len(c["designator"]) * 0.62, 1))
            if size < fs * 0.45 and not hot:
                continue
            parts.append(f'<text class="d" x="{_num(x1 + w / 2)}" '
                         f'y="{_num(y1 + h / 2 + size * 0.35)}" '
                         f'font-size="{_num(size)}" fill="{HOT if hot else "#46586c"}" '
                         f'text-anchor="middle">{_esc(c["designator"])}</text>')

    if hot_set:
        # 单颗时外框画在它周围并挂标签；多颗时标签会互相压住，只画框，数量写在页面上
        c = (next((x for x in v["components"] if x["designator"] == highlight), None)
             if len(hot_set) == 1 else None)
        if c:
            x1, x2 = f.x(c["x1"]), f.x(c["x2"])
            y1, y2 = f.y(c["y2"]), f.y(c["y1"])
            m = fs * 0.8
            parts.append(f'<rect x="{_num(x1 - m)}" y="{_num(y1 - m)}" '
                         f'width="{_num(x2 - x1 + 2 * m)}" height="{_num(y2 - y1 + 2 * m)}" '
                         f'rx="{_num(fs * 0.4)}" fill="none" stroke="{HOT}" '
                         f'stroke-width="{_num(max(3, W / 380))}" stroke-dasharray="{_num(fs * 0.9)} {_num(fs * 0.6)}"/>')
            if label:
                tw = len(label) * fs * 0.62 + fs
                ty = max(y1 - m - fs * 0.9, fs * 1.6)
                # 器件贴着板边时标签被顶到上方，画条引线连回框，别让标签飘着
                if (y1 - m) - ty > fs * 1.2:
                    parts.append(f'<path d="M{_num(x1 - m)} {_num(ty)} L{_num(x1 - m)} '
                                 f'{_num((ty + y1 - m) / 2)} L{_num(x1 - m + fs * 0.2)} {_num(y1 - m)}" '
                                 f'fill="none" stroke="{HOT}" stroke-width="{_num(max(2, W / 950))}" '
                                 f'stroke-opacity="0.8"/>')
                parts.append(f'<rect x="{_num(x1 - m)}" y="{_num(ty - fs * 1.25)}" '
                             f'width="{_num(tw)}" height="{_num(fs * 1.7)}" rx="{_num(fs * 0.3)}" '
                             f'fill="{HOT}"/>')
                parts.append(f'<text x="{_num(x1 - m + fs * 0.4)}" y="{_num(ty - fs * 0.15)}" '
                             f'font-size="{_num(fs * 0.95)}" fill="#fff">{_esc(label)}</text>')
        else:
            # 多颗：每颗都要能对上清单。框本身不带字（板上框太多），
            # 所以在框的角上挂一枚位号签，压住了就往上/往右让，
            # 每个签用白描边，压着走线也读得出来。
            placed: list[tuple[float, float, float, float]] = []

            def _hit(box, p):
                return (box[0] < p[0] + p[2] and p[0] < box[0] + box[2]
                        and box[1] < p[1] + p[3] and p[1] < box[1] + box[3])

            for c in sorted((x for x in v["components"] if x["designator"] in hot_set),
                            key=lambda z: (f.y(z["y2"]), f.x(z["x1"]))):
                x1 = f.x(c["x1"])
                y1 = f.y(c["y2"])          # 框顶
                y2 = f.y(c["y1"])          # 框底
                t = c["designator"]
                size = fs * 0.82
                tw = len(t) * size * 0.66 + size * 0.5
                th = size * 1.45
                tx = min(max(2, x1), W - tw - 2)
                ty = y1 - th * 0.35
                below = False
                for _ in range(6):
                    if not any(_hit((tx, ty, tw, th), p) for p in placed):
                        break
                    if ty - th * 1.05 < 2:
                        # 上面顶到板边了：翻到框下面，别让签跑到画布外
                        ty, below = y2 + th * 0.2, True
                        break
                    ty -= th * 1.05
                ty = max(2, min(ty, H - th - 2))
                placed.append((tx, ty, tw, th))
                # 签离框远了就必须有引线：一排签飘在板上方，用户不知道该圈哪颗。
                gap = (ty - y2) if below else (y1 - (ty + th))
                if gap > th * 0.45:
                    ax = min(max(x1, tx + size * 0.3), tx + tw - size * 0.3)
                    ay = ty if below else ty + th
                    parts.append(f'<path d="M{_num(ax)} {_num(ay)} L{_num(ax)} '
                                 f'{_num((ay + (y2 if below else y1)) / 2)} '
                                 f'L{_num(x1)} {_num(y2 if below else y1)}" '
                                 f'fill="none" stroke="{HOT}" stroke-width="{_num(max(1, W / 1400))}" '
                                 f'stroke-opacity="0.75"/>')
                    parts.append(f'<circle cx="{_num(x1)}" cy="{_num(y2 if below else y1)}" '
                                 f'r="{_num(size * 0.2)}" fill="{HOT}"/>')
                parts.append(f'<rect x="{_num(tx)}" y="{_num(ty)}" width="{_num(tw)}" '
                             f'height="{_num(th)}" rx="{_num(size * 0.25)}" fill="#fff" '
                             f'fill-opacity="0.9" stroke="{HOT}" stroke-width="{_num(max(1, W / 1200))}"/>')
                parts.append(f'<text x="{_num(tx + tw / 2)}" y="{_num(ty + th * 0.74)}" '
                             f'font-size="{_num(size)}" fill="{HOT}" text-anchor="middle" '
                             f'font-weight="600">{_esc(t)}</text>')

    # 比例尺：换算成 mm 写出来，避免"看着差不多"的错觉
    mm = f"{v['size']['mmW']} × {v['size']['mmH']} mm"
    parts.append(f'<text x="{_num(W - fs * 0.4)}" y="{_num(H - fs * 0.4)}" '
                 f'font-size="{_num(fs * 0.85)}" fill="{DIM}" text-anchor="end">'
                 f'{_esc(mm)}　{v["layerCount"]} 层</text>')
    return _svg(W, H, "".join(parts))


# ---------------------------------------------------------------- 单器件焊盘图

def pin_geometry(v: dict, des: str, rows: list[dict] | None = None) -> dict:
    """取一颗器件的焊盘几何。PCB 里没有就按脚号排一个示意环（并标明是示意）。"""
    pads = v["pins"].get(des) if v else None
    if pads:
        comp = next((c for c in (v["components"] if v else []) if c["designator"] == des), None)
        return {"source": "pcb", "pads": pads,
                "bbox": (comp["x1"], comp["y1"], comp["x2"], comp["y2"]) if comp else None}
    if not rows:
        raise NoPcb(f"工程里没有 {des} 的焊盘，也没有它的引脚表")

    # 按脚数排成示意环：QFP 四边，SOIC 两边
    n = len(rows)
    S = 200.0
    per = 0 if n > 20 else n // 2
    pads = []
    if per:
        pitch = S / (per + 1)
        for i, r in enumerate(rows):
            if i < per:                       # 左边，自上而下
                x, y = 0.0, S - pitch * (i + 1)
            else:                             # 右边，自下而上
                x, y = S, pitch * (i - per + 1)
            pads.append({"n": r["n"], "net": r["after"], "x": x, "y": y, "w": 26, "h": 14})
        bbox = (-30, 0, S + 30, S)
    else:
        per = (n + 3) // 4
        pitch = S / (per + 1)
        for i, r in enumerate(rows):
            side = i // per
            k = i % per
            if side == 0:
                x, y = -pitch * (k + 1), S
            elif side == 1:
                x, y = pitch * (k + 1), 0
            elif side == 2:
                x, y = S, pitch * (k + 1)
            else:
                x, y = S - pitch * (k + 1), S
            pads.append({"n": r["n"], "net": r["after"], "x": x, "y": y, "w": 16, "h": 16})
        bbox = (-pitch, -pitch, S + pitch, S + pitch)
    return {"source": "synthetic", "pads": pads, "bbox": bbox, "S": S}


def svg_pins(v: dict | None, des: str, rows: list[dict], side: str = "after",
             title: str = "", part: str = "") -> str:
    """一颗器件的引脚对照符号 —— 两列排布，左右对齐，专门用来看"哪个脚换了网"。

    **不是封装图**：真实 QFP 焊盘长 55mil、间距 19.7mil，按真实尺寸画出来焊盘会连成一条，
    脚号也挤成一团。这里按编号两列排，脚号与网名都在，读的是"连接关系"而不是"几何形状"。
    几何形状看 `svg_layout` / `svg_part`。

    `side` 取 `before` / `after`，左右两栏用同一份 rows，所以两图逐行对齐。
    """
    per = (len(rows) + 1) // 2
    s = 27.0                     # 行距
    fs = 18.0                    # 字号
    body_w = 150.0
    stub = 26.0
    lab_w = 165.0                # 两侧网名区
    top, bottom = 34.0, 30.0
    body_h = per * s + 20
    W = lab_w * 2 + stub * 2 + body_w
    H = top + body_h + bottom

    bx1, bx2 = lab_w + stub, lab_w + stub + body_w
    by1 = top
    by2 = top + body_h

    out = [f'<rect x="0" y="0" width="{_num(W)}" height="{_num(H)}" fill="#ffffff"/>',
           f'<rect x="{_num(bx1)}" y="{_num(by1)}" width="{_num(body_w)}" '
           f'height="{_num(body_h)}" rx="6" fill="#f5f8fc" stroke="{LINE}" stroke-width="2"/>',
           f'<text class="d" x="{_num((bx1+bx2)/2)}" y="{_num(by1+body_h/2)}" '
           f'font-size="26" fill="#46586c" text-anchor="middle">{_esc(des)}</text>']

    for i, r in enumerate(rows):
        left = i < per
        k = i if left else i - per
        y = by1 + 24 + k * s
        net = r.get(side, "") or ""
        changed = bool(r.get("changed"))
        tone = HOT if (changed and side == "after") else (AMBER if changed else "#9aa9bb")
        color = tone
        text_color = tone if changed else INK
        num_color = "#ffffff" if changed else "#5f7185"

        if left:
            x0, x1 = bx1 - stub, bx1
            num_x, num_anchor = bx1 - 3, "end"
            net_x, net_anchor = bx1 - stub - 5, "end"
            num_bg_x = bx1 - stub + 3
        else:
            x0, x1 = bx2, bx2 + stub
            num_x, num_anchor = bx2 + 3, "start"
            net_x, net_anchor = bx2 + stub + 5, "start"
            num_bg_x = bx2 + stub - 3

        out.append(f'<line x1="{_num(x0)}" y1="{_num(y)}" x2="{_num(x1)}" y2="{_num(y)}" '
                   f'stroke="{color}" stroke-width="{3.2 if changed else 2}"/>')
        # 脚号：给一个底色块，48 脚也不糊
        bw = max(18, len(r["n"]) * fs * 0.62 + 6)
        bx = num_bg_x if left else num_bg_x - bw
        out.append(f'<rect x="{_num(bx)}" y="{_num(y - fs * 0.78)}" width="{_num(bw)}" '
                   f'height="{_num(fs * 1.56)}" rx="{_num(fs * 0.3)}" '
                   f'fill="{tone if changed else "#e8eef6"}"/>')
        out.append(f'<text class="d" x="{_num(num_x if left else num_x)}" y="{_num(y + fs * 0.34)}" '
                   f'font-size="{_num(fs * 0.86)}" fill="{num_color}" '
                   f'text-anchor="{num_anchor}">{_esc(r["n"])}</text>')
        if net:
            out.append(f'<text class="d" x="{_num(net_x)}" y="{_num(y + fs * 0.34)}" '
                       f'font-size="{_num(fs * 0.92)}" fill="{text_color}" '
                       f'text-anchor="{net_anchor}" '
                       f'font-weight="{"700" if changed else "400"}">{_esc(net)}</text>')
        elif changed and side == "after":
            # 改前有网、改后没有：脚还在但不再接任何东西，必须写出来而不是留白
            out.append(f'<text class="d" x="{_num(net_x)}" y="{_num(y + fs * 0.34)}" '
                       f'font-size="{_num(fs * 0.86)}" fill="{HOT}" '
                       f'text-anchor="{net_anchor}">（悬空）</text>')

    if title:
        out.append(f'<text x="10" y="22" font-size="16" fill="{INK}" '
                   f'font-weight="600">{_esc(title)}</text>')
    if part:
        out.append(f'<text class="d" x="10" y="{_num(H - 10)}" font-size="13" '
                   f'fill="{DIM}">{_esc(part)}</text>')
    return _svg(W, H, "".join(out))


def svg_part(v: dict, des: str, rows: list[dict] | None = None,
             label: str = "", side: str = "after") -> str:
    """把那颗器件放大：**真实焊盘中心**，方焊盘 + 改动的脚标红。

    焊盘按 min(w,h) 画成方块 —— 真实焊盘是长条，按原尺寸画相邻会叠在一起；
    块小一点，位置仍是真实中心，看的是"哪个位置换了网络"。
    """
    geo = pin_geometry(v, des, rows)
    pads = geo["pads"]
    x1, y1, x2, y2 = geo["bbox"]
    pad = max((x2 - x1), (y2 - y1)) * 0.16 + 40
    fx1, fy1, fx2, fy2 = x1 - pad, y1 - pad, x2 + pad, y2 + pad
    W, H = fx2 - fx1, fy2 - fy1
    fs = max(12.0, W / 44)

    by_n = {str(r["n"]): r for r in (rows or [])}
    pcb_coords = geo["source"] == "pcb"
    out = [f'<rect x="0" y="0" width="{_num(W)}" height="{_num(H)}" fill="#fbfcfe"/>',
           f'<rect x="{_num(x1-fx1)}" y="{_num(fy2-y2)}" width="{_num(x2-x1)}" '
           f'height="{_num(y2-y1)}" rx="{_num(fs*0.4)}" fill="#f2f5f9" '
           f'stroke="{LINE}" stroke-width="{_num(fs*0.12)}" stroke-dasharray="{_num(fs*0.3)} {_num(fs*0.2)}"/>']

    for p in pads:
        px = p["x"] - fx1
        py = (fy2 - p["y"]) if pcb_coords else (p["y"] - fy1)
        a = max(min(p["w"], p["h"]), fs * 0.5)
        row = by_n.get(str(p["n"]), {})
        changed = bool(row.get("changed"))
        ring = "#ffffff" if changed else "#a9b8c8"
        out.append(f'<rect x="{_num(px-a/2)}" y="{_num(py-a/2)}" width="{_num(a)}" '
                   f'height="{_num(a)}" rx="{_num(a*0.16)}" fill="{HOT if changed else PAD}" '
                   f'stroke="{ring}" stroke-width="{_num(fs*0.08)}"/>')
        if changed or len(pads) <= 8:
            out.append(f'<text class="d" x="{_num(px)}" y="{_num(py - a/2 - fs*0.25)}" '
                       f'font-size="{_num(fs*0.7)}" fill="{HOT if changed else DIM}" '
                       f'text-anchor="middle">{_esc(p["n"])}</text>')

    if label:
        out.append(f'<text x="{_num(fs*0.3)}" y="{_num(fs*0.9)}" font-size="{_num(fs*0.85)}" '
                   f'fill="{HOT}" font-weight="600">{_esc(label)}</text>')
    return _svg(W, H, "".join(out))


# ---------------------------------------------------------------- 走线图

# 走线图专用配色：底深，普通线按层，**要动的线**用亮橙加粗
TRK_BG = "#0f1520"
TRK_PLATE = "#141d2b"
TRK_EDGE = "#2a3a52"
TRK_HOT = "#ff6b35"      # 改版后要接的新网络 / 要挪的线
TRK_WARM = "#ffc45c"     # 改版前的老网络（要被断开的那根）
TRK_PAD = "#e8c46a"
TRK_VIA = "#cfd8e3"


def changed_pins(rows: list[dict] | None) -> list[dict]:
    """从逐脚表里挑出「网络变了」的脚。空串表示悬空，同样算变化。"""
    out = []
    for r in rows or []:
        b = str(r.get("before") or "").strip()
        a = str(r.get("after") or "").strip()
        if b != a:
            out.append({"n": str(r.get("n") or "").strip(),
                        "name": r.get("name") or "",
                        "before": b, "after": a})
    return out


def _seg_hits(f: Frame, t: dict) -> bool:
    """线段是否落在当前窗口里（含线宽余量）。窗口图靠它裁掉看不见的段。"""
    xs = (t["x1"], t["x2"])
    ys = (t["y1"], t["y2"])
    m = (t.get("w") or 0) / 2 + 20
    return (max(xs) + m >= f.x0 and min(xs) - m <= f.x0 + f.w
            and max(ys) + m >= f.y0 - f.h and min(ys) - m <= f.y0)


def svg_tracks(v: dict, max_segments: int = 24000, des: str | None = None,
               rows: list[dict] | None = None, window: tuple | None = None,
               detail: bool = False, title: str = "") -> str:
    """走线图。可选把「换版的脚」和它们的网络描出来。

    window=(cx, cy, w, h) 开局部放大；detail=True 时给每个变化脚写标签
    （整板图上写不下，会糊成一片，所以只在放大图里写）。
    """
    b = v["board"]
    f = Frame.window(*window) if window else Frame(b, margin=max(40, b["w"] * 0.015))
    W, H = f.w, f.h
    out = [f'<rect x="0" y="0" width="{_num(W)}" height="{_num(H)}" fill="{TRK_BG}"/>',
           f'<rect x="{_num(f.x(b["x"]))}" y="{_num(f.y(b["y"]))}" width="{_num(b["w"])}" '
           f'height="{_num(b["h"])}" fill="{TRK_PLATE}" stroke="{TRK_EDGE}" '
           f'stroke-width="{_num(max(2, W/800))}"/>']

    ch = changed_pins(rows) if des else []
    hot = {c["before"] for c in ch if c["before"]} | {c["after"] for c in ch if c["after"]}

    segs = [t for t in v["tracks"][:max_segments] if _seg_hits(f, t)]
    base_by_layer: dict = {}
    hot_paths: list[str] = []
    for t in segs:
        d = (f'M{_num(f.x(t["x1"]))} {_num(f.y(t["y1"]))}'
             f'L{_num(f.x(t["x2"]))} {_num(f.y(t["y2"]))}')
        if t.get("net") in hot:
            hot_paths.append(d)
        else:
            base_by_layer.setdefault(t.get("layer"), []).append(d)

    for layer, ds in sorted(base_by_layer.items(), key=lambda kv: (kv[0] is None, kv[0])):
        color, _name = LAYER.get(layer, ("#7f8fa6", "?"))
        out.append(f'<path d="{"".join(ds)}" stroke="{color}" stroke-width="{_num(max(1.2, W/900))}" '
                   f'fill="none" stroke-linecap="round" stroke-linejoin="round" opacity="0.75"/>')

    # 高亮网络压在最上层，先描一圈深色衬边，浅底深底都能看清
    if hot_paths:
        d = "".join(hot_paths)
        w = max(3.0, W / 620)
        out.append(f'<path d="{d}" stroke="#0b0f16" stroke-width="{_num(w*2.1)}" fill="none" '
                   f'stroke-linecap="round" stroke-linejoin="round" opacity="0.85"/>')
        out.append(f'<path d="{d}" stroke="{TRK_HOT}" stroke-width="{_num(w)}" fill="none" '
                   f'stroke-linecap="round" stroke-linejoin="round"/>')

    def _vis(x: float, y: float, pad: float = 40) -> bool:
        return (f.x0 - pad <= x <= f.x0 + f.w + pad) and (f.y0 - f.h - pad <= y <= f.y0 + pad)

    comp = next((c for c in v["components"] if c["designator"] == des), None)
    # 器件本体：不做这块底色，放大图里就看不出中间那块空区是芯片
    if comp:
        out.append(f'<rect x="{_num(f.x(comp["x1"]))}" y="{_num(f.y(comp["y1"]))}" '
                   f'width="{_num(max(comp["x2"]-comp["x1"],1))}" '
                   f'height="{_num(max(comp["y2"]-comp["y1"],1))}" '
                   f'fill="#22334c" fill-opacity="0.55"/>')

    for pads in (v["pins"].values() if v.get("pins") else []):
        for q in pads:
            if not _vis(q["x"], q["y"]):
                continue
            px, py = f.x(q["x"]), f.y(q["y"])
            out.append(f'<rect x="{_num(px-q["w"]/2)}" y="{_num(py-q["h"]/2)}" '
                       f'width="{_num(max(q["w"],2))}" height="{_num(max(q["h"],2))}" '
                       f'fill="{TRK_PAD}"/>')
    for via in v.get("vias") or []:
        if via.get("x") is None or not _vis(via["x"], via["y"], 0):
            continue
        r = max((via.get("diameter") or 24) / 2, 4)
        out.append(f'<circle cx="{_num(f.x(via["x"]))}" cy="{_num(f.y(via["y"]))}" '
                   f'r="{_num(r)}" fill="{TRK_VIA}" opacity="0.5"/>')

    # 器件轮廓与位号：走线图不加参照物就看不出哪儿是哪儿
    fs = max(16, W / 110)
    for c in v["components"]:
        if not (_vis(c["x1"], c["y1"]) or _vis(c["x2"], c["y2"])):
            continue
        x1, x2 = f.x(c["x1"]), f.x(c["x2"])
        y1, y2 = f.y(c["y2"]), f.y(c["y1"])
        is_des = c["designator"] == des
        out.append(f'<rect x="{_num(x1)}" y="{_num(y1)}" width="{_num(max(x2-x1,1))}" '
                   f'height="{_num(max(y2-y1,1))}" fill="none" '
                   f'stroke="{TRK_WARM if is_des else "#5f7fa8"}" '
                   f'stroke-width="{_num(max(1, W/1600) * (2.2 if is_des else 1))}" '
                   f'opacity="{0.95 if is_des else 0.55}"/>')
        if c["pins"] >= 8 or is_des:
            out.append(f'<text class="d" x="{_num(x1+(x2-x1)/2)}" '
                       f'y="{_num(y1+(y2-y1)/2+fs*0.35)}" font-size="{_num(fs)}" '
                       f'fill="{"#ffd9a8" if is_des else "#9fb4cf"}" text-anchor="middle">'
                       f'{_esc(c["designator"])}</text>')

    # ---------------------------------------------------------------- 变化脚标记
    pads_by_n = {}
    for q in (v["pins"].get(des) or []) if des else []:
        pads_by_n.setdefault(str(q["n"]).strip(), []).append(q)

    marks = [c for c in ch if c["n"] in pads_by_n]
    cx = cy = None
    if comp:
        cx, cy = (comp["x1"] + comp["x2"]) / 2, (comp["y1"] + comp["y2"]) / 2

    # 整板图上只画环 + 一个汇总标签，不写每个脚的名字（写不下）
    if marks and not detail:
        for c in marks:
            for q in pads_by_n[c["n"]]:
                px, py = f.x(q["x"]), f.y(q["y"])
                r = max(fs * 0.6, W / 75)
                out.append(f'<circle cx="{_num(px)}" cy="{_num(py)}" r="{_num(r)}" fill="none" '
                           f'stroke="{TRK_HOT}" stroke-width="{_num(max(2, W/700))}"/>')
                out.append(f'<circle cx="{_num(px)}" cy="{_num(py)}" r="{_num(r*1.9)}" fill="none" '
                           f'stroke="{TRK_HOT}" stroke-width="{_num(max(1, W/1400))}" '
                           f'stroke-dasharray="{_num(r*0.7)} {_num(r*0.5)}" opacity="0.8"/>')
        if comp:
            fs_lab = max(fs * 1.6, W / 58)
            x1, y1 = f.x(comp["x1"]), f.y(comp["y1"])
            w, h = f.x(comp["x2"]) - x1, f.y(comp["y2"]) - y1
            lab = title or f"{des} · {len(marks)} 脚换网"
            tw = len(lab) * fs_lab * 0.60 + fs_lab * 1.1
            ty = y1 + h + fs_lab * 1.9
            out.append(f'<rect x="{_num(x1)}" y="{_num(ty - fs_lab*1.3)}" width="{_num(tw)}" '
                       f'height="{_num(fs_lab*1.7)}" rx="{_num(fs_lab*0.26)}" fill="{TRK_HOT}"/>')
            out.append(f'<text x="{_num(x1 + fs_lab*0.5)}" y="{_num(ty - fs_lab*0.12)}" '
                       f'font-size="{_num(fs_lab*0.9)}" fill="#1a0d06">{_esc(lab)}</text>')

    # 放大图：标签一律引到画布左右两侧的列里，不压在焊盘上
    if marks and detail:
        fs2 = max(14, W / 64)
        th = fs2 * 2.55
        col: dict[bool, list] = {False: [], True: []}
        top_lim, bot_lim = fs * 3.4, H - fs * 0.9
        order = sorted(marks, key=lambda c: (pads_by_n[c["n"]][0]["y"], c["n"]))
        for c in order:
            q = max(pads_by_n[c["n"]], key=lambda z: abs(z["w"] * z["h"]))
            px, py = f.x(q["x"]), f.y(q["y"])
            r = max(fs2 * 0.52, W / 110)
            out.append(f'<circle cx="{_num(px)}" cy="{_num(py)}" r="{_num(r)}" fill="none" '
                       f'stroke="{TRK_HOT}" stroke-width="{_num(max(2.5, W/700))}"/>')
            out.append(f'<circle cx="{_num(px)}" cy="{_num(py)}" r="{_num(r*0.5)}" '
                       f'fill="{TRK_HOT}" opacity="0.85"/>')

            right = (cx is None) or (q["x"] >= cx)
            l1 = f'{c["n"]} {c["name"]}'.strip()
            l2 = f'{c["before"] or "—"} → {c["after"] or "悬空"}'
            tw = max(len(l1), len(l2)) * fs2 * 0.60 + fs2 * 1.1
            # 纵向避让：同一列里挤在一起就往下推，推到底再往上找位置
            ty = min(max(py, top_lim), bot_lim)
            step = th * 1.05
            for i in range(48):
                cand = ty + step * (i // 2 + 1) * (1 if i % 2 == 0 else -1)
                if top_lim <= cand <= bot_lim and all(abs(cand - y) > step for y in col[right]):
                    ty = cand
                    break
            col[right].append(ty)

            if right:
                bx = W - fs2 * 0.9 - tw
                tx, anchor = W - fs2 * 1.35, "end"
            else:
                bx, tx, anchor = fs2 * 0.9, fs2 * 1.35, "start"
            edge = bx if right else bx + tw
            hook = edge + (-fs2 * 1.15 if right else fs2 * 1.15)
            out.append(f'<path d="M{_num(px)} {_num(py)}L{_num(hook)} {_num(py)}'
                       f'L{_num(hook)} {_num(ty)}L{_num(edge)} {_num(ty)}" '
                       f'stroke="{TRK_HOT}" stroke-width="{_num(max(1.1, W/1300))}" '
                       f'fill="none" opacity="0.85"/>')
            out.append(f'<rect x="{_num(bx)}" y="{_num(ty - th/2)}" width="{_num(tw)}" '
                       f'height="{_num(th)}" rx="{_num(fs2*0.3)}" fill="#120d08" '
                       f'stroke="{TRK_HOT}" stroke-width="{_num(max(1, W/1500))}"/>')
            out.append(f'<text class="d" x="{_num(tx)}" y="{_num(ty - fs2*0.22)}" '
                       f'font-size="{_num(fs2)}" fill="#ffd9a8" text-anchor="{anchor}">{_esc(l1)}</text>')
            out.append(f'<text class="d" x="{_num(tx)}" y="{_num(ty + fs2*1.02)}" '
                       f'font-size="{_num(fs2)}" fill="{TRK_HOT}" text-anchor="{anchor}">{_esc(l2)}</text>')

    # 图例不画在 SVG 里：整板坐标系 3914 宽、渲染到 1200px 时字会缩到 9px 看不清。
    # 交给页面用正常字号写（tracks_pair 的 notes 字段）。
    return _svg(W, H, "".join(out))


def tracks_pair(v: dict, des: str | None, rows: list[dict] | None,
                label: str = "") -> dict:
    """一次出两张：整板走线（看位置）+ 该器件周边放大（看具体哪两个脚）。"""
    ch = changed_pins(rows) if des else []
    board = svg_tracks(v, des=des, rows=rows,
                       title=(f"{des} · {len(ch)} 脚换网" if des and ch else ""))
    zoom = ""
    comp = next((c for c in v["components"] if c["designator"] == des), None) if des else None
    if comp:
        cw = max(comp["x2"] - comp["x1"], comp["y2"] - comp["y1"])
        span = max(cw * 3.4, 640)
        b = v["board"]
        w = min(span, b["w"] + 120)
        h = min(span * 0.64, b["h"] + 120)
        hw, hh = w / 2, h / 2
        cx = (comp["x1"] + comp["x2"]) / 2
        cy = (comp["y1"] + comp["y2"]) / 2
        # 别把窗口开到板外：越界就整体平移回来
        cx = min(max(cx, b["x"] - 40 + hw), b["x"] + b["w"] + 40 - hw)
        cy = min(max(cy, b["y"] - b["h"] - 40 + hh), b["y"] + 40 - hh)
        zoom = svg_tracks(v, des=des, rows=rows, window=(cx, cy, w, h),
                          detail=True, title=label)

    on_board = {t.get("net") for t in v["tracks"]}
    old_nets = sorted({c["before"] for c in ch if c["before"]})
    new_nets = sorted({c["after"] for c in ch if c["after"]})
    notes = []
    if ch:
        notes.append(f"橙色圆圈 + 引线 = 要改的 {len(ch)} 个脚；第二行是「改前网络 → 改后网络」，"
                     f"改后写「悬空」表示这个脚不再接任何东西。")
        hit = [n for n in old_nets if n in on_board]
        notes.append(f"橙色粗线 = 改前网络在板上的实际走线（{len(hit)}/{len(old_nets)} 个网络在板上找得到："
                     f"{'、'.join(hit) if hit else '无'}）。"
                     f"这些就是要拆掉或改道的线，在放大图里能看清从哪个脚出发、走到哪。")
        miss = [n for n in new_nets if n not in on_board]
        if miss:
            notes.append(f"改后网络 {'、'.join(miss)} 在原板上没有走线 —— 图上画不出来，"
                         f"因为那是要新连的线，不是现有铜。这也是为什么「改版后的走线图」只能由你画："
                         f"我们不替你布线。")
    notes.append("走线、焊盘、过孔全部取自 .epcb2 的真实坐标，一段都没有补画；"
                 "不含铜皮填充和丝印。")
    return {"board": board, "zoom": zoom, "changed": ch,
            "hotNets": sorted(set(old_nets) | set(new_nets)),
            "onBoard": [n for n in old_nets if n in on_board],
            "missing": [n for n in new_nets if n not in on_board],
            "notes": notes}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="把板子画成 SVG")
    ap.add_argument("project")
    ap.add_argument("--des", default=None, help="要高亮的位号")
    ap.add_argument("--out", default="board.svg")
    a = ap.parse_args(argv)
    v = view(a.project)
    Path(a.out).write_text(svg_layout(v, highlight=a.des, label=a.des or ""), encoding="utf-8")
    print(f"{a.out}　{v['size']['mmW']}×{v['size']['mmH']}mm　"
          f"{len(v['components'])} 器件　{len(v['tracks'])} 走线段")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
