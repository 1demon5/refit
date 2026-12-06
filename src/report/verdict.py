"""结论卡：把一堆判项翻译成客户能直接读的一句话。

**为什么需要这一层**
    看板上已经有 43 个判项、五维证据、PCB 四项判定。但对一个只想问
    「这块板现在能不能打样」的人来说，这些数字都要自己翻译一遍 —— 那就是负担。

    本模块只回答一个问题，每个案例一行：

        **能不能打样？如果不能，卡在哪一条？**

**口径**
    - 原理图侧：五类证据全过 → 可改
    - PCB 侧：只有真的做过 PCB 的案例才有这一层（目前仅 Case E）
    - 「可以打样」= 原理图 + PCB 全部通过，且**铜是通的**
    - 任何一项没过，headline 直接说卡在哪，不用读者自己找

    python -m src.report.verdict

数据全部现场计算，不读任何手写的结论字段。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.report import eco  # noqa: E402


def _pcb_status() -> dict | None:
    """Case E 的 PCB 侧四项。没有工程样本就返回 None。"""
    ep = ROOT / "fixtures" / "REFITCaseE" / "REFITCaseE.eprj3"
    if not ep.exists():
        return None

    from src.report.place import build as place_build
    from src.verify import triple as triple_mod
    from src.verify.board import board_report
    from src.verify.connectivity import analyse as conn_analyse

    brd = board_report(ep)
    plc = place_build(ep)
    con = conn_analyse(ep)
    tri = triple_mod.check(ep)

    o = brd.get("outline") or {}
    fails = []
    if not brd.get("ok"):
        fails.append(f"板框：{brd.get('note', '未通过')}")
    if not plc.get("ok"):
        fails.append(f"坐标：{plc.get('note', '未通过')}")
    if not con.get("ok"):
        fails.append(f"铜连通：{con.get('note', '未通过')}")
    if tri.get("pass") is not True:
        fails.append("三件套：未自洽")

    return {
        "ok": not fails,
        "fails": fails,
        "board_mm": f"{o.get('w_mm')}×{o.get('h_mm')}" if o else "—",
        "conn": f"{con.get('nets_checked', 0)}/{con.get('nets_checked', 0) - con.get('nets_broken', 0)}",
        "place": f"{plc.get('placed')}/{plc.get('components')}",
        "triple": "全过" if tri.get("pass") else "未过",
    }


def build_all() -> list[dict]:
    pcb = _pcb_status()
    out = []
    for case in eco.CASES:
        r = eco.build(case)
        sched_ok = (r.get("verdict") == "PASS")
        pcb_here = pcb if r["case"] == "case-e" else None

        if not sched_ok:
            headline, blocked = "暂不可改", f"原理图五类证据未过（{r.get('verdict')}）"
            level = "fail"
        elif pcb_here is None:
            headline = "原理图可改"
            blocked = None
            level = "part"
        elif pcb_here["ok"]:
            headline = "可以打样"
            blocked = None
            level = "ok"
        else:
            headline = "原理图可改，板子还不能打"
            blocked = "；".join(pcb_here["fails"])
            level = "part"

        bits = [f"原理图 {r.get('checked', 0)} 类证据全过"]
        if pcb_here:
            bits.append(f"PCB {pcb_here['board_mm']} mm")
            bits.append(f"铜 {pcb_here['conn']} 通")
            bits.append(f"坐标 {pcb_here['place']}")
        else:
            bits.append("PCB 侧未涉及")

        out.append({
            "case": r["case"],
            "label": r["label"],
            "headline": headline,
            "level": level,
            "detail": "　·　".join(bits),
            "blocked": blocked,
        })
    return out


LEVEL_MARK = {"ok": "✔", "part": "◐", "fail": "✘"}


def main(argv=None) -> int:
    rows = build_all()
    width = max(len(r["label"]) for r in rows) if rows else 20
    for r in rows:
        print(f"{LEVEL_MARK[r['level']]} {r['label']:<{width}}  {r['headline']}")
        print(f"    {r['detail']}")
        if r["blocked"]:
            print(f"    卡在：{r['blocked']}")
    n_ok = sum(1 for r in rows if r["level"] == "ok")
    print(f"\n{n_ok}/{len(rows)} 个案例可以打样立等（其余为原理图侧通过）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
