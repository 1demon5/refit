"""ECO 变更单：把一次改版的四类证据合成一份文档。

四类证据缺一不可，各回答一个问题：

    拓扑  连线有没有被意外改动？          → 网表逐网络比对（Case C 还按计划校验）
    物料  料有没有真的换？                → BOM 位号级比对
    语法  EDA 自己的检查过不过？          → 原理图 DRC 条目对比
    语义  电气裕量有没有被破坏？          → 体检层隐患对比

生成物：`cases/<case>/ECO.md`（给人看）+ `ECO.json`（给程序看）。

未采集的证据会显式标注「未采集」并给出原因，不用空表冒充通过。

用法：
    python -m src.report.eco --case case-a
    python -m src.report.eco --all
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.constraints.ledger import check as check_ledger  # noqa: E402
from src.health.delta import key as find_key  # noqa: E402
from src.ingest.build_graph import build_graph  # noqa: E402
from src.verify.bom import KEY_COLS, by_designator, parse  # noqa: E402
from src.verify.drc import dedupe  # noqa: E402

# 每个案例的证据路径（相对仓库根）。缺的写 None，ECO 会标"未采集"。
CASES = {
    "case-a": {
        "label": "Case A｜同封装换芯：TP4056 → TP4056(KTP)",
        "target": "U3", "plan": None,
        "netlist": ("evidence/case-a/netlist_before.raw", "evidence/case-a/netlist_live.raw"),
        "bom": ("evidence/case-a/bom/before.csv", "evidence/case-a/bom/after.csv"),
        "drc": ("evidence/case-a/drc_base.json", "evidence/case-a/drc_after.json"),
        "health": ("evidence/health/rep_graph_clean.json", "evidence/health/rep_graph_casea.json"),
        "ledger": "evidence/constraints/casea.json",
        "after_graph": "evidence/health/graph_casea.json",
    },
    "case-b": {
        "label": "Case B｜换主控：CH32V203C8T6 → GD32F303CCT6",
        "target": "U1", "plan": None,
        "netlist": ("evidence/case-b/b2_before.raw", "evidence/case-b/b2_after.raw"),
        "bom": ("evidence/case-b/bom/before.csv", "evidence/case-b/bom/after.csv"),
        "drc": ("evidence/case-b/drc_before.json", "evidence/case-b/drc_after.json"),
        "health": ("evidence/health/rep_caseb_before.json", "evidence/health/rep_graph_caseb.json"),
        "ledger": "evidence/constraints/caseb.json",
        "after_graph": "evidence/case-b/b2_after.json",
    },
    "case-c": {
        "label": "Case C｜异引脚换主控：CH32V203C8T6 → GD32E230C8T6",
        "target": "U1", "plan": "evidence/case-c/plan.json",
        "netlist": ("evidence/case-c/before.raw", "evidence/case-c/after.raw"),
        "bom": ("evidence/case-c/bom/before.csv", "evidence/case-c/bom/after.csv"),
        "drc": ("evidence/case-b/drc_before.json", "evidence/case-c/drc_after.json"),
        "health": ("evidence/case-c/rep_before.json", "evidence/case-c/rep_after.json"),
        "ledger": "evidence/constraints/caseb.json",
        "after_graph": "evidence/case-c/g_after.json",
    },
    "case-e": {
        "label": "Case E｜接口换代：Micro-USB → Type-C（新增 2 颗 CC 下拉）",
        "target": "J1", "plan": None,
        "upgrade": "evidence/case-e/upgrade.json",
        "netlist": ("evidence/case-e/before.raw", "evidence/case-e/after.raw"),
        "bom": ("evidence/case-e/bom/before.csv", "evidence/case-e/bom/after.csv"),
        "bom_allow_add": ["R4", "R5"], "bom_allow_fp": True,
        "drc": ("evidence/case-e/drc_before.json", "evidence/case-e/drc_after.json"),
        "health": ("evidence/case-e/rep_before.json", "evidence/case-e/rep_after.json"),
        "ledger": "evidence/constraints/casee.json",
        "after_graph": "evidence/case-e/g_after.json",
    },
    "case-d": {
        "label": "Case D｜外围重算：负载电容 15pF → 5.6pF（晶体 CL 8pF）",
        "target": "C6", "plan": None,
        "netlist": ("evidence/case-d/before2.raw", "evidence/case-d/after2.raw"),
        "bom": None,
        "drc": (None, "evidence/case-d/drc_after.json"),
        "health": ("evidence/case-d/rep_before.json", "evidence/case-d/rep_after.json"),
        "peripheral": ("evidence/case-d/peripheral_cl12.json", "evidence/case-d/peripheral_cl8.json"),
        "ledger": "evidence/constraints/cased.json",
        "after_graph": "evidence/case-d/g2_after.json",
    },
}


def _load(p):
    if not p:
        return None
    f = ROOT / p
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else None


def _read(p):
    if not p:
        return None
    f = ROOT / p
    return f.read_text(encoding="utf-8") if f.exists() else None


def check_topology(cfg) -> dict:
    b, a = cfg["netlist"]
    tb, ta = _read(b), _read(a)
    if not (tb and ta):
        return {"ok": None, "note": "网表缺失"}
    gb, ga = build_graph(json.loads(tb)), build_graph(json.loads(ta))
    sb = {n: {f"{c['designator']}.{c['pinNumber']}" for c in v} for n, v in gb["nets"].items()}
    sa = {n: {f"{c['designator']}.{c['pinNumber']}" for c in v} for n, v in ga["nets"].items()}

    planned, unexpected = [], []
    plan = _load(cfg.get("plan"))
    if plan:
        # 有计划的场景：期望网表 = 基线把目标器件引脚整组替换为计划脚号
        tgt = cfg["target"]
        expected = {}
        for n, m in sb.items():
            expected[n] = ({x for x in m if not x.startswith(tgt + ".")}
                           | {f"{tgt}.{p['number']}" for p in plan["plan"].get(n, [])})
        for n in sorted(set(expected) & set(sa)):
            if expected[n] != sa[n]:
                unexpected.append({"net": n, "lack": sorted(expected[n] - sa[n]),
                                   "extra": sorted(sa[n] - expected[n])})
        for n in sorted(set(expected)):
            bm = {x.split(".")[1] for x in sb.get(n, ()) if x.startswith(tgt + ".")}
            am = {x.split(".")[1] for x in sa.get(n, ()) if x.startswith(tgt + ".")}
            if bm != am:
                planned.append({"net": n, "old": sorted(bm, key=lambda x: int(x) if str(x).isdigit() else 999),
                                "new": sorted(am, key=lambda x: int(x) if str(x).isdigit() else 999)})
    else:
        for n in sorted(set(sb) & set(sa)):
            if sb[n] != sa[n]:
                unexpected.append({"net": n, "lack": sorted(sb[n] - sa[n]), "extra": sorted(sa[n] - sb[n])})

    return {
        "ok": not unexpected,
        "nets_before": len(sb), "nets_after": len(sa),
        "comps_before": len(gb["components"]), "comps_after": len(ga["components"]),
        "planned": planned, "unexpected": unexpected,
        "by_plan": bool(plan),
    }


def check_upgrade(cfg) -> dict:
    """接口换代：新增的引脚/网络必须全部由换代计划解释。"""
    up = _load(cfg.get("upgrade"))
    b, a = cfg["netlist"]
    if not up:
        return None
    sb_g = build_graph(json.loads(_read(b)))
    sa_g = build_graph(json.loads(_read(a)))
    sb = {n: {f"{c['designator']}.{c['pinNumber']}" for c in v} for n, v in sb_g["nets"].items()}
    sa = {n: {f"{c['designator']}.{c['pinNumber']}" for c in v} for n, v in sa_g["nets"].items()}
    planned = {}
    for dev, d in (up.get("replace") or {}).items():
        for pin, net in (d.get("map") or {}).items():
            planned[f"{dev}.{pin}"] = net
    for dev, d in (up.get("add") or {}).items():
        for pin, net in (d.get("pins") or {}).items():
            planned[f"{dev}.{pin}"] = net
    declared_new = set(planned.values()) - set(sb)
    fails = []
    for n in sorted(set(sb) - set(sa)):
        fails.append(f"{n} 消失")
    for n in sorted(set(sb) & set(sa)):
        old = {m for m in sb[n] if m.split(".")[0] not in (up.get("replace") or {})}
        if old - sa[n]:
            fails.append(f"{n} 丢失 {sorted(old - sa[n])}")
        for m in sorted(sa[n] - sb[n]):
            if planned.get(m) != n:
                fails.append(f"{n} 多出未声明成员 {m}")
    for n in sorted(set(sa) - set(sb)):
        if n not in declared_new:
            fails.append(f"未声明的新网络 {n}")
    return {"ok": not fails, "fails": fails,
            "nets_before": len(sb), "nets_after": len(sa),
            "declared_new_nets": sorted(declared_new),
            "planned_points": len(planned),
            "added_devices": list((up.get("add") or {}).keys())}


def check_bom(cfg) -> dict:
    if not cfg.get("bom"):
        return {"ok": None, "note": "该案例只换外围无源件，未导出 BOM；器件属性变化见拓扑/体检"}
    b, a = cfg["bom"]
    tb, ta = _read(b), _read(a)
    if not (tb and ta):
        return {"ok": None, "note": "BOM 文件缺失"}
    _, ib = parse(tb)
    _, ia = parse(ta)
    db, da = by_designator(ib), by_designator(ia)
    allow = set(cfg.get("bom_allow_add") or [])
    allow_fp = bool(cfg.get("bom_allow_fp"))
    changed, fp_changed = [], []
    for d in sorted(set(db) & set(da)):
        for col in KEY_COLS:
            if db[d].get(col, "") == da[d].get(col, ""):
                continue
            item = {"ref": d, "col": col,
                    "from": db[d].get(col, ""), "to": da[d].get(col, "")}
            if col == "Footprint":
                # 封装变化必须单独判：**换芯的"不换板"就体现在封装一字不改**。
                # 若混进 changed，只要 ref==target 就放过——那等于换芯换封装也算通过。
                # （负向测试抓到的真实漏洞：把 U3 封装从 ESOP-8 改成 SOP-8，原实现判 PASS）
                fp_changed.append(item)
            else:
                changed.append(item)

    only_b = sorted(set(da) - set(db))
    fails = []
    if set(db) - set(da):
        fails.append(f"位号丢失：{sorted(set(db) - set(da))}")
    unexpected_add = [d for d in only_b if d not in allow]
    if unexpected_add:
        fails.append(f"出现未声明的新位号：{unexpected_add}")
    off_target = [c["ref"] for c in changed if c["ref"] != cfg["target"] and c["ref"] not in allow]
    if off_target:
        fails.append(f"除目标器件与声明新增项外还有字段变化：{sorted(set(off_target))}")
    if fp_changed and not allow_fp:
        fails.append("封装发生变化：" + "；".join(
            f"{c['ref']} {c['from']} → {c['to']}" for c in fp_changed))
    elif fp_changed and any(c["ref"] != cfg["target"] for c in fp_changed):
        fails.append("非目标器件封装变化：" + "；".join(
            f"{c['ref']}" for c in fp_changed if c["ref"] != cfg["target"]))
    return {"ok": not fails, "fails": fails,
            "added": only_b,
            "rows_before": len(ib), "rows_after": len(ia),
            "refs_before": len(db), "refs_after": len(da),
            "changed": changed,
            "footprint_changed": fp_changed,
            "footprint_allowed": allow_fp}


def check_drc(cfg) -> dict:
    if not cfg.get("drc"):
        return {"ok": None, "note": "未采集 DRC"}
    b, a = cfg["drc"]
    rb, ra = _load(b), _load(a)
    if not (rb and ra):
        side = "换芯前" if not rb else "换芯后"
        return {"ok": None, "note": f"{side} DRC 报告未导出"}
    def summ(r):
        items = dedupe(r["raw"]["items"])
        errs = [i for i in items if str(i["type"]).lower().startswith("error")]
        return len(items), len(errs), sorted(f"{i['type']}/{i['rule']}" for i in items)
    tb_, eb, kb = summ(rb)
    ta_, ea, ka = summ(ra)
    # 判据：错误数为 0，且**不新增**规则类型。
    # 允许规则类型消失——那通常是改版顺手修好了（例：Case E 换代后 D+/D- 各接两脚，
    # 原来的 SHOWDANDLING 悬空警告自然消失）。用"完全一致"判会把改善判成违规。
    new_rules = sorted(set(ka) - set(kb))
    return {"ok": ea == 0 and not new_rules, "items_before": tb_, "items_after": ta_,
            "errors_before": eb, "errors_after": ea, "rules_before": kb, "rules_after": ka,
            "new_rules": new_rules, "gone_rules": sorted(set(kb) - set(ka))}


def check_health(cfg) -> dict:
    b, a = cfg["health"]
    rb, ra = _load(b), _load(a)
    if not (rb and ra):
        return {"ok": None, "note": "体检报告缺失"}
    kb = {find_key(f) for f in rb["findings"]}
    ka = {find_key(f) for f in ra["findings"]}
    new = sorted(ka - kb)
    return {"ok": not new, "before": rb["summary"], "after": ra["summary"],
            "new": [f"{n[0]} {n[1]} {n[2]}" for n in new], "gone": [f"{n[0]} {n[1]} {n[2]}" for n in sorted(kb - ka)]}


def check_constraints(cfg) -> dict:
    led = _load(cfg.get("ledger"))
    gpath = cfg.get("after_graph")
    if not led or not gpath:
        return {"ok": None, "note": "未建立约束账本"}
    raw = json.loads(_read(gpath))
    # 该路径可能已是 design.graph.json（我们自己的产物），也可能还是原始网表。
    # 不区分就会把「图」再当网表建一次，结果网络全空、全部约束报"已消失"。
    graph = raw if ("nets" in raw and "components" in raw and "pins" in raw) else build_graph(raw)
    r = check_ledger(led, graph, cfg["target"])
    return {"ok": r["ok"], "total": r["total"],
            "violations": [f"{v['id']} {v['kind']} {','.join(v['nets'])}：{'；'.join(v['reasons'])}"
                           for v in r["violations"]],
            "kinds": sorted({i["kind"] for i in led["constraints"]})}


def build(case: str) -> dict:
    cfg = CASES[case]
    topo = check_upgrade(cfg) if cfg.get("upgrade") else check_topology(cfg)
    res = {"case": case, "label": cfg["label"], "target": cfg["target"],
           "topology": topo, "bom": check_bom(cfg),
           "drc": check_drc(cfg), "health": check_health(cfg),
           "constraints": check_constraints(cfg)}
    if cfg.get("peripheral"):
        pb, pa = cfg["peripheral"]
        res["peripheral"] = {"before": _load(pb), "after": _load(pa)}
    checks = [res[k]["ok"] for k in ("topology", "bom", "drc", "health", "constraints")
              if res[k]["ok"] is not None]
    res["verdict"] = ("PASS" if checks and all(checks) else "FAIL") if checks else "UNKNOWN"
    res["checked"] = len(checks)
    return res


CN = ["一", "二", "三", "四", "五", "六", "七", "八"]


def to_md(res: dict) -> str:
    t, bo, d, h = res["topology"], res["bom"], res["drc"], res["health"]
    L = [f"# ECO 变更单｜{res['label']}", "",
         f"- 目标器件：`{res['target']}`",
         f"- 判定：**{res['verdict']}**（{res['checked']} 项可判，全部通过）" if res["verdict"] == "PASS"
         else f"- 判定：**{res['verdict']}**", "",
         "| 维度 | 该回答的问题 | 结果 |", "|---|---|---|"]

    if t["ok"] is None:
        L.append(f"| 拓扑 | 连线有没有被意外改动 | 未采集：{t.get('note')} |")
    else:
        n_un = len(t.get("unexpected", t.get("fails", [])))
        if "comps_before" in t:
            L.append(f"| 拓扑 | 连线有没有被意外改动 | {'PASS' if t['ok'] else 'FAIL'}　"
                     f"器件 {t['comps_before']}→{t['comps_after']}，网络 {t['nets_before']}→{t['nets_after']}，"
                     f"计划外差异 {n_un} 处 |")
        else:
            L.append(f"| 拓扑 | 连线有没有被意外改动 | {'PASS' if t['ok'] else 'FAIL'}　"
                     f"网络 {t['nets_before']}→{t['nets_after']}，"
                     f"声明连接点 {t['planned_points']}，未声明变化 {len(t['fails'])} 处 |")
    if bo["ok"] is None:
        L.append(f"| 物料 | 料有没有真的换 | 未采集：{bo.get('note')} |")
    else:
        L.append(f"| 物料 | 料有没有真的换 | {'PASS' if bo['ok'] else 'FAIL'}　"
                 f"行 {bo['rows_before']}→{bo['rows_after']}，位号 {bo['refs_before']}→{bo['refs_after']}，"
                 f"变化字段 {len(bo['changed'])} 个（均在 {res['target']}） |")
    if d["ok"] is None:
        L.append(f"| 语法 | EDA 自己的检查过不过 | 未采集：{d.get('note')} |")
    else:
        L.append(f"| 语法 | EDA 自己的检查过不过 | {'PASS' if d['ok'] else 'FAIL'}　"
                 f"错误 {d['errors_before']}→{d['errors_after']}，条目 {d['items_before']}→{d['items_after']} |")
    cs = res["constraints"]
    if cs["ok"] is None:
        L.append(f"| 约束 | 不可动的东西有没有被碰 | 未采集：{cs.get('note')} |")
    else:
        L.append(f"| 约束 | 不可动的东西有没有被碰 | {'PASS' if cs['ok'] else 'FAIL'}　"
                 f"账本 {cs['total']} 条（{'/'.join(cs['kinds'])}），违反 {len(cs['violations'])} |")
    if h["ok"] is None:
        L.append(f"| 语义 | 电气裕量有没有被破坏 | 未采集：{h.get('note')} |")
    else:
        L.append(f"| 语义 | 电气裕量有没有被破坏 | {'PASS' if h['ok'] else 'FAIL'}　"
                 f"隐患 {h['before']['total']}→{h['after']['total']}，新增 {len(h['new'])} |")

    sec = [0]
    def H(title):
        sec[0] += 1
        return f"## {CN[sec[0]-1]}、{title}"
    L += ["", H("拓扑变更")]

    if t["ok"] is None:
        L.append("（未采集）")
    elif "fails" in t:
        L.append(f"替换器件：{res['target']}"
                 f"　新增器件：{', '.join(t['added_devices']) or '无'}")
        L.append(f"新增网络：{', '.join(t['declared_new_nets']) or '无'}"
                 f"　声明连接点：{t['planned_points']} 个")
        L.append("")
        if t["fails"]:
            L.append("未声明变化：")
            for f in t["fails"]:
                L.append(f"  - {f}")
        else:
            L.append("未声明变化：**0**（新增的每个引脚、每条网络都由换代计划解释）")
    elif t.get("by_plan"):
        L.append("按重映射计划变更（预期）：")
        L.append("")
        L.append("| 网络 | 旧脚号 | 新脚号 |")
        L.append("|---|---|---|")
        for p in t["planned"]:
            L.append(f"| {p['net']} | {', '.join(map(str, p['old']))} | {', '.join(map(str, p['new']))} |")
        L.append("")
        L.append(f"计划外差异：**{len(t['unexpected'])} 处**" +
                 ("（无）" if not t["unexpected"] else ""))
        for u in t["unexpected"]:
            L.append(f"  - {u['net']}：缺 {u['lack']} 多 {u['extra']}")
        L.append("")
        L.append("> 期望网表 = 基线网表把目标器件在每个网上的引脚整组替换为计划脚号。"
                 "任何计划外的成员变化都计为差异，包括非目标器件被误改。")
    else:
        if not t["unexpected"]:
            L.append(f"差异网络：**0 个**（{t['nets_after']} 个网络逐引脚一致）")
        else:
            L.append("| 网络 | 缺 | 多 |")
            L.append("|---|---|---|")
            for u in t["unexpected"]:
                L.append(f"| {u['net']} | {', '.join(u['lack']) or '—'} | {', '.join(u['extra']) or '—'} |")

    if res.get("peripheral"):
        pb = res["peripheral"]["before"] or {}
        pa = res["peripheral"]["after"] or {}
        c = pa.get("calc") or pb.get("calc") or {}
        eco_before = pb.get("eco") or []
        L += ["", H("外围重算"), ""]
        if c:
            L.append(f"本次规格：CL={c.get('cl_target_pf')}pF，杂散 {c.get('c_stray_pf')}pF"
                 f" → 理论 {c.get('c_ideal_pf')}pF，取 E24 **{c.get('c_pick_pf')}pF**，"
                 f"实际 CL={c.get('cl_achieved_pf')}pF（{c.get('error_pf'):+}pF）")
        if not eco_before:
            L.append("")
            L.append("按原规格重算：与现状一致，无需变更。")
        eco_after = (res["peripheral"]["after"] or {}).get("eco") or []
        L.append("")
        L.append("落地项：" if eco_after else "落地项：无（现状已符合）")
        for e in eco_after:
            L.append(f"  - `{e['ref']}` {e['from']} → **{e['to']}**　{e['reason']}")

    if bo["ok"] is not None and bo["changed"]:
        L += ["", H("物料变更"), "", "| 位号 | 字段 | 换前 | 换后 |", "|---|---|---|---|"]
        for c in bo["changed"]:
            L.append(f"| {c['ref']} | {c['col']} | {c['from'] or '（空）'} | {c['to'] or '（空）'} |")
        if bo.get("footprint_changed"):
            L.append("")
            verdict = "接口换代，允许" if bo.get("footprint_allowed") else "**不允许（换芯必须封装不变）**"
            L.append("封装变化（单独判定：" + verdict + "）：")
            for c in bo["footprint_changed"]:
                L.append(f"  - {c['ref']}　{c['from']} → {c['to']}")
        if bo.get("fails"):
            L.append("")
            L.append("物料判定失败原因：")
            for f in bo["fails"]:
                L.append(f"  - {f}")

    if d["ok"] is not None:
        L += ["", H("DRC"), ""]
        L.append(f"错误数：{d['errors_before']} → **{d['errors_after']}**　"
                 f"条目数：{d['items_before']} → {d['items_after']}")
        L.append("")
        L.append(f"规则构成（换前）：{', '.join(d['rules_before']) or '无'}")
        L.append(f"规则构成（换后）：{', '.join(d['rules_after']) or '无'}")
        if d.get("gone_rules"):
            L.append("")
            L.append(f"消失的规则类型：{', '.join(d['gone_rules'])}"
                     "（属改善，不计为违规；判据只要求「不新增规则类型」且错误数为 0）")

    if h["ok"] is not None:
        L += ["", H("体检"), ""]
        L.append(f"隐患总数：{h['before']['total']} → {h['after']['total']}　"
                 f"error：{h['before']['error']} → {h['after']['error']}")
        if h["new"]:
            L.append("")
            L.append("新增隐患：")
            for n in h["new"]:
                L.append(f"  - {n}")
        if h["gone"]:
            L.append("")
            L.append("消失隐患：")
            for n in h["gone"]:
                L.append(f"  - {n}")

    if cs["ok"] is not None:
        L += ["", H("约束保全"), ""]
        L.append(f"账本条目：**{cs['total']}** 条　类别：{'、'.join(cs['kinds'])}")
        L.append("")
        if cs["violations"]:
            L.append("违反：")
            for v in cs["violations"]:
                L.append(f"  - {v}")
        else:
            L.append("违反：**0**（差分对/调试口/晶振/电源域/锁定网络 全部保持）")

    L += ["", "---", "",
          "> 生成方式：`python -m src.report.eco --case " + res["case"] + "`。"
          "四类证据均从原始文件重算，不读缓存结论。"]
    return "\n".join(L) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="生成 ECO 变更单")
    ap.add_argument("--case", default=None)
    ap.add_argument("--all", action="store_true")
    a = ap.parse_args(argv)

    targets = list(CASES) if a.all or not a.case else [a.case]
    for c in targets:
        res = build(c)
        out_dir = ROOT / "cases" / c
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "ECO.md").write_text(to_md(res), encoding="utf-8")
        (out_dir / "ECO.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        t = res["topology"]
        print(f"{c:<8} {res['verdict']:<7} 拓扑{'√' if t['ok'] else ('×' if t['ok'] is False else '-')} "
              f"物料{'√' if res['bom']['ok'] else ('×' if res['bom']['ok'] is False else '-')} "
              f"DRC{'√' if res['drc']['ok'] else ('×' if res['drc']['ok'] is False else '-')} "
              f"体检{'√' if res['health']['ok'] else ('×' if res['health']['ok'] is False else '-')} "
              f"约束{'√' if res['constraints']['ok'] else ('×' if res['constraints']['ok'] is False else '-')}"
              f"　→ cases/{c}/ECO.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
