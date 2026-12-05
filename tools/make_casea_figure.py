"""生成 Case A 的图片级对比图：换芯前 / 换芯后。

输入是同一工程（REFITCaseA）在换芯前后各渲染一次得到的整页原理图 PNG。
本脚本按「器件在源图中的坐标」自动计算裁切与红框位置，保证两侧缩放接近、框贴住芯片。
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

ROOT = Path(__file__).resolve().parents[1]
EV = ROOT / "evidence" / "case-a"
OUT = ROOT / "cases" / "case-a" / "case-a-compare.png"

FONT_CANDIDATES = [
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\simsun.ttc",
]

# src: 源图；crop: 源图裁切窗口；u3: U3 芯片本体在源图中的包围盒
PANELS = [
    {
        "src": "before.png",
        "crop": (255, 212, 392, 312),
        "u3": (293, 252, 356, 298),
        "tag": "换芯前",
        "title": "U3 = TP4056",
        "sub": "立创编号 C9900002169　　引脚 1 名称 TEMP",
    },
    {
        "src": "after.png",
        "crop": (470, 6, 663, 122),
        "u3": (503, 42, 582, 118),
        "tag": "换芯后",
        "title": "U3 = TP4056(KTP)",
        "sub": "立创编号 C54176825　　引脚 1 名称 Ts",
    },
]

PANEL_W, PANEL_H = 900, 500
MARGIN = 40
HEADER = 112
FOOTER = 158


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    order = ([FONT_CANDIDATES[1]] if bold else []) + FONT_CANDIDATES
    for p in order:
        if Path(p).exists():
            try:
                return ImageFont.truetype(p, size)
            except OSError:
                continue
    return ImageFont.load_default()


def crop_and_mark(src: Image.Image, panel: dict) -> Image.Image:
    x1, y1, x2, y2 = panel["crop"]
    region = src.crop(panel["crop"])
    # 等比放大后居中裁到面板尺寸，保留芯片居中
    fitted = ImageOps.fit(region, (PANEL_W, PANEL_H), method=Image.LANCZOS, centering=(0.5, 0.5))
    scale = max(PANEL_W / (x2 - x1), PANEL_H / (y2 - y1))
    off_x = (PANEL_W - (x2 - x1) * scale) / 2
    off_y = (PANEL_H - (y2 - y1) * scale) / 2

    ux1, uy1, ux2, uy2 = panel["u3"]
    box = (
        (ux1 - x1) * scale + off_x,
        (uy1 - y1) * scale + off_y,
        (ux2 - x1) * scale + off_x,
        (uy2 - y1) * scale + off_y,
    )
    pad = 10
    box = (box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad)
    d = ImageDraw.Draw(fitted)
    d.rounded_rectangle(box, radius=10, outline=(214, 40, 40), width=4)
    return fitted


def main() -> int:
    panels = []
    for p in PANELS:
        src = Image.open(EV / p["src"]).convert("RGB")
        panels.append((crop_and_mark(src, p), p))

    W = MARGIN * 3 + PANEL_W * 2
    H = HEADER + PANEL_H + FOOTER
    img = Image.new("RGB", (W, H), (255, 255, 255))
    d = ImageDraw.Draw(img)

    d.rectangle((0, 0, W, HEADER - 1), fill=(24, 32, 48))
    d.text((MARGIN, 18), "Case A｜换芯不换板验证", font=font(38, True), fill=(255, 255, 255))
    d.text((MARGIN, 70), "同一工程，只替换 U3 一颗料；其余 36 个器件、全部导线与网络名保持不变",
           font=font(22), fill=(180, 196, 220))

    for i, (panel_img, p) in enumerate(panels):
        x = MARGIN + i * (PANEL_W + MARGIN)
        y = HEADER + 8
        img.paste(panel_img, (x, y))
        d.rectangle((x - 1, y - 1, x + PANEL_W, y + PANEL_H), outline=(205, 212, 222), width=2)
        d.rectangle((x + 14, y + 14, x + 14 + 112, y + 14 + 38), fill=(24, 32, 48))
        d.text((x + 26, y + 20), p["tag"], font=font(24, True), fill=(255, 255, 255))

    fy = HEADER + PANEL_H + 20
    for i, (_, p) in enumerate(panels):
        x = MARGIN + i * (PANEL_W + MARGIN)
        d.text((x, fy), p["title"], font=font(30, True), fill=(24, 32, 48))
        d.text((x, fy + 44), p["sub"], font=font(21), fill=(96, 106, 122))

    cx = MARGIN + PANEL_W + MARGIN // 2
    d.line((cx, HEADER + 8, cx, HEADER + PANEL_H + 10), fill=(214, 40, 40), width=3)

    d.rectangle((0, H - 36, W, H), fill=(24, 32, 48))
    d.text((MARGIN, H - 31),
           "网表逐引脚比对：37 器件 / 25 网络 / 97 引脚　　成员有差异的网络 = 0　　判定 PASS",
           font=font(22, True), fill=(255, 255, 255))

    OUT.parent.mkdir(parents=True, exist_ok=True)
    img.save(OUT)
    print(f"已生成 {OUT}  {img.size[0]}x{img.size[1]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
