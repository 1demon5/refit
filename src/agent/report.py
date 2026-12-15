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


_PIN_FATE = {
    "keep": "保持", "rename": "更名", "drop": "**断开**",
    "add": "**新增**", "switch": "**换网**", "idle": "空闲",
}


def _fate(r: dict) -> str:
    b, a = r.get("before") or "", r.get("after") or ""
    if b and a and b == a:
        return _PIN_FATE["rename" if r.get("beforeName") != r.get("afterName") else "keep"]
    if b and not a:
        return _PIN_FATE["drop"]
    if a and not b:
        return _PIN_FATE["add"]
    if b != a:
        return _PIN_FATE["switch"]
    return _PIN_FATE["idle"]


def _pin_table(rows: list[dict]) -> list[str]:
    """逐脚对照表。只在这颗器件真有脚位变化时才会被调用。"""
    L = [f"## 逐脚对照（{len(rows)} 脚）", ""]
    L.append("改前 / 改后逐脚摆在一起。**「断开」那几行就是板上要剪的线**，"
             "「更名」只是脚名写法不同、连接没动。")
    L.append("")
    L.append("| 脚号 | 源脚名 | 目标脚名 | 源网络 | 目标网络 | 结论 |")
    L.append("|---|---|---|---|---|---|")
    for r in rows:
        L.append(f"| {r['n']} | {r.get('beforeName') or '—'} | {r.get('afterName') or '—'} "
                 f"| {r.get('before') or '—'} | {r.get('after') or '—'} | {_fate(r)} |")
    L.append("")
    cnt: dict[str, int] = {}
    for r in rows:
        k = _fate(r).strip("*")
        cnt[k] = cnt.get(k, 0) + 1
    L.append("合计：" + " · ".join(f"{k} {v}" for k, v in cnt.items()))
    L.append("")
    return L


def _rewire_section(rew: dict) -> list[str]:
    """板上要动的线：剪哪几段、多长、剪完会不会留孤孔。"""
    L = ["## 板上要动的线", ""]
    if not rew.get("available"):
        L.append(f"> 这一节没算出来：{rew.get('why')}　**这不代表板上不用动**，"
                 "只是本工具没读到那块 PCB。")
        L.append("")
        return L
    rows = rew.get("rows") or []
    if not rows:
        L.append("这次换型没有掉脚，板上没有要剪的段。")
        L.append("")
        return L
    L.append(f"板 `{rew.get('board')}`，共 {rew.get('tracks')} 段带网络的走线。"
             "下面只算**贴着掉脚焊盘的那几段**（走线的端点落在焊盘框内才算，"
             "从焊盘上方路过的不算——剪了会断别处的路）：")
    L.append("")
    for r in rows:
        head = f"- `{r['pad']}`（{r.get('net')} → 目标该脚 {r.get('targetThatPin')}）"
        segs = r.get("segments")
        if segs is None:
            L.append(f"{head}：{r.get('note')}")
            continue
        if not segs:
            L.append(f"{head}：**焊盘上没有贴着本网络的走线**，剪都不用剪"
                     "（可能靠铜皮接着，你看一眼）")
            continue
        L.append(f"{head}：剪 **{len(segs)} 段 / {r['lengthMil']} mil**"
                 f"（层 {'、'.join(str(x) for x in r['layers'])}）")
        for s in segs:
            fs = s.get("farSupport") or {}
            if fs.get("kind") == "via":
                after = ("该孔上另有 %d 段同网走线 → 剪完不留孤孔" % fs["otherSegments"]
                         if not fs.get("orphanRisk")
                         else "该孔上**没有别的同网走线** → 剪完这个孔就成孤孔，孔要一起删")
                L.append(f"    - {s['lengthMil']} mil（宽 {s['w']}）远端接到过孔 "
                         f"{fs['at']}；{after}")
            elif fs.get("kind") == "trace":
                L.append(f"    - {s['lengthMil']} mil（宽 {s['w']}）远端接另一段同网走线 "
                         f"{fs['at']}，剪到焊盘这一段就停")
            elif fs.get("kind") == "pour":
                L.append(f"    - {s['lengthMil']} mil（宽 {s['w']}）远端靠 L{fs['layer']} 铜皮接着，"
                         "剪完铜皮回流要人看一眼")
            else:
                L.append(f"    - {s['lengthMil']} mil（宽 {s['w']}）远端 {s['far']} "
                         "**没有过孔、也没接到别的走线——未判**，要看图")
    L.append("")
    if rew.get("note"):
        L.append(f"> {rew['note']}。")
        L.append("")
    return L


def _draft_section(dsum: dict, art_dir: Path | None = None) -> list[str]:
    """换脚后的重连草稿：新脚怎么接回原来的铜、多长、会不会压线、布不通时谁挡着。"""
    L = ["## 换脚后的重连草稿", ""]
    if not dsum.get("available"):
        L.append(f"> 这一节没算出来：{dsum.get('why')}　**这不代表不用重连**，"
                 "只是本工具没读到那块 PCB。")
        L.append("")
        return L
    L.append(f"{dsum['count']} 条挪动的网络，两套规则各布一次："
             f"**8/8 补出 {dsum['ok8']} 条，6/6 补出 {dsum['ok6']} 条**。"
             "两套规则不是「多试几次碰运气」：8/8 是我们惯用的保守值，"
             "6/6 是**贴着这块板自己的规则**跑的"
             + (f"（{dsum['boardRules']}）" if dsum.get("boardRules") else "（工程文件里没读到规则，6/6 仍只是假设）")
             + "。都不是板厂 DRU，也不是 EDA 的 DRC 结果。")
    L.append("")
    L.append("| 网络 | 从 | 到 | 8/8 | 6/6 |")
    L.append("|---|---|---|---|---|")

    def cell(x: dict) -> str:
        if x.get("ok"):
            return f"通 {x.get('lengthMil')} mil"
        if x.get("why") == "压线":
            v = (x.get("violations") or [{}])[0]
            who = v.get("at") or v.get("net") or "?"
            return f"压线（离 {who} 差 {abs(v.get('gapMil') or 0)} mil）"
        bs = "、".join(x.get("blockers") or [])
        return "布不通" + (f"（{bs} 挡着）" if bs else "")

    for r in dsum["rows"]:
        pic = ""
        if art_dir and (art_dir / "drafts" / f"{r['net']}.svg").is_file():
            pic = f" [图](drafts/{r['net']}.svg)"
        # 图是哪套规则布出来的，就挂在那一列：8/8 过了挂 8/8，否则挂 6/6
        p8 = pic if (r.get("8") or {}).get("ok") else ""
        p6 = pic if (not p8 and (r.get("6") or {}).get("ok")) else ""
        L.append(f"| `{r['net']}` | {r['from']} | {r['to']} "
                 f"| {cell(r.get('8') or {})}{p8} | {cell(r.get('6') or {})}{p6} |")
    L.append("")
    if art_dir and (art_dir / "drafts").is_dir():
        L.append("每条的草稿图在 `drafts/<网络>.svg`，明细在 `drafts.json`。"
                 "图是草图：线宽/间距按规则文字画，不是 EDA 的渲染。")
        L.append("")
    L.append("**怎么读这张表**：8/8 通、6/6 也通 → 按常规规则就能补；只有 6/6 通 → "
             "这片得按 6 mil 做扇出，先问板厂；两列都不通 → 这块板补不了线，"
             "要挪旁边的铜或加层，不是\"再想想办法\"能解决的。")
    L.append("")
    L.append(f"> {dsum.get('note')}。")
    L.append("")
    return L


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
            # 只说"连接要撤掉"人不落地：每颗掉脚后面紧跟板上那几段要剪的铜。
            # rewire 的 rows 与 dropped 同序（同一次循环生成），按下标对。
            rew_rows = (run.ctx.get("rewire") or {}).get("rows") or []
            for i, d in enumerate(planres["dropped"]):
                out.append(f"  · {d['net']} 的 {d['pin']}({d['name']})　"
                           f"目标该脚是 {d['targetThatPin']}")
                r = rew_rows[i] if i < len(rew_rows) else None
                if not r:
                    continue
                segs = r.get("segments")
                if segs:
                    out.append(f"    板上 {r['pad']}：剪 {len(segs)} 段 / "
                               f"{r['lengthMil']} mil（层 "
                               f"{'、'.join(str(x) for x in r['layers'])}）"
                               + ("　**剪完会留孤孔**" if r.get("orphanRisk") else ""))
                elif segs == []:
                    out.append(f"    板上 {r['pad']}：没有贴着本网络的走线，不用剪")
                elif segs is None:
                    out.append(f"    板上 {r['pad']}：判不了 —— {r.get('note')}")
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

        rew = run.ctx.get("rewire")
        if rew is not None:
            L.extend(_rewire_section(rew))

        # 抢脚：目标把两个功能并到一个脚上，计划里这两条网络都撤出（不挑赢家）
        for c in (planres.get("pinClash") or []):
            L.append(f"**{c['pin']} 脚（{c['targetPinName']}）被 "
                     f"{len(c['nets'])} 条网络争用**：{'、'.join(c['nets'])}。"
                     f"{c.get('why')}。这一处**计划里没给答案**，不能说它通了。")
            L.append("")

        drafts = run.ctx.get("drafts")
        if drafts is not None:
            L.extend(_draft_section(drafts, art_dir))

        drc = run.ctx.get("drc")
        if drc is not None:
            from src.verify import review as review_mod
            L.extend(review_mod.report(drc))

        # 逐脚对照：只在**脚位真有变化**时出表。同脚位换料 48 行全是「保持」，
        # 那是噪音，不是证据 —— 出表反而把该看的 2 行埋掉。
        pin_rows_ = run.ctx.get("mcuPins") or []
        if pin_rows_ and any(r.get("changed") for r in pin_rows_):
            L.extend(_pin_table(pin_rows_))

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
    # 草稿图 + 明细：有几条挪动网络补得出，就出几张 SVG
    drafts = run.ctx.get("drafts") or {}
    if drafts.get("available"):
        dd = d / "drafts"
        dd.mkdir(exist_ok=True)
        try:
            from src.draft import router
            rows_out = []
            for r in drafts.get("rows") or []:
                wrote = ""
                for tag, rule in (("8", "8/8"), ("6", "6/6")):
                    res = r.get(f"_res{tag}")
                    if not res:
                        continue
                    svg = router.svg_of(res, str(run.project))
                    (dd / f"{r['net']}.svg").write_text(svg, encoding="utf-8")
                    wrote = rule
                    break
                rows_out.append({
                    "net": r["net"], "from": r["from"], "to": r["to"],
                    "svg": f"drafts/{r['net']}.svg" if wrote else None,
                    "by": wrote or None,
                    "ok8": (r.get("8") or {}).get("ok"),
                    "ok6": (r.get("6") or {}).get("ok"),
                    "detail": {k: v for k, v in r.items() if k in ("8", "6")},
                })
            dump("drafts.json", {"ok8": drafts.get("ok8"), "ok6": drafts.get("ok6"),
                                 "assumed": drafts.get("assumed"), "rows": rows_out})
        except Exception as e:  # noqa: BLE001
            (d / "drafts").mkdir(exist_ok=True)
            (dd / "ERROR.txt").write_text(f"草稿图没画出来：{e}", encoding="utf-8")

    drc = run.ctx.get("drc")
    if drc is not None:
        dump("drc.json", drc)

    (d / "RUN.md").write_text(render_md(run, d), encoding="utf-8")
    return d
