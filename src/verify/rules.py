"""把设计规则从工程文件里读出来。

之前草稿一直用「8 mil 线宽 / 8 mil 间距」——那是**我们自己假设的**，文档里也一直这么写。
实测发现规则就写在 `.epcb2` 里（`RULE` 记录）：

    RULE / SAFE / safeClearance      ruleState=DEFAULT   safeSpacing.content[0] = [[6], [6,6], ...]
    RULE / TRACK / trackWidth        stroMin 5 / stroDef 10 / stroMax 100
    RULE / RADIUS / viaSize          minRadius 9.8425 / defRadius 12.0079（半径）
    RULE / OTHER / otherClearance    holeClearance 11.8

数值单位是 mil（0.25 mm = 9.8425，对得上），虽然字段里写着 `"unit":"mm"` —— 不另做换算。

只认 `ruleState == "DEFAULT"` 的那一份：文件里还有 `NORMAL` / `0` 的副本，
那是 2 oz 铜厚等替代规则，拿来当默认规则会算错。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.ingest.epcb import split_records  # noqa: E402


def _default_rule(path: Path, rule_id: str) -> dict | None:
    """取某个规则在 DEFAULT 状态下的 context。"""
    for _dt, _du, t, h, b in split_records(path):
        if t != "RULE" or not isinstance(b, dict):
            continue
        rid = str((h or {}).get("id") or b.get("id") or "")
        if rule_id not in rid:
            continue
        if str(b.get("ruleState")) != "DEFAULT":
            continue
        return b.get("ruleContext") or {}
    return None


def read_rules(pcb_path: str | Path) -> dict:
    """读一块板的默认设计规则。读不到就返回 {} —— 调用方要明说「未采集」。"""
    p = Path(pcb_path)
    if not p.is_file():
        return {}
    out: dict = {"source": str(p)}
    cu = _default_rule(p, "safeClearance")
    if cu:
        m = (cu.get("safeSpacing") or [{}])[0].get("content") or []
        # content 是个下三角矩阵：第一行第一列 = 最普通的「铜到铜」间距
        try:
            out["clearance"] = float(m[0][0])
        except (IndexError, TypeError, ValueError):
            pass
    tw = _default_rule(p, "trackWidth")
    if tw:
        tr = ((tw.get("track") or {}).get("content") or [{}])[0]
        for k, key in (("trackMin", "stroMin"), ("trackDef", "stroDef"), ("trackMax", "stroMax")):
            if tr.get(key) is not None:
                out[k] = float(tr[key])
    vr = _default_rule(p, "viaSize")
    if vr:
        for k in ("minRadius", "defRadius"):
            if vr.get(k) is not None:
                out[k] = float(vr[k])
    oc = _default_rule(p, "otherClearance")
    if oc and oc.get("holeClearance") is not None:
        out["holeClearance"] = float(oc["holeClearance"])
    # 只留下真的读到的量；一个都没读到就当作没有规则
    if not any(k in out for k in ("clearance", "trackDef", "clearance")):
        return {}
    return out


def summary(r: dict) -> str:
    if not r:
        return "设计规则：未采集（工程文件里没有规则记录）"
    bits = []
    if "clearance" in r:
        bits.append(f"间距 {r['clearance']:g} mil")
    if "trackMin" in r or "trackDef" in r:
        bits.append(f"线宽 {r.get('trackMin', '?')}/{r.get('trackDef', '?')} mil（最小/默认）")
    if "defRadius" in r:
        bits.append(f"过孔默认 Ø{r['defRadius'] * 2:.1f} mil")
    return "设计规则（工程文件）：" + "，".join(bits)


if __name__ == "__main__":
    for arg in sys.argv[1:]:
        print(summary(read_rules(arg)))
