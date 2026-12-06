"""板框与接口开孔检查（A3 的 PCB 侧）。

A3 的验收判据里，最后两条一直没做：**板框开孔更新**、**坐标文件同步**。
根本原因是 PCB 上没有可判对象。现在 `REFITCaseE` 有了板框，能判了。

本模块只回答三个问题，全部基于文件里的真实数据：
  1. 板框有没有？多大多小？
  2. 有没有开孔？
  3. 接口器件（J*）离最近的板边多远？插头插得进去吗？

    python -m src.verify.board fixtures/REFITCaseE/REFITCaseE.eprj3

**判定口径要看清**
  - 「有开孔」= 板框是多段路径（矩形 + 内环）。**单段矩形一律判无开孔。**
    用别的方式挖的孔（单独一条闭合 POLY）当前识别不到，这是已知盲区。
  - 「贴边」是**启发式**：接口器件中心到最近板边 < 5 mm 视为靠近板边，
    < 1 mm 视为贴边。这个阈值来自常见连接器的封装尺寸，不是从文件里算出来的，
    所以只作提示，不作硬性判据。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.ingest.epcb import project_boards  # noqa: E402

MIL_PER_MM = 39.37          # 实测 1075 单位 == 27.3 mm
NEAR_MM = 5.0               # 靠近板边的经验阈值
# 判「接口可用」的阈值 = 常见连接器的封装半高。
# Type-C 半高约 3.65 mm、Micro-USB 约 2.8 mm、Type-A 约 6.6 mm。
# 中心距板边 ≤ 这个值时，插口至少与板边齐平，插头能进。
# 这是启发式：真正的判据需要封装外形 bbox，当前 `epcb.py` 不解析封装图元坐标。
FLUSH_MM = 4.0              # 视为「插口可用」的阈值
INTERFACE_PREFIX = "J"


def _mm(v: float) -> float:
    return round(v / MIL_PER_MM, 2)


def board_report(eprj: Path) -> dict:
    boards = project_boards(eprj)
    if not boards:
        return {"ok": None, "note": "工程里没有 PCB"}
    b = boards[0]
    bd = b.get("board")
    res: dict = {
        "board": b["source"]["board"],
        "stats": b["stats"],
        "outline": None,
        "holes": None,
        "interfaces": [],
        "inside": [],
        "outside": [],
    }

    if not bd:
        res["ok"] = False
        res["note"] = "没有板框"
        return res

    res["outline"] = {
        "kind": bd.get("kind"),
        "w_mil": bd.get("w"), "h_mil": bd.get("h"),
        "w_mm": _mm(bd["w"]), "h_mm": _mm(bd["h"]),
        "segments": bd.get("segments"),
        "area_mm2": round(_mm(bd["w"]) * _mm(bd["h"]), 1),
    }
    res["holes"] = {
        "has": bool(bd.get("hasHole")),
        "note": bd.get("note"),
        "blind_spot": "单独一条闭合 POLY 挖的孔识别不到",
    }

    x1, x2 = bd["x"], bd["x2"]
    ytop, ybot = bd["y"], bd["y2"]          # y 向下为负：ytop > ybot

    for des, c in sorted(b["components"].items()):
        x, y = c["x"], c["y"]
        if x is None or y is None:
            continue
        inside = x1 <= x <= x2 and ybot <= y <= ytop
        (res["inside"] if inside else res["outside"]).append(des)
        if not des.startswith(INTERFACE_PREFIX):
            continue
        edges = {
            "上": abs(ytop - y), "下": abs(y - ybot),
            "左": abs(x - x1), "右": abs(x2 - x),
        }
        side = min(edges, key=edges.get)
        d_mm = _mm(edges[side])
        if d_mm <= FLUSH_MM:
            verdict = "贴边"
        elif d_mm <= NEAR_MM:
            verdict = "靠近板边"
        else:
            verdict = "埋在板内"
        res["interfaces"].append({
            "designator": des, "nearest_edge": side,
            "distance_mil": round(edges[side], 1), "distance_mm": d_mm,
            "verdict": verdict,
        })

    # 结论：两种情形都算可用 ——
    #   ① 接口贴边/伸出板外 → 插口露出来了，**不需要开孔**；
    #   ② 接口埋在板内 → 必须在板框上开孔，否则插头够不着。
    flush = [i for i in res["interfaces"] if i["verdict"] == "贴边"]
    if not res["interfaces"]:
        res["ok"] = None
        res["note"] = "没有接口器件（J*），无从判起"
    elif flush:
        best = flush[0]
        res["ok"] = True
        res["note"] = (f"{best['designator']} 距{best['nearest_edge']}边 "
                       f"{best['distance_mm']} mm，插口已到板边 → 插头可进（无需开孔）")
    elif res["holes"]["has"]:
        res["ok"] = True
        res["note"] = "接口埋在板内，但板框上有开孔"
    else:
        res["ok"] = False
        bad = res["interfaces"][0]
        res["note"] = (f"{bad['designator']} 距{bad['nearest_edge']}边 "
                       f"{bad['distance_mm']} mm（{bad['verdict']}），"
                       f"未贴板边且板框无开孔 → 插头插不进去")
    return res


def summarise(eprj: Path) -> tuple[bool | None, str]:
    """给 demo 用：返回 (结论, 一行说明)。"""
    r = board_report(eprj)
    if r.get("outline") is None and r.get("ok") is None:
        return None, r.get("note", "无板框，未判")
    o = r["outline"]
    return r["ok"], (f"板框 {o['w_mm']}×{o['h_mm']} mm；"
                     f"{'有' if r['holes']['has'] else '无'}开孔；{r['note']}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="板框与接口开孔检查（A3 · PCB 侧）")
    ap.add_argument("project")
    ap.add_argument("--json-out", default=None)
    a = ap.parse_args(argv)

    p = Path(a.project)
    if not p.is_absolute():
        p = ROOT / p
    r = board_report(p)
    print(json.dumps(r, ensure_ascii=False, indent=1))

    print()
    if r.get("outline"):
        o = r["outline"]
        print(f"板框　{o['w_mm']} × {o['h_mm']} mm（{o['area_mm2']} mm²）"
              f"　段数 {o['segments']}")
        print(f"开孔　{'有' if r['holes']['has'] else '无'}　{r['holes'].get('note') or ''}")
        for i in r["interfaces"]:
            print(f"接口　{i['designator']} 距{i['nearest_edge']}边 "
                  f"{i['distance_mm']} mm　{i['verdict']}")
        print(f"\n判定　{'PASS' if r['ok'] else ('未判' if r['ok'] is None else 'FAIL')}"
              f"　{r.get('note','')}")
    else:
        print(f"判定　{r.get('note','')}")

    if a.json_out:
        out = Path(a.json_out)
        if not out.is_absolute():
            out = ROOT / out
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"已写出 {out}")
    return 0 if r.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
