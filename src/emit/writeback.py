"""把一次判定落成**副本工程**，然后回读证明只改了该改的。

铁律三条（写死在代码里，不靠人记）：

1. **原工程只读**。只复制，不改；写完后重新算一次原工程哈希，与开始时不一致就报错。
2. **只做能证明的写回**。改值 / 删除这两类有明确的记录级改法；换型（换型号要换
   符号与器件定义）、加器件、查询都不在这里做 —— 说出来，不硬来。
3. **被拦下的不落地**。REFUSE / NEED_INFO 一律拒绝写盘；HOLD 要显式
   `allow_hold=True`（意思是你已经人工确认过了）。

产物：
    <dest>/                    副本工程（可编辑，原工程一字节没动）
    <dest>/REFIT-CHANGES.md    变更单（给人看）
    <dest>/REFIT-CHANGES.json  变更单（给程序看）
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import audit, project, records

# 目前能落地的动作。故意短：每加一类，都要先能证明"除它之外零差异"。
SUPPORTED = ("revalue", "revalue_batch", "remove", "remove_batch")


def plan_of(run) -> dict:
    """从管线的上下文里取出「这次到底要改哪几颗」。"""
    e = run.ctx.get("edit") or {}
    op = str(e.get("op") or "")
    if op == "revalue":
        des, to = e.get("designator"), e.get("to")
        if not des or not to:
            return {"ok": False, "op": op, "why": "改值计划里缺位号或目标值"}
        return {"ok": True, "op": op,
                "values": [(des, str(e.get("from") or ""), str(to))], "removals": [],
                "label": f"{des} {e.get('from') or '（空）'} → {to}"}
    if op == "revalue_batch":
        rows = [r for r in (e.get("rows") or []) if r.get("ok") and r.get("to")]
        if not rows:
            return {"ok": False, "op": op, "why": "批量改值计划里没有可执行的条目"}
        return {"ok": True, "op": op,
                "values": [(r["designator"], str(r.get("from") or ""), str(r["to"]))
                           for r in rows],
                "removals": [],
                "label": f"{len(rows)} 颗改值"}
    if op == "remove":
        des = e.get("designator")
        if not des:
            return {"ok": False, "op": op, "why": "删除计划里缺位号"}
        return {"ok": True, "op": op, "values": [], "removals": [des],
                "label": f"删除 {des}"}
    if op == "remove_batch":
        ds = [d for d in (e.get("designators") or []) if d]
        if not ds:
            return {"ok": False, "op": op, "why": "批量删除计划里没有可删的位号"}
        return {"ok": True, "op": op, "values": [], "removals": ds,
                "label": f"删除 {len(ds)} 颗"}
    return {"ok": False, "op": op,
            "why": f"「{op or '未知动作'}」还没有写回实现：目前只有改值、删除能落地。"
                   "换型要换符号与器件定义，那需要目标器件的完整定义，不能靠猜"}


def _sch_files(root: Path) -> list[Path]:
    out = sorted(root.rglob("*.esch2")) + sorted(root.rglob("*.esch"))
    return [p for p in out if p.is_file()]


def _pcb_files(root: Path) -> list[Path]:
    return [p for p in sorted(root.rglob("*.epcb2")) if p.is_file()]


def _outside(src: Path, dst: Path) -> bool:
    try:
        dst.relative_to(src)
        return False
    except ValueError:
        return True


def _md(res: dict) -> str:
    """变更单（人看的那份）。所有数字都来自本次运行，不写死。"""
    L: list[str] = []
    L.append(f"# 变更单：{res['label']}")
    L.append("")
    L.append(f"> 由 `src/emit` 生成于一次运行。判定 **{res['verdict']}**，"
             f"写回结论 **{'通过' if res['ok'] else '未通过'}**。")
    L.append("")
    if res.get("dest"):
        L.append(f"- 副本工程：`{res['dest']}`")
        L.append(f"- 原工程：`{res['source']}`（哈希未变：{res['checks']['sourceUntouched']}）")
    L.append("")
    L.append("## 1. 改了什么")
    L.append("")
    if res["values"]:
        L.append("| 位号 | 原值 | 新值 | 原料号 | 新料号 |")
        L.append("|---|---|---|---|---|")
        for v in res["values"]:
            L.append(f"| {v['designator']} | {v['from']} | {v['to']} | "
                     f"{v.get('part') or '—'} | 待选（按 {v['to']} + {v.get('footprint') or '封装'}） |")
        L.append("")
        L.append("值改了，**料号不会自己跟着变**：BOM 上这一行要按新值 + 同封装重选。"
                 "我们不编造立创编号。")
    if res["removals"]:
        L.append("| 位号 | 型号 | 封装 | 原理图删行 | PCB 删记录 |")
        L.append("|---|---|---|---|---|")
        for r in res["removals"]:
            L.append(f"| {r['designator']} | {r.get('part') or '—'} | {r.get('footprint') or '—'} | "
                     f"{r.get('schLines') if r.get('schLines') is not None else '—'} | "
                     f"{r.get('pcbLines') if r.get('pcbLines') is not None else '—'} |")
        L.append("")
        L.append("接在它脚上的**引线与铜没有删**——引线属于页面、铜属于板，不归器件。"
                 "哪些网络因此只剩一个焊盘、哪几段线要一起删，见第 3 节。")
    L.append("")
    L.append("## 2. 核对（四层，逐层给数字）")
    L.append("")
    L.append("| 层 | 查什么 | 结果 |")
    L.append("|---|---|---|")
    c = res["checks"]
    L.append(f"| 原工程 | 改前/改后快照哈希相同 | {'PASS' if c['sourceUntouched'] else 'FAIL'} |")
    L.append(f"| 文件 | 行级差分：消失/新增的每一行都在计划内（Value / Device 指针 / 复制的器件定义） | "
             f"{'PASS' if c['lines']['ok'] else 'FAIL'}（改 {res['counts']['changed']} 行 / "
             f"删 {res['counts']['removed']} 行 / 增 {res['counts']['added']} 行） |")
    L.append(f"| 语义 | 副本读回：器件/值/网络 与沙盘推演一致 | "
             f"{'PASS' if c['semantic']['ok'] else 'FAIL'} |")
    L.append(f"| PCB | 器件数 {c['pcb'].get('before')} → {c['pcb'].get('after')}，"
             f"计划删 {len(res['removals'])} 颗 | {'PASS' if c['pcb']['ok'] else 'FAIL'} |")
    if res.get("orphanCopper"):
        L.append("")
        L.append(f"孤儿铜（有走线、焊盘不足 2 个）：{len(res['orphanCopper'])} 条网络，"
                 f"共 {sum(res['orphanCopper'].values())} 段 —— 删线归你，我们不删别人的铜。")
    L.append("")
    if res["issues"]:
        L.append("### 未通过的原因")
        L.append("")
        for i in res["issues"]:
            L.append(f"- {i}")
        L.append("")
    L.append("## 3. 还要人做的事")
    L.append("")
    for m in res["manual"]:
        L.append(f"- {m}")
    L.append("")
    L.append("## 4. 这次没做的")
    L.append("")
    L.append("- 不开 EDA 客户端、不跑官方 DRC：这一版是离线写回 + 自算几何复核，"
             "DRC 结论标注为「未采集」，不用空表冒充通过。")
    L.append("- 不替你选料：值改了，料号要按新值 + 同封装重选。")
    if res["removals"]:
        L.append("- 不删引线/走线：器件记录删了，页面上的引线和板上的铜还在，"
                 "要你在编辑器里按第 3 节清掉。")
    L.append("")
    return "\n".join(L)


def write_copy(run, dest: str | Path, allow_hold: bool = False,
               force: bool = False) -> dict:
    """主入口：判定 → 复制 → 改副本 → 回读 → 变更单。"""
    from src.ingest.esch import load_design
    from src.ingest.epcb import project_boards

    plan = plan_of(run)
    if not plan.get("ok"):
        return {"ok": False, "label": "未写回", "verdict": run.system_verdict or run.verdict,
                "issues": [plan.get("why") or "计划不可落地"], "values": [],
                "removals": [], "manual": [], "dest": None, "source": None,
                "checks": {}, "counts": {}}

    verdict = getattr(run, "system_verdict", "") or run.verdict
    if verdict not in ("GO",) and not (verdict == "HOLD" and allow_hold):
        why = (f"判定是 {verdict}，不写盘：被拦下/要人看一眼的改动不落地，"
               "这是纪律，不是没实现")
        if verdict == "HOLD":
            why += "。确认要改就加 --emit-hold（等于你签了字）"
        return {"ok": False, "label": plan["label"], "verdict": verdict,
                "issues": [why], "values": [], "removals": [], "manual": [],
                "dest": None, "source": str(run.project), "checks": {}, "counts": {}}

    if run.project is None or Path(run.project).suffix.lower() == ".json":
        return {"ok": False, "label": plan["label"], "verdict": verdict,
                "issues": ["这次是拿图文件跑的，没有工程可复制 —— 写回需要 .eprj3 工程目录"],
                "values": [], "removals": [], "manual": [], "dest": None,
                "source": str(run.project), "checks": {}, "counts": {}}

    src = project.project_root(run.project)
    dst = Path(dest)
    if not _outside(src, dst):
        return {"ok": False, "label": plan["label"], "verdict": verdict,
                "issues": [f"副本不能放在原工程里面（{dst} 在 {src} 内）：那样一复制就把原工程弄脏了"],
                "values": [], "removals": [], "manual": [], "dest": str(dst),
                "source": str(src), "checks": {}, "counts": {}}

    s0 = project.snapshot(src)
    mv = project.mirror(src, dst, force=force)

    graph = run.ctx.get("graph") or {}
    comps = graph.get("components") or {}
    issues: list[str] = []
    manual: list[str] = []

    # ---- 逐文件改 ----
    sch = _sch_files(dst)
    pcb = _pcb_files(dst)
    if not sch:
        return {"ok": False, "label": plan["label"], "verdict": verdict,
                "issues": [f"副本里没有 .esch2：{dst} 不像一个 eprj3 工程"],
                "values": [], "removals": [], "manual": [], "dest": str(dst),
                "source": str(src), "checks": {}, "counts": {}}

    lines: dict[Path, list[str]] = {p: records.read_lines(p) for p in sch + pcb}
    orig: dict[Path, list[str]] = {p: list(v) for p, v in lines.items()}
    touched: dict[Path, dict] = {}
    allowed_ids: dict[Path, set] = {}

    def bucket(p: Path) -> dict:
        return touched.setdefault(p, {"values": [], "removals": []})

    values_out = []
    exp_values: dict[Path, dict] = {}
    exp_devices: dict[Path, dict] = {}
    exp_clones: dict[Path, dict] = {}

    for des, old_from, to in plan["values"]:
        hit = next((p for p in sch if records.find_component(lines[p], des)), None)
        if hit is None:
            issues.append(f"原理图里找不到 {des}：没有改")
            continue
        cid = records.find_component(lines[hit], des)
        c = comps.get(des) or {}
        dev_ref = records.get_attr(lines[hit], cid, "Device") or {}
        dev_uuid = str(dev_ref.get("value") or "")
        dev_attrs = records.device_attrs(lines[hit], dev_uuid) or {}
        old_dev_val = str(dev_attrs.get("Value") or "")
        old_page = str((records.get_attr(lines[hit], cid, "Value") or {}).get("value") or "")
        old = old_dev_val or old_page or old_from

        # ① 显示值（页面上的 Value 属性）。有的器件没有这一行，不新建。
        try:
            records.set_value(lines[hit], des, to)
        except KeyError:
            pass
        # ② 器件定义（Value 真正的存放处）。共用的定义必须复制一份再指过去，
        #    否则"改这一颗"会变成"改这一类"。
        users = records.device_users(lines[hit]).get(dev_uuid) or []
        # 一律复制定义、不改原定义。理由有两条：
        #   ① Value 存在定义上，不复制就会把共用这颗定义的其它位号一起改掉；
        #   ② "只被自己用"是**当时**的判断，批量改值时会随着前几颗指走而变成
        #      "只剩自己"——按那个判断就地改，最后会把原定义改掉（实测踩过，
        #      原器件定义那一行凭空消失，文件级核对当场报错）。
        # 代价：原定义没人用了会留在文件里，编辑器打开时一般会自己清理，不影响设计。
        if dev_uuid:
            new_uuid = hashlib.sha256(f"{dev_uuid}|{des}|{to}".encode("utf-8")).hexdigest()[:16]
            records.clone_device(lines[hit], dev_uuid, to, new_uuid)
            records.set_device_ref(lines[hit], des, new_uuid)
            exp_devices.setdefault(hit, {})[des] = (dev_uuid, new_uuid)
            exp_clones.setdefault(hit, {})[new_uuid] = to
            mode = ("复制器件定义" + (f"（原定义还被 {len(users) - 1} 颗共用）" if len(users) > 1
                                    else "（原定义只这一颗用，也复制一份，原定义不动）"))
        else:
            issues.append(f"{des} 没有 Device 指针，值改不到定义上")

        if old and old_from and old.strip() != old_from.strip():
            issues.append(f"{des} 文件里的原值是 {old!r}，计划里写的是 {old_from!r}")
        if old_page and old_page.strip() != old.strip():
            issues.append(f"{des} 的显示值与器件定义不一致（{old_page!r} / {old!r}），"
                          "已按定义改，建议在编辑器里看一眼")
        exp_values.setdefault(hit, {})[des] = (old, to)
        bucket(hit)["values"].append(des)
        values_out.append({"designator": des, "from": old, "to": to, "mode": mode,
                           "sharedWith": max(0, len(users) - 1),
                           "part": c.get("manufacturerPart") or "",
                           "footprint": c.get("footprintName") or ""})

    removals_out = []
    for des in plan["removals"]:
        hit = next((p for p in sch if records.find_component(lines[p], des)), None)
        c = comps.get(des) or {}
        row = {"designator": des, "part": c.get("manufacturerPart") or "",
               "footprint": c.get("footprintName") or "", "schLines": None, "pcbLines": None}
        if hit is None:
            issues.append(f"原理图里找不到 {des}：没有删")
        else:
            cid = records.find_component(lines[hit], des)
            try:
                info = records.delete_component(lines[hit], des)
                row["schLines"] = info["removedLines"]
                allowed_ids.setdefault(hit, set()).add(cid)
                bucket(hit)["removals"].append(des)
            except KeyError as e:
                issues.append(f"{des} 删除失败：{e}")
        # PCB 侧
        uid = str(c.get("internalId") or "")
        for p in pcb:
            pid = records.find_pcb_component(lines[p], uid)
            if not pid:
                continue
            try:
                info = records.delete_pcb_component(lines[p], pid)
                row["pcbLines"] = info["removedLines"]
                allowed_ids.setdefault(p, set()).add(pid)
                bucket(p)["removals"].append(des)
            except Exception as e:  # noqa: BLE001
                issues.append(f"{des} 的 PCB 记录删除失败：{e}")
            break
        if uid and row["pcbLines"] is None and pcb:
            issues.append(f"{des} 在 PCB 里没找到（Unique ID={uid or '—'}），"
                          "原理图删了、板上还在 —— 副本会自相矛盾")
        removals_out.append(row)

    for p, b in touched.items():
        if b["values"] or b["removals"]:
            records.write_lines(p, lines[p])

    # ---- 回读 ----
    try:
        design = load_design(dst)
        sig = audit.graph_signature(design)
    except Exception as e:  # noqa: BLE001
        sig = None
        issues.append(f"副本读不回来：{e}")
    after = run.ctx.get("after")
    if sig is not None and after:
        sem = audit.compare_to_expected(sig, audit.graph_signature(after))
    else:
        sem = {"ok": False, "issues": ["沙盘里没有 after 图，无法比"], "counts": {}}
    issues += sem["issues"]

    # ---- 文件级 ----
    file_rows = []
    total_changed = total_removed = total_added = 0
    lines_ok = True
    for p in sch + pcb:
        if p not in touched:
            continue
        old_l, new_l = orig[p], lines[p]
        if old_l == new_l:
            continue
        v = audit.verify_line_changes(old_l, new_l, exp_values.get(p, {}),
                                      exp_devices.get(p, {}), exp_clones.get(p, {}),
                                      allowed_ids.get(p))
        total_changed += v["changed"]
        total_removed += v["removed"]
        total_added += v["added"]
        lines_ok = lines_ok and v["ok"]
        file_rows.append({"file": str(p.relative_to(dst)), "ok": v["ok"],
                          "changed": v["changed"], "removed": v["removed"],
                          "added": v["added"], "clones": v.get("clones", 0),
                          "issues": v["issues"]})
        issues += [f"{p.name}：{i}" for i in v["issues"]]

    # ---- 原工程指纹 ----
    s1 = project.snapshot(src)
    untouched = s0["digest"] == s1["digest"]

    # ---- PCB 器件数 ----
    pcb_check = {"ok": True, "before": None, "after": None}
    try:
        b_before = project_boards(src)
        b_after = project_boards(dst)
        pcb_check["before"] = sum(len(b.get("components") or {}) for b in b_before)
        pcb_check["after"] = sum(len(b.get("components") or {}) for b in b_after)
        # 只把「在 PCB 里真找到并删掉」的颗数算进预期。工程里本来就没有 PCB 时
        # before/after 都是 0，此时不该拿"应该少一颗"去判失败。
        in_pcb = sum(1 for r in removals_out if r.get("pcbLines") is not None)
        want = pcb_check["before"] - in_pcb
        pcb_check["ok"] = pcb_check["after"] == want
        pcb_check["expectedRemovals"] = in_pcb
        if not pcb_check["before"]:
            pcb_check["note"] = "工程里没有 PCB（或读不出器件），这一层不适用"
        elif not pcb_check["ok"]:
            issues.append(f"PCB 器件数 {pcb_check['before']} → {pcb_check['after']}，"
                          f"按计划应是 {want}")
    except Exception as e:  # noqa: BLE001
        pcb_check["ok"] = False
        issues.append(f"PCB 回读失败：{e}")

    # ---- 孤儿铜：器件删了，铜还在 ----
    # 这不是错误：器件记录归器件，走线归板。但必须数出来，否则"删完了"会让人
    # 以为板上已经干净。判据：某网络的焊盘剩不到 2 个，而它还有走线。
    orphan: dict[str, int] = {}
    try:
        from collections import Counter

        from src.ingest.epcb import tracks_of
        for b in project_boards(dst):
            pads = Counter((p.get("net") or "") for p in (b.get("pins") or {}).values())
            for net, n in Counter(t.get("net") or "" for t in
                                 tracks_of(Path(b["source"]["path"]))).items():
                if net and pads.get(net, 0) < 2:
                    orphan[net] = n
    except Exception:  # noqa: BLE001
        orphan = {}

    # ---- 人要做的事 ----
    e = run.ctx.get("edit") or {}
    if plan["values"]:
        manual.append("在 EDA 里打开副本，确认改过的值显示正确（我们只改了 Value 字段）")
        manual.append("按新值 + 同封装重选料号，更新 BOM —— 料号不会自己跟着值变")
    if plan["removals"]:
        manual.append("删掉连在这些器件焊盘上的引线与走线（我们没动它们），"
                      "并对悬空网络标 NC 或改接")
        dang = e.get("danglingNets") or []
        gone = e.get("goneNets") or []
        if dang:
            manual.append(f"这些网络删完只剩一个焊盘，必须处置：{'、'.join(map(str, dang[:6]))}")
        if gone:
            manual.append(f"这些网络随器件一起消失，整条作废：{'、'.join(map(str, gone[:6]))}")
        near = e.get("nearTracks") or 0
        if near:
            manual.append(f"贴着这些焊盘、要一起删的走线共 {near} 段")
        if orphan:
            top = sorted(orphan.items(), key=lambda kv: -kv[1])[:5]
            manual.append("板上还留着没有焊盘的铜（删器件不删铜）："
                          + "、".join(f"{n} {c} 段" for n, c in top)
                          + " —— 删线或改接，别留在板上")
    manual.append("在 EDA 里跑一次 DRC（这一版离线，DRC 标为未采集）")
    manual.append("保存落盘：编辑器默认不写盘，要人工 Ctrl+S")

    ok = bool(untouched and lines_ok and (sig is not None) and sem["ok"] and pcb_check["ok"]
              and not issues)
    res = {
        "ok": ok, "label": plan["label"], "op": plan["op"], "verdict": verdict,
        "source": str(src), "dest": str(dst), "copied": mv,
        "values": values_out, "removals": removals_out,
        "counts": {"changed": total_changed, "removed": total_removed, "added": total_added,
                   "files": len(file_rows)},
        "checks": {"sourceUntouched": untouched, "lines": {"ok": lines_ok,
                                                           "files": file_rows},
                   "semantic": sem, "pcb": pcb_check},
        "issues": issues, "manual": manual, "orphanCopper": orphan,
        "sourceDigest": s0["digest"][:16],
    }

    # ---- 变更单写进副本 ----
    try:
        (dst / "REFIT-CHANGES.json").write_text(
            json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        (dst / "REFIT-CHANGES.md").write_text(_md(res), encoding="utf-8")
    except Exception as ex:  # noqa: BLE001
        res["issues"].append(f"变更单写不进副本：{ex}")
        res["ok"] = False
    return res
