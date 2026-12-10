"""python -m src.agent —— 一句话改版

用法：
    python -m src.agent "把 U1 换成 GD32E230C8T6" --project <工程目录>
    python -m src.agent "检查一下这块板" --project <工程目录>
    python -m src.agent --project <工程目录> --designator U1 --target GD32E230C8T6

退出码：0 GO　1 HOLD　2 REFUSE　3 缺信息　4 读不到工程
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.agent import pipeline  # noqa: E402
from src.agent import report as report_mod  # noqa: E402

RC = {"GO": 0, "HOLD": 1, "REFUSE": 2, "NEED_INFO": 3, "ERROR": 4}


def _brief(run) -> str:
    """会话模式里的短回执：结论 + 前几条理由 + 承接说明。

    过程（几十步推演）不逐条刷屏 —— 那是 RUN.md 的活。会话里人只想知道
    「这句成了没有、改的是不是我要的那批」。
    """
    lines = [f"{run.verdict}　{(run.verdict_why or [''])[0]}"]
    for w in (run.verdict_why or [])[1:4]:
        lines.append("　· " + w)
    sv = getattr(run, "system_verdict", "") or run.verdict
    if sv != run.verdict:
        # 硬件 GO、整机 HOLD：只有一句「GO」会让人误以为能直接打样出货
        lines = [f"硬件 {run.verdict}　整机 {sv}",
                 "　· " + (run.verdict_why or [""])[0]]
        for w in (run.verdict_why or [])[1:3]:
            lines.append("　· " + w)
        for w in (getattr(run, "system_why", []) or [])[:1]:
            lines.append("　· " + w)
    car = run.ctx.get("carried") or {}
    if car.get("targets"):
        how = {"add": "并入新点的", "drop": "剔除点名的"}.get(car.get("mode"), "沿用")
        lines.append(f"　承接上一句（{car.get('text') or ''}）的 {car.get('count')} 颗，"
                     f"{how} → 这一句 {len(car['targets'])} 颗")
    elif car.get("mode") in ("coarse", "gone"):
        lines.append("　（上一批不能承接，原因见上）")
    return "\n".join(lines)


def _emit_brief(wb: dict) -> str:
    """写回结果的短回执：落到哪、改了什么、四层核对结果、卡在哪。"""
    if not wb.get("dest"):
        return "没写副本：" + "；".join(wb.get("issues") or ["—"])
    head = f"副本工程　{wb['dest']}" + ("　回读核对通过" if wb.get("ok")
                                       else "　**核对未通过**（见下）")
    out = [head]
    for v in (wb.get("values") or [])[:6]:
        out.append(f"　改值 {v['designator']}：{v['from'] or '（空）'} → {v['to']}（料号待选）")
    for r in (wb.get("removals") or [])[:6]:
        out.append(f"　删除 {r['designator']}：原理图 {r['schLines'] or 0} 行 / "
                   f"PCB {r['pcbLines'] or 0} 行")
    c = wb.get("checks") or {}
    ln = (c.get("lines") or {})
    sem = (c.get("semantic") or {})
    pcb = (c.get("pcb") or {})
    out.append(f"　核对：原工程未动 {c.get('sourceUntouched')}　"
               f"文件级 {ln.get('ok')}　语义 {sem.get('ok')}　PCB {pcb.get('ok')}")
    ct = wb.get("counts") or {}
    out.append(f"　文件级：改 {ct.get('changed')} 行、删 {ct.get('removed')} 行、"
               f"增 {ct.get('added')} 行")
    for i in (wb.get("issues") or [])[:5]:
        out.append("　! " + str(i))
    out.append(f"　变更单 {Path(wb['dest']) / 'REFIT-CHANGES.md'}")
    return "\n".join(out)


def _chat(a, first: str = "") -> int:
    from src.agent.session import Session

    sess = Session()
    print(f"会话模式　工程 {a.project}")
    print("一句一句说。可以接着说「这几颗都改成 2.2uF」「这几颗去掉 C3」。")
    print("clear 开新会话，空行退出。\n")

    rc = 0
    pending = first
    while True:
        if pending:
            line, pending = pending, ""
        else:
            try:
                line = input("改 > ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
        if not line:
            break
        if line in ("clear", "reset", "新会话"):
            sess.reset()
            print("已开新会话\n")
            continue
        if line in ("q", "quit", "exit"):
            break

        run = pipeline.run(line, a.project, db_path=a.db, pins_file=a.pins_file,
                           assume_same=a.assume_same_pinout, lcsc=a.lcsc, live=a.live,
                           session=sess)
        print(_brief(run))
        rc = RC.get(getattr(run, "system_verdict", "") or run.verdict, 4)
        if not a.no_write:
            d = report_mod.write_artifacts(run, Path(a.out))
            print(f"　产物 {d}")
        print()
    return rc


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m src.agent",
        description="说一句话，推演这次改版能不能做、要怎么改、改完会不会坏",
    )
    ap.add_argument("text", nargs="*", help="一句话，例如：把 U1 换成 GD32E230C8T6")
    ap.add_argument("-p", "--project", required=True, help=".eprj3 工程目录")
    ap.add_argument("--designator", default=None, help="位号（替代从一句话里认）")
    ap.add_argument("--target", default=None, help="目标型号（替代从一句话里认）")
    ap.add_argument("--db", default=None, help="型号引脚库 JSON（默认 evidence/case-b/mcus.json）")
    ap.add_argument("--pins-file", default=None,
                    help="目标型号的引脚表（CSV「脚号,脚名」或 JSON），库里没有时用")
    ap.add_argument("--lcsc", default=None,
                    help="目标型号立创编号，客户端开着时现场取引脚表并缓存")
    ap.add_argument("--assume-same-pinout", action="store_true",
                    help="你自己确认目标与源脚位一一对应（不核验，结论降为 HOLD）")
    ap.add_argument("--live", action="store_true", help="允许连 EDA 客户端取引脚表")
    ap.add_argument("--out", default=str(ROOT / "runs"), help="产物目录")
    ap.add_argument("--json", action="store_true", help="只输出 JSON")
    ap.add_argument("--no-write", action="store_true", help="不写产物，只看结论")
    ap.add_argument("--emit-copy", default=None, metavar="DIR",
                    help="把这次改动落到**副本工程** DIR（原工程只读）；改值/删除已支持")
    ap.add_argument("--emit-hold", action="store_true",
                    help="判定为 HOLD 时也写副本（等于你签字确认「我看过了，改吧」）")
    ap.add_argument("--emit-force", action="store_true",
                    help="DIR 已存在且是本工具生成的副本时覆盖它")
    ap.add_argument("--chat", action="store_true",
                    help="会话模式：一句接一句地说，可以承接「这几颗」「刚才那批」")
    a = ap.parse_args(argv)

    text = " ".join(a.text).strip()

    if a.chat and a.emit_copy:
        ap.error("--chat 是一句看一句，不写副本；要落地用单句 + --emit-copy")

    if a.chat:
        return _chat(a, text)

    if a.designator and a.target:
        text = f"把 {a.designator} 换成 {a.target}"
    elif a.designator and not text:
        text = f"检查 {a.designator}"
    if not text:
        ap.error("给一句话，或用 --designator/--target 指明")

    run = pipeline.run(text, a.project, db_path=a.db,
                       pins_file=a.pins_file, assume_same=a.assume_same_pinout,
                       lcsc=a.lcsc, live=a.live)

    wb = None
    if a.emit_copy:
        from src.emit import writeback as wb_mod
        wb = wb_mod.write_copy(run, a.emit_copy, allow_hold=a.emit_hold,
                              force=a.emit_force)

    if a.json:
        payload = {
            "text": run.text, "verdict": run.verdict,
            "systemVerdict": getattr(run, "system_verdict", "") or run.verdict,
            "systemWhy": list(getattr(run, "system_why", []) or []),
            "why": run.verdict_why,
            "steps": run.steps,
        }
        if wb is not None:
            payload["writeback"] = wb
        print(json.dumps(payload, ensure_ascii=False, indent=1))
    else:
        print(report_mod.render_terminal(run))
        if wb is not None:
            print("\n" + _emit_brief(wb))

    if not a.no_write:
        d = report_mod.write_artifacts(run, Path(a.out))
        if not a.json:
            print(f"\n产物　{d}")

    # 退出码取**整机**判定：脚本拿它决定「能不能继续往下走」，
    # 硬件 GO 但固件要重写时，返回 0 会让流水线以为已经可以打样了。
    return RC.get(getattr(run, "system_verdict", "") or run.verdict, 4)


if __name__ == "__main__":
    raise SystemExit(main())
