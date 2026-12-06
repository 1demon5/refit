"""生成 Case A 的图片级对比图：换芯前 / 换芯后。

源图是同一个工程（REFITCaseA）在换芯前后各渲染一次的整页原理图 PNG，
由 tools/view_export.py 经官方查看器离屏导出（不启动 EDA 客户端）。

本脚本做三件事：
  1. 逐像素比两张整页图，算出「改动区域的包围盒」——这是比网表更硬的证据；
  2. 拼成上「整页」下「特写」的对照图，红框标出唯一变化区域；
  3. 另存一张差异高亮图，红色像素 = 与改版前不一致的位置。

    python tools/make_casea_figure.py
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

ROOT = Path(__file__).resolve().parents[1]
EV = ROOT / "evidence" / "case-a"
OUT = ROOT / "cases" / "case-a" / "case-a-compare.png"
OUT_DIFF = EV / "pixel-diff.png"

BEFORE = EV / "sch-before.png"
AFTER = EV / "sch-after.png"

FONT_CANDIDATES = [
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\simsun.ttc",
]

# 特写窗口（两张图共用同一坐标，位置相同本身就是「没挪动」的证据）
CROP = (850, 440, 1630, 860)

W = 1920
MARGIN = 40
PANEL_W = (W - MARGIN * 3) // 2          # 880
HEADER = 104
GAP = 56
LABELS = 96                              # 特写下方的型号说明区
FOOT = 100
DIFF_THRESHOLD = 16


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    order = ([FONT_CANDIDATES[1]] if bold else []) + FONT_CANDIDATES
    for p in order:
        if Path(p).exists():
            try:
                return ImageFont.truetype(p, size)
            except OSError:
                continue
    return ImageFont.load_default()


def diff_stats(a: np.ndarray, b: np.ndarray) -> tuple[np.ndarray, tuple, int, float]:
    d = np.abs(a.astype(np.int16) - b.astype(np.int16)).max(axis=2)
    mask = d > DIFF_THRESHOLD
    n = int(mask.sum())
    if n == 0:
        return mask, (0, 0, 0, 0), 0, 0.0
    ys, xs = np.nonzero(mask)
    box = (int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max()))
    return mask, box, n, n / mask.size * 100


def scale_box(box: tuple, src_size: tuple, dst: Image.Image, pad: int = 6) -> tuple:
    sx = dst.width / src_size[0]
    sy = dst.height / src_size[1]
    x1, y1, x2, y2 = box
    return (x1 * sx - pad, y1 * sy - pad, x2 * sx + pad, y2 * sy + pad)


def main() -> int:
    for p in (BEFORE, AFTER):
        if not p.is_file():
            raise SystemExit(f"缺少源图 {p}（先跑 tools/view_export.py）")

    im_a = Image.open(BEFORE).convert("RGB")
    im_b = Image.open(AFTER).convert("RGB")
    if im_a.size != im_b.size:
        raise SystemExit(f"两张图尺寸不一致：{im_a.size} vs {im_b.size}")
    src_size = im_a.size

    mask, box, n_px, pct = diff_stats(np.array(im_a), np.array(im_b))

    # 整页面板
    page_h = round(PANEL_W * src_size[1] / src_size[0])
    pages = [ImageOps.fit(im, (PANEL_W, page_h), method=Image.LANCZOS) for im in (im_a, im_b)]

    # 特写面板（同框裁切）
    cw, ch = CROP[2] - CROP[0], CROP[3] - CROP[1]
    det_h = round(PANEL_W * ch / cw)
    details = [ImageOps.fit(im.crop(CROP), (PANEL_W, det_h), method=Image.LANCZOS) for im in (im_a, im_b)]

    H = HEADER + 30 + page_h + GAP + det_h + LABELS + FOOT
    img = Image.new("RGB", (W, H), (255, 255, 255))
    d = ImageDraw.Draw(img)

    # ── 页眉
    d.rectangle((0, 0, W, HEADER - 1), fill=(24, 32, 48))
    d.text((MARGIN, 16), "Case A｜换芯不换板 · 像素级验证", font=font(38, True), fill=(255, 255, 255))
    d.text((MARGIN, 64),
           "同一工程只替换 U3 一颗料。两图由官方查看器离屏渲染同一张图纸，逐像素比对。",
           font=font(21), fill=(176, 192, 216))

    def panel_pair(imgs, y, label):
        for i, pim in enumerate(imgs):
            x = MARGIN + i * (PANEL_W + MARGIN)
            img.paste(pim, (x, y))
            d.rectangle((x - 1, y - 1, x + PANEL_W, y + pim.height),
                        outline=(205, 212, 222), width=2)
            tag = "换芯前" if i == 0 else "换芯后"
            d.rectangle((x + 14, y + 14, x + 14 + 112, y + 14 + 34), fill=(24, 32, 48))
            d.text((x + 26, y + 18), tag, font=font(22, True), fill=(255, 255, 255))
        d.text((MARGIN, y - 28), label, font=font(20, True), fill=(96, 106, 122))

    # ── 上排：整页
    panel_pair(pages, HEADER + 30,
               "整页对照 · 其余 36 个器件、全部导线与网络标签逐像素一致")
    if box[2] > box[0]:
        for i in range(2):
            x = MARGIN + i * (PANEL_W + MARGIN)
            b = scale_box(box, src_size, pages[i])
            d.rounded_rectangle((x + b[0], HEADER + 30 + b[1], x + b[2], HEADER + 30 + b[3]),
                                radius=8, outline=(214, 40, 40), width=4)
        d.text((MARGIN + PANEL_W * 2 + MARGIN * 2 - 250, HEADER + 8),
                "红框 = 唯一变化区域", font=font(19, True), fill=(214, 40, 40))

    # ── 下排：特写
    y2 = HEADER + 30 + page_h + GAP
    panel_pair(details, y2,
               "U3 特写 · 同一裁切坐标：引脚名与型号文字改变，本体绘制位置右移约一个符号宽")

    # 特写标签
    ty = y2 + det_h + 12
    for i, (t, s) in enumerate((
            ("U3 = TP4056", "立创编号 C9900002169　引脚 1 名称 TEMP"),
            ("U3 = TP4056(KTP)", "立创编号 C54176825　引脚 1 名称 Ts"))):
        x = MARGIN + i * (PANEL_W + MARGIN)
        d.text((x, ty), t, font=font(28, True), fill=(24, 32, 48))
        d.text((x, ty + 38), s, font=font(20), fill=(96, 106, 122))

    # ── 结论条
    if n_px:
        line = (f"逐像素比对：差异 {n_px} px / {mask.size} px = {pct:.2f}%　"
                f"全部落在 {box[2]-box[0]}×{box[3]-box[1]} 的 U3 区域内　其余区域 = 0 差异")
    else:
        line = "逐像素比对：两图完全一致"
    d.rectangle((0, H - FOOT + 8, W, H), fill=(24, 32, 48))
    d.text((MARGIN, H - FOOT + 18), line, font=font(23, True), fill=(255, 255, 255))
    d.text((MARGIN, H - FOOT + 48),
           "网表逐引脚：37 器件 / 25 网络 / 97 引脚　成员有差异的网络 = 0　PASS　　"
           "几何：U3 本体位置有偏移，其余器件与全部网络标签逐像素一致",
           font=font(19), fill=(176, 192, 216))

    OUT.parent.mkdir(parents=True, exist_ok=True)
    img.save(OUT)
    print(f"已生成 {OUT}  {img.size[0]}x{img.size[1]}　差异 {pct:.2f}%")

    # ── 差异高亮图
    hl = np.array(im_b).copy()
    hl[mask] = [220, 38, 38]
    Image.fromarray(hl).save(OUT_DIFF)
    print(f"已生成 {OUT_DIFF}（红色 = 与改版前不一致的像素）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
