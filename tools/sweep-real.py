#!/usr/bin/env python
"""批量扫真实工程：只读、不改任何文件，把「真工程上到底什么样」跑成一张表。

    python tools/sweep-real.py                       # 扫 samples/ + 本机 LCEDA 工程目录
    python tools/sweep-real.py --root <目录> ...     # 只扫指定目录
    python tools/sweep-real.py --json build/rw.json --md build/rw.md

为什么要这个脚本：`docs/real-world/` 里的数字必须能重跑出来。
手敲几个数字写进文档，等于把文档变成一张过期的照片。

扫的是**工程文件**，不是板子。脚本不会告诉你板子焊出来能不能用 ——
它只知道文件里写了什么，以及我们对那些字做了什么判断。
"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.health import inspect as health_mod          # noqa: E402
from src.ingest.esch import load_design                # noqa: E402


def _project_of(d: Path) -> Path | None:
    """目录 → 可读的工程入口。

    文件夹工程：`<dir>/*.eprj3` 且旁边有 `sch/*/*.esch2`。
    `samples/` 下套了两层（`<dir>/board/rev3-4layer`），所以最多往下找三层。
    单文件桩：`.eprj3` 只有几百字节、没有 sch/ —— 那不是工程，只是壳子。
    """
    cands = [d, *(p for p in d.rglob("*") if p.is_dir()
                  and not any(x.startswith(".") for x in p.relative_to(d).parts)
                  and len(p.relative_to(d).parts) <= 3)]
    for base in cands:
        eprjs = sorted(base.glob("*.eprj3"))
        if eprjs and sorted(base.glob("sch/*/*.esch2")):
            return eprjs[0]
    return None


def _pcb_of(d: Path) -> list[Path]:
    return sorted(d.glob("pcb/*.epcb2"))


def one(d: Path) -> dict:
    """扫一个工程目录。任何一步失败都记进结果，不抛。"""
    row: dict = {"name": d.name, "status": "ok"}
    eprj = _project_of(d)
    if eprj is None:
        row["status"] = "无原理图（单文件壳或空目录）"
        row["bytes"] = sum(f.stat().st_size for f in d.rglob("*") if f.is_file())
        return row

    base = eprj.parent
    row["sizeKB"] = sum(f.stat().st_size for f in base.rglob("*") if f.is_file()) // 1024
    row["sheets"] = len(sorted(base.glob("sch/*/*.esch2")))
    row["pcb"] = len(_pcb_of(base))

    try:
        g = load_design(eprj)
    except Exception as e:                                  # noqa: BLE001
        row["status"] = f"读工程失败：{type(e).__name__}: {e}"
        return row

    comps = g.get("components") or {}
    pins = g.get("pins") or {}
    nets = g.get("nets") or {}
    row["devices"] = len(comps)
    row["pins"] = len(pins)
    row["nets"] = len(nets)
    row["problems"] = len(g.get("problems") or [])

    # 0 器件有两种完全不同的原因：真的没有器件（符号模板页），或者我们没读懂。
    # 混着报「0」等于把「读不懂」伪装成「空工程」。
    if not comps:
        row["status"] = "原理图里没有器件记录（符号模板页？）"

    # 器件类型分布：只记前几类，避免表里塞满长串
    pref: dict[str, int] = {}
    for des in comps:
        p = "".join(ch for ch in des if ch.isalpha()) or "?"
        pref[p] = pref.get(p, 0) + 1
    row["kinds"] = dict(sorted(pref.items(), key=lambda kv: -kv[1])[:6])

    # 电气体检：老规矩，rails 从网络名推
    try:
        rails = health_mod.infer_rails(list(nets))
        res = health_mod.inspect(g, rails)
        row["health"] = res.get("summary") or {}
        row["health_rules"] = sorted({f["rule"] for f in (res.get("findings") or [])})
    except Exception as e:                                  # noqa: BLE001
        row["health"] = f"体检失败：{type(e).__name__}: {e}"

    # 连通性：需要 PCB。没有 PCB 就写「无」，不猜
    if row["pcb"]:
        try:
            from src.verify.connectivity import analyse
            a = analyse(eprj)
            row["conn"] = {
                "nets": a.get("nets_checked"),
                "broken": a.get("nets_broken"),
                "undecided": len(a.get("undecided") or []),
                "layers": len(a.get("layers") or []),
                "vias": a.get("vias"),
                "pours": a.get("pours"),
                "segs": a.get("track_segments"),
                "ok": a.get("ok"),
                "note": a.get("note"),
            }
        except Exception as e:                              # noqa: BLE001
            row["conn"] = f"连通性算不了：{type(e).__name__}: {e}"
    else:
        row["conn"] = "无 PCB"
    return row


def sweep(roots: list[Path]) -> list[dict]:
    rows: list[dict] = []
    for root in roots:
        if not root.exists():
            rows.append({"name": str(root), "status": "目录不存在"})
            continue
        for d in sorted(root.iterdir()):
            if not d.is_dir() or d.name.startswith("."):
                continue
            try:
                rows.append(one(d))
            except Exception:                                  # noqa: BLE001
                rows.append({"name": d.name, "status": "扫描崩了",
                             "trace": traceback.format_exc(limit=2)})
    return rows


def to_md(rows: list[dict]) -> str:
    head = ("| 工程 | 器件 | 网络 | 引脚 | 体检 error/warn | 连通 断路/网络 | 层/过孔/铜皮 | 备注 |\n"
            "|---|---|---|---|---|---|---|---|\n")
    body = []
    for r in rows:
        if r.get("status") != "ok":
            body.append(f"| `{r['name']}` | — | — | — | — | — | — | {r['status']} |")
            continue
        h = r.get("health") or {}
        hs = f"{h.get('error', 0)} / {h.get('warn', 0)}" if isinstance(h, dict) else "—"
        c = r.get("conn")
        if isinstance(c, dict):
            if c.get("ok") is None and not c.get("segs"):
                cs = "未布线"
            else:
                cs = f"{c.get('broken')}/{c.get('nets')}"
            xs = f"{c.get('layers')} / {c.get('vias')} / {c.get('pours')}"
            note = c.get("note") or ""
        else:
            cs, xs, note = str(c), "—", ""
        body.append(f"| `{r['name']}` | {r.get('devices')} | {r.get('nets')} | "
                    f"{r.get('pins')} | {hs} | {cs} | {xs} | {note} |")
    return head + "\n".join(body) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="批量扫真实工程（只读）")
    ap.add_argument("--root", action="append", default=None,
                    help="工程目录，可给多个；默认 samples/ 与本机 LCEDA 工程目录")
    ap.add_argument("--json", default="build/realworld.json")
    ap.add_argument("--md", default=None, help="额外写一份 markdown 表")
    args = ap.parse_args(argv)

    roots = args.root
    if not roots:
        roots = [str(ROOT / "samples")]
        home = Path.home() / "Documents" / "LCEDA-Pro" / "projects"
        if home.exists():
            roots.append(str(home))

    rows = sweep([Path(x) for x in roots])
    ok = [r for r in rows if r.get("status") == "ok"]

    out = Path(args.json)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"roots": [str(r) for r in roots], "rows": rows},
                              ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"扫了 {len(rows)} 个目录，读到 {len(ok)} 个工程")
    print(f"{'工程':26s} {'器件':>4s} {'网络':>4s} {'引脚':>5s} {'体检':>9s} {'连通':>9s}")
    for r in rows:
        if r.get("status") != "ok":
            print(f"{r['name'][:24]:26s} {r['status']}")
            continue
        h = r.get("health") or {}
        hs = f"{h.get('error',0)}/{h.get('warn',0)}" if isinstance(h, dict) else "—"
        c = r.get("conn")
        if isinstance(c, dict):
            cs = ("未布线" if c.get("ok") is None and not c.get("segs")
                  else f"{c.get('broken')}/{c.get('nets')}")
        else:
            cs = "—"
        print(f"{r['name'][:24]:26s} {r['devices']:4d} {r['nets']:4d} "
              f"{r['pins']:5d} {hs:>9s} {cs:>9s}")
    print(f"\n明细写到 {out}")
    if args.md:
        Path(args.md).write_text(to_md(rows), encoding="utf-8")
        print(f"表格写到 {args.md}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
