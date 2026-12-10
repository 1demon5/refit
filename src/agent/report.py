"""把一次 Run 渲染成终端表格与 RUN.md。

原则：**先说是什么方式做的，再说结论。** 人工步骤单独成段，不混在自动结果里。
"""

from __future__ import annotations

import json
import unicodedata
from pathlib import Path

from src.agent.pipeline import MANUAL_STEPS, VERDICT_TEXT

W = 74

# ECO 动作 → 给人看的说法。少一个词，别人就要去翻源码才知道是什么意思。
ACTION_LABEL = {
    "keep": "不用动（同信号同脚号）",
    "reallocate_power": "电源/地脚重新分配",
    "func_match": "按功能角色换脚（要人确认）",
    "remap": "换到别的脚",
    "drop": "原脚悬空",
    # 删除器件
    "delete_part": "移除器件",
    "delete_net": "网络整条消失",
    "dangling": "删完只剩一个焊盘（必须处置）",
    "delete_member": "网络仍成立，少一个成员",
    # 新增器件
    "add_part": "新增器件",
    "add_member": "新脚接到已有网络",
    "new_track": "待布新线",
    # 改值
    "revalue": "只改值（换料不换板）",
}

MARKS = {
    "PASS": "√", "FAIL": "×", "SKIP": "–",
    "auto": "自动", "manual": "人工",
}


def w(s: str) -> int:
    """显示宽度：中文/全角算 2。终端对齐必须按这个算，不能按 len()。"""
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in str(s))


def pad(s: str, width: int) -> str:
    return s + " " * max(0, width - w(s))


def trunc(s: str, width: int) -> str:
    if w(s) <= width:
        return s
    out, acc = "", 0
    for c in s:
        cw = 2 if unicodedata.east_asian_width(c) in "WF" else 1
        if acc + cw > width - 1:
            break
        out += c
        acc += cw
    return out + "…"


def wrap_pins(items: list[str], per_line: int = 6) -> list[str]:
    return [", ".join(items[i:i + per_line]) for i in range(0, len(items), per_line)]


def _group_plan(eco: list[dict]) -> dict:
    """同一个网络上有多个脚时（比如 GND 同时接 EP 和 CE），合成一块显示。"""
    out: dict[str, dict] = {}
    for e in eco:
        g = out.setdefault(e["net"], {"action": "keep", "from": [], "to": []})
        f = [e["from"]] if isinstance(e["from"], str) else list(e["from"])
        t = [e["to"]] if isinstance(e["to"], str) else list(e["to"])
        g["from"] += [x for x in f if x not in g["from"]]
        g["to"] += [x for x in t if x not in g["to"]]
        if e["action"] != "keep":
            g["action"] = e["action"]
    return out


def _eco_summary(eco: list[dict]) -> dict:
    """ECO 里大部分是「同信号同脚号 → 不用动」。

    只报总条数会让人以为有几十处要改，所以按网络去重后分开算：
    哪些是真要动的，哪些只是复核过一遍。
    """
    if not eco:
        return {}
    groups = _group_plan(eco)
    actions: dict[str, int] = {}
    for g in groups.values():
        actions[g["action"]] = actions.get(g["action"], 0) + 1
    unchanged = actions.get("keep", 0)
    return {
        "nets": len(groups),
        "unchanged": unchanged,
        "changed": len(groups) - unchanged,
        "byAction": actions,
        "labels": ACTION_LABEL,
    }


def _rule(ch: str = "-") -> str:
    return ch * W


def render_terminal(run) -> str:
    out: list[str] = []
    out.append(_rule("="))
    out.append(f"REFIT · 换芯不换板　改版推演")
    out.append(_rule("="))
    out.append(f"一句话　{run.text or '（未给）'}")
    out.append(f"工程　　{run.project}")
    out.append("")

    out.append(f"{pad('阶段', 20)}{pad('方式', 8)}{pad('结论', 6)}说明")
    out.append(_rule())
    for i, s in enumerate(run.steps, 1):
        title = f"{i:>2} {s['title']}"
        head = (f"{pad(trunc(title, 18), 20)}{pad(MARKS.get(s['mode'], s['mode']), 8)}"
                f"{pad(MARKS.get(s['status'], s['status']), 6)}")
        if w(s["detail"]) <= 38:
            out.append(head + s["detail"])
        else:
            out.append(head.rstrip())
            out.append(" " * 34 + s["detail"])
    out.append(_rule())

    v = run.verdict
    sysv = getattr(run, "system_verdict", "") or v
    if sysv != v:
        out.append(f"硬件判定　{v}　{VERDICT_TEXT.get(v, '')}")
        out.append(f"整机判定　{sysv}　整机还要过固件这关，硬件对了≠能直接出货")
    else:
        out.append(f"判定　{v}　{VERDICT_TEXT.get(v, '')}")
    for why in run.verdict_why:
        out.append(f"　　　· {why}")
    for why in (getattr(run, "system_why", []) or []):
        out.append(f"　　　· {why}")
    out.append("")

    # 圈定范围（批量）：先说改哪些，再说改成什么
    scope = run.ctx.get("scope")
    if scope and scope.get("rules"):
        head = f"圈定范围（{len(scope['targets'])} 颗"
        head += "，粗筛需确认）" if scope.get("broad") else "）"
        out.append(head)
        out.append(_rule())
        for r in scope["rules"]:
            out.append(f"  {pad(r['type'], 10)}{pad(trunc(r['text'], 20), 22)}"
                       f"{r['hit']:>4} / {r['of']}")
            if r.get("note"):
                out.append(f"      · {r['note']}")
        out.append(f"  最终：{', '.join(scope['targets'][:12])}"
                   + (f" 等 {len(scope['targets'])} 颗" if len(scope["targets"]) > 12 else ""))
        out.append("")

    # 重映射计划
    planres = run.ctx.get("plan")
    if planres and planres.get("plan"):
        out.append(f"重映射计划（{len(planres['plan'])} 个网络）")
        out.append(_rule())
        sym = {"reallocate_power": "电源重分配", "move": "移位", "keep": "保持"}
        for net, g in _group_plan(planres["eco"]).items():
            out.append(f"  {net}　{sym.get(g['action'], g['action'])}")
            for ln in wrap_pins(g["from"]):
                out.append(f"     源   {ln}")
            for ln in wrap_pins(g["to"]):
                out.append(f"     目标 {ln}")
        if planres.get("dropped"):
            out.append("")
            out.append("撤销的源电源脚（目标该脚位是 GPIO）：")
            for d in planres["dropped"]:
                out.append(f"  · {d['net']} 的 {d['pin']}({d['name']})　"
                           f"目标该脚是 {d['targetThatPin']}")
        out.append("")

    # 需要人做的事
    if run.manual:
        out.append(f"需要你动手（{len(run.manual)} 步）")
        out.append(_rule())
        for i, (t, d) in enumerate(run.manual, 1):
            out.append(f"  {i}. {t}")
            out.append(f"     {d}")
        out.append("")

    # 缺信息时的候选
    sug = run.ctx.get("suggest")
    if sug:
        out.append("同封装现成可换（库里有的）")
        out.append(_rule())
        for s in sug:
            out.append(f"  · {s['name']:<18}{s['lcsc']}")
        out.append("")

    out.append(_rule("="))
    out.append("本工具不改原工程：沙盘在内存里推演；要落地加 --emit-copy（只写副本，原工程只读）。")
    return "\n".join(out)


def render_md(run, art_dir: Path | None = None) -> str:
    L: list[str] = []
    L.append(f"# 改版推演　{run.verdict}")
    L.append("")
    L.append(f"> **一句话**：{run.text or '（未给）'}")
    L.append(f"> **工程**：`{run.project}`")
    if art_dir:
        L.append(f"> **产物目录**：`{art_dir}`")
    L.append("")
    sysv = getattr(run, "system_verdict", "") or run.verdict
    if sysv != run.verdict:
        L.append(f"**硬件判定 {run.verdict}** —— {VERDICT_TEXT.get(run.verdict, '')}")
        L.append("")
        L.append(f"**整机判定 {sysv}** —— 硬件接线成立，但整机还要过固件这一关，不能直接拿去打样")
    else:
        L.append(f"**判定 {run.verdict}** —— {VERDICT_TEXT.get(run.verdict, '')}")
    L.append("")
    for why in run.verdict_why:
        L.append(f"- {why}")
    for why in (getattr(run, "system_why", []) or []):
        L.append(f"- {why}")
    L.append("")

    L.append("## 流程")
    L.append("")
    L.append("| # | 阶段 | 谁做的 | 结论 | 说明 |")
    L.append("|---|---|---|---|---|")
    for i, s in enumerate(run.steps, 1):
        m = {"PASS": "✅", "FAIL": "❌", "SKIP": "⏭"}.get(s["status"], s["status"])
        L.append(f"| {i} | {s['title']} | {'自动' if s['mode'] == 'auto' else '人工'} "
                 f"| {m} | {s['detail']} |")
    L.append("")

    intent = run.ctx.get("intent")
    if intent:
        L.append("## 意图解析")
        L.append("")
        L.append("| 字段 | 值 |")
        L.append("|---|---|")
        for k, kk in (("action", "动作"), ("designator", "位号"), ("target", "目标型号"),
                      ("source_hint", "你提到的源型号"), ("locks", "锁定约束")):
            v = intent.get(k)
            L.append(f"| {kk} | {('、'.join(v) if isinstance(v, list) else v) or '—'} |")
        if intent.get("batch"):
            L.append(f"| 批量 | 是（{'位号列表 ' + str(len(intent['designators'])) + ' 个' if intent.get('designators') else '按条件圈定'}） |")
        if intent.get("filterValue"):
            L.append(f"| 筛选值 | {(intent['filterValue'] or {}).get('label')} |")
        if intent.get("exclude"):
            L.append(f"| 排除 | {'、'.join(intent['exclude'])} |")
        L.append("")

    scope = run.ctx.get("scope")
    if scope and scope.get("rules"):
        L.append("## 圈定范围")
        L.append("")
        L.append("条件逐层收窄，每一层都报命中数——**这一批改哪些，以此表为准**：")
        L.append("")
        L.append("| 条件 | 写法 | 命中 | 说明 |")
        L.append("|---|---|---|---|")
        for r in scope["rules"]:
            L.append(f"| {r['type']} | `{r['text']}` | {r['hit']} / {r['of']} "
                     f"| {r.get('note') or ''} |")
        L.append("")
        if scope.get("broad"):
            L.append("> ⚠️ **粗筛**：这批只有类型条件，没有值 / 型号 / 封装 / 网络这类可核对的条件。"
                     "范围对不对只能靠逐颗看清单。")
            L.append("")
        for v in scope.get("vague") or []:
            L.append(f"- ⚠️ {v}")
        if scope.get("vague"):
            L.append("")

    ros = ((run.ctx.get("edit") or {}).get("roster") or {})
    if ros.get("rows"):
        L.append(f"### 待改清单（{ros['count']} 颗）")
        L.append("")
        L.append("| 位号 | 型号 | 当前值 | 封装 | 脚数 | 接了几条网络 |")
        L.append("|---|---|---|---|---|---|")
        for r in ros["rows"][:60]:
            L.append(f"| `{r['designator']}` | {r['part'] or '—'} | {r['value'] or '—'} "
                     f"| {r['footprint'] or '—'} | {r['pinCount']} | {r['nets']} |")
        if ros["count"] > 60:
            L.append(f"| … | 另有 {ros['count'] - 60} 颗 | | | | |")
        L.append("")

    planres = run.ctx.get("plan")
    if planres and planres.get("plan"):
        L.append("## 重映射计划")
        L.append("")
        L.append("| 网络 | 动作 | 源引脚 | 目标引脚 |")
        L.append("|---|---|---|---|")
        sym = {"reallocate_power": "电源重分配", "move": "移位", "keep": "保持"}
        for net, g in _group_plan(planres["eco"]).items():
            L.append(f"| `{net}` | {sym.get(g['action'], g['action'])} "
                     f"| {', '.join(g['from'])} | {', '.join(g['to'])} |")
        L.append("")
        if planres.get("dropped"):
            L.append("**撤销的源电源脚**（目标该脚位是 GPIO，连接必须撤掉）：")
            L.append("")
            for d in planres["dropped"]:
                L.append(f"- `{d['net']}` 的 {d['pin']}({d['name']})　目标该脚是 `{d['targetThatPin']}`")
            L.append("")
        pf = planres.get("peripheral") or {}
        if pf:
            L.append(f"**外围核对**：目标 VDD 脚 {len(pf.get('target_vdd_pins') or [])} 个，"
                     f"去耦需求 {pf.get('decoupling_needed')} 颗，"
                     f"现有 {pf.get('decoupling_present')} 颗 → {pf.get('verdict')}")
            L.append("")

    # 增 / 删 / 改值没有「net → 脚号」的映射表，走另一张清单
    if planres and planres.get("eco") and not planres.get("plan"):
        L.append("## 变更清单")
        L.append("")
        L.append("| 网络 | 动作 | 改前 | 改后 | 说明 |")
        L.append("|---|---|---|---|---|")
        for e in planres["eco"]:
            f = "、".join(e["from"]) if isinstance(e.get("from"), list) else (e.get("from") or "—")
            t = "、".join(e["to"]) if isinstance(e.get("to"), list) else (e.get("to") or "—")
            L.append(f"| `{e.get('net') or '—'}` | {ACTION_LABEL.get(e.get('action'), e.get('action'))} "
                     f"| {f} | {t} | {e.get('note') or ''} |")
        L.append("")

    dif = run.ctx.get("diff")
    if dif:
        L.append("## 零意外差异（沙盘）")
        L.append("")
        L.append(dif.get("note") or
                 (f"把 `{dif['mcu']}` 从两侧成员里剔掉后，逐网络比对 {dif['nets_checked']} 个网络："
                  + ("**非本器件成员零变化**。" if dif["ok"] else f"**{len(dif['changed'])} 个网络被波及**。")))
        L.append("")
        for c in dif["changed"][:10]:
            L.append(f"- `{c['net']}` {c['kind']}：缺 {c.get('gone')} 多 {c.get('added')}")
        if not dif["ok"]:
            L.append("")

    hl = run.ctx.get("health")
    if hl and hl.get("new"):
        L.append("## 新增隐患")
        L.append("")
        for n in hl["new"]:
            L.append(f"- {n[0]}　{n[1]}　{n[2]}")
        L.append("")

    if run.manual:
        L.append("## 需要人做的事")
        L.append("")
        for i, (t, d) in enumerate(run.manual, 1):
            L.append(f"{i}. **{t}** —— {d}")
        L.append("")

    L.append("## 本工具没做的事")
    L.append("")
    L.append("- 没有改工程文件的任何一个字节（沙盘在内存里推演）")
    L.append("- 没有替换器件库 uuid / 符号（库里没有这项信息，不猜）")
    L.append("- 没有做 PCB 布局布线（CLI 自动布线不可用，且不在改版范围）")
    L.append("- 没有验证实物（尚未打样）")
    L.append("")
    return "\n".join(L)


def to_dict(run) -> dict:
    """给界面层用的 JSON 视图。与 RUN.md 同源，不另算一遍。"""
    ctx = run.ctx or {}
    plan = ctx.get("plan") or {}
    return {
        "text": run.text,
        "project": str(run.project),
        "verdict": run.verdict,
        "verdictText": VERDICT_TEXT.get(run.verdict, ""),
        "systemVerdict": getattr(run, "system_verdict", "") or run.verdict,
        "systemWhy": list(getattr(run, "system_why", []) or []),
        "why": list(run.verdict_why or []),
        "steps": [dict(s) for s in run.steps],
        "manual": [{"title": t, "detail": d} for t, d in (run.manual or [])],
        "intent": ctx.get("intent") or {},
        "scope": ctx.get("scope") or {},
        "carried": ctx.get("carried") or {},
        "mcu": ctx.get("mcu"),
        "mcuPins": ctx.get("mcuPins") or [],
        "source": ctx.get("source") or {},
        "target": ctx.get("target") or {},
        "pinmap": ctx.get("pinmap") or {},
        "plan": plan.get("plan") or {},
        "eco": plan.get("eco") or [],
        "ecoSummary": _eco_summary(plan.get("eco") or []),
        "dropped": plan.get("dropped") or [],
        "diff": ctx.get("diff") or {},
        "dangling": ctx.get("dangling") or [],
        "ledger": ctx.get("ledger") or {},
        "health": ctx.get("health") or {},
        "connectivity": ctx.get("connectivity") or {},
        "pinshort": ctx.get("pinshort") or {},
        "board": ctx.get("board") or {},
        "suggest": ctx.get("suggest") or [],
        "core": ctx.get("core") or {},
        "dbSize": ctx.get("db_size"),
        "edit": ctx.get("edit") or {},
    }


def write_artifacts(run, out_root: Path) -> Path:
    stamp = __import__("time").strftime("%Y%m%d-%H%M%S")
    slug = "".join(ch for ch in (run.text or "run")
                   if ch.isascii() and (ch.isalnum() or ch in "-_"))[:24] or "run"
    d = out_root / f"{stamp}-{slug}"
    d.mkdir(parents=True, exist_ok=True)

    def dump(name, obj):
        (d / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")

    dump("intent.json", run.ctx.get("intent") or {})
    dump("plan.json", run.ctx.get("plan") or {})
    dump("ledger.json", run.ctx.get("ledger") or {})
    dump("report.json", {
        "text": run.text, "project": str(run.project), "verdict": run.verdict,
        "systemVerdict": getattr(run, "system_verdict", "") or run.verdict,
        "systemWhy": list(getattr(run, "system_why", []) or []),
        "why": run.verdict_why, "steps": run.steps,
    })
    if run.ctx.get("after"):
        dump("after.graph.json", run.ctx["after"])
    (d / "RUN.md").write_text(render_md(run, d), encoding="utf-8")
    return d
