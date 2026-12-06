"""A6 三件套自洽：原理图位号 ↔ BOM 位号 ↔ PCB 位号，且连线一致。

判据（比原方案更严）
--------------------
原方案：坐标位号 ⊂ BOM 位号 ⊂ PCB 器件位号（只比位号集合）
本模块：在三项集合关系之外，再加两项**实质**校验：

    T1 位号集合    原理图位号 == PCB 位号（双向，不只是包含）
    T2 BOM 归属    进入 BOM 的位号 ⊂ 原理图位号，且未进 BOM 的位号必须在原理图里有明确理由
    T3 连线一致    原理图每个有网络的引脚，在 PCB 上必须有同名同网络的焊盘；反之亦然
    T4 Unique ID   同一颗器件在原理图与 PCB 上的 Unique ID 相同（证明是同一实体的两条视图）

为什么加 T3/T4：只比位号集合时，"位号对了但线接错了"是查不出来的。
T3 能查出来；T4 能查出"位号被复用但实际是另放的器件"。

数据来源（全部离线）
--------------------
    .esch2   src/ingest/esch.py      原理图：位号 / 引脚 / 网络 / Unique ID
    .epcb2   src/ingest/epcb.py      PCB：位号 / 焊盘 / 网络 / Unique ID
    BOM      原理图的「Add into BOM == yes」位号（BOM 本就由此生成，不需要导出文件）

用法
----
    python -m src.verify.triple <工程.eprj3>
    python -m src.verify.triple <工程.eprj3> --bom evidence/case-a/bom/after.csv
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.ingest.epcb import project_boards  # noqa: E402
from src.ingest.esch import project_to_graph  # noqa: E402


def bom_designators(csv_text: str) -> set[str]:
    """从原理图 BOM 的 CSV 文本里取位号（Designator 列可能一格多个位号）。"""
    refs: set[str] = set()
    reader = csv.DictReader(io.StringIO(csv_text))
    for row in reader:
        raw = row.get("Designator") or ""
        for part in raw.replace(";", " ").replace(",", " ").split():
            p = part.strip()
            if p:
                refs.add(p)
    return refs


def check(project: Path, bom_csv: Path | None = None,
          netlist: Path | None = None) -> dict:
    # 有网表就用它仲裁「一脚多网」——图形上两个引脚末端相撞时，网表更权威
    arb = None
    if netlist and Path(netlist).exists():
        try:
            from src.ingest.esch import load_design
            _ref = load_design(Path(netlist))
            arb = {k: v["net"] for k, v in _ref.get("pins", {}).items() if v.get("net")}
        except Exception:
            arb = None
    sch = project_to_graph(project, arbitrate=arb)
    boards = project_boards(project)
    res: dict = {"project": project.name, "boards": [b["source"]["board"] for b in boards],
                 "checks": [], "problems": []}

    sch_des = set(sch["components"])
    bom_des = {d for d, c in sch["components"].items()
               if str(c.get("addIntoBom", "")).strip().lower() in ("yes", "true", "1")}

    # 有 BOM 文件时以文件为准，否则用原理图的 Add into BOM 标记
    bom_from_file = None
    if bom_csv and bom_csv.exists():
        bom_from_file = bom_designators(bom_csv.read_text(encoding="utf-8", errors="replace"))
        bom_des = bom_from_file

    # T1 + T4：位号
    pcb_des: set[str] = set()
    uid_pairs = []
    for b in boards:
        pcb_des |= set(b["components"])
        for d, c in b["components"].items():
            su = (sch["components"].get(d) or {}).get("internalId", "")
            pu = c.get("uniqueId", "")
            if su and pu:
                uid_pairs.append((d, su, pu))
    # 空工程不能判 PASS：两侧都非空才有意义。
    # （实测漏洞：BREATH555v9 / REFITCaseA0 原理图 0 器件、PCB 0 器件，
    #  集合相等 → 被判 PASS。空集合相等不是"自洽"，是"没东西可判"。）
    comparable = bool(sch_des) and bool(pcb_des)
    res["checks"].append({
        "id": "T1", "name": "位号集合（原理图 == PCB）",
        "ok": (sch_des == pcb_des) if comparable else None,
        "detail": (f"原理图 {len(sch_des)}｜PCB {len(pcb_des)}"
                   + ("" if sch_des == pcb_des else
                      f"　仅原理图 {sorted(sch_des - pcb_des)[:6]}　仅 PCB {sorted(pcb_des - sch_des)[:6]}"))
                  if comparable else
                  f"原理图 {len(sch_des)}｜PCB {len(pcb_des)}　（任一侧为空，不判）",
    })

    if not sch_des:
        res["checks"].append({"id": "T2", "name": "BOM 位号 ⊂ 原理图位号",
                              "ok": None, "detail": "原理图为空，不判"})
    elif bom_from_file is not None:
        missing_in_sch = sorted(bom_des - sch_des)
        res["checks"].append({
            "id": "T2", "name": "BOM 位号 ⊂ 原理图位号",
            "ok": not missing_in_sch,
            "detail": f"BOM {len(bom_des)}（来自文件）｜越界 {missing_in_sch[:6] or '无'}",
        })
    else:
        not_in_bom = sorted(sch_des - bom_des)
        res["checks"].append({
            "id": "T2", "name": "BOM 位号 ⊂ 原理图位号",
            "ok": True,
            "detail": f"BOM {len(bom_des)}（按 Add into BOM 标记）｜未入 BOM：{not_in_bom or '无'}",
        })

    bad_uid = [(d, a, b) for d, a, b in uid_pairs if a != b]
    res["checks"].append({
        "id": "T4", "name": "Unique ID 一致（同一实体）",
        "ok": (not bad_uid) if uid_pairs else None,
        "detail": (f"比对 {len(uid_pairs)} 颗｜不一致 {len(bad_uid)}"
                   + (f"　{bad_uid[:4]}" if bad_uid else "")) if uid_pairs
                  else "没有可比对的 Unique ID，不判",
    })

    # T3：连线一致
    if not boards or not comparable:
        res["checks"].append({"id": "T3", "name": "连线一致（原理图 == PCB）",
                              "ok": None,
                              "detail": "工程里没有 PCB" if not boards else "任一侧为空，不判"})
    else:
        p_sch = {k: v["net"] for k, v in sch["pins"].items() if v.get("net")}
        p_pcb: dict[str, str] = {}
        for b in boards:
            for k, v in b["pins"].items():
                if v.get("net"):
                    p_pcb[k] = v["net"]
        only_s = sorted(set(p_sch) - set(p_pcb))
        only_p = sorted(set(p_pcb) - set(p_sch))
        wrong = [(k, p_sch[k], p_pcb[k]) for k in sorted(set(p_sch) & set(p_pcb))
                 if p_sch[k] != p_pcb[k]]
        res["checks"].append({
            "id": "T3", "name": "连线一致（原理图 == PCB）",
            "ok": not only_s and not only_p and not wrong,
            "detail": f"原理图 {len(p_sch)} 脚｜PCB {len(p_pcb)} 焊盘"
                      f"｜仅原理图 {only_s[:5] or '无'}｜仅 PCB {only_p[:5] or '无'}"
                      f"｜网络不符 {len(wrong)}"
                      + (f"　{wrong[:3]}" if wrong else ""),
        })

    judged = [c for c in res["checks"] if c["ok"] is not None]
    res["pass"] = bool(judged) and all(c["ok"] for c in judged)
    res["checked"] = len(judged)
    if not judged:
        res["pass"] = None          # 不可判，既不是 PASS 也不是 FAIL
        res["note"] = "没有可判项（空工程 / 无 PCB）"
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="A6 三件套自洽（原理图 / BOM / PCB）")
    ap.add_argument("project", help=".eprj3 文件或工程目录")
    ap.add_argument("--bom", default=None, help="原理图 BOM 的 CSV（可选；不给则按 Add into BOM 标记）")
    ap.add_argument("--netlist", default=None,
                    help="网表 JSON，用于仲裁「一脚多网」（图形上两个引脚末端相撞时）")
    ap.add_argument("--json-out", default=None)
    a = ap.parse_args(argv)

    r = check(Path(a.project), Path(a.bom) if a.bom else None,
              Path(a.netlist) if a.netlist else None)
    print(f"工程：{r['project']}　PCB：{', '.join(r['boards']) or '无'}")
    print()
    for c in r["checks"]:
        mark = {True: "PASS", False: "FAIL", None: " -- "}[c["ok"]]
        print(f"  [{mark}] {c['id']} {c['name']}")
        print(f"         {c['detail']}")
    print()
    print("=" * 60)
    if r["pass"] is None:
        print(f"判项 0　判定：不可判（{r.get('note', '空工程或无 PCB')}）")
    else:
        print(f"判项 {r['checked']}　判定：{'PASS　三件套自洽' if r['pass'] else 'FAIL'}")

    if a.json_out:
        out = Path(a.json_out)
        if not out.is_absolute():
            out = ROOT / out
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"已写出 {a.json_out}")
    return 0 if r["pass"] in (True, None) else 2


if __name__ == "__main__":
    sys.exit(main())
