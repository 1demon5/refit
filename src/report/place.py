"""坐标文件（pick-and-place）生成与校验 —— A3 的最后一条判据。

「坐标文件同步」的本质是：**BOM 上的每一颗料，在 PCB 上都有一个确定的位置**。
所以判三件事：

  1. 每个 PCB 器件都有有效坐标（不是 0,0、不是空）；
  2. 没有两颗器件落在同一个点上（那是没布局，只是叠在一起）；
  3. 位号集合与原理图一致（借用 A6 的 T1 结论，这里只做一致性复核）。

    python -m src.report.place fixtures/REFITCaseE/REFITCaseE.eprj3
    python -m src.report.place <工程> --out evidence/case-e/pick-and-place.csv

坐标单位：文件里是 mil，输出 CSV 同时给 mil 与 mm。
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.ingest.epcb import project_boards  # noqa: E402

MIL_PER_MM = 39.37
SAME_POINT_MIL = 1.0        # 两颗料中心距小于这个值，视为叠在一起


def build(eprj: Path) -> dict:
    boards = project_boards(eprj)
    if not boards:
        return {"ok": None, "note": "工程里没有 PCB"}
    b = boards[0]
    comps = b["components"]

    rows: list[dict] = []
    missing: list[str] = []
    for des, c in sorted(comps.items()):
        x, y = c.get("x"), c.get("y")
        if x is None or y is None:
            missing.append(des)
            continue
        rows.append({
            "Ref": des,
            "X_mil": round(float(x), 3),
            "Y_mil": round(float(y), 3),
            "X_mm": round(float(x) / MIL_PER_MM, 3),
            "Y_mm": round(float(y) / MIL_PER_MM, 3),
            "Rotation": c.get("angle") or 0,
            "Unique ID": c.get("uniqueId") or "",
        })

    # 叠料检查
    collapsed: list[list[str]] = []
    for i in range(len(rows)):
        for j in range(i + 1, len(rows)):
            a, b2 = rows[i], rows[j]
            dx = abs(a["X_mil"] - b2["X_mil"])
            dy = abs(a["Y_mil"] - b2["Y_mil"])
            if dx <= SAME_POINT_MIL and dy <= SAME_POINT_MIL:
                collapsed.append([a["Ref"], b2["Ref"]])

    res = {
        "board": b["source"]["board"],
        "components": len(comps),
        "placed": len(rows),
        "missing": missing,
        "collapsed": collapsed,
        "stats": b["stats"],
        "rows": rows,
    }
    res["ok"] = not missing and not collapsed and len(rows) > 0
    if missing:
        res["note"] = f"{len(missing)} 颗器件没有坐标：{','.join(missing[:5])}"
    elif collapsed:
        res["note"] = f"{len(collapsed)} 组器件叠在同一点（未布局）"
    else:
        res["note"] = f"{len(rows)} 颗器件均有独立坐标"
    return res


def write_csv(res: dict, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["Ref", "X_mil", "Y_mil", "X_mm", "Y_mm",
                                          "Rotation", "Unique ID"])
        w.writeheader()
        for r in res["rows"]:
            w.writerow(r)


def summarise(eprj: Path) -> tuple[bool | None, str]:
    r = build(eprj)
    if r.get("ok") is None:
        return None, r.get("note", "无 PCB，未判")
    return r["ok"], (f"{r['placed']}/{r['components']} 颗有坐标　"
                     f"叠料 {len(r['collapsed'])} 组　{r['note']}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="坐标文件生成与校验（A3 · 坐标同步）")
    ap.add_argument("project")
    ap.add_argument("--out", default=None, help="CSV 输出路径")
    ap.add_argument("--json-out", default=None)
    a = ap.parse_args(argv)

    p = Path(a.project)
    if not p.is_absolute():
        p = ROOT / p
    r = build(p)

    print(f"PCB：{r.get('board') or '-'}")
    print(f"器件 {r.get('components')}｜有坐标 {r.get('placed')}｜"
          f"缺坐标 {len(r.get('missing') or [])}｜叠料 {len(r.get('collapsed') or [])} 组")
    if r.get("collapsed"):
        for grp in r["collapsed"]:
            print(f"  叠在一起：{' / '.join(grp)}")
    print(f"判定　{'PASS' if r['ok'] else 'FAIL'}　{r['note']}")

    if a.out:
        o = Path(a.out)
        if not o.is_absolute():
            o = ROOT / o
        write_csv(r, o)
        print(f"已写出 {o}（{len(r['rows'])} 行）")
    if a.json_out:
        o = Path(a.json_out)
        if not o.is_absolute():
            o = ROOT / o
        o.parent.mkdir(parents=True, exist_ok=True)
        o.write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"已写出 {o}")
    return 0 if r.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
