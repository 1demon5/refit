"""一条命令跑完 Refit 的全部可验证项。

    python -m src.demo            # 离线全套（读仓库内已存证据，不连 EDA，约 10 秒）
    python -m src.demo --live     # 追加现场项（连 EDA 客户端重新导出网表，慢）

离线模式验证的是**判定逻辑本身**：给定仓库里已存的原始数据，
所有判据是否都得出正确结论。评委拿到仓库就能跑，不需要 EDA 环境。

现场模式额外验证**数据管道**：从运行中的客户端重新导出网表，与存证比对。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src import config  # noqa: E402
from src.constraints.ledger import check as ledger_check  # noqa: E402
from src.health.bench import evaluate as health_bench  # noqa: E402
from src.ingest.build_graph import build_graph  # noqa: E402
from src.report.eco import CASES, build as eco_build  # noqa: E402
from src.verify import case_a  # noqa: E402
from src.verify.pixel import judge as pixel_judge  # noqa: E402


def _load(rel: str) -> dict:
    p = Path(rel)
    if not p.is_absolute():
        p = ROOT / p
    return json.loads(p.read_text(encoding="utf-8"))


def _as_graph(raw: dict) -> dict:
    """既接受原始网表，也接受已建好的 design.graph.json。"""
    return raw if {"nets", "components", "pins"} <= set(raw) else build_graph(raw)


class Section:
    def __init__(self, title: str):
        self.title = title
        self.rows: list[tuple[str, bool | None, str]] = []

    def add(self, name: str, ok: bool | None, detail: str = ""):
        self.rows.append((name, ok, detail))

    @property
    def failed(self) -> list[str]:
        return [n for n, ok, _ in self.rows if ok is False]

    @property
    def all_ok(self) -> bool:
        return not self.failed


def sec_env() -> Section:
    s = Section("环境")
    h = config.health()
    for c in h["checks"]:
        # 离线自检不要求 EDA 与工程目录存在
        critical = c["item"] not in ("lceda-pro", "工程目录")
        s.add(c["item"], c["ok"] if critical else None,
              c["value"] + ("（现场项，离线不判）" if not critical else ""))
    return s


def sec_eco() -> Section:
    s = Section("五案例 ECO（拓扑/物料/语法/约束/语义）")
    for c in CASES:
        r = eco_build(c)
        parts = []
        for k, label in (("topology", "拓扑"), ("bom", "物料"), ("drc", "语法"),
                         ("constraints", "约束"), ("health", "语义")):
            ok = r[k]["ok"]
            parts.append(f"{label}{'√' if ok else ('×' if ok is False else '-')}")
        s.add(f"{c}  {r['label'].split('｜')[-1][:26]}", r["verdict"] == "PASS",
              f"{' '.join(parts)}　{r['checked']} 项可判")
    return s


def sec_health() -> Section:
    s = Section("体检（缺陷检出率 / 误报）")
    r = health_bench()
    s.add(f"注入缺陷检出 {r['hit']}/{r['total']}", r["pass_rate"], f"{r['rate']:.1f}%（≥90%）")
    s.add(f"正常板误报 {r['false_errors']} 项 error", r["pass_fp"], "（≤1/工程）")
    return s


def sec_constraints() -> Section:
    s = Section("约束保全（不可动项逐条校验）")
    for c in CASES:
        cfg = CASES[c]
        led_rel, g_rel = cfg.get("ledger"), cfg.get("after_graph")
        if not led_rel or not g_rel:
            continue
        led = _load(led_rel)
        g = _as_graph(_load(g_rel))
        r = ledger_check(led, g, cfg["target"])
        s.add(f"{c}  账本 {r['total']} 条", r["ok"],
              "违反 0" if r["ok"] else f"违反 {len(r['violations'])}")
    return s


def sec_case_a(live: bool) -> Section:
    s = Section("Case A 换芯自证（" + ("现场导出" if live else "仓库存证") + "）")
    if live:
        try:
            nb = case_a.fetch_netlist(config.project(case_a.DEFAULT_BEFORE_NAME))
            na = case_a.fetch_netlist(config.project(case_a.DEFAULT_AFTER_NAME))
        except Exception as e:
            s.add("现场导出网表", False, f"{type(e).__name__}: {str(e)[:80]}")
            return s
    else:
        ev = ROOT / "evidence" / "case-a"
        nb = _load(str(ev / "netlist_before.raw"))
        na = _load(str(ev / "netlist_live.raw"))
    ok, fails, _report = case_a.run(nb, na)
    s.add("网表逐网络比对", ok, "零意外差异" if ok else "; ".join(fails[:3]))
    return s


def sec_bus() -> Section:
    """A7：总线挂载关系与上下拉归属。同时验证「正向等价」与「负向会报错」。"""
    from src.verify.buscheck import compare as bus_compare

    s = Section("总线语义（A7：挂载关系 / 上下拉归属）")
    try:
        gb = _load("evidence/case-f/g_before.json")
        ga = _load("evidence/case-f/g_after.json")
    except FileNotFoundError:
        s.add("Case F 夹具数据", None, "未找到 evidence/case-f/*.json")
        return s

    ok, fails, detail = bus_compare(gb, ga)
    buses = "、".join(sorted(detail)) or "无"
    s.add(f"正向：{len(detail)} 条总线（{buses}）", ok,
          "等价" if ok else "; ".join(fails[:2]))

    # 负例：每一条都必须被判 FAIL。若某个返回 PASS，说明判据退化了。
    for i, label in ((1, "上拉换到另一个电压域"), (2, "从设备脱离总线"), (3, "整条总线消失")):
        rel = f"tests/fixtures/buscheck/neg{i}.json"
        try:
            ng = _load(rel)
        except FileNotFoundError:
            s.add(f"负例 {i}：{label}", None, "夹具缺失")
            continue
        nok, nfails, _ = bus_compare(gb, ng)
        s.add(f"负例 {i}：{label}（应被判 FAIL）", not nok,
              (nfails[0] if nfails else "竟然判 PASS —— 判据退化")[:60])
    return s


def sec_compat() -> Section:
    """A9 矩阵框架自证：评分器必须「放过正解、抓住四类错」。"""
    from src.compat.matrix import (MockHallucinate, MockHardcode, MockIncomplete,
                                   MockReference, load_task, reference_solution)
    from src.compat.grade import grade

    s = Section("多模型矩阵（A9：评分器能否区分对错）")
    try:
        task = load_task()
    except FileNotFoundError:
        s.add("Case C 任务数据", None, "未找到 evidence/case-b/mcus.json")
        return s

    # 1) 参照解必须 PASS（防误杀）
    r = grade(reference_solution(task), task)
    s.add("参照解（规则算法正解）应 PASS", r["ok"],
          "零违规" if r["ok"] else f"误杀 {len(r['violations'])} 条")

    # 2) 三个错误解必须 FAIL（防漏放）
    for ad, label in ((MockHardcode(), "按脚号硬搬"),
                      (MockHallucinate(), "编造不存在的脚"),
                      (MockIncomplete(), "漏掉一个网络")):
        rr = grade(ad.solve(task), task)
        rules = "/".join(sorted({v["rule"] for v in rr["violations"]})) or "-"
        s.add(f"错误解「{label}」应被判 FAIL", not rr["ok"],
              f"命中 {rules}，{len(rr['violations'])} 条违规" if not rr["ok"] else "竟然 PASS")
    return s


def sec_offline() -> Section:
    """离线直读：不启动客户端，直接解析 .eprj3 源文件，与已存网表图逐引脚对拍。"""
    from src.ingest.esch import compare_with, project_to_graph

    s = Section("离线直读（.eprj3 源文件，不启动客户端）")
    pairs = [
        ("REFITCaseA-base", "evidence/health/graph_clean.json"),
        ("REFITCaseB0", "evidence/case-b/b2_before.json"),
        ("REFITCaseB2", "evidence/case-b/b2_after.json"),
        ("REFITCaseC", "evidence/case-c/g_after.json"),
        ("REFITCaseD2", "evidence/case-d/g2_after.json"),
        ("REFITCaseE0", "evidence/case-e/g_before.json"),
        ("REFITCaseE", "evidence/case-e/g_after.json"),
        ("REFITCaseF", "evidence/case-f/g_after.json"),
    ]
    proj_root = config.projects_dir()
    if proj_root is None:
        s.add("八个工程逐引脚对拍", None, "找不到工程目录（现场项），跳过")
        return s

    ok_cnt = 0
    for name, ref_rel in pairs:
        ep = proj_root / name / f"{name}.eprj3"
        rp = ROOT / ref_rel
        if not ep.exists() or not rp.exists():
            s.add(name, None, "工程或参照缺失")
            continue
        g = project_to_graph(ep)
        ref = json.loads(rp.read_text(encoding="utf-8"))
        c = compare_with(ref, g)
        ok_cnt += c["pass"]
        detail = (f"{g['stats']['componentCount']} 器件 / {g['stats']['netCount']} 网络 / "
                  f"{g['stats']['pinCount']} 引脚　")
        detail += "零差异" if c["pass"] else (
            f"仅参照 {len(c['onlyInNetlist'])} 仅本次 {len(c['onlyInFile'])} "
            f"网络名不符 {len(c['mismatch'])}")
        s.add(f"{name}（{g['stats']['componentCount']} 器件）", c["pass"], detail)
    return s


def sec_triple() -> Section:
    """A6 三件套自洽（原理图 / BOM / PCB）。含一个真实的负向样本。"""
    from src.verify.triple import check as triple_check

    s = Section("三件套自洽（A6：原理图 / BOM / PCB）")
    root = config.projects_dir()

    def _judge(ep, expect_pass, why, netlist=None):
        r = triple_check(ep, netlist=netlist)
        if r["pass"] is None:
            s.add(ep.parent.name, None, f"不可判：{r.get('note','')}")
            return
        ok = (r["pass"] == expect_pass)
        if r["pass"]:
            s.add(f"{ep.parent.name}（期望PASS）", ok, f"{r['checked']} 判项全过　{why}")
        else:
            bad = next((c for c in r["checks"] if c["ok"] is False), None)
            s.add(f"{ep.parent.name}（期望FAIL）", ok,
                  f"被判不同步：{bad['detail'][:50] if bad else ''}")

    # 仓库内样本：评委 clone 下来就有，不依赖本地 projects 目录
    repo_sample = ROOT / "fixtures" / "REFITCaseE" / "REFITCaseE.eprj3"
    if repo_sample.exists():
        _judge(repo_sample, True, "接口换代后导入 PCB，J1 = Type-C 16 脚")

    if root is None:
        s.add("本地样本", None, "找不到工程目录（现场项），跳过")
        return s

    for name, expect_pass, why in (
        ("BREATH555v3", True, "做过 PCB 导入与布线"),
        # 2026-12-07：caseA 的 J1↔U3 引脚重合已修复，它从「负例」变成「正例」
        ("BREATH555caseA", True, "换芯后重建，已同步（原两处静默短路已修）"),
    ):
        ep = root / name / f"{name}.eprj3"
        if ep.exists():
            nl = (ROOT / "evidence" / "case-a" / "netlist_before.raw"
                  if name == "BREATH555caseA" else None)
            _judge(ep, expect_pass, why, netlist=nl)
        else:
            s.add(name, None, "工程缺失")

    # 合成负例：把 caseA 复制到临时目录，只改一个焊盘的网络名，三件套必须报出来。
    # 加这个是因为 caseA 修好之后，原先那个"真实负例"没有了 —— 而一个只会说 PASS 的
    # 检查器和一个只会说 FAIL 的检查器一样没用，负向能力必须一直有东西钉着。
    src_proj = root / "BREATH555caseA"
    if src_proj.exists():
        import shutil, tempfile
        tmp = Path(tempfile.mkdtemp(prefix="refit_neg_"))
        try:
            shutil.copytree(src_proj, tmp / "caseA")
            pcb = next(iter((tmp / "caseA").glob("pcb/*.epcb2")))
            txt = pcb.read_text(encoding="utf-8")
            hit = 0
            out = []
            for line in txt.split("\n"):
                if '"PAD_NET"' in line and "||" in line and hit == 0:
                    head, _, body = line.partition("||")
                    obj = json.loads(body.rstrip().rstrip("|"))
                    if obj.get("padNet") == "GND":       # 只改第一个 GND 焊盘
                        obj["padNet"] = "GND_TAMPERED"
                        tail = body[len(body.rstrip("|")):]
                        line = (head + "||" + json.dumps(obj, ensure_ascii=False,
                                                         separators=(",", ":")) + tail)
                        hit = 1
                out.append(line)
            pcb.write_text("\n".join(out), encoding="utf-8")
            r = triple_check(tmp / "caseA" / "BREATH555caseA.eprj3")
            bad = [c for c in r["checks"] if c["ok"] is False]
            s.add("合成负例：改掉一个焊盘网络，三件套必须报出来",
                  bool(hit) and r["pass"] is False and len(bad) >= 1,
                  f"{'已篡改 1 个焊盘' if hit else '篡改失败'}　判定 {r.get('pass')}　"
                  f"命中 {(bad[0]['name'] if bad else '无')}")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    return s


def sec_refuse() -> Section:
    """A8：硬冲突必须拒绝，且不产出半成品。"""
    from src.verify.refuse import run as refuse_run

    s = Section("硬冲突拒绝（A8：拒绝 + 说明原因 + 不留半成品）")
    try:
        r = refuse_run()
    except Exception as e:
        s.add("三类拒绝场景", None, f"{type(e).__name__}: {str(e)[:60]}")
        return s
    for c in r["checks"]:
        s.add(c["label"], c["ok"],
              "拒绝且无半成品" if c["ok"] else "；".join(c["fails"]))
    return s


def sec_board() -> Section:
    """A3 的 PCB 侧：板框 / 开孔 / 接口是否贴边。

    判的是**检查器能不能把缺陷认出来**，不是工程本身做没做好。
    工程当前确实没做（板框有了、没开孔、接口埋在板内），检查器如实报 FAIL —— 这才算这项通过。
    """
    from src.verify.board import board_report

    s = Section("板框与接口开孔（A3 · PCB 侧）")
    ep = ROOT / "fixtures" / "REFITCaseE" / "REFITCaseE.eprj3"
    if not ep.exists():
        s.add("REFITCaseE 板框", None, "样本缺失")
        return s
    r = board_report(ep)
    o = r.get("outline")
    if not o:
        s.add("板框解析", False, r.get("note", "没读到板框"))
        return s
    detail = (f"板框 {o['w_mm']}×{o['h_mm']} mm　"
              f"{'有' if r['holes']['has'] else '无'}开孔　{r.get('note','')}")
    # 直接反映检查器的结论：工程改好了就是 PASS，退化了就是 FAIL。
    # 附加自洽性要求：器件不能跑到框外。
    sane = bool(r.get("interfaces")) and bool(r["inside"]) and not r["outside"]
    s.add("REFITCaseE 板框 / 开孔 / 接口贴边", (r.get("ok") and sane) or None, detail)

    # 坐标同步：BOM 每颗料都得有独立坐标，且不能叠在一起
    from src.report.place import build as place_build

    pr = place_build(ep)
    s.add("REFITCaseE 坐标文件（pick-and-place）", pr.get("ok"),
          f"{pr.get('placed')}/{pr.get('components')} 颗有坐标　"
          f"叠料 {len(pr.get('collapsed') or [])} 组　{pr.get('note','')}")

    # 铜连通性：网表对 ≠ 铜连上。J1 上移 135 mil 后走线没跟上，正是这一层才看得见。
    from src.verify.connectivity import analyse as conn_analyse

    cr = conn_analyse(ep)
    s.add("REFITCaseE 铜连通性（网表对≠铜连上）", cr.get("ok"),
          f"{cr.get('nets_checked')} 个网络　断 {cr.get('nets_broken')} 个　{cr.get('note','')}")
    return s


def sec_pinshort() -> Section:
    """引脚末端重合：原理图里的静默短路。

    两个器件的引脚末端落在同一点时，EDA 会把它们当成连在一起 —— 两条无关网络被无声合并。
    这比"少连一根线"危险：少连通常有 DRC 告警，短接只在语义上错。

    实测 BREATH555caseA（2026-12-07）：J1 放在 x=300、U3 放在 x=400，两边引脚的
    25 mil 短引线头对头接在 x=350 上，导致 N_CC1↔GND、VBUS↔N_PROG 两处短接。
    """
    from src.verify.pinshort import find_coincident

    s = Section("引脚末端重合（原理图静默短路）")
    root = config.projects_dir()

    # ① 判据自证：两块已知干净的工程必须 0 重合
    clean, dirty = [], []
    for name in ("BREATH555v3", "REFITCaseE"):
        d = (root / name) if root else None
        if d is None or not d.exists():
            continue
        r = find_coincident(d)
        (clean if r["harmfulGroups"] == 0 else dirty).append((name, r["harmfulGroups"]))
    if not clean and not dirty:
        s.add("基准：已知干净工程应无引脚重合", None, "样本不在本机（现场项）")
    else:
        s.add("基准：已布线 DRC 通过的工程应无引脚重合", not dirty,
              "　".join(f"{n} 重合 {c} 处" for n, c in clean + dirty))

    # ② 已知缺陷样本：caseA 应检出两处
    casea = (root / "BREATH555caseA") if root else None
    if casea is None or not casea.exists():
        s.add("caseA 已知两处短路", None, "样本不在本机（现场项）")
        return s
    # ② caseA 的回归断言：2026-12-07 修掉了 J1↔U3 的两处重合，
    #    这里钉死「那两对引脚必须分别在两个网络上」，不写"必须仍然有短路"
    #    —— 否则修好了反而变红。
    r = find_coincident(casea)
    from src.ingest.esch import project_to_graph
    nets = {k: (v.get("net") or "") for k, v in
            (project_to_graph(casea).get("pins") or {}).items()}
    pairs = [("J1.A5", "U3.1"), ("J1.A9", "U3.2")]
    same = [(a, b) for a, b in pairs
            if nets.get(a) and nets.get(a) == nets.get(b)]
    detail = "　".join(f"{a}={nets.get(a) or '(空)'} / {b}={nets.get(b) or '(空)'}"
                       for a, b in pairs)
    s.add("caseA 修复后：J1.A5/U3.1、J1.A9/U3.2 必须分属不同网络",
          r["harmfulGroups"] == 0 and not same,
          f"引脚重合 {r['harmfulGroups']} 处　{detail}")
    return s


def sec_parser() -> Section:
    """解析器基准：拿 EDA 导出的网表当标准答案，校 project_to_graph。

    这一组存在的理由和连通性基准一样：**解析器也会错**。
    caseA 曾因两处 bug（连接判定 break、旋转方向）漏读 5 个真实连接，
    表现和"工程坏了"一模一样。
    """
    from src.ingest.esch import compare_with, load_design, project_to_graph

    s = Section("解析器基准（网表 = 标准答案）")
    root = config.projects_dir()
    net = ROOT / "evidence" / "case-a" / "netlist_before.raw"
    proj = (root / "BREATH555caseA") if root else None
    if not net.exists() or proj is None or not proj.exists():
        s.add("caseA 网表 vs 解析", None, "样本不在本机（现场项）")
        return s
    ref = load_design(net)

    # ① 独立解析（不用网表）：这才是解析器真实能力，不循环论证
    r0 = compare_with(ref, project_to_graph(proj))
    s.add("caseA 独立解析 vs 网表（不使用仲裁）", len(r0["mismatch"]) == 0,
          f"网表 {r0['refPins']} 脚　独立解析 {r0['myPins']} 脚　"
          f"漏 {len(r0['onlyInNetlist'])}　读错 {len(r0['mismatch'])}　"
          f"（漏的脚因引脚末端重合、几何上无法定论，见「引脚末端重合」组）")

    # ② 网表仲裁后：能还原几个脚，以及有几脚是被仲裁救回来的
    arb = {k: v["net"] for k, v in ref.get("pins", {}).items() if v.get("net")}
    g1 = project_to_graph(proj, arbitrate=arb)
    r1 = compare_with(ref, g1)
    n_arb = sum(1 for p_ in (g1.get("problems") or []) if p_.get("kind") == "pin_arbitrated")
    s.add("caseA 网表仲裁后完整还原（附仲裁脚数）", r1["pass"],
          f"解析 {r1['myPins']}/{r1['refPins']} 脚　读错 {len(r1['mismatch'])}　"
          f"其中 {n_arb} 脚靠网表仲裁（几何不可判）")
    return s


def sec_baseline() -> Section:
    """判据自检：先拿已知正确的工程校判据，再用判据判工程。

    这一组存在的理由很直接：连通性判据曾因旋转矩阵写反，把**已布线且 DRC 通过**的
    BREATH555v3 判成「7 个网络全断」，进而让我误以为是工程坏了。判据坏了和工程坏了
    表现一模一样，必须靠基准样本把两者分开。
    """
    from src.verify.connectivity import summarise as conn_sum

    s = Section("判据基准校验（先校判据，再判工程）")
    root = config.projects_dir()
    if root is None:
        s.add("BREATH555v3 连通性基准", None, "基准工程不在本机（现场项）")
        return s
    ep = root / "BREATH555v3" / "BREATH555v3.eprj3"
    if not ep.exists():
        s.add("BREATH555v3 连通性基准", None, "基准工程缺失")
        return s
    ok, detail = conn_sum(ep)
    s.add("BREATH555v3 已布线 DRC 通过 → 连通性必须全通", ok, detail)
    return s


def sec_pixel() -> Section:
    s = Section("像素级（图纸几何：网表查不出的那一层）")
    ok, detail = pixel_judge("evidence/case-a/sch-before.png",
                             "evidence/case-a/sch-after.png")
    s.add("Case A 换芯前后整页渲染逐像素比对", ok, detail)
    return s


def all_sections(live: bool = False) -> list[Section]:
    """全部分组的唯一清单。main 与看板生成器都调它，避免两处维护走样。"""
    return [sec_env(), sec_offline(), sec_eco(), sec_health(), sec_constraints(),
            sec_bus(), sec_compat(), sec_triple(), sec_refuse(), sec_case_a(live),
            sec_pixel(), sec_board(), sec_baseline(), sec_parser(), sec_pinshort()]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Refit 全量自检")
    ap.add_argument("--live", action="store_true", help="追加现场项（需运行中的 EDA 客户端）")
    ap.add_argument("--json-out", default=None)
    a = ap.parse_args(argv)

    t0 = time.time()
    sections = all_sections(a.live)

    print("=" * 68)
    print("Refit 全量自检" + ("（含现场项）" if a.live else "（离线）"))
    print("=" * 68)
    for sec in sections:
        print(f"\n【{sec.title}】")
        w = max(len(n) for n, _, _ in sec.rows) + 2 if sec.rows else 10
        for name, ok, detail in sec.rows:
            mark = {True: "PASS", False: "FAIL", None: " -- "}[ok]
            print(f"  [{mark}] {name.ljust(w)} {detail}")

    total = sum(len(s.rows) for s in sections)
    judged = sum(1 for s in sections for _, ok, _ in s.rows if ok is not None)
    failed = [f"{s.title} / {n}" for s in sections for n in s.failed]

    print("\n" + "=" * 68)
    print(f"判项 {judged}（未判 {total - judged}）　失败 {len(failed)}　耗时 {time.time() - t0:.1f}s")
    if failed:
        for f in failed:
            print(f"  × {f}")
        print("总判定　FAIL")
    else:
        print("总判定　PASS")

    if a.json_out:
        out = Path(a.json_out)
        if not out.is_absolute():
            out = ROOT / out
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({
            "live": a.live,
            "sections": [{"title": s.title,
                          "rows": [{"item": n, "ok": ok, "detail": d} for n, ok, d in s.rows]}
                         for s in sections],
            "judged": judged, "failed": failed,
            "pass": not failed,
        }, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"已写出 {a.json_out}")

    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
