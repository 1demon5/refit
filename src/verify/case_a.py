"""Case A 一键自证：换芯不换板。

做三件事，全部可复现、全部二值判定：

  1. 分别从「换芯前」「换芯后」两个工程导出网表（走真实 EDA CLI，不读缓存文件）
  2. 各自构建「器件—网络—引脚」语义图
  3. 逐网络比对成员集合，只允许 U3 的料号与引脚名变化

用法：
    python -m src.verify.case_a                     # 用默认两个工程路径
    python -m src.verify.case_a --before X.eprj3 --after Y.eprj3
    python -m src.verify.case_a --offline           # 不连 EDA，直接比对仓库内已存网表

判据（全部满足才算 PASS）：
    - 两工程器件数相同
    - 网络名集合完全相同
    - 每个网络的引脚成员集合完全相同（零意外差异）
    - 无单引脚网络
    - 目标器件料号不同（证明确实换了）、封装相同（证明确实没换封装）
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.config import project
from src.eda import bridge  # noqa: E402
from src.ingest.build_graph import build_graph  # noqa: E402

DEFAULT_BEFORE_NAME = "BREATH555v10"
DEFAULT_AFTER_NAME = "REFITCaseA"
EV = ROOT / "evidence" / "case-a"
TARGET = "U3"


def fetch_netlist(project: Path) -> dict:
    sid = bridge.open_project(str(project))
    try:
        r = bridge.invoke(sid, "return { nl: await __EDA__.exportNetlist() };",
                          timeout_ms=240_000, with_prelude=True)
        if not r.get("ok"):
            raise RuntimeError(json.dumps(r.get("error"), ensure_ascii=False)[:300])
        nl = (r["value"] or {}).get("nl") or ""
        if len(nl) < 1000:
            raise RuntimeError(f"网表为空或过短（{len(nl)} 字符）")
        return json.loads(nl)
    finally:
        bridge.close_session(sid)


def net_sig(graph: dict) -> dict[str, frozenset[str]]:
    return {
        name: frozenset(f"{c['designator']}.{c['pinNumber']}" for c in conns)
        for name, conns in graph["nets"].items()
    }


def run(before_netlist: dict, after_netlist: dict) -> tuple[bool, list[str]]:
    gb, ga = build_graph(before_netlist), build_graph(after_netlist)
    report: list[str] = []
    fails: list[str] = []

    cb, ca = len(gb["components"]), len(ga["components"])
    report.append(f"器件数　　 换芯前 {cb}　换芯后 {ca}")
    if cb != ca:
        fails.append(f"器件数不同（{cb} → {ca}）")

    sb, sa = net_sig(gb), net_sig(ga)
    report.append(f"网络数　　 换芯前 {len(sb)}　换芯后 {len(sa)}")
    if set(sb) != set(sa):
        only_b, only_a = sorted(set(sb) - set(sa)), sorted(set(sa) - set(sb))
        fails.append(f"网络名集合不同：仅前有 {only_b}／仅后有 {only_a}")

    changed = [n for n in sorted(set(sb) & set(sa)) if sb[n] != sa[n]]
    report.append(f"成员有差异的网络　{len(changed)} 个" + (f"：{changed}" if changed else "（无）"))
    if changed:
        for n in changed:
            report.append(f"    {n}: 缺 {sorted(sb[n] - sa[n])} 多 {sorted(sa[n] - sb[n])}")
        fails.append(f"{len(changed)} 个网络的引脚成员发生变化")

    if ga["singlePinNets"]:
        fails.append(f"存在单引脚网络 {list(ga['singlePinNets'])}")

    bmpn = gb["components"].get(TARGET, {})
    ampn = ga["components"].get(TARGET, {})
    report.append("")
    report.append(f"目标器件 {TARGET}")
    report.append(f"    换芯前：{bmpn.get('manufacturerPart')}　LCSC {bmpn.get('supplierPart')}"
                  f"　封装 {bmpn.get('supplierFootprint')}　{bmpn.get('pinCount')} 脚")
    report.append(f"    换芯后：{ampn.get('manufacturerPart')}　LCSC {ampn.get('supplierPart')}"
                  f"　封装 {ampn.get('supplierFootprint')}　{ampn.get('pinCount')} 脚")
    if bmpn.get("supplierPart") == ampn.get("supplierPart"):
        fails.append("目标器件料号没变——没有换芯")
    if bmpn.get("supplierFootprint") != ampn.get("supplierFootprint"):
        fails.append("目标器件封装变了——不是同封装换芯")
    if bmpn.get("pinCount") != ampn.get("pinCount"):
        fails.append("目标器件引脚数变了——封装不兼容")

    # 引脚名差异（允许，但要列出来）
    bp = {p["pinNumber"]: p["pinName"] for p in gb["pins"].values() if p["designator"] == TARGET}
    ap = {p["pinNumber"]: p["pinName"] for p in ga["pins"].values() if p["designator"] == TARGET}
    named = {k: (bp[k], ap[k]) for k in sorted(bp) if bp.get(k) != ap.get(k)}
    report.append(f"    引脚名变化：{named if named else '无'}")

    report.append("")
    report.append(f"未连接引脚（换芯后）：{ga['unconnectedPins']}")
    return (not fails), fails, report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Case A 换芯不换板 自证")
    ap.add_argument("--before", default=None, help="换芯前工程（默认按 DEFAULT_BEFORE_NAME 自动定位）")
    ap.add_argument("--after", default=None, help="换芯后工程（默认按 DEFAULT_AFTER_NAME 自动定位）")
    ap.add_argument("--offline", action="store_true", help="不连 EDA，用仓库内已存网表")
    a = ap.parse_args(argv)

    # 工程名 → 路径（换机器不用改代码，只设 REFIT_PROJECTS）
    if not a.offline:
        a.before = a.before or str(project(DEFAULT_BEFORE_NAME))
        a.after = a.after or str(project(DEFAULT_AFTER_NAME))

    if a.offline:
        nb = json.loads((EV / "netlist_before.raw").read_text(encoding="utf-8"))
        na = json.loads((EV / "netlist_live.raw").read_text(encoding="utf-8"))
        src = "仓库内已存网表"
    else:
        print(f"→ 导出换芯前网表：{a.before}")
        nb = fetch_netlist(Path(a.before))
        print(f"→ 导出换芯后网表：{a.after}")
        na = fetch_netlist(Path(a.after))
        src = "现场从 EDA 导出"

    ok, fails, report = run(nb, na)

    print(f"\n数据来源：{src}\n")
    print("\n".join(report))
    print("\n" + "=" * 52)
    if ok:
        print("判定：PASS　换芯不换板（零意外差异）")
        return 0
    print("判定：FAIL")
    for f in fails:
        print("  · " + f)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
