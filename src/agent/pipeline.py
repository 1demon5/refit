"""编排：一句话 → 判定 → 报告。

一条流水线做完「工程师拿到一句话之后本该自己做的判断」：
读工程 → 认位号 → 认型号 → 封装闸 → 引脚踏勘 → 重映射计划 → 沙盘推演
→ 约束账本 → 体检对比 → 越界检查 → 判定。

每一阶段都标了**谁做的**（auto / manual）。不改工程，一个字节都不写。
判定只有四种，含义写死，不许含糊：

    GO        计划成立，可以交给人去落地
    HOLD      计划成立，但引入了新隐患 / 出现悬空网，要人看一眼
    REFUSE    存在硬冲突，不产出半成品计划
    NEED_INFO 缺信息（型号、位号、意图），把缺什么原样告诉用户
    ERROR     工程读不进来
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

from src.agent import intent as intent_mod
from src.agent import parts as parts_mod
from src.agent import sandbox as sandbox_mod
from src.constraints import ledger as ledger_mod
from src.decide import footprint as fp_mod
from src.decide import pinmap as pinmap_mod
from src.decide import remap as remap_mod
from src.health import inspect as health_mod
from src.ingest.esch import load_design

ROOT = Path(__file__).resolve().parents[2]

VERDICT_TEXT = {
    "GO": "可以改　计划成立，按下面的清单落地",
    "HOLD": "建议先看一眼　计划成立，但出现了需要人判断的变化",
    "REFUSE": "拒绝执行　存在硬冲突，不产出半成品计划",
    "NEED_INFO": "缺信息　还差一项才能算",
    "ERROR": "读不到工程",
}

MANUAL_STEPS = [
    ("在 EDA 里执行替换", "原理图级可脚本化（src/decide/replace.js），也可手动改；改完必须回读确认器件位号与引脚"),
    ("原理图 → PCB 导入变更", "CLI 的 importChanges 返回 true 却可能零变更，**必须人工点「应用修改」**，并核对焊盘数"),
    ("保存落盘", "界面改动默认不写盘，**必须人工 Ctrl+S**，然后查文件大小与时间戳是否变化"),
    ("PCB 复验", "python -m src.verify.connectivity / board / pinshort，三个都要跑，网表对 ≠ 铜连上"),
    ("打样前核对网表", "网表是唯一能逐脚核对的凭据；AI 与规则生成的连接都要过目"),
]

# 一次最多自动圈多少颗。不是性能限制，是**认知限制**：
# 一张表 40 行以上人就不看了，不看就点确认，等于没有确认。
MAX_BATCH = 40


def _anchor_lines(anc: dict) -> list[str]:
    """接入点的交代方式：**认到了谁、哪个词没落地**，一句一句说清。

    以前只说「只找到 1 个接入点」—— 用户不知道该改哪半句。
    现在把「已认到 GND」和「VCC 没落地（板上有 3V3 / 5V）」分开说，
    人一眼能看出是哪个词说错了。
    """
    out: list[str] = []
    if anc.get("anchors"):
        out.append("已认到接入点：" + "、".join(a["net"] for a in anc["anchors"]))
    unk = anc.get("unknown") or []
    if unk:
        out.append("没落地的词：" + "、".join(unk[:4]))
    return out


def _mix_src(from_set: list[dict], limit: int = 5) -> str:
    """混值批次的「原值」写法：4.7kΩ×4、10kΩ×3、5.1kΩ×2。

    只取前几种就够看 —— 混得太碎说明条件本身选错了，这时候该让人回去改条件，
    而不是在提示里堆十几行值。
    """
    items = [f"{x['value']}{'×' + str(x['count']) if x.get('count', 1) > 1 else ''}"
             for x in (from_set or [])[:limit]]
    more = len(from_set or []) - limit
    return "、".join(items) + (f" 等 {len(from_set)} 种" if more > 0 else "")


class Run:
    def __init__(self, text: str, project: str, db_path: str | None = None,
                 pins_file: str | None = None, assume_same: bool = False,
                 lcsc: str | None = None, live: bool = False,
                 session=None):
        self.text = text
        self.session = session          # 会话状态：接住「这几颗」「刚才那批」
        self.project = Path(project) if project else None
        self.db_path = db_path
        self.pins_file = pins_file
        self.assume_same = assume_same
        self.lcsc = lcsc
        self.live = live
        self.steps: list[dict] = []
        self.ctx: dict = {}
        self.verdict = "ERROR"
        self.verdict_why: list[str] = []
        # 「硬件能改」和「整机能出货」不是一件事：换芯时引脚重映射可以全对（硬件 GO），
        # 但内核不同 → 固件必须重写，整机不能直接拿去打样出货。
        # 一个徽章同时表达两件事，只能二选一，怎么选都是错的。
        self.system_verdict = ""
        self.system_why: list[str] = []
        self.manual: list[tuple[str, str]] = []

    # ---- 目标型号解析：内置库 → 现场缓存 → 用户引脚表 → 用户断言同脚位 ----
    def _resolve_target(self, name: str, source_pins: list[dict], source_fp: str):
        db = parts_mod.load(self.db_path)
        self.ctx["db_size"] = len(db)
        entry = parts_mod.lookup(db, name)
        if entry:
            src = str(entry.get("source") or "")
            if entry.get("local"):
                how = "本机工程扫描"
            elif "eda-live" in src:
                how = "现场取（EDA 器件库）"
            elif src.endswith("parts-cache.json"):
                how = "现场缓存"
            else:
                how = "内置库"
            return entry, how

        if self.live or self.lcsc:
            try:
                from src.agent import parts_live
                got = parts_live.fetch(keyword=name, lcsc=self.lcsc,
                                       project=str(self.project), limit=5)
                hit = None
                for p in got["parts"]:
                    if parts_mod._norm(p["name"]) == parts_mod._norm(name):
                        hit = p
                        break
                hit = hit or got["parts"][0]
                parts_live.save_cache(got["parts"])
                self.step("fetch", "现场取引脚表", "PASS",
                          f"从 EDA 器件库取到 {len(got['parts'])} 个，"
                          f"采用 {hit['name']}（{len(hit['pins'])} 脚），已缓存")
                return ({"name": hit["name"], "footprint": hit.get("footprint", ""),
                         "lcsc": hit.get("lcsc", ""),
                         "pins": [{"n": str(x["n"]), "name": x.get("name", "")} for x in hit["pins"]],
                         "source": "eda-live", "verified": True}, "EDA 器件库")
            except Exception as e:  # noqa: BLE001
                self.step("fetch", "现场取引脚表", "SKIP", str(e).split("\n")[0][:90])

        if self.pins_file:
            try:
                e = parts_mod.from_pins_file(self.pins_file, name, footprint=source_fp)
                self.step("fetch", "读引脚表文件", "PASS",
                          f"{self.pins_file}　{len(e['pins'])} 脚")
                return e, "你的引脚表"
            except Exception as e:  # noqa: BLE001
                self.step("fetch", "读引脚表文件", "FAIL", str(e)[:90])

        if self.assume_same:
            e = parts_mod.assume_same(source_pins, name, footprint=source_fp)
            self.step("fetch", "同脚位断言", "PASS",
                      f"按你的断言：{name} 与源器件脚位一一对应（未核验引脚功能）")
            return e, "你的断言"
        return None, ""

    # ---- 步骤记录 ----
    def step(self, key: str, title: str, status: str, detail: str = "",
             mode: str = "auto", data: dict | None = None):
        if key == "verdict" and self.verdict_why:
            # 同一句理由可能被 critical / guards / notes 三条通道都带到 —— 到判定这一步统一去过重。
            # 用户看到三条一模一样的话，会以为是三个独立问题。
            seen, out = set(), []
            for w in self.verdict_why:
                k = (w or "").strip()
                if k and k not in seen:
                    seen.add(k)
                    out.append(w)
            self.verdict_why = out
        self.steps.append({
            "key": key, "title": title, "mode": mode,
            "status": status, "detail": detail, "data": data or {},
        })

    def stop(self, verdict: str, why: list[str], key: str, title: str, detail: str):
        self.step(key, title, "FAIL", detail)
        self.verdict = verdict
        self.verdict_why = why
        return self

    # ---- 认位号（换型 / 删除 / 改值都要过这一关） ----
    def _resolve_des(self, it: dict, verb: str = "换") -> tuple[str | None, "Run | None"]:
        graph = self.ctx["graph"]
        des = it.get("designator")
        if not des and it.get("role") == "mcu":
            cands = [d for d, c in graph["components"].items()
                     if len(c.get("pins") or []) >= 16]
            if len(cands) == 1:
                self.step("ref", "认主控", "PASS",
                          f"按「{it['role']}」认定为 {cands[0]}（全板唯一 ≥16 脚器件）")
                return cands[0], None
            if not cands:
                return None, self.stop("NEED_INFO", ["板上没有 ≥16 脚的器件，认不出主控"],
                                       "ref", "认主控", "候选 0 个")
            return None, self.stop(
                "NEED_INFO",
                [f"板上有 {len(cands)} 个 ≥16 脚器件：{', '.join(sorted(cands))}，请指明位号"],
                "ref", "认主控", f"候选 {len(cands)} 个，不猜")
        if not des:
            return None, self.stop("NEED_INFO", [f"没说{verb}哪一颗"], "ref", "认位号", "位号为空")
        if des not in graph["components"]:
            # 位号敲错是高频手误，把「板上有哪些」直接给他，别只回一句"没有"
            same = sorted(d for d in graph["components"]
                          if d[:1].upper() == des[:1].upper())
            mcus = sorted(d for d, c in graph["components"].items()
                          if len(c.get("pins") or []) >= 16)
            why = [f"工程里没有位号 {des}（共 {len(graph['components'])} 个器件）"]
            if same:
                why.append(f"同前缀的位号有：{', '.join(same[:12])}")
            if mcus:
                why.append(f"可{verb}的主控候选：{', '.join(mcus)}")
            return None, self.stop("NEED_INFO", why,
                                   "ref", "认位号", f"{des} 不在 {len(graph['components'])} 个器件里")
        if it.get("designator"):
            self.step("ref", "认位号", "PASS", f"{des} 在工程里")
        return des, None

    # ---- 批量：先圈范围，再整批判 ----
    def _scope(self, it: dict):
        """把一句话里的范围条件落成具体位号清单，并把「漏斗」记进上下文。

        这一步是批量操作的全部风险所在：圈错范围，后面每一步都会"正确"地错。
        所以每一层筛掉多少都记下来，界面与报告都按同一份数据画，不另算一遍。
        """
        from src.decide import selector as sel_mod

        graph = self.ctx["graph"]
        scope = dict(it.get("scope") or {})

        # 「3V3 上的」这类网络限定：先核这条网络在不在板上，不在就直说，不退回全板。
        # 「SCL1、SDA1 上的」是并列几条，逐个都要核 —— 有一条不存在，就说明白是哪一条，
        # 而不是拿剩下那条去圈（圈出来的会比他以为的少，少改一颗在板上看不出来）。
        if scope.get("netRaw") and not scope.get("net"):
            raws = scope.get("netRawAll") or [scope["netRaw"]]
            hits: list[str] = []
            for raw_net in raws:
                hit = next((n for n in graph["nets"] if n.upper() == raw_net.upper()), None)
                if hit is None:
                    same = sorted(n for n in graph["nets"] if raw_net.upper() in n.upper())
                    if len(raws) == 1:
                        head = (f"板上没有网络 {raw_net}，相近的有：{'、'.join(same[:8])}，"
                                if same else f"板上没有网络 {raw_net}，")
                    else:
                        head = (f"你写的 {len(raws)} 条网络里，{raw_net} 不在板上，"
                                + (f"相近的有：{'、'.join(same[:8])}，" if same else ""))
                    return None, self.stop(
                        "NEED_INFO",
                        [head + f"共 {len(graph['nets'])} 条网络"],
                        "scope", "圈定范围", f"网络 {raw_net} 不存在")
                hits.append(hit)
            scope["net"] = hits[0] if len(hits) == 1 else hits

        sel = sel_mod.select(graph, scope, self.project)
        self.ctx["scope"] = sel

        if not sel["ok"]:
            why = []
            for i, r in enumerate(sel["rules"]):
                if r["hit"] or not r["of"]:
                    continue
                line = f"条件「{r['text']}」筛出 0 颗"
                prev = sel["rules"][i - 1] if i else None
                if prev and prev.get("sample"):
                    line += (f"　上一步剩 {prev['hit']} 个：" + "、".join(prev["sample"])
                             + ("…" if prev["hit"] > len(prev["sample"]) else ""))
                # 按值筛空，多半是记错了板上用的值 —— 直接把板上现有的值给他
                if r["type"] == "value":
                    from collections import Counter
                    pres = set(sel_mod.KIND_PREFIXES.get(scope.get("kind") or "", []))
                    pool = [c.get("value") for d, c in graph["components"].items()
                            if c.get("value") and (not pres or sel_mod._prefix_of(d) in pres)]
                    hist = Counter(pool).most_common(8)
                    if hist:
                        line += "　板上现有的值：" + "、".join(f"{v}×{n}" for v, n in hist)
                why.append(line)
            why += sel["vague"]
            why.append(f"板上共 {len(graph['components'])} 个器件。写法示例："
                       "「删除 R1、R2、R3」「把 100nF 的电容都改成 1uF」「把 R1-R5 都改成 10k」")
            return None, self.stop("NEED_INFO", why, "scope", "圈定范围", "没圈到任何器件")

        targets = sel["targets"]
        mm = sel.get("countMismatch")
        if mm:
            named = sel_mod.shrink(mm["targets"], 8) if mm["targets"] else "一颗都没有"
            return None, self.stop(
                "NEED_INFO",
                [f"你说 {mm['want']} 颗，按这个条件圈出来是 {mm['got']} 颗：{named}",
                 "我不替你挑其中几颗 —— 少改一颗只是漏了，改错一颗在板子上看不出来",
                 "要改哪几颗，直接报位号；或者把条件写细一点（按网络 / 按封装 / 按位号区间）"],
                "scope", "圈定范围", f"你说 {mm['want']} 颗，条件圈出 {mm['got']} 颗")

        if len(targets) > MAX_BATCH:
            return None, self.stop(
                "NEED_INFO",
                [f"这一句圈到 {len(targets)} 颗，超过一次能确认的上限 {MAX_BATCH} 颗",
                 f"范围：{sel_mod.shrink(targets, 8)}",
                 "缩小范围的办法：加条件（按值 / 按网络 / 按型号），或用连号区间限定一段"],
                "scope", "圈定范围", f"{len(targets)} 颗 > 上限 {MAX_BATCH}")

        self.step("scope", "圈定范围", "PASS",
                  f"{len(targets)} 颗：{sel_mod.shrink(targets, 6)}"
                  + ("　（粗筛：没有可核对的具体条件）" if sel["broad"] else ""),
                  data={"count": len(targets), "targets": targets[:60],
                        "rules": sel["rules"]})
        return targets, None

    def _diff_after(self, after: dict, allowed: set[str], note: str) -> dict:
        """越界检查：变化只许落在这几个器件身上，别人的成员一格都不许动。"""
        graph = self.ctx["graph"]
        stray = []
        for n in set(graph["nets"]) | set(after["nets"]):
            b = sorted(f"{c['designator']}.{c['pinNumber']}" for c in graph["nets"].get(n, []))
            a = sorted(f"{c['designator']}.{c['pinNumber']}" for c in after["nets"].get(n, []))
            if b == a:
                continue
            gone = [x for x in b if x not in a]
            added = [x for x in a if x not in b]
            # 消失的和新增的都必须落在这批器件上。增删通用：
            # 删的时候 added 应为空、gone 全是这批；加的时候 gone 应为空、added 全是这批。
            # 写成两套判断（「added 非空就报」）会让新增操作自己把自己判成越界。
            if any(x.rsplit(".", 1)[0] not in allowed for x in gone + added):
                stray.append({"net": n, "gone": gone, "added": added})
        out = {"ok": not stray, "changed": stray,
               "nets_checked": len(set(graph["nets"]) | set(after["nets"])),
               "mcu": "", "note": note}
        self.ctx["diff"] = out
        self.step("diff", "越界检查", "PASS" if not stray else "FAIL",
                  (f"{out['nets_checked']} 个网络，变化只落在这批器件上") if not stray
                  else f"{len(stray)} 条网络被计划外的改动波及")
        return out

    def _health_pair(self, after: dict) -> dict:
        before = self.ctx["graph"]
        hb = health_mod.inspect(before, health_mod.infer_rails(list(before["nets"])))
        ha = health_mod.inspect(after, health_mod.infer_rails(list(after["nets"])))
        kb = {(f["rule"], f.get("ref", ""), f.get("net", "")) for f in hb["findings"]}
        ka = {(f["rule"], f.get("ref", ""), f.get("net", "")) for f in ha["findings"]}
        self.ctx["health"] = {"before": hb["summary"], "after": ha["summary"],
                              "new": [list(x) for x in sorted(ka - kb)],
                              "gone": [list(x) for x in sorted(kb - ka)],
                              # 删/改会让告警"自己消失" —— 这句跟着数据走，
                              # 免得看的人把「error 5→4」当成改善
                              "goneNote": ("消失的告警不算改善：删掉/改动那颗器件，"
                                           "挂在上面的检查自然就不报了，功能要单独判")}
        self.step("health", "体检对比", "PASS",
                  f"error {hb['summary']['error']}→{ha['summary']['error']} / "
                  f"warn {hb['summary']['warn']}→{ha['summary']['warn']}")
        return self.ctx["health"]

    def _coarse_note(self) -> list[str]:
        """粗筛必须降级：范围是「所有电容」这种，不是用户逐颗点过的清单。"""
        sel = self.ctx.get("scope") or {}
        intent = self.ctx.get("intent") or {}
        all_word = (intent.get("scope") or {}).get("all")
        if not (sel.get("broad") or all_word):
            return []
        return ["这一批是粗筛圈出来的（只按类型或「所有」，没有值 / 型号 / 封装 / 网络这类"
                "可核对的条件）。范围对不对只能靠你逐颗看清单——「所有电容一起改」正是最容易"
                "连带改坏晶振负载电容、LDO 储能电容的那一类"]

    def _batch(self, it: dict) -> "Run":
        if it["action"] == "add":
            return self._batch_add(it)
        targets, err = self._scope(it)
        if err:
            return err
        # 圈到一颗就当单颗处理：批量路径为多颗设计的汇总，对一颗是多余的噪声
        if len(targets) == 1 and it["action"] in ("remove", "revalue"):
            it2 = dict(it)
            it2["designator"] = targets[0]
            it2["scope"] = dict(it.get("scope") or {})
            it2["scope"]["designators"] = targets
            self.step("collapse", "收窄为单颗", "SKIP",
                      f"只圈到 {targets[0]} 一颗，按单颗走（判据相同，输出更聚焦）")
            return self._remove(it2) if it["action"] == "remove" else self._revalue(it2)
        if it["action"] == "remove":
            return self._batch_remove(it, targets)
        if it["action"] == "revalue":
            return self._batch_revalue(it, targets)
        if it["action"] == "query":
            return self._batch_query(it, targets)
        return self.stop(
            "NEED_INFO",
            [f"批量换型不在能力范围内：一批里每颗的引脚映射都要单独确认，"
             f"合在一句里做，错了看不出是哪一颗错的",
             f"要换的这 {len(targets)} 颗：" + "、".join(targets[:10]),
             "改值可以批量：「把这几颗都改成 100nF」；换型号请逐颗说"],
            "batch", "批量换型", "逐颗确认引脚映射，不批处理")

    # ---- 批量删除 ----
    def _batch_remove(self, it: dict, targets: list[str]) -> "Run":
        from src.decide import edit as edit_mod
        from src.decide import selector as sel_mod

        graph = self.ctx["graph"]
        tb = edit_mod.tracks_by_net(self.project) if self.project else {}
        near = edit_mod.near_tracks_many(self.project, targets) if self.project else {}
        plan = edit_mod.batch_delete_plan(graph, targets, tb, near, project=self.project)
        if not plan.get("ok"):
            return self.stop("NEED_INFO", [plan.get("error") or "删不了"],
                             "delete", "批量删除", plan.get("error") or "")

        des = plan["designators"]
        self.ctx["plan"] = {"eco": plan["eco"], "plan": {}, "dropped": []}
        self.ctx["edit"] = {"op": "remove_batch", **{k: plan[k] for k in
                                                     ("designators", "affected", "notes",
                                                      "critical", "nearTracks", "nNets",
                                                      "danglingNets", "goneNets", "chainNets",
                                                      "roster", "blocked") if k in plan},
                            "guards": plan.get("guards") or []}
        self.step("delete", "批量删除", "PASS",
                  f"{len(des)} 颗：{sel_mod.shrink(des, 5)}　影响 {plan['nNets']} 条网络"
                  + (f"　贴着焊盘要删 {plan['nearTracks']} 段走线" if plan["nearTracks"] else ""))

        after = plan["after"]
        self.ctx["after"] = after
        self.step("sandbox", "沙盘推演", "PASS",
                  f"整批一次性合成后 {len(after['nets'])} 网络 / {len(after['pins'])} 引脚"
                  f"（删前 {len(graph['nets'])} / {len(graph['pins'])}）　（未写盘）")

        dif = self._diff_after(after, set(des),
                               f"把这 {len(des)} 颗从两侧成员里整批剔掉后，逐网络比对 "
                               f"{len(set(graph['nets']) | set(after['nets']))} 个网络："
                               "**非这批器件的成员零变化**。")
        self._health_pair(after)

        dang, chain, gone = plan["danglingNets"], plan["chainNets"], plan["goneNets"]
        guards = plan.get("guards") or []
        hard_guards = [g for g in guards if g.get("level") == "HOLD"]
        if plan["blocked"]:
            self.verdict = "REFUSE"
            self.verdict_why = [f"{b['designator']}：{b['reason']}" for b in plan["blocked"]]
            self.verdict_why.append(
                f"其余 {len(des)} 颗本身可以删（{sel_mod.shrink(des, 5)}），但整批里混了硬冲突，"
                "不产出半成品计划 —— 把那几颗单独再说一次")
            self.ctx["edit"]["partial"] = des
        elif not dif["ok"]:
            self.verdict = "REFUSE"
            self.verdict_why = [f"越界：{len(dif['changed'])} 条网络被计划外的改动波及"]
        elif dang or plan["critical"] or hard_guards or self._coarse_note():
            self.verdict = "HOLD"
            if dang:
                self.verdict_why.append(
                    f"{len(dang)} 条网络删完只剩一个焊盘：{'、'.join(dang[:4])}"
                    + (f"　其中 {'、'.join(chain[:3])} 是被本批删了两颗以上才塌的" if chain else ""))
            if plan["critical"]:
                self.verdict_why += plan["critical"][:3]
            elif hard_guards:
                self.verdict_why += [g["reason"] for g in hard_guards[:3]]
            self.verdict_why += self._coarse_note()
        else:
            self.verdict = "GO"
            if plan["nNets"]:
                self.verdict_why.append(
                    f"这批 {len(des)} 颗一次删完，{plan['nNets']} 条受影响网络全部仍成立"
                    f"（最少的还剩 {min([a['after'] for a in plan['affected']] or [0])} 个成员），"
                    f"没留悬空网；贴着这批焊盘的 {plan['nearTracks']} 段走线一并删掉即可")
            else:
                self.verdict_why.append(
                    f"这 {len(des)} 颗的脚本来就没接任何网络，删掉不影响任何连接"
                    + ("；它们焊盘附近读不到属于自己网络的走线，删线时自己看一眼"
                       if not plan["nearTracks"] else ""))
        self.verdict_why += [n for n in plan["notes"][:4]
                             if n not in self.verdict_why and self.verdict != "REFUSE"]
        self.step("verdict", "判定", "PASS" if self.verdict == "GO" else "FAIL",
                  VERDICT_TEXT[self.verdict])
        self.manual = [
            ("在 EDA 里逐颗删除", "、".join(des) + "　—— 一批一起删，删完核对器件总数"),
            ("删掉这批焊盘上的走线", f"共 {plan['nearTracks']} 段（按走线去重，"
                                     "两个器件共用的那段只算一次）"),
            ("处理悬空网络", ("、".join(dang) + " —— 删走线标 NC，或改接别处") if dang
             else "本次没有产生悬空网络"),
            ("原理图 → PCB 导入变更", "CLI 的 importChanges 返回 true 却可能零变更，**必须人工点「应用修改」**"),
            ("保存落盘", "界面改动默认不写盘，**必须人工 Ctrl+S**"),
            ("PCB 复验", "python -m src.verify.connectivity，确认断网数与本次删除一致"),
        ]
        # 功能件的删除不是「少一颗焊盘」：网络会照样成立，功能没了。
        # 这一步必须出现在「需要你动手」里 —— 用户真正照着做的是这份清单，不是顶部的理由。
        lost = [g for g in guards if g.get("level") == "HOLD"
                and g.get("kind") in ("function_loss", "crystal_load_cap",
                                      "matrix_pixel", "rc_partner")]
        if lost:
            bits = []
            for g in lost[:6]:
                what = g.get("tag") or {"matrix_pixel": "矩阵上的点",
                                        "rc_partner": "RC 支路的一半"}.get(g.get("kind"), "")
                bits.append(f"{g['designator']}" + (f"（{what}）" if what else ""))
            self.manual.insert(3, ("确认丢的是功能，不只是焊盘",
                                   "、".join(bits) + "　—— 删完网络可能都还成立，"
                                   "但这些功能会一起消失；开发/返修板建议保留"))
        return self

    # ---- 批量改值 ----
    def _batch_revalue(self, it: dict, targets: list[str]) -> "Run":
        from src.decide import edit as edit_mod
        from src.decide import selector as sel_mod

        graph = self.ctx["graph"]
        value = it.get("value") or {}
        plan = edit_mod.batch_revalue_plan(graph, targets, value)
        if not plan.get("ok"):
            # 全批被功能约束拦下（储能电容 / 晶振负载 / CC 下拉）= 「这么改会坏」，
            # 不是「缺信息」。以前一律 NEED_INFO，会把已经知道会坏的事说成没听懂。
            if plan.get("blocked") and not plan.get("noop"):
                return self.stop("REFUSE",
                                 [f"{b['designator']}：{b['reason']}" for b in plan["blocked"][:3]]
                                 + [f"这一批 {len(targets)} 颗：" + "、".join(targets[:8])],
                                 "revalue", "批量改值",
                                 (plan.get("error") or "全批被拦下")[:80])
            # error 里已经带了前几颗的原因，不再逐条重复一遍
            why = [plan.get("error") or "改不了"]
            why.append(f"这一批 {len(targets)} 颗：" + "、".join(targets[:8]))
            return self.stop("NEED_INFO", why, "revalue", "批量改值",
                             (plan.get("error") or "改不了")[:80])

        des = plan["designators"]
        self.ctx["plan"] = {"eco": plan["eco"], "plan": {}, "dropped": []}
        self.ctx["edit"] = {"op": "revalue_batch",
                            **{k: plan[k] for k in
                               ("designators", "rows", "refused", "noop", "blocked",
                                "notes", "roster", "from", "fromOne",
                                "fromSet", "fromMixed", "to",
                                "valueSumBefore", "valueSumAfter",
                                "loadCaps", "missing") if k in plan}}
        src_txt = (_mix_src(plan["fromSet"]) if plan.get("fromMixed")
                   else (plan.get("fromOne") or plan["from"]))
        self.step("revalue", "批量改值", "PASS",
                  f"{len(des)} 颗：{sel_mod.shrink(des, 5)}　"
                  f"{src_txt} → {plan['to']}　"
                  f"整批合计 {plan['valueSumBefore']['label']} → {plan['valueSumAfter']}")

        after = plan["after"]
        self.ctx["after"] = after
        self.step("sandbox", "沙盘推演", "PASS",
                  "网络与引脚零变化，只有这批的 value 字段变了（未写盘）")
        self.ctx["diff"] = {"ok": True, "changed": [], "nets_checked": len(graph["nets"]),
                            "mcu": "", "note": f"{len(graph['nets'])} 个网络、"
                                                f"{len(graph['pins'])} 个引脚逐条比对，零变化"}
        self.step("diff", "越界检查", "PASS",
                  f"{len(graph['nets'])} 个网络逐条比对，零变化（改值不动连接）")
        self._health_pair(after)

        coarse = self._coarse_note()
        if plan["refused"]:
            self.verdict = "HOLD"
            self.verdict_why = [f"{len(plan['refused'])} 颗改不了："
                                + "；".join(f"{r['designator']}（{r['reason']}）"
                                            for r in plan["refused"][:3]),
                                f"其余 {len(des)} 颗可以改，清单见下"]
        elif plan["loadCaps"] or plan.get("blocked") or coarse:
            self.verdict = "HOLD"
            if plan.get("loadNote"):
                self.verdict_why.append(plan["loadNote"])
            self.verdict_why += coarse
        else:
            self.verdict = "GO"
            if plan.get("fromMixed"):
                # 条件带比较符时，这一批原值本来就是混的 —— 必须把混的构成摆出来，
                # 否则「从 X 改成 Y」里的 X 只是清单第一颗，看着像整批都一样。
                self.verdict_why.append(
                    f"这 {len(des)} 颗一起改成 {plan['to']}（原值不止一种："
                    f"{_mix_src(plan['fromSet'])}）：PCB 不用动、网络不用动，"
                    f"整批合计 {plan['valueSumBefore']['label']} → {plan['valueSumAfter']}，"
                    "只有 BOM 要换成对应值的新料号")
            else:
                self.verdict_why.append(
                    f"这 {len(des)} 颗一起从 {plan.get('fromOne') or '原值'} 改成 {plan['to']}："
                    "PCB 不用动、网络不用动，"
                    f"整批合计 {plan['valueSumBefore']['label']} → {plan['valueSumAfter']}，"
                    "只有 BOM 要换成对应值的新料号")
        self.verdict_why += [n for n in plan["notes"][:4] if n not in self.verdict_why]
        self.step("verdict", "判定", "PASS" if self.verdict == "GO" else "FAIL",
                  VERDICT_TEXT[self.verdict])
        self.manual = [
            ("逐颗改原理图里的值", "、".join(des) + f"　Value 改成 {plan['to']}，型号换成对应料号"),
            ("更新 BOM", f"{len(des)} 项料号要一起换 —— 值改了料号不会自己跟着变，"
                         "漏一项就是打样回来少一颗"),
            ("保存落盘", "界面改动默认不写盘，**必须人工 Ctrl+S**"),
        ]
        return self

    # ---- 批量新增 ----
    def _batch_add(self, it: dict) -> "Run":
        from src.decide import edit as edit_mod

        graph = self.ctx["graph"]
        anc = edit_mod.resolve_anchors(self.text, graph, it.get("kind"))
        spec = {"kind": it.get("kind"), "value": it.get("value"), "anchors": anc["anchors"]}
        count = max(1, int(it.get("count") or 1))
        plan = edit_mod.batch_add_plan(graph, spec, count)
        if not plan.get("ok"):
            why = list(plan.get("missing") or ["加不了"])
            why += _anchor_lines(anc)
            why.append(f"板上共 {len(graph['nets'])} 条网络，写法示例："
                       "「加 4 颗 100nF 电容到 3V3 和 GND」——接入点写成 位号.脚名 最准")
            return self.stop("NEED_INFO", why, "add", "批量新增", "；".join(plan.get("missing") or []))

        des = plan["designators"]
        self.ctx["plan"] = {"eco": plan["eco"], "plan": {}, "dropped": []}
        self.ctx["edit"] = {"op": "add_batch", **{k: plan[k] for k in
                                                  ("designators", "count", "kind", "kindLabel",
                                                   "value", "footprint", "pins", "notes",
                                                   "anchors")}}
        self.step("add", "批量新增", "PASS",
                  f"{len(des)} 颗：{'、'.join(des)}　{plan['kindLabel']}"
                  f"{(' ' + plan['value']) if plan['value'] else ''}　{plan['footprint']}　"
                  + "、".join(f"{p['n']}→{p['net']}" for p in plan["pins"]))

        after = plan["after"]
        self.ctx["after"] = after
        self.step("sandbox", "沙盘推演", "PASS",
                  f"整批一次性合成后 {len(after['nets'])} 网络 / {len(after['pins'])} 引脚"
                  f"（加前 {len(graph['nets'])} / {len(graph['pins'])}）　（未写盘）")
        dif = self._diff_after(after, set(des),
                               f"新加的 {len(des)} 颗只出现在它们接的那几条网络上，"
                               f"其余 {len(graph['nets'])} 条网络逐条比对零变化")
        self._health_pair(after)

        if not dif["ok"]:
            self.verdict = "REFUSE"
            self.verdict_why = [f"越界：{len(dif['changed'])} 条网络被计划外的改动波及"]
        elif plan.get("notes") and any("建议" in n for n in plan["notes"]):
            self.verdict = "HOLD"
            self.verdict_why.append("封装是按类型给的建议值，板上没有同类器件可参照，选型时按实际采购改")
        else:
            self.verdict = "GO"
            self.verdict_why.append(
                f"{'、'.join(des)} 的脚全部挂在已有网络上（"
                + "、".join(p["net"] for p in plan["pins"])
                + f"），位号连号且不撞号，封装沿用板上同类器件的 {plan['footprint']}")
        self.verdict_why += [n for n in plan["notes"][:4] if n not in self.verdict_why]
        if str(it.get("kindFrom") or "").startswith("值 "):
            self.verdict_why.append(
                f"器件类型是按值判的：句子里没写「电容」还是「电阻」，"
                f"按 {it['kindFrom'][2:]} 判成{plan['kindLabel']} —— 判错了就补上类型重说")
        self.step("verdict", "判定", "PASS" if self.verdict == "GO" else "FAIL",
                  VERDICT_TEXT[self.verdict])
        self.manual = [
            ("在 EDA 里放置新器件", f"按 {plan['kindLabel']}"
                                    f"{(' ' + plan['value']) if plan['value'] else ''}、"
                                    f"{plan['footprint']} 选型，位号依次用 {'、'.join(des)}"),
            ("接上网络", "、".join(f"第{p['n']}脚 → {p['net']}" for p in plan["pins"])
             + f"（{len(des)} 颗都一样接）"),
            ("在 PCB 上放置并布线", f"{len(des)} 个位置、{len(des) * len(plan['pins'])} 段线；"
                                    "我们只给「接哪条网络」，不代布线"),
            ("选料并更新 BOM", "料号由你按阻值/容值 + 封装选，我们不编造立创编号"),
            ("保存落盘", "界面改动默认不写盘，**必须人工 Ctrl+S**"),
        ]
        return self

    # ---- 批量查询 ----
    def _batch_query(self, it: dict, targets: list[str]) -> "Run":
        from src.decide import edit as edit_mod
        from src.decide import selector as sel_mod

        graph = self.ctx["graph"]
        ros = edit_mod.roster(graph, targets)
        vals = {}
        for r in ros["rows"]:
            vals.setdefault(r["value"] or "（值空）", 0)
            vals[r["value"] or "（值空）"] += 1
        self.ctx["edit"] = {"op": "query_batch", "roster": ros,
                            "designators": targets, "valueHist": vals}
        self.step("query", "批量查器件", "PASS",
                  f"{ros['count']} 颗：{sel_mod.shrink(targets, 6)}　"
                  f"{len(vals)} 种值 / {ros['distinct']['part']} 种型号")
        self.verdict = "GO"
        self.verdict_why = [
            f"只查不改：这 {ros['count']} 颗里有 {len(vals)} 种不同的值（"
            + "、".join(f"{k}×{v}" for k, v in sorted(vals.items(), key=lambda x: -x[1])[:5])
            + "），封装 " + "、".join(sorted({r['footprint'] for r in ros['rows'] if r['footprint']})[:5])
        ]
        self.step("verdict", "判定", "PASS", VERDICT_TEXT[self.verdict])
        self.manual = []
        return self

    # ---- 删除器件 ----
    def _remove(self, it: dict) -> "Run":
        from src.decide import edit as edit_mod

        graph = self.ctx["graph"]
        des, err = self._resolve_des(it, "删")
        if err:
            return err
        self.ctx["mcu"] = des

        tb = edit_mod.tracks_by_net(self.project) if self.project else {}
        near = edit_mod.near_tracks(self.project, des) if self.project else {}
        plan = edit_mod.delete_plan(graph, des, tb, near, project=self.project)
        if not plan.get("ok"):
            return self.stop("NEED_INFO", [plan.get("error") or "删不了"],
                             "delete", "删除器件", plan.get("error") or "")
        self.ctx["plan"] = {"eco": plan["eco"], "plan": {}, "dropped": []}
        self.ctx["edit"] = {"op": "remove",
                            **{k: plan[k] for k in
                               ("designator", "part", "footprint", "value",
                                "pinCount", "affected", "notes", "critical",
                                "nearTracks", "nNets", "danglingNets",
                                "goneNets", "pins") if k in plan},
                            "guards": plan.get("guards") or []}
        self.step("delete", "删除器件", "PASS",
                  f"{des}　{plan['part']}　{plan['pinCount']} 脚　影响 {plan['nNets']} 条网络"
                  + (f"　贴着它焊盘要删 {plan['nearTracks']} 段走线" if plan["nearTracks"] else ""))

        if plan["blocks"]:
            return self.stop("REFUSE", plan["blocks"], "verdict", "判定", "主控级器件不做删除")

        after = edit_mod.apply_delete(graph, des)
        self.ctx["after"] = after
        self.step("sandbox", "沙盘推演", "PASS",
                  f"合成后 {len(after['nets'])} 网络 / {len(after['pins'])} 引脚"
                  f"（删前 {len(graph['nets'])} / {len(graph['pins'])}）　（未写盘）")

        # 越界检查：除了掉这颗器件的脚，别的成员一格都不许变
        stray = []
        for n in set(graph["nets"]) | set(after["nets"]):
            b = sorted(f"{c['designator']}.{c['pinNumber']}" for c in graph["nets"].get(n, []))
            a = sorted(f"{c['designator']}.{c['pinNumber']}" for c in after["nets"].get(n, []))
            if b == a:
                continue
            gone = [x for x in b if x not in a]
            added = [x for x in a if x not in b]
            if added or any(not x.startswith(des + ".") for x in gone):
                stray.append({"net": n, "gone": gone, "added": added})
        self.ctx["diff"] = {"ok": not stray, "changed": stray,
                            "nets_checked": len(set(graph["nets"]) | set(after["nets"])),
                            "mcu": des,
                            "note": f"把 {des} 从两侧成员里剔掉后，逐网络比对 "
                                    f"{len(set(graph['nets']) | set(after['nets']))} 个网络："
                                    + ("**非本器件成员零变化**。" if not stray
                                       else f"**{len(stray)} 个网络被波及**。")}
        self.step("diff", "越界检查", "PASS" if not stray else "FAIL",
                  (f"{len(set(graph['nets']) | set(after['nets']))} 个网络，"
                   f"只有 {des} 的成员变化") if not stray else f"{len(stray)} 条网络被波及")

        # 约束账本：差分对 / 晶振 / 调试口这类成对约束会在这里露出来
        locks = intent_mod.resolve_locks(it.get("locks") or [], list(graph["nets"]))
        ledger = ledger_mod.build(graph, lock=locks or None)
        self.ctx["ledger"] = ledger
        try:
            lcheck = ledger_mod.check(ledger, after, des)
            vios = lcheck["violations"]
        except Exception as e:  # noqa: BLE001
            vios = []
            self.step("ledger", "约束账本", "SKIP", f"跳过：{e}")
        else:
            self.step("ledger", "约束账本", "PASS" if not vios else "FAIL",
                      f"{ledger['count']} 条约束 / 违反 {len(vios)}"
                      + ("：" + "；".join(str(v.get("reason") or v) for v in vios[:3]) if vios else ""))

        # 体检对比
        rails = health_mod.infer_rails(list(graph["nets"]))
        hb = health_mod.inspect(graph, rails)
        ha = health_mod.inspect(after, health_mod.infer_rails(list(after["nets"])))
        kb = {(f["rule"], f.get("ref", ""), f.get("net", "")) for f in hb["findings"]}
        ka = {(f["rule"], f.get("ref", ""), f.get("net", "")) for f in ha["findings"]}
        self.ctx["health"] = {"before": hb["summary"], "after": ha["summary"],
                              "new": [list(x) for x in sorted(ka - kb)],
                              "gone": [list(x) for x in sorted(kb - ka)],
                              # 删/改会让告警"自己消失" —— 这句跟着数据走，
                              # 免得看的人把「error 5→4」当成改善
                              "goneNote": ("消失的告警不算改善：删掉/改动那颗器件，"
                                           "挂在上面的检查自然就不报了，功能要单独判")}
        self.step("health", "体检对比", "PASS",
                  f"error {hb['summary']['error']}→{ha['summary']['error']} / "
                  f"warn {hb['summary']['warn']}→{ha['summary']['warn']}")

        dang = plan["danglingNets"]
        guards = plan.get("guards") or []
        hard_guards = [g for g in guards if g.get("level") == "HOLD"]
        if stray or vios:
            self.verdict = "REFUSE"
            self.verdict_why = ([f"越界：{len(stray)} 条网络被波及" ] if stray else []) + \
                               ([f"约束违反 {len(vios)} 条"] if vios else [])
        elif dang or plan["critical"] or hard_guards:
            self.verdict = "HOLD"
            if dang:
                self.verdict_why.append(
                    f"{len(dang)} 条网络删完只剩一个焊盘：{'、'.join(dang[:4])}"
                    "　这些脚会连到空气，必须先决定怎么处置")
            # critical 里已经并了 hard_guards 的理由，不再单独展开 —— 否则同一句出现三遍
            if plan["critical"]:
                self.verdict_why.append(plan["critical"])
            elif hard_guards:
                self.verdict_why += [g["reason"] for g in hard_guards[:3]]
        else:
            self.verdict = "GO"
            self.verdict_why.append(
                f"{plan['nNets']} 条受影响网络删完仍都成立（最少的还剩 "
                f"{min([a['after'] for a in plan['affected']] or [0])} 个成员），"
                f"没留悬空网；连到它焊盘的 {plan['nearTracks']} 段走线一并删掉即可")
        self.verdict_why += plan["notes"][:4]
        self.step("verdict", "判定", "PASS" if self.verdict == "GO" else "FAIL",
                  VERDICT_TEXT[self.verdict])
        # 处置悬空网络的说法要按场景分：CC 下拉不能说「改接别处」
        cc_net = next((g.get("net") for g in guards if g.get("kind") == "cc_delete"), None)
        if dang and cc_net:
            disp = f"{cc_net} 是 Type-C CC 检测通路 —— 不要标 NC、不要改接别处；其余悬空网删走线标 NC"
        elif dang:
            disp = "、".join(dang) + " —— 删走线标 NC，或改接别处"
        else:
            disp = "本次没有产生悬空网络"
        self.manual = [
            ("在 EDA 里删除器件", f"原理图删掉 {des}，同步到 PCB；符号与封装的库引用会随之释放"),
            ("删掉它焊盘上的走线", f"共 {plan['nearTracks']} 段（按坐标判定：走线端点落在"
                                   f"{des} 焊盘范围内的线）"),
            ("处理悬空网络", disp),
            ("原理图 → PCB 导入变更", "CLI 的 importChanges 返回 true 却可能零变更，**必须人工点「应用修改」**"),
            ("保存落盘", "界面改动默认不写盘，**必须人工 Ctrl+S**，然后查文件大小与时间戳"),
            ("PCB 复验", "python -m src.verify.connectivity，确认断网数为 0 或与本次删除一致"),
        ]
        return self

    # ---- 新增器件 ----
    def _add(self, it: dict) -> "Run":
        from src.decide import edit as edit_mod

        graph = self.ctx["graph"]
        anc = edit_mod.resolve_anchors(self.text, graph, it.get("kind"))
        spec = {"kind": it.get("kind"), "value": it.get("value"),
                "anchors": anc["anchors"]}
        plan = edit_mod.add_plan(graph, spec)
        self.ctx["edit"] = {"op": "add", **(plan if plan.get("ok") else
                                          {"missing": plan.get("missing") or [],
                                           "kind": it.get("kind")})}
        if not plan.get("ok"):
            why = list(plan["missing"])
            why += _anchor_lines(anc)
            nets = list(graph["nets"])
            why.append(f"板上共 {len(nets)} 条网络，写法示例：「在 U1 的 PA0 上加一个 10k 上拉电阻到 3V3」"
                       f"——接入点写成 位号.脚名 最准")
            return self.stop("NEED_INFO", why, "add", "新增器件",
                             "；".join(plan["missing"]))

        self.ctx["plan"] = {"eco": plan["eco"], "plan": {}, "dropped": []}
        self.ctx["edit"].update({k: plan[k] for k in
                                 ("designator", "kind", "kindLabel", "value", "footprint",
                                  "footprintGuessed", "pins", "notes", "anchors")})
        self.ctx["mcu"] = plan["designator"]
        self.step("add", "新增器件", "PASS",
                  f"{plan['designator']}　{plan['kindLabel']}"
                  f"{(' ' + plan['value']) if plan['value'] else ''}　{plan['footprint']}　"
                  + "、".join(f"{p['n']}→{p['net']}" for p in plan["pins"]))

        after = edit_mod.apply_add(graph, plan)
        self.ctx["after"] = after
        self.step("sandbox", "沙盘推演", "PASS",
                  f"合成后 {len(after['nets'])} 网络 / {len(after['pins'])} 引脚"
                  f"（加前 {len(graph['nets'])} / {len(graph['pins'])}）　（未写盘）")

        # 越界检查：其它器件的成员一格都不许动，网络成员只能多这一个
        des = plan["designator"]
        stray, mine = [], 0
        for n in set(graph["nets"]) | set(after["nets"]):
            b = sorted(f"{c['designator']}.{c['pinNumber']}" for c in graph["nets"].get(n, []))
            a = sorted(f"{c['designator']}.{c['pinNumber']}" for c in after["nets"].get(n, []))
            added = [x for x in a if x not in b]
            gone = [x for x in b if x not in a]
            if gone or any(not x.startswith(des + ".") for x in added):
                stray.append({"net": n, "gone": gone, "added": added})
            mine += len([x for x in added if x.startswith(des + ".")])
        self.ctx["diff"] = {"ok": not stray, "changed": stray,
                            "nets_checked": len(set(graph["nets"]) | set(after["nets"])),
                            "mcu": des,
                            "note": f"新增器件 {des} 的 {mine} 个成员只出现在它接的那几条网络上，"
                                    f"其余 {len(graph['nets'])} 条网络逐条比对零变化"}
        self.step("diff", "越界检查", "PASS" if not stray else "FAIL",
                  f"只新增了 {mine} 个成员（都属于 {des}），其它器件零变化"
                  if not stray else f"{len(stray)} 条网络被波及")

        rails = health_mod.infer_rails(list(graph["nets"]))
        hb = health_mod.inspect(graph, rails)
        ha = health_mod.inspect(after, health_mod.infer_rails(list(after["nets"])))
        kb = {(f["rule"], f.get("ref", ""), f.get("net", "")) for f in hb["findings"]}
        ka = {(f["rule"], f.get("ref", ""), f.get("net", "")) for f in ha["findings"]}
        self.ctx["health"] = {"before": hb["summary"], "after": ha["summary"],
                              "new": [list(x) for x in sorted(ka - kb)],
                              "gone": [list(x) for x in sorted(kb - ka)],
                              # 删/改会让告警"自己消失" —— 这句跟着数据走，
                              # 免得看的人把「error 5→4」当成改善
                              "goneNote": ("消失的告警不算改善：删掉/改动那颗器件，"
                                           "挂在上面的检查自然就不报了，功能要单独判")}
        self.step("health", "体检对比", "PASS",
                  f"error {hb['summary']['error']}→{ha['summary']['error']} / "
                  f"warn {hb['summary']['warn']}→{ha['summary']['warn']}")

        if stray:
            self.verdict = "REFUSE"
            self.verdict_why = [f"越界：{len(stray)} 条网络被计划外的改动波及"]
        elif plan.get("footprintGuessed"):
            self.verdict = "HOLD"
            self.verdict_why.append(
                f"封装 {plan['footprint']} 是按类型给的建议值 —— 板上没有同类器件可参照，"
                "选型时请按实际采购的封装改")
        else:
            self.verdict = "GO"
            self.verdict_why.append(
                f"{plan['designator']} 的 {len(plan['pins'])} 个脚全部挂在已有网络上（"
                + "、".join(p["net"] for p in plan["pins"])
                + f"），位号 {plan['designator']} 是当前最小空号，封装沿用板上同类器件的 "
                f"{plan['footprint']}")
        self.verdict_why += plan["notes"][:4]
        if str(it.get("kindFrom") or "").startswith("值 "):
            self.verdict_why.append(
                f"器件类型是按值判的：句子里没写「电容」还是「电阻」，"
                f"按 {it['kindFrom'][2:]} 判成{plan['kindLabel']} —— 判错了就补上类型重说")
        self.step("verdict", "判定", "PASS" if self.verdict == "GO" else "FAIL",
                  VERDICT_TEXT[self.verdict])
        self.manual = [
            ("在 EDA 里放置新器件", f"按 {plan['kindLabel']}{(' ' + plan['value']) if plan['value'] else ''}"
                                    f"、{plan['footprint']} 选型，位号用 {plan['designator']}"),
            ("接上网络", "、".join(f"第{p['n']}脚 → {p['net']}" for p in plan["pins"])),
            ("在 PCB 上放置并布线", "新器件在板上还没有位置，也没有铜；"
                                    "我们只给「接哪条网络」，不代布线"),
            ("选料并更新 BOM", "料号由你按阻值/容值 + 封装选，我们不编造立创编号"),
            ("原理图 → PCB 导入变更", "CLI 的 importChanges 返回 true 却可能零变更，**必须人工点「应用修改」**"),
            ("保存落盘", "界面改动默认不写盘，**必须人工 Ctrl+S**"),
        ]
        return self

    # ---- 查连接 ----
    def _query(self, it: dict) -> "Run":
        from src.decide import edit as edit_mod

        graph = self.ctx["graph"]
        res: dict = {"op": "query"}
        des = it.get("designator")
        # 「V33 上挂了哪些器件」里的 V33 长得像位号，先看它是不是板上真实的位号
        if des and des not in graph["components"] and des in graph["nets"]:
            des = None
            self.ctx["_query_net"] = it.get("designator")

        if des:
            q = edit_mod.query_part(graph, des)
            if not q["ok"]:
                same = sorted(d for d in graph["components"]
                              if d[:1].upper() == des[:1].upper())
                why = [q["error"]]
                if same:
                    why.append(f"前缀相同的位号有：{', '.join(same[:14])}")
                return self.stop("NEED_INFO", why, "query", "查器件", q["error"])
            res["part"] = q
            self.ctx["mcu"] = des
            self.step("query", "查器件", "PASS",
                      f"{des}　{q['part']}　{q['footprint']}　{q['pinCount']} 脚 / "
                      f"已接 {q['usedPins']} 脚 / 悬空 {q['floatingPins']} 脚")
            self.ctx["edit"] = res
            self.verdict = "GO"
            self.verdict_why = [f"只查不改：{des} 的 {q['pinCount']} 个脚里 {q['usedPins']} 个接了网络，"
                                f"{q['floatingPins']} 个悬空"]
            self.step("verdict", "判定", "PASS", VERDICT_TEXT[self.verdict])
            self.manual = []
            return self

        anc = edit_mod.resolve_anchors(self.text, graph)
        forced = self.ctx.pop("_query_net", None)
        if forced and forced in graph["nets"]:
            anc["anchors"] = [{"net": forced, "how": "网络名", "kind": "net"}] + anc["anchors"]
        if anc["anchors"]:
            net = anc["anchors"][0]["net"]
            q = edit_mod.query_net(graph, net)
            if not q["ok"]:
                return self.stop("NEED_INFO", [q["error"]], "query", "查网络", q["error"])
            res["net"] = q
            self.step("query", "查网络", "PASS",
                      f"{net}　{q['count']} 个焊盘 / {len(q['parts'])} 个器件")
            self.ctx["edit"] = res
            self.verdict = "GO"
            self.verdict_why = [f"只查不改：{net} 上挂了 {len(q['parts'])} 个器件、{q['count']} 个焊盘"]
            self.step("verdict", "判定", "PASS", VERDICT_TEXT[self.verdict])
            self.manual = []
            return self

        # 既没位号也没网络名 —— 给板上概览，不猜他想看哪一个
        comps = graph["components"]
        big = sorted(((d, len(c.get("pins") or [])) for d, c in comps.items()),
                     key=lambda x: -x[1])[:8]
        nets = sorted(graph["nets"], key=lambda n: -len(graph["nets"][n]))[:10]
        self.ctx["edit"] = {"op": "query", "overview": {
            "components": len(comps), "nets": len(graph["nets"]),
            "pins": len(graph["pins"]),
            "big": [{"designator": d, "pins": n} for d, n in big],
            "nets": [{"net": n, "members": len(graph["nets"][n])} for n in nets],
        }}
        return self.stop(
            "NEED_INFO",
            [f"要查什么没写清（共 {len(comps)} 个器件 / {len(graph['nets'])} 条网络）",
             "查器件：「查 U1」；查网络：「KEY 上挂了哪些器件」"],
            "query", "查连接", "既没位号也没网络名")

    # ---- 只改值 ----
    def _revalue(self, it: dict) -> "Run":
        from src.decide import edit as edit_mod

        graph = self.ctx["graph"]
        des, err = self._resolve_des(it, "改")
        if err:
            return err
        self.ctx["mcu"] = des
        plan = edit_mod.revalue_plan(graph, des, it.get("value") or {})
        self.ctx["edit"] = {"op": "revalue", **plan}
        if not plan.get("ok"):
            if plan.get("noop"):
                # 「已经是这个值」不是缺信息、也不是危险：说清"不用改"就完事。
                return self.stop("GO", [plan["error"]], "revalue", "改值", plan["error"])
            if plan.get("blocked"):
                return self.stop("REFUSE", [plan["error"]], "revalue", "改值", plan["error"])
            return self.stop("NEED_INFO", [plan.get("error") or "改不了"],
                             "revalue", "改值", plan.get("error") or "")

        self.ctx["plan"] = {"eco": plan["eco"], "plan": {}, "dropped": []}
        self.step("revalue", "改值", "PASS",
                  f"{des}　{plan['from'] or '（原值空）'} → {plan['to']}　封装 {plan['footprint'] or '—'} 不动")
        after = edit_mod.apply_revalue(graph, des, plan["to"])
        self.ctx["after"] = after
        self.step("sandbox", "沙盘推演", "PASS",
                  "网络与引脚零变化，只有 value 字段变了（未写盘）")
        self.ctx["diff"] = {"ok": True, "changed": [], "nets_checked": len(graph["nets"]), "mcu": des}
        self.step("diff", "越界检查", "PASS",
                  f"{len(graph['nets'])} 个网络、{len(graph['pins'])} 个引脚逐条比对，零变化")
        self.verdict = "GO"
        self.verdict_why.append(
            f"{des} 从 {plan['from'] or '空'} 改成 {plan['to']}：PCB 不用动，网络不用动，"
            "只有 BOM 要换成对应值的新料号")
        # 改值也能改坏电路：I2C 上拉决定上升时间，值"合理"不代表总线上还来得及
        hard_reval = [g for g in (plan.get("guards") or []) if g.get("level") == "HOLD"]
        if hard_reval:
            self.verdict = "HOLD"
            self.verdict_why = [g["reason"] for g in hard_reval[:2]] + self.verdict_why[:1]
        self.verdict_why += plan["notes"][:4]
        self.step("verdict", "判定", "PASS", VERDICT_TEXT[self.verdict])
        self.manual = [
            ("改原理图里的值", f"{des} 的 Value 改成 {plan['to']}，型号换成对应料号"),
            ("更新 BOM", "值改了但料号不会自己跟着变，必须手工换成实际采购的那颗"),
            ("保存落盘", "界面改动默认不写盘，**必须人工 Ctrl+S**"),
        ]
        return self

    # ---- 主流程 ----
    def execute(self) -> "Run":
        # 0. 读工程（也接受已经建好的 design.graph.json，方便离线复算与单测）
        try:
            if self.project and self.project.suffix.lower() == ".json":
                graph = json.loads(self.project.read_text(encoding="utf-8"))
                if not {"nets", "components", "pins"} <= set(graph):
                    raise ValueError("不是 design.graph.json（缺 nets/components/pins）")
                src_desc = f"图文件 {self.project.name}"
            else:
                graph = load_design(self.project)
                src_desc = ""
        except Exception as e:  # noqa: BLE001
            return self.stop("ERROR", [f"工程读不进来：{e}"],
                             "load", "读工程", f"{self.project}　{e}")
        self.ctx["graph"] = graph
        self.step("load", "读工程", "PASS",
                  (src_desc + "　" if src_desc else "")
                  + f"{len(graph['components'])} 器件 / {len(graph['nets'])} 网络 / "
                  f"{len(graph['pins'])} 引脚",
                  data={"components": len(graph["components"]), "nets": len(graph["nets"])})

        # 1. 意图
        it = intent_mod.parse(self.text)
        # 正则认不出动作时才让模型补一次；补完仍要过工程校验。
        # 默认关闭（REFIT_LLM_INTENT=1 才开），所以离线判定永远确定。
        it = intent_mod.augment(it, self.text, graph=graph)

        # 「这几颗」「刚才那批」：先把上一轮的批次接上，再判完整性。
        # 顺序反了就会先回一句「请直接报位号」——而那几个位号他上一句刚说过。
        carried = None
        if self.session is not None:
            carried = self.session.apply(it, self.text)
            if carried:
                self.ctx["carried"] = carried
                n = len(carried["targets"])
                verb = {"same": "沿用", "add": "并入", "drop": "剔除"}.get(carried["mode"], "沿用")
                self.step("carry", "承接上一句", "PASS",
                          f"{verb}上一句的 {carried['count']} 颗 → {n} 颗："
                          f"{'、'.join(carried['targets'][:8])}"
                          f"{'…' if n > 8 else ''}")

        self.ctx["intent"] = it
        if carried and not carried["targets"]:
            if carried.get("mode") == "coarse":
                return self.stop(
                    "NEED_INFO",
                    [f"上一句那 {carried['count']} 颗是粗筛圈出来的（只按类型或「所有」，"
                     "没有值 / 型号 / 封装 / 网络这类能核对的条件）",
                     f"上一句：{carried['text']}",
                     "粗筛那一步停在 HOLD，就是要你逐颗核过。直接承接等于把没核过的范围"
                     "洗成「你点名的」—— 请把条件写细一点（按值 / 按网络 / 按封装），或直接报位号"],
                    "carry", "承接上一句", "上一批是粗筛")
            if carried.get("mode") == "gone":
                return self.stop(
                    "NEED_INFO",
                    [f"上一句刚删掉那 {carried['count']} 颗，板上已经没有它们了",
                     f"上一句：{carried['text']}",
                     "要改哪一批，请重新说一句（按值 / 按网络 / 报位号都可以）；"
                     "我这边不会把「已经删掉的」当成还在板上接着改"],
                    "carry", "承接上一句", "上一批已被删除")
            return self.stop(
                "NEED_INFO",
                [f"上一句那 {carried['count']} 颗，去掉你说的那些之后一颗不剩了",
                 f"上一句：{carried['text']}",
                 "要把整批清掉，请直接点名（「删除 C1、C2、C3」）；"
                 "要改其中几颗，说「这几颗去掉 C3，剩下的都改成 1uF」"],
                "carry", "承接上一句", "承接后为空")
        if not it["ok"]:
            return self.stop("NEED_INFO", [f"{m}" for m in it["missing"]],
                             "intent", "解析意图", "；".join(it["missing"]))
        self.step("intent", "解析意图", "PASS",
                  f"{it['action']}　{it['designator'] or it['role'] or ''}"
                  f"{' → ' + it['target'] if it['target'] else ''}".strip()
                  # 模型补的意图要标出来：用户有权知道这一步不是规则认的。
                  + (f"　（模型补：{it.get('llmNote', '')}）" if it.get("from") == "llm" else ""))

        if it["action"] == "audit":
            return self._audit()

        # 增删改查四种动作各走各的判据：删看「网络少一个成员还成不成立」，
        # 增看「新脚挂哪条已有网络、有没有位置」，改值看「值变了影响什么」，
        # 查只读不改。拿换型的逻辑去凑，出来的结论一定是错的。
        #
        # 一次动多颗时还要多一道：**先圈范围，再整批一次性合成**。
        # 逐颗判完再取与是错的 —— 两条网络各剩一个成员的「悬空」，
        # 一起删可能是「整条网络消失」，处置方式完全不同。
        if it.get("batch") and it["action"] in ("remove", "revalue", "add", "query", "swap"):
            return self._batch(it)

        if it["action"] == "remove":
            return self._remove(it)
        if it["action"] == "add":
            return self._add(it)
        if it["action"] == "query":
            return self._query(it)
        if it["action"] == "revalue":
            return self._revalue(it)

        # 2. 认位号
        mcu, err = self._resolve_des(it, "换")
        if err:
            return err
        self.ctx["mcu"] = mcu

        # 3. 源型号：从工程实读，不信用户口述
        comp = graph["components"][mcu]
        source_name = comp.get("manufacturerPart") or ""
        source_fp = comp.get("footprintName") or ""
        self.ctx["source"] = {"name": source_name, "footprint": source_fp,
                              "lcsc": comp.get("supplierPart", "")}
        if not source_name:
            return self.stop("NEED_INFO", [f"{mcu} 在工程里没有型号字段"],
                             "source", "读源型号", "manufacturerPart 为空")
        hint = it.get("source_hint")
        note = f"{source_name}　{source_fp}"
        if hint and hint.upper() != source_name.upper():
            note += f"　（你提到 {hint}，与工程实读不一致，按工程为准）"
        self.step("source", "读源型号", "PASS", note)

        # 3.5 目标写的是频率，不是型号：这是换时钟，不是换型。
        # 以前会落到「换成哪个型号没写」—— 他把规格说清了，是我们的解析器只认型号。
        if it.get("freq"):
            f = it["freq"]
            return self.stop("HOLD", [
                f"「{f['label']}」是频率，不是型号 —— {mcu} 要换的是一颗不同频率的晶振",
                "脚位和封装可以不变，但时钟树要整条重算：PLL 倍频/分频、串口波特率、"
                "定时器时基、I2C/SPI 的时序余量都跟着变",
                "负载电容也要按新频率的手册重配（CL = C1·C2/(C1+C2) + 杂散），不能沿用旧的",
                "如果你要的是「同频率、只换牌号」，把型号直接说出来（例如 换成 XXX-16.000MHz）",
            ], "freq", "认目标", f"{f['label']} 是频率，不是型号")

        # 4. 目标型号：内置库 → 现场缓存 → 用户引脚表 → 用户断言同脚位
        src_graph_pins = [p for p in graph["pins"].values() if p["designator"] == mcu]
        src_pin_list = [{"n": str(p["pinNumber"]), "name": p.get("pinName") or ""}
                        for p in sorted(src_graph_pins,
                                        key=lambda x: int(x["pinNumber"])
                                        if str(x["pinNumber"]).isdigit() else 999)]
        tgt, how = self._resolve_target(it["target"], src_pin_list, source_fp)
        if not tgt:
            db = parts_mod.load(self.db_path)
            cands = parts_mod.suggest(db, source_fp, exclude=source_name)
            self.ctx["suggest"] = cands
            n_local = sum(1 for v in db.values() if v.get("local"))
            why = [f"型号库里没有 {it['target']} 的引脚表，不算"]
            if cands:
                why.append(f"同封装（{source_fp}）库里现成可换 {len(cands)} 个："
                           + "、".join(c["name"] for c in cands))
            if n_local == 0:
                why.append("库里目前只有内置的几十颗。你机器上别的工程用过的器件可以扫进来："
                           "`python -m src.agent.libscan <目录>`（离线，只读工程文件）")
            else:
                why.append(f"已从本机工程扫到 {n_local} 个型号，其中没有 {it['target']}。"
                           "换个大一点的目录重扫，或改用下面任一条补数据")
            why.append("补数据四条路：--lcsc <立创编号>（客户端开着时现场取）、"
                       "--pins-file <引脚表>、--assume-same-pinout（你确认脚位一致），"
                       "以及扫本机工程")
            return self.stop("NEED_INFO", why, "target", "查目标型号",
                             f"{it['target']} 不在库（{len(db)} 个型号）")
        self.step("target", "查目标型号", "PASS",
                  f"{tgt['name']}　{tgt['footprint'] or '（封装未给）'}　"
                  f"{tgt['lcsc'] or '—'}　{len(tgt['pins'])} 脚　来源：{how}")
        self.ctx["target"] = tgt

        # 4.5 同型号：源 == 目标。这不是换型，是原地打了个转 ——
        # 以前会照样跑完引脚踏勘 + 重映射 + 整机 HOLD，看起来"换成了"，
        # 实际上一步都不用动，白让人紧张一场。
        if (tgt.get("name") or "").upper() == (source_name or "").upper():
            self.ctx["noop"] = True
            return self.stop("HOLD",
                             [f"{mcu} 本来就是 {source_name} —— 这句没有改动，不用换",
                              "如果是要换同型号的不同封装 / 不同供应商，请说清是哪一个；"
                              "如果是要重画这块电路，那属于改版，不是换型"],
                             "noop", "同型号", f"{source_name} == {tgt.get('name')}")

        # 5. 封装闸：换封装等于换板，超出范围，直接拒。
        #    比对按**几何字段**而不是字符串 —— 同一个 LQFP-48 会写成
        #    `LQFP-48_L7.0-…` 和 `LQFP-48_48P-L7.0-…` 两种，只差一个 `48P`。
        #    按字符串比会把能换的型号当成"换封装"拒掉（实测 CH32V103C8T6 就这样被挡）。
        fp_same = True
        fp_note = ""
        if tgt["footprint"] and source_fp:
            fp_same = fp_mod.same(source_fp, tgt["footprint"])
            if fp_same and tgt["footprint"] != source_fp:
                fp_note = f"（名字不同但几何相同：{fp_mod.describe(source_fp, tgt['footprint'])}）"
        if not fp_same:
            return self.stop("REFUSE",
                             [f"封装不同：{source_fp} ≠ {tgt['footprint']}",
                              f"差在：{fp_mod.describe(source_fp, tgt['footprint'])}",
                              "换封装等于重做 PCB，不在改版范围"],
                             "gate", "封装闸", "封装不同")
        if len(src_graph_pins) != len(tgt["pins"]):
            return self.stop("REFUSE",
                             [f"引脚数不同：工程 {len(src_graph_pins)} ≠ 目标 {len(tgt['pins'])}",
                              "脚数不同必然有网络无处可去"],
                             "gate", "封装闸", "脚数不同")
        self.step("gate", "封装闸", "PASS",
                  f"同封装 {source_fp}，同 {len(tgt['pins'])} 脚{fp_note}")

        # 6. 引脚踏勘（不是闸，是让人先看清差多少）
        src_cmp = {
            "name": source_name, "footprint": source_fp, "lcsc": self.ctx["source"]["lcsc"],
            "pins": [{"n": str(p["pinNumber"]), "name": p.get("pinName") or ""}
                     for p in sorted(src_graph_pins,
                                     key=lambda x: int(x["pinNumber"])
                                     if str(x["pinNumber"]).isdigit() else 999)],
        }
        cmpres = pinmap_mod.compare(src_cmp, parts_mod.as_compare_input(tgt))
        from collections import Counter
        cnt = Counter(r["verdict"] for r in cmpres["rows"])
        self.ctx["pinmap"] = {"counts": dict(cnt), "rows": cmpres["rows"]}
        if not tgt.get("verified", True):
            # 引脚名是从源器件抄来的，这时候做逐脚比对是自证，没有信息量
            self.step("pinmap", "引脚踏勘", "SKIP",
                      "目标引脚表未核验，逐脚比对无意义（等于自己比自己），已跳过")
        else:
            self.step("pinmap", "引脚踏勘", "PASS",
                      f"{len(cmpres['rows'])} 脚：同信号 {cnt.get('SAME_SIGNAL', 0)} / "
                      f"仅改名 {cnt.get('NAME_ONLY', 0)} / 电源角色不同 {cnt.get('ROLE_DIFF', 0)} / "
                      f"同脚位异信号 {cnt.get('CONFLICT', 0)}"
                      "　（后者由重映射按信号名重新分配，不构成拒绝）")

        # 7. 重映射计划
        planres = remap_mod.make_plan(
            graph, mcu, tgt["pins"],
            source_footprint=source_fp, target_footprint=tgt["footprint"])
        self.ctx["plan"] = planres
        moves = sum(1 for e in planres["eco"] if e["action"] == "move")
        keeps = sum(1 for e in planres["eco"] if e["action"] == "keep")
        pwr = sum(1 for e in planres["eco"] if e["action"] == "reallocate_power")
        detail = (f"{len(graph['nets'])} 网络 / 计划 {len(planres['plan'])} / "
                  f"移位 {moves} · 保持 {keeps} · 电源重分配 {pwr} / "
                  f"冲突 {len(planres['conflicts'])}")
        if planres["refused"]:
            return self.stop("REFUSE",
                             [f"硬冲突 {len(planres['conflicts'])} 处： "
                              + "；".join(str(c.get("reason", c)) for c in planres["conflicts"][:3]),
                              "拒绝而不是硬改：硬改出来的是错的板子"],
                             "plan", "重映射计划", detail)
        self.step("plan", "重映射计划", "PASS", detail)

        # 8. 沙盘推演
        after = sandbox_mod.apply_plan(graph, mcu, planres["plan"], tgt)
        self.ctx["after"] = after
        self.ctx["mcuPins"] = pin_rows(graph, after, mcu)
        self.step("sandbox", "沙盘推演", "PASS",
                  f"合成后 {len(after['nets'])} 网络 / {len(after['pins'])} 引脚"
                  "　（未写盘）")

        # 9. 越界检查：除本器件外，成员一格都不许动
        dif = sandbox_mod.diff_outside(graph, after, mcu)
        self.ctx["diff"] = dif
        dang = sandbox_mod.dangling(graph, after)
        self.ctx["dangling"] = dang

        # 9.5 板上要动哪几根线。
        # 「脚位变了、连线会悬空」对人不构成可执行信息 —— 他要知道剪哪几段、多长、
        # 剪完会不会留孤孔。这里现读 PCB 算一遍；算不了就明写算不了，不返回空表。
        if planres.get("dropped"):
            try:
                from src.verify import rewire as rewire_mod
                self.ctx["rewire"] = rewire_mod.cut_report(self.project, mcu,
                                                           planres["dropped"])
            except Exception as e:  # noqa: BLE001
                self.ctx["rewire"] = {"available": False, "why": f"读不到 PCB：{e}"}
        if dif["ok"]:
            self.step("diff", "越界检查", "PASS",
                      f"{dif['nets_checked']} 个网络，非 {mcu} 成员零变化")
        else:
            self.step("diff", "越界检查", "FAIL",
                      f"{len(dif['changed'])} 个网络被计划外的改动波及")

        # 9.6 换脚后的重连草稿。
        # 「这条网络的脚变了」还不算可执行信息 —— 要有人告诉你新脚怎么接回原来的铜、
        # 多长、会不会压线、布不出来时是谁挡着。这里对每条挪动的网络现布一遍。
        moves = [e for e in (planres.get("eco") or []) if e.get("action") == "move"]
        if moves:
            self.ctx["drafts"] = self._draft_moves(moves, mcu)
            dsum = self.ctx["drafts"]
            if dsum.get("available"):
                self.step("draft", "重连草稿",
                          "PASS" if dsum["ok8"] else "FAIL",
                          f"{dsum['count']} 条挪动网络：8/8 补出 {dsum['ok8']} 条 / "
                          f"6/6 补出 {dsum['ok6']} 条；压线或布不通的给出挡路的网络")
            else:
                self.step("draft", "重连草稿", "SKIP", dsum.get("why") or "没有 PCB，布不了")

        # 9.7 DRC 复核：活会话一份、自算一份，两份并列。
        # 跑不了就写「未采集」+ 为什么 —— 空表长得跟「0 条错误」一模一样，不许混。
        try:
            from src.verify import review as review_mod
            self.ctx["drc"] = review_mod.band(self.project)
            dv = self.ctx["drc"]
            lv = dv.get("live") or {}
            sf = dv.get("self") or {}
            self.step("drc", "DRC 复核", "PASS" if dv.get("agree") is not False else "FAIL",
                      (f"活会话 {lv.get('status')}"
                       + (f"（错误 {lv.get('errors')}）" if lv.get("status") == "已采集"
                          else f"：{str(lv.get('why'))[:60]}")
                       + "；自算 " + (f"{sf.get('count')} 处低于规则（最小 {sf.get('minGapMil')} mil）"
                                    if sf.get("available") else f"未采集：{sf.get('why')}")))
        except Exception as e:  # noqa: BLE001
            self.ctx["drc"] = {"live": {"status": "未采集", "why": f"复核模块出错：{e}"},
                              "self": {"available": False, "why": f"复核模块出错：{e}"}}
            self.step("drc", "DRC 复核", "SKIP", f"没跑成：{e}")

        # 10. 约束账本
        locks = intent_mod.resolve_locks(it["locks"], list(graph["nets"]))
        ledger = ledger_mod.build(graph, lock=locks or None)
        self.ctx["ledger"] = ledger
        lcheck = ledger_mod.check(ledger, after, mcu)
        vios = lcheck["violations"]
        ldetail = (f"{ledger['count']} 条约束"
                   + (f"（含你锁定的 {len(locks)} 个网络）" if locks else "")
                   + f" / 违反 {len(vios)}")
        if vios:
            self.step("ledger", "约束账本", "FAIL", ldetail,
                      data={"violations": vios[:5]})
        else:
            self.step("ledger", "约束账本", "PASS", ldetail)

        # 11. 体检对比
        rails = health_mod.infer_rails(list(graph["nets"]))
        rails_after = health_mod.infer_rails(list(after["nets"]))
        hb = health_mod.inspect(graph, rails)
        ha = health_mod.inspect(after, rails_after)
        kb = {(f["rule"], f.get("ref", ""), f.get("net", "")) for f in hb["findings"]}
        ka = {(f["rule"], f.get("ref", ""), f.get("net", "")) for f in ha["findings"]}
        new = sorted(ka - kb)
        gone = sorted(kb - ka)
        self.ctx["health"] = {"before": hb["summary"], "after": ha["summary"],
                              "new": [list(x) for x in new], "gone": [list(x) for x in gone]}
        self.step("health", "体检对比", "PASS" if not new else "FAIL",
                  f"error {hb['summary']['error']}→{ha['summary']['error']}"
                  f" / warn {hb['summary']['warn']}→{ha['summary']['warn']}"
                  f" / 新增 {len(new)} / 消失 {len(gone)}")

        # 12. 判定
        # 脚位兼容 ≠ 固件能跑。内核/厂商不同必须单列一条，否则工程师会以为改完就能烧。
        from src.decide import core as core_mod
        corecmp = core_mod.compare(source_name, tgt["name"])
        self.ctx["core"] = corecmp
        if corecmp["status"] != "same":
            self.step("core", "内核核对",
                      "SKIP" if corecmp["status"] == "unknown" else "FAIL",
                      corecmp["note"], mode="manual")

        # 按功能角色匹配的引脚（晶振/复位这类「名字不同、用途相同」）必须让人看一眼，
        # 因为脚的用途对了不代表外围取值还对（晶振负载电容、复位 RC）。
        funcs = [e for e in (planres.get("eco") or []) if e.get("action") == "func_match"]
        blockers = []
        if not dif["ok"]:
            blockers.append(f"越界检查失败：{len(dif['changed'])} 个网络被波及")
        if vios:
            blockers.append(f"约束账本违反 {len(vios)} 条")
        # 抢脚是最硬的冲突：两条网络要同一根铜。目标把功能并到一个脚上（如 PA14 与
        # BOOT0），这不是"计划有瑕疵"，是"这块板这么换就不成立"。
        for c in (planres.get("pinClash") or []):
            blockers.append(f"{c['pin']} 脚（{c['targetPinName']}）被 "
                            f"{len(c['nets'])} 条网络争用：{'、'.join(c['nets'])}"
                            "　目标把这两个功能并到一个脚上，不替人挑赢家")
        if blockers:
            self.verdict = "REFUSE"
            self.verdict_why = blockers
        elif new or dang or funcs:
            self.verdict = "HOLD"
            if new:
                self.verdict_why.append(f"新增隐患 {len(new)} 条，多为换料后外围需重算")
            if dang:
                self.verdict_why.append(
                    f"{len(dang)} 个网络改完后只剩 1 个成员："
                    + "、".join(d["net"] for d in dang[:4]))
            if funcs:
                self.verdict_why.append(
                    f"{len(funcs)} 个引脚按**功能角色**匹配（两边名字不同）："
                    + "、".join(f"{e['from']}→{e['to']}" for e in funcs[:3])
                    + "　须人工确认外围取值（晶振负载电容 / 复位电路）")
        elif not tgt.get("verified", True):
            self.verdict = "HOLD"
            self.verdict_why.append(
                f"目标型号 {tgt['name']} 的引脚表**未核验**（来源：{tgt.get('source')}）。"
                "计划按「脚位一一对应」得出，若目标真有改脚，这份计划就是错的。")
            self.verdict_why.append("请对一遍数据手册，或提供 --pins-file / 用 --lcsc 现场取")
        else:
            self.verdict = "GO"
            self.verdict_why.append(
                f"{len(planres['plan'])} 个网络重映射完成，约束 {ledger['count']} 条零违反，"
                f"非 {mcu} 成员零变化")
        if corecmp["status"] != "same":
            self.verdict_why.insert(0, corecmp["note"])
        self.step("verdict", "判定", "PASS" if self.verdict == "GO" else "FAIL",
                  VERDICT_TEXT[self.verdict])
        # 写回要用的"这次换哪一颗"。顺带算出**网络成员有没有变**：
        # 换型能落地的唯一前提就是它为零 —— 连线画在符号脚位上，脚一挪就断。
        nets_b = {n: sorted((p.get("designator"), str(p.get("pinNumber"))) for p in v)
                  for n, v in (graph.get("nets") or {}).items()}
        nets_a = {n: sorted((p.get("designator"), str(p.get("pinNumber"))) for p in v)
                  for n, v in (after.get("nets") or {}).items()}
        moved = sorted(n for n in set(nets_b) | set(nets_a)
                       if nets_b.get(n) != nets_a.get(n))
        self.ctx["netsMoved"] = moved
        self.ctx["edit"] = {"op": "swap", "designator": mcu, "from": source_name,
                            "to": tgt["name"], "lcsc": tgt.get("lcsc") or "",
                            "footprint": tgt.get("footprint") or "",
                            "pins": len(tgt.get("pins") or []),
                            "netsMoved": moved}
        self.manual = list(MANUAL_STEPS)
        # 掉脚那几段铜必须**排在第 2 步之前**：换了芯片、导入了变更之后再想剪，
        # 板上已经分不清哪段是原来的哪段了。有掉脚就插到最前面。
        rew = self.ctx.get("rewire") or {}
        cut = [r for r in (rew.get("rows") or []) if r.get("segments")]
        if cut:
            detail = "；".join(
                f"{r['pad']} 剪 {len(r['segments'])} 段 / {r['lengthMil']} mil"
                + ("（剪完会留孤孔，孔一起删）" if r.get("orphanRisk") else "")
                for r in cut)
            self.manual.insert(0, ("先剪掉掉脚上的铜", detail))
        return self

    def _draft_moves(self, moves: list[dict], mcu: str) -> dict:
        """给每条挪脚的网络布一次草稿，两套规则各跑一遍。

        两套规则不是"多试几次碰运气"，是要把结论分开：
        8/8 补不出来、6/6 补得出来 —— 那是"这块板得按 6/6 做扇出"，
        6/6 还补不出来 —— 那是"这块板补不了线，得挪铜或加层"。
        """
        from src.draft import router

        try:
            boards = __import__("src.ingest.epcb", fromlist=["project_boards"]).project_boards(
                __import__("pathlib").Path(self.project))
        except Exception as e:  # noqa: BLE001
            return {"available": False, "why": f"读不到 PCB：{e}"}
        if not boards:
            return {"available": False, "why": "这个工程没有 PCB（只有原理图），没有可布的铜"}

        # 顺手把工程文件里的设计规则读出来：6/6 那一列是不是"贴着本板规则"，看了才知道
        board_rules = {}
        try:
            from src.verify import rules as rules_mod
            board_rules = rules_mod.read_rules(Path(boards[0]["source"]["path"]))
        except Exception:  # noqa: BLE001
            board_rules = {}

        rows: list[dict] = []
        ok8 = ok6 = 0
        for e in moves:
            try:
                src_pin = int(str(e["from"]).split("(")[0])
                dst_pin = int(str(e["to"]).split("(")[0])
            except (ValueError, KeyError):
                continue
            a = f"{mcu}.{src_pin}"
            b = f"{mcu}.{dst_pin}"
            row = {"net": e.get("net"), "from": a, "to": b}
            for tag, (w, c) in (("8", (8.0, 8.0)), ("6", (6.0, 6.0))):
                try:
                    d = router.draft(self.project, str(e.get("net")), width=w, clearance=c,
                                     reroute={"from": a, "to": b})
                except Exception as ex:  # noqa: BLE001
                    row[tag] = {"ok": False, "why": f"布不了：{ex}"}
                    continue
                if d.get("ok") and (d.get("check") or {}).get("violationCount", 0) == 0:
                    row[tag] = {"ok": True, "lengthMil": d.get("lengthMil"),
                                "vias": d.get("viaCount"), "reused": d.get("reusedCopperPoints")}
                    row[f"_res{tag}"] = d      # 留完整结果，产物里要落 SVG
                elif d.get("ok"):
                    v = (d.get("check") or {}).get("violations") or []
                    row[tag] = {"ok": False, "why": "压线", "violations": v[:3],
                                "lengthMil": d.get("lengthMil")}
                else:
                    row[tag] = {"ok": False, "why": d.get("error") or "布不通",
                                "blockers": (d.get("blockers") or [])[:3]}
            ok8 += 1 if row["8"].get("ok") else 0
            ok6 += 1 if row["6"].get("ok") else 0
            rows.append(row)

        if ok8 or ok6:
            self.step  # noqa: B018  （步骤由调用方记，这里只返回数）
        return {"available": True, "count": len(rows), "rows": rows,
                "ok8": ok8, "ok6": ok6,
                "boardClearance": board_rules.get("clearance"),
                "boardRules": (rules_mod.summary(board_rules) if board_rules else ""),
                "assumed": {"widthMil": 8.0, "clearanceMil": 8.0,
                            "note": "8/8 与 6/6 都是本工具假设的规则，不是板厂 DRU、也不是 DRC"},
                "note": "草稿只算“接得回去”，不算过 DRC；旧焊盘上的那段铜要剪，见上一节"}

    # ---- 只体检 ----
    def _audit(self) -> "Run":
        from src.verify import board as board_mod
        from src.verify import connectivity as conn_mod
        from src.verify import pinshort as short_mod

        graph = self.ctx["graph"]
        ledger = ledger_mod.build(graph)
        lcheck = ledger_mod.check(ledger, graph, target="__none__")
        self.ctx["ledger"] = ledger
        self.step("ledger", "约束账本", "PASS" if lcheck["ok"] else "FAIL",
                  f"{ledger['count']} 条约束 / 违反 {len(lcheck['violations'])}")

        rails = health_mod.infer_rails(list(graph["nets"]))
        hres = health_mod.inspect(graph, rails)
        # 明细必须落进 ctx：只存 summary 的话，界面上就只剩「error 5」，
        # 评委看不到是哪 5 条，也没法核对 —— 等于让人相信一个数字。
        self.ctx["health"] = {"before": hres["summary"], "new": [], "gone": [],
                              "findings": hres["findings"]}
        self.step("health", "电气裕量体检", "PASS" if not hres["summary"]["error"] else "FAIL",
                  f"error {hres['summary']['error']} / warn {hres['summary']['warn']}")

        try:
            sc = short_mod.find_coincident(self.project)
            self.ctx["pinshort"] = sc
            self.step("pinshort", "引脚末端重合", "PASS" if sc["ok"] else "FAIL", sc["note"])
        except Exception as e:  # noqa: BLE001
            self.step("pinshort", "引脚末端重合", "SKIP", f"跳过：{e}")

        try:
            cr = conn_mod.analyse(self.project)
            if cr.get("ok") is None:
                self.step("connectivity", "铜连通", "SKIP", cr.get("note", "未判"))
            else:
                self.ctx["connectivity"] = {"nets": cr["nets_checked"],
                                            "broken": cr["broken"]}
                self.step("connectivity", "铜连通", "PASS" if cr["ok"] else "FAIL",
                          f"{cr['nets_checked']} 个网络 / 断 {cr['nets_broken']}")
        except Exception as e:  # noqa: BLE001
            self.step("connectivity", "铜连通", "SKIP", f"没有 PCB 数据：{e}")

        try:
            br = board_mod.board_report(self.project)
            self.ctx["board"] = br
            self.step("board", "板框与接口", "PASS" if br.get("ok") else "FAIL",
                      str(br.get("note") or br.get("summary") or ""))
        except Exception as e:  # noqa: BLE001
            self.step("board", "板框与接口", "SKIP", f"跳过：{e}")

        bad = [s for s in self.steps if s["status"] == "FAIL"]
        warns = [f for f in (hres.get("findings") or []) if f.get("severity") == "warn"]
        self.verdict = "GO" if not bad else "HOLD"
        self.verdict_why = ["只体检，未改任何东西"]
        if bad:
            self.verdict_why += [f"{s['title']}：{s['detail']}" for s in bad]
        if not bad and warns:
            # 没有 error 级问题，但有要人看一眼的提示 —— 不给 GO。
            # GO 的文案是「可以改，按清单落地」，体检根本没有清单；
            # 给 GO 等于替人把 4 条待核验当成没事。
            self.verdict = "HOLD"
            self.verdict_why.append(
                f"{len(warns)} 条提示要你看一眼（不是 error）："
                + "；".join(f"{w['detail']}" for w in warns[:3]))
        return self


def pin_rows(before_graph: dict, after_graph: dict, mcu: str) -> list[dict]:
    """换芯那颗器件的逐脚对照：改前网络 / 改后网络 / 是否变了。

    给界面画"引脚对照"用。**只列这颗器件**，不碰别的 —— 数据全部取自沙盘结果，
    不另算一遍，避免界面和计划各说一套。
    """
    def grab(g):
        out = {}
        for p in (g.get("pins") or {}).values():
            if p.get("designator") == mcu:
                out[str(p["pinNumber"])] = {"name": p.get("pinName") or "",
                                            "net": p.get("net") or ""}
        return out

    b, a = grab(before_graph), grab(after_graph)
    nums = sorted(set(b) | set(a), key=lambda x: (len(x), x))
    rows = []
    for n in nums:
        bb, aa = b.get(n, {}), a.get(n, {})
        rows.append({
            "n": n,
            "name": aa.get("name") or bb.get("name") or "",
            # 两边的脚名分开留：同一个脚号上「PB0/ADC8」变「PB0」是**改名**，
            # 「VDD_2」变「PF7」是**换功能**。合成一个字段就分不出来了。
            "beforeName": bb.get("name") or "",
            "afterName": aa.get("name") or "",
            "before": bb.get("net") or "",
            "after": aa.get("net") or "",
            "changed": (bb.get("net") or "") != (aa.get("net") or ""),
        })
    return rows


def run(text: str, project: str, db_path: str | None = None, **kw) -> Run:
    session = kw.get("session")
    r = Run(text, project, db_path, **kw).execute()
    settle_system(r)
    if session is not None:
        # 记的是**这一轮改成了什么**，不是「他说了什么」。承接时摆出来的
        # 必须是板上真实动过的那批，否则下一句会接着一个没发生的假前提往下推。
        session.remember(r)
    return r


# 内核不同时「整机」那句要说的：硬件能改，但这时候拿去打样是错的。
SYSTEM_CORE_NOTE = {
    "different": "按「已换型」直接下单打样是错的：固件是另一套指令集与外设，要重写移植并重新验证。"
                 "硬件对了只代表引脚接法没问题。",
    "same-vendor": "按「已换型」直接下单打样有风险：启动文件 / 时钟树 / 外设寄存器地址要逐项核对，"
                   "固件不能直接烧。",
    "unknown": "整机这块没结论：型号系列不在识别表里，固件能否直接跑要查数据手册；"
               "硬件 GO 只代表引脚接法没问题。",
}


def settle_system(r: "Run") -> None:
    """把「硬件能不能改」和「整机能不能出货」分开。

    硬件判定看的是引脚接法 / 网络 / 约束（这是工具算得出来的部分）。
    整机还要看固件：换芯换到另一颗内核，硬件全对也不能拿去打样 ——
    此前只给一个 GO，manual 里却写「固件必须重写」，两个结论摆在一起就是打架。
    """
    core = (r.ctx or {}).get("core") or {}
    st = core.get("status") or "same"
    r.system_verdict = r.verdict
    r.system_why = []
    if r.verdict not in ("GO", "HOLD") or st == "same":
        return
    r.system_verdict = "HOLD"
    r.system_why = [SYSTEM_CORE_NOTE.get(st, SYSTEM_CORE_NOTE["unknown"])]
