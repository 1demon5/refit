"""DRC 复核：活会话一份、自算一份，两份并列。

C 段判据要的是「副本上 DRC error 0」。可这条判据有个陷阱：
**跑不了 DRC 的时候，空表长得跟「0 条错误」一模一样。**
所以这里把两份来源分开记：

    live  EDA 的 sch_Drc（要客户端 / headless 会话）—— 跑不了就明写「未采集」+ 为什么
    self  自算几何复核（src/verify/geom.py）—— 不靠客户端，按工程文件里的规则量铜间距

两份不是「有一个过就行」，是**互相能推翻**：自称 0 条而自算说 16 条，那就得看；
活会话说 0 条而自算一条都没有，才叫两份对上了。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def _eprj(project: str | Path) -> Path | None:
    p = Path(project)
    if p.is_file() and p.suffix.lower() in (".eprj3", ".eprj2", ".eprj"):
        return p
    if p.is_dir():
        for f in sorted(p.glob("*.eprj*")):
            return f
    return None


def live_drc(project: str | Path, *, timeout: int = 30) -> dict:
    """跑一遍活会话 DRC（原理图）。跑不了返回 status=未采集，不抛错、不返回空表。"""
    proj = _eprj(project)
    if proj is None:
        return {"status": "未采集", "why": "工程里找不到 .eprj3 文件，活会话无从打开"}
    try:
        from src.verify import drc
        from src.eda import bridge
    except Exception as e:  # noqa: BLE001
        return {"status": "未采集", "why": f"DRC 模块不可用：{type(e).__name__}: {e}"}

    # open_project 的超时原本固定 120s；沙箱里 spawn 失败会很快返回，
    # 但真挂住时不该让人等两分钟，这里单独压一下。
    orig_run = bridge.subprocess.run

    def _run(*a, **kw):
        kw.setdefault("timeout", timeout)
        return orig_run(*a, **kw)

    bridge.subprocess.run = _run
    try:
        res = drc.fetch_drc(proj)
    except Exception as e:  # noqa: BLE001
        why = str(e)
        try:
            import json as _json
            for line in reversed(why.splitlines()):
                line = line.strip()
                if line.startswith("{"):
                    d = _json.loads(line)
                    why = (d.get("error") or {}).get("message") or why
                    break
        except Exception:  # noqa: BLE001
            pass
        return {"status": "未采集", "why": why[:200] or type(e).__name__}
    finally:
        bridge.subprocess.run = orig_run
    c = drc.classify(res)
    return {"status": "已采集", "pages": len(res.get("pages") or []),
            "total": c["total"], "errors": len(c["errors"]), "warnings": len(c["warnings"]),
            "byType": c["by_type"]}


def band(project: str | Path, *, with_live: bool = True, clearance: float | None = None) -> dict:
    """两份结果并列的一条记录，直接写进 RUN.md / 变更单。"""
    from src.verify import geom

    self_res = geom.check(project, clearance=clearance)
    out = {"self": self_res,
           "live": live_drc(project) if with_live else {"status": "未采集", "why": "未请求"}}
    if self_res.get("available") and out["live"].get("status") == "已采集":
        agree = (self_res["count"] == 0 and out["live"]["errors"] == 0) or \
                (self_res["count"] > 0 and out["live"]["errors"] > 0)
        out["agree"] = agree
    else:
        out["agree"] = None
    return out


def report(res: dict) -> list[str]:
    from src.verify import geom

    L = ["## DRC 复核（两份并列）", ""]
    lv = res.get("live") or {}
    if lv.get("status") == "已采集":
        L.append(f"- **EDA 活会话 sch_Drc**：{lv['pages']} 页，条目 {lv['total']} 条 "
                 f"（错误 {lv['errors']} / 警告 {lv['warnings']}）")
    else:
        L.append(f"- **EDA 活会话 sch_Drc**：**未采集** —— {lv.get('why') or '原因未知'}")
        L.append("  （未采集不是「没问题」：这一份此刻没有结论）")
    sf = res.get("self") or {}
    if sf.get("available"):
        L.append(f"- **自算几何复核**（{sf['board']}）：按工程规则间距 "
                 f"{sf['clearance']:g} mil 量 {sf['checkedPairs']} 对铜，"
                 f"低于规则 **{sf['count']} 处**，最小实测 {sf['minGapMil']} mil")
        for f in (sf.get("worst") or [])[:5]:
            L.append(f"    - [{f['kind']}] `{f['a']}` ↔ `{f['b']}`（{'/'.join(n or '无网' for n in f['nets'])}）"
                     f" 差 {f['gapMil']} mil")
        if sf["count"] > 5:
            L.append(f"    - 另有 {sf['count'] - 5} 处，明细见 `drc.json`")
    else:
        L.append(f"- **自算几何复核**：**未采集** —— {sf.get('why')}")
    if res.get("agree") is True:
        L.append("- 两份结论**一致**")
    elif res.get("agree") is False:
        L.append("- 两份结论**不一致** —— 以更严的那份为准，先看差在哪")
    L.append("")
    return L
