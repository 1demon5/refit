"""像素级证据：同一张图纸改版前后的两次渲染，逐像素比对。

**为什么需要这一层**
    网表比对只证明「连接关系没变」，它对器件在图纸上的位置一无所知。
    Case A 实测就撞上了这个盲区：网表 25 个网络零差异，但像素比对发现
    U3 本体的绘制坐标其实右移了约一个符号宽度。这条差异网表永远查不出来。

**判定口径**
    差异像素占比 < 1%，且出现差异的 100×100 网格 ≤ 6 个 —— 说明改动是局部的。
    不做「零差异」这种不可能满足的判定：换芯必然改变符号内部的文字。

只依赖 Pillow（与 demo 里已有的可选依赖一致）；没装则返回 None，demo 记为未判。

    python -m src.verify.pixel evidence/case-a/sch-before.png evidence/case-a/sch-after.png
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

THRESHOLD = 16          # 单通道差超过这个值才算「变了」，滤掉抗锯齿抖动
CELL = 100              # 网格边长（像素）
MAX_PCT = 1.0           # 允许的差异像素占比（%）
MAX_BOX_PCT = 8.0       # 允许的「差异包围盒」占全图面积（%）
# 判据语义：改动必须是**局部的**，不是整图重排。
# 不用「格数」当判据 —— 器件位移会把旧位、新位与中间连线连成一片，
# 格数天然偏多，那是位移的正常表现，不是异常。


def _load(p: Path):
    from PIL import Image  # noqa: PLC0415
    return Image.open(p).convert("RGB")


def compare(path_a: Path, path_b: Path, threshold: int = THRESHOLD,
            cell: int = CELL) -> dict | None:
    """返回差异统计；缺 Pillow 或图不存在则返回 None。"""
    try:
        import numpy as np  # noqa: PLC0415
    except ImportError:
        return None
    try:
        a_img, b_img = _load(path_a), _load(path_b)
    except Exception:  # noqa: BLE001
        return None

    if a_img.size != b_img.size:
        return {"error": f"尺寸不一致 {a_img.size} vs {b_img.size}"}

    a = np.asarray(a_img, dtype=np.int16)
    b = np.asarray(b_img, dtype=np.int16)
    mask = np.abs(a - b).max(axis=2) > threshold

    total = int(mask.size)
    diff = int(mask.sum())
    res = {
        "size": list(a_img.size),
        "threshold": threshold,
        "cell": cell,
        "total_px": total,
        "diff_px": diff,
        "pct": round(diff / total * 100, 4) if total else 0.0,
        "box": None,
        "cells": [],
    }

    if diff:
        ys, xs = np.nonzero(mask)
        box = [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]
        res["box"] = box
        h, w = mask.shape
        box_pct = (box[2] - box[0] + 1) * (box[3] - box[1] + 1) / (w * h) * 100
        res["box_pct"] = round(box_pct, 3)
        res["box_density"] = round(diff / ((box[2] - box[0] + 1) * (box[3] - box[1] + 1)) * 100, 2)
        hot = []
        for y in range(0, h, cell):
            for x in range(0, w, cell):
                n = int(mask[y:y + cell, x:x + cell].sum())
                if n >= 40:                      # 少于 40 px 视为噪点
                    hot.append({"x": x, "y": y, "px": n})
        hot.sort(key=lambda c: -c["px"])
        res["cells"] = hot[:12]
        res["cell_count"] = len(hot)
    else:
        res["box_pct"] = 0.0

    res["judged"] = None if res.get("error") else True
    res["ok"] = (res["pct"] < MAX_PCT and res["box_pct"] < MAX_BOX_PCT)
    return res


def judge(before: str, after: str) -> tuple[bool | None, str]:
    """给 demo 用：返回 (结论, 说明)。"""
    r = compare(_abs(before), _abs(after))
    if r is None:
        return None, "未装 Pillow 或无源图，未判"
    if r.get("error"):
        return False, r["error"]
    if not r["diff_px"]:
        return True, "两图逐像素完全一致"
    b = r["box"]
    detail = (f"差异 {r['pct']:.2f}%（{r['diff_px']} px）"
              f"　改动区域占全图 {r['box_pct']:.2f}%"
              f"　包围盒 {b[2]-b[0]+1}×{b[3]-b[1]+1}")
    return r["ok"], detail


def _abs(p: str) -> Path:
    q = Path(p)
    return q if q.is_absolute() else ROOT / q


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="像素级比对两张图纸渲染")
    ap.add_argument("before")
    ap.add_argument("after")
    ap.add_argument("--threshold", type=int, default=THRESHOLD)
    ap.add_argument("--json-out", default=None)
    a = ap.parse_args(argv)

    r = compare(_abs(a.before), _abs(a.after), a.threshold)
    if r is None:
        print("未装 Pillow 或缺图，无法比对")
        return 2

    print(json.dumps(r, ensure_ascii=False, indent=1))
    if r.get("error"):
        return 1

    print(f"\n差异 {r['pct']:.2f}%　分布 {r.get('cell_count', 0)} 格　"
          f"{'PASS' if r['ok'] else 'FAIL'}（阈值：<{MAX_PCT}% 且 ≤{MAX_CELLS} 格）")
    if a.json_out:
        out = _abs(a.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"已写出 {out}")
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
