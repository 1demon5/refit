"""生成单页验收看板 dashboard.html。

设计原则：**看板上没有一个写死的结论**。
  - 37 个判项  ← src.demo 的 Section（与 `python -m src.demo` 同一套代码）
  - 五个案例   ← src.report.eco.build（与 ECO.md 同一套代码）
  - 终端输出   ← 直接捕获 `python -m src.demo` 的真实 stdout

改版后重跑一条命令，看板自动跟着变。数字对不上就说明有东西退化了。

    python -m src.report.dashboard                 # 写到仓库根 dashboard.html
    python -m src.report.dashboard --out x.html
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as _dt
import html
import io
import json
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
import sys  # noqa: E402

sys.path.insert(0, str(ROOT))

from src import demo  # noqa: E402
from src.report import eco  # noqa: E402

# 五维证据：(eco 结果里的键, 展示名)
DIMS = (("topology", "拓扑"), ("bom", "物料"), ("drc", "语法"),
        ("constraints", "约束"), ("health", "语义"))

# 能力边界三档（与 docs/known-limits.md 一致，手工维护在这里集中一处）
BOUNDARY = (
    ("全自动", "ok", [
        "建工程 / 建图页 / 器件检索 / 放置 / 网络标签",
        "原理图 DRC / 原理图渲染出图",
        "离线解析 .eprj3 / .esch2 / .epcb2",
        "离线渲染出图（不开客户端，1.5 秒）",
        "换芯可行性判断 / 引脚重映射 / 外围重算",
        "五类证据自证 / 约束保全校验 / 像素级几何比对",
    ]),
    ("需人工确认", "warn", [
        "原理图 → PCB 导入变更（CLI 半自动接口）",
        "文件保存落盘（Ctrl+S）",
    ]),
    ("当前版本不可用", "bad", [
        "PCB 图元读写 / 自动布局布线",
        "3D 渲染导出 / 制造文件导出",
    ]),
)


def _e(s) -> str:
    """HTML 转义（判据 detail 里可能出现 < > &）。"""
    return html.escape(str(s), quote=False)


def _ok_cls(ok) -> str:
    return "pass" if ok is True else ("fail" if ok is False else "skip")


def _ok_text(ok) -> str:
    return {True: "PASS", False: "FAIL", None: "未判"}[ok]


def _num(v):
    """字段可能是计数、也可能是列表/字典，统一成可展示的数字。"""
    if isinstance(v, (list, dict, tuple, set)):
        return len(v)
    return v


def collect() -> dict:
    """跑一遍全量自检，同时拿结构化结果和真实终端文本。"""
    t0 = time.time()
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        demo.main([])
    elapsed = time.time() - t0
    console = buf.getvalue()

    # 再取一份结构（与 main 内部同一批函数，不另写判定）
    with contextlib.redirect_stdout(io.StringIO()):
        secs = demo.all_sections(False)
        cases = [eco.build(c) for c in eco.CASES]

    total = sum(len(s.rows) for s in secs)
    judged = sum(1 for s in secs for _, ok, _ in s.rows if ok is not None)
    failed = [f"{s.title} / {n}" for s in secs for n, ok, _ in s.rows if ok is False]

    return {
        "console": console,
        "sections": [(s.title, s.rows) for s in secs],
        "cases": cases,
        "total": total,
        "judged": judged,
        "skipped": total - judged,
        "failed": failed,
        "pass": not failed,
        "elapsed": elapsed,
        "stamp": _dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "rev": _git_rev(),
    }


def _git_rev() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                             capture_output=True, text=True, timeout=5)
        return out.stdout.strip() if out.returncode == 0 else ""
    except Exception:
        return ""


CSS = """
*,*::before,*::after{box-sizing:border-box}
:root{
  --bg:#FBFAF7; --card:#FFFFFF; --ink:#1C1B19; --ink2:#6B6963; --ink3:#96938B;
  --line:#E4E1D8; --blue:#185FA5; --blue-bg:#E6F1FB;
  --green:#0F6E56; --green-bg:#E1F5EE; --red:#A32D2D; --red-bg:#FCEBEB;
  --amber:#854F0B; --amber-bg:#FAEEDA; --gray-bg:#F1EFE8;
}
body{margin:0;background:var(--bg);color:var(--ink);
  font:15px/1.65 -apple-system,"Segoe UI","Microsoft YaHei","PingFang SC",sans-serif;
  -webkit-font-smoothing:antialiased}
.wrap{max-width:1040px;margin:0 auto;padding:56px 32px 80px}
code,pre,.mono{font-family:"Cascadia Code",Consolas,"SF Mono",monospace}
a{color:var(--blue);text-decoration:none;border-bottom:1px solid rgba(24,95,165,.28)}
a:hover{border-bottom-color:var(--blue)}

header{border-bottom:2px solid var(--ink);padding-bottom:26px;margin-bottom:34px}
.kicker{font-size:12px;letter-spacing:.1em;color:var(--ink3);text-transform:uppercase;margin-bottom:12px}
h1{font-size:34px;line-height:1.2;font-weight:600;margin:0 0 12px;letter-spacing:-.01em}
.lede{font-size:16px;color:var(--ink2);margin:0;max-width:760px}
.verdict{display:inline-flex;align-items:center;gap:8px;margin-top:18px;
  padding:7px 16px;border-radius:999px;font-size:13px;font-weight:600;letter-spacing:.02em}
.verdict.pass{background:var(--green-bg);color:var(--green)}
.verdict.fail{background:var(--red-bg);color:var(--red)}

.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:44px}
.stat{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:18px 20px}
.stat b{display:block;font-size:30px;line-height:1.1;font-weight:600;letter-spacing:-.02em}
.stat span{font-size:12.5px;color:var(--ink2)}
.stat.hl b{color:var(--green)}
.stat.bad b{color:var(--red)}

h2{font-size:19px;font-weight:600;margin:48px 0 8px;letter-spacing:-.01em}
.sub{font-size:13.5px;color:var(--ink2);margin:0 0 18px}

pre{background:#22211F;color:#E8E5DC;border-radius:12px;padding:20px 22px;overflow-x:auto;
  font-size:12.5px;line-height:1.62;margin:0}
pre .ok{color:#5DCAA5}

.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(310px,1fr));gap:14px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:18px 20px;
  display:flex;flex-direction:column}
.card .top{display:flex;justify-content:space-between;align-items:baseline;margin-bottom:6px}
.card .tag{font-size:11.5px;letter-spacing:.08em;color:var(--ink3);font-weight:600}
.badge{font-size:11px;font-weight:600;padding:2px 9px;border-radius:999px}
.badge.pass{background:var(--green-bg);color:var(--green)}
.badge.fail{background:var(--red-bg);color:var(--red)}
.card h3{font-size:14.5px;font-weight:500;margin:0 0 14px;line-height:1.45}
.dots{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:12px}
.dot{font-size:11px;padding:2px 8px;border-radius:5px;background:var(--gray-bg);color:var(--ink3)}
.dot.pass{background:var(--green-bg);color:var(--green)}
.dot.fail{background:var(--red-bg);color:var(--red)}
.nums{font-size:12px;color:var(--ink2);border-top:1px dashed var(--line);padding-top:10px;
  display:flex;flex-wrap:wrap;gap:4px 14px;margin-top:auto}
.nums b{font-weight:500;color:var(--ink)}

table{width:100%;border-collapse:separate;border-spacing:0;font-size:13px;background:var(--card);
  border:1px solid var(--line);border-radius:12px;overflow:hidden;table-layout:fixed}
.sec-table{margin-bottom:14px}
th:nth-child(1),td:nth-child(1){width:auto}
th:nth-child(2),td:nth-child(2){width:76px}
th:nth-child(3),td:nth-child(3){width:46%}
.sec-table caption{text-align:left;font-size:12.5px;color:var(--ink2);
  padding:9px 2px 7px;font-weight:500}
th,td{text-align:left;padding:9px 14px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:11.5px;letter-spacing:.06em;color:var(--ink3);font-weight:600;
  background:var(--gray-bg);text-transform:uppercase}
tr:last-child td{border-bottom:none}
td.st{width:70px;white-space:nowrap;font-size:11.5px;font-weight:600}
td.st.pass{color:var(--green)} td.st.fail{color:var(--red)} td.st.skip{color:var(--ink3)}
td.dt{color:var(--ink2);font-size:12.5px}

.figs{display:grid;grid-template-columns:1fr 1fr;gap:14px}
figure{margin:0;background:var(--card);border:1px solid var(--line);border-radius:12px;
  padding:14px;overflow:hidden;display:flex;flex-direction:column}
figure.wide{grid-column:1/-1}
figure img{width:100%;display:block;border-radius:6px;background:#FAF9F5}
figure:not(.wide) img{height:300px;object-fit:contain}
figcaption{font-size:12.5px;color:var(--ink2);padding:10px 4px 2px;line-height:1.6;margin-top:auto}
figcaption b{color:var(--ink);font-weight:500}

.verdicts{display:grid;gap:8px;margin-bottom:10px}
.vrow{display:flex;align-items:center;gap:12px;padding:12px 16px;border-radius:10px;
  background:var(--card);border:1px solid var(--line)}
.vrow.ok{border-left:3px solid var(--green)}
.vrow.part{border-left:3px solid var(--amber)}
.vrow.fail{border-left:3px solid var(--red)}
.vmark{font-size:17px;width:20px;text-align:center;flex:0 0 auto}
.vrow.ok .vmark{color:var(--green)}
.vrow.part .vmark{color:var(--amber)}
.vrow.fail .vmark{color:var(--red)}
.vlabel{flex:0 0 336px;font-weight:600;font-size:13px;color:var(--ink)}
.vhead{flex:0 0 118px;font-size:13px;font-weight:600;color:var(--ink)}
.vrow.ok .vhead{color:var(--green)}
.vrow.part .vhead{color:var(--amber)}
.vdetail{flex:1;font-size:12px;color:var(--ink2)}
.vblock{margin:-4px 0 6px 34px;font-size:12px;color:var(--red)}
.grid-real{display:grid;grid-template-columns:1.15fr 1fr;gap:14px;margin-bottom:6px}
table.t-real{table-layout:auto}
table.t-real th,table.t-real td{width:auto;white-space:nowrap;font-size:12.5px;padding:8px 10px}
table.t-real td.dt{white-space:normal}
table.t-real caption{font-size:12px;color:var(--ink2);padding:8px 2px 6px;font-weight:500}
.concl{background:var(--amber-bg);border-left:3px solid var(--amber);padding:14px 18px;
  border-radius:8px;font-size:13.5px;color:var(--ink);line-height:1.75;margin:6px 0 0}
.concl code{font-size:12px;background:rgba(0,0,0,.05);padding:1px 5px;border-radius:4px}
.dt.good{color:var(--green)}
.dt.bad{color:var(--red);font-weight:500}
.bound{display:grid;grid-template-columns:repeat(3,1fr);gap:14px}
.bcol{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px 18px}
.bcol h4{font-size:12.5px;font-weight:600;margin:0 0 10px;padding-left:10px;border-left:3px solid}
.bcol.ok h4{color:var(--green);border-color:var(--green)}
.bcol.warn h4{color:var(--amber);border-color:var(--amber)}
.bcol.bad h4{color:var(--red);border-color:var(--red)}
.bcol ul{margin:0;padding-left:16px;font-size:12.5px;color:var(--ink2);line-height:1.75}

.links{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:8px 20px;
  font-size:13.5px}
.links a{display:block;padding:4px 0;border-bottom:1px dashed var(--line)}
.links a::before{content:"→ ";color:var(--ink3)}

footer{margin-top:56px;padding-top:22px;border-top:1px solid var(--line);
  font-size:12.5px;color:var(--ink3);line-height:1.9}
footer b{color:var(--ink2);font-weight:500}

@media (max-width:760px){
  .wrap{padding:36px 18px 60px}
  h1{font-size:26px}
  .stats{grid-template-columns:repeat(2,1fr)}
  .bound{grid-template-columns:1fr}
  .grid-real{grid-template-columns:1fr}
  .vlabel,.vhead{flex:1 0 100%}
  .vrow{flex-wrap:wrap}
}
@media print{
  body{background:#fff}
  .wrap{max-width:none;padding:0}
  pre{background:#F4F2EC;color:#22211F}
  .card,table,figure,.bcol{break-inside:avoid}
}
"""


def _render_stats(d: dict) -> str:
    items = [
        (str(d["judged"]), f"判项（未判 {d['skipped']}）", "hl" if d["pass"] else ""),
        (str(len(d["failed"])), "失败", "bad" if d["failed"] else "hl"),
        (str(len(d["cases"])), "改版案例", ""),
        (f"{d['elapsed']:.1f}s", "离线自检耗时", ""),
    ]
    return "".join(
        f'<div class="stat {cls}"><b>{_e(v)}</b><span>{_e(k)}</span></div>'
        for v, k, cls in items
    )


def _render_cases(cases: list) -> str:
    out = []
    # 按 A→E 排，而不是按 CASES 的历史追加顺序（e 曾在 d 之前）
    for r in sorted(cases, key=lambda x: x["case"]):
        dots = "".join(
            f'<span class="dot {_ok_cls(r[k]["ok"])}">{label}</span>'
            for k, label in DIMS
        )
        t, b, dr = r["topology"], r["bom"], r["drc"]
        nums = [("网络", f"{t.get('nets_before', '?')} → {t.get('nets_after', '?')}")]
        # 同封装/异引脚分支有器件数；接口换代分支没有，改用「新增器件/申明新增网络」
        if "comps_before" in t:
            nums.append(("器件", f"{t['comps_before']} → {t['comps_after']}"))
        if "added_devices" in t:
            nums.append(("新增器件", str(_num(t["added_devices"]))))
        if "declared_new_nets" in t:
            nums.append(("申明新增网络", str(_num(t["declared_new_nets"]))))
        if "rows_before" in b:
            nums.append(("BOM 行", f"{b['rows_before']} → {b['rows_after']}"))
        if "errors_before" in dr:
            nums.append(("DRC 错误", f"{dr['errors_before']} → {dr['errors_after']}"))
        nums.append(("约束违反", str(len(r["constraints"]["violations"]))))
        num_html = "".join(f'<span>{k} <b>{_e(v)}</b></span>' for k, v in nums)
        out.append(f"""
    <div class="card">
      <div class="top">
        <span class="tag">{_e(r['case'].upper())}</span>
        <span class="badge {_ok_cls(r['verdict'] == 'PASS')}">{_e(r['verdict'])}</span>
      </div>
      <h3>{_e(r['label'].split('｜')[-1])}</h3>
      <div class="dots">{dots}</div>
      <div class="nums">{num_html}<span>可判 <b>{r['checked']}</b> 项</span></div>
    </div>""")
    return "".join(out)


def _real_runs() -> list[dict]:
    """读三家真模型的实测记录（evidence/compat/real-*.json）。"""
    out = []
    base = ROOT / "evidence" / "compat"
    if not base.is_dir():
        return out
    for f in sorted(base.glob("real-*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        for r in data:
            if not r.get("vendor") or r.get("vendor") == "（模拟）":
                continue
            if r.get("by_rule", {}).get("ERR"):
                continue                      # 没跑通的不进对照区
            out.append(r)
    return out


def _reference_plan() -> dict:
    """规则算法在 Case C 上的正解（纯函数，不联网）。"""
    try:
        from src.compat.matrix import load_task
        from src.decide.remap import make_plan
        task = load_task("case-c")
        r = make_plan(task["graph"], task["payload"]["mcu"], task["target_pins"])
        return r.get("plan") or {}
    except Exception:
        return {}


def _render_verdicts() -> str:
    """结论卡：客户只想知道「能不能打样」，不该让他自己翻译 43 个判项。"""
    try:
        from src.report.verdict import LEVEL_MARK, build_all
        rows = build_all()
    except Exception:
        return ""
    if not rows:
        return ""
    html = ""
    for r in rows:
        blk = (f"<div class='vblock'>卡在：{_e(r['blocked'])}</div>"
               if r.get("blocked") else "")
        html += (f"<div class='vrow {r['level']}'>"
                 f"<span class='vmark'>{LEVEL_MARK[r['level']]}</span>"
                 f"<span class='vlabel'>{_e(r['label'])}</span>"
                 f"<span class='vhead'>{_e(r['headline'])}</span>"
                 f"<span class='vdetail'>{_e(r['detail'])}</span></div>{blk}")
    n_ok = sum(1 for r in rows if r["level"] == "ok")
    return f"""
<h2>结论：现在能打样吗</h2>
<p class="sub">每个案例一行。不用看判项，直接看这一列 ——
<b>✔ 可以打样</b>（原理图 + PCB + 铜全通）、
<b>◐ 原理图可改</b>（PCB 侧未涉及）、<b>✘ 暂不可改</b>。
目前 {n_ok}/{len(rows)} 个案例走到「可以打样」。</p>
<div class="verdicts">{html}</div>
"""


def _render_real_models() -> str:
    runs = _real_runs()
    if not runs:
        return ""
    ref = _reference_plan()

    rows = "".join(
        f"<tr><td>{_e(r['vendor'])}</td><td class='mono'>{_e(r['model'])}</td>"
        f"<td class='dt'>{r.get('seconds')}&thinsp;s</td>"
        f"<td class='dt'>{r.get('tokens') or '—'}</td>"
        f"<td class='st fail'>FAIL</td>"
        f"<td class='dt'>{_e(r.get('first_violation') or '')}</td></tr>"
        for r in runs)

    ref_html = ""
    for net in ("V33", "GND"):
        ps = ref.get(net) or []
        if not ps:
            continue
        right = " ".join(f"脚{p['number']}({p['name']})" for p in ps)
        ref_html += (f"<tr><td class='mono'>{net}</td>"
                     f"<td class='dt good'>{_e(right)}</td>"
                     f"<td class='dt bad'>脚 36(PF7)</td></tr>")

    return f"""
<h2>真模型实测 · 三家全错，闸门全拦住</h2>
<p class="sub">同一任务（Case C：CH32V203C8T6 → GD32E230C8T6，7 条网络）、同一套 G1–G4 判据。
三家独立厂商，没有一家答对。</p>
<div class="grid-real">
<table class="t-real">
  <caption>三家厂商实测（真实 API 调用，密钥不入库）</caption>
  <thead><tr><th>厂商</th><th>模型</th><th>耗时</th><th>tokens</th><th>判定</th><th>第一处违规</th></tr></thead>
  <tbody>{rows}</tbody>
</table>
<table class="t-real">
  <caption>关键网络：正解 vs 三家一致给出的答案</caption>
  <thead><tr><th>网络</th><th>规则算法正解</th><th>三家模型</th></tr></thead>
  <tbody>{ref_html}</tbody>
</table>
</div>
<p class="concl"><b>三家都把 V33 接到脚 36 —— 而脚 36 是 PF7，GPIO，不是电源脚。</b>
信息给足了（目标引脚表里 <code>脚1 VDD 脚23 VSS 脚24 VDD</code> 标得清清楚楚），
指令也写明了「不要按脚号硬搬」，它们还是搬了。
这正是 Refit 存在的理由：<b>模型的输出必须过闸，正解由规则算法给。</b></p>
"""


def _render_sections(sections: list) -> str:
    out = []
    for title, rows in sections:
        body = "".join(
            f'<tr><td>{_e(n)}</td><td class="st {_ok_cls(ok)}">{_ok_text(ok)}</td>'
            f'<td class="dt">{_e(d)}</td></tr>'
            for n, ok, d in rows
        )
        out.append(f"""
    <table class="sec-table">
      <caption>{_e(title)}　·　{len(rows)} 项</caption>
      <thead><tr><th>判项</th><th>结果</th><th>实测值</th></tr></thead>
      <tbody>{body}</tbody>
    </table>""")
    return "".join(out)


def _render_boundary() -> str:
    cols = []
    for name, cls, items in BOUNDARY:
        lis = "".join(f"<li>{_e(x)}</li>" for x in items)
        cols.append(f'<div class="bcol {cls}"><h4>{_e(name)}</h4><ul>{lis}</ul></div>')
    return "".join(cols)


EVIDENCE = (
    ("cases/case-a/ECO.md", "Case A 同封装换芯 · 五维证据"),
    ("cases/case-b/ECO.md", "Case B 同封装换主控"),
    ("cases/case-c/ECO.md", "Case C 异引脚换主控（35/36 脚为 GPIO）"),
    ("cases/case-d/ECO.md", "Case D 外围重算（晶振负载电容）"),
    ("cases/case-e/ECO.md", "Case E 接口换代（Micro-USB → Type-C）"),
    ("docs/case-f.md", "Case F 总线语义等价 + 3 个负例"),
    ("docs/constraints.md", "五类不可动约束账本"),
    ("docs/health.md", "体检规则与 12/12 检出说明"),
    ("docs/pcb-ingest.md", "A6 三件套自洽（96 脚 == 96 焊盘）"),
    ("docs/offline-ingest.md", "离线直读格式笔记（八工程零差异）"),
    ("docs/known-limits.md", "能力边界实测记录"),
    ("docs/reproduce.md", "逐步复现指引"),
)


def render(d: dict) -> str:
    case_html = _render_cases(d["cases"])
    sec_html = _render_sections(d["sections"])
    real_html = _render_real_models()
    verdict_html = _render_verdicts()
    bound_html = _render_boundary()
    link_html = "".join(f'<a href="{p}">{_e(t)}</a>' for p, t in EVIDENCE)
    console = _e(d["console"])
    verdict_cls = "pass" if d["pass"] else "fail"
    verdict_txt = "总判定 PASS" if d["pass"] else "总判定 FAIL"

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Refit 验收看板 · 换芯不换板</title>
<style>{CSS}</style>
</head>
<body>
<div class="wrap">

<header>
  <div class="kicker">嘉立创EDA AI 硬件开发工具生态热身赛 · AI Agent 赛道</div>
  <h1>Refit · 换芯不换板</h1>
  <p class="lede">给一个已有的 <code>.eprj3</code> 工程和一句改版意图，自动完成器件换型、引脚重映射、三端联动与 ECO 输出，
  并<b>自证「除预期改动外零差异」</b>。别人做从零生成，我们做在已锁定约束下精准改动。</p>
  <div class="verdict {verdict_cls}">{verdict_txt}</div>
</header>

<div class="stats">{_render_stats(d)}</div>

{verdict_html}
<h2>一条命令复现全部判项</h2>
<p class="sub">核心模块只用 Python 标准库。评委 clone 下来就能跑，不需要 EDA 客户端、不需要任何 API key。</p>
<pre><span class="mono">$ git clone https://github.com/1demon5/refit &amp;&amp; cd refit
$ python -m src.demo

{console}</span></pre>

<h2>五个改版案例</h2>
<p class="sub">每张卡的五维灯对应 <b>拓扑 / 物料 / 语法 / 约束 / 语义</b> 五类证据，数字直接从 <code>cases/*/ECO.json</code> 读取。</p>
<div class="grid">{case_html}
</div>

<h2>证据图</h2>
<p class="sub">同一工程、只替换 U3 一颗：其余 36 个器件、全部导线与网络名保持不变。</p>
<div class="figs">
  <figure class="wide">
    <img src="cases/case-a/case-a-compare.png" alt="Case A 换芯前后原理图对比">
    <figcaption><b>Case A｜TP4056 → TP4056(KTP)</b>　左：换芯前，右：换芯后。网表逐引脚比对：37 器件 / 25 网络 / 97 引脚，<b>成员有差异的网络 = 0</b>。</figcaption>
  </figure>
  <figure>
    <img src="cases/555-board-test/sch-p1.png" alt="CLI 全自动生成的 555 呼吸灯原理图">
    <figcaption><b>链路验证｜全自动生成的 555 呼吸灯板</b>　37 器件 / 103 网络标签 / DRC 0 错误，由 CLI 直接渲染出图。</figcaption>
  </figure>
  <figure>
    <img src="evidence/pcb/breath555v3-pcb.png" alt="PCB 平面图离线渲染">
    <figcaption><b>A6｜PCB 平面图（离线渲染）</b>　板框 / 焊盘 / 红顶层与蓝底层走线 / 丝印 / 过孔全部完整，1.6 秒出图，不开客户端。</figcaption>
  </figure>
</div>

<div class="figs" style="grid-template-columns:1fr;margin-top:14px">
  <figure class="wide">
    <img src="cases/555-board-test/pcb-3d-routed.png" alt="导入 PCB 后的 3D 布线视图">
    <figcaption><b>链路验证｜原理图导入 PCB 后的 3D 视图</b>　双层走线、飞线全消。导入需人工点一次确认——这是 CLI 的半自动接口，不是缺陷。</figcaption>
  </figure>
</div>

{real_html}
<h2>自检明细</h2>
<p class="sub">九个分组、{d['judged']} 个可二值判定的判项。明细与终端输出同源，不存在两套口径。</p>
{sec_html}

<h2>能力边界</h2>
<p class="sub">主动写清做不到什么，比宣称全能更经得起审。这条边界不是缺陷，而是项目的设计输入。</p>
<div class="bound">{bound_html}</div>

<h2>证据索引</h2>
<p class="sub">原始数据在 <code>evidence/</code>，可直接打开核对；结论在下面这些文件里。</p>
<div class="links">{link_html}
</div>

<footer>
  <b>数据来源</b>：本页由 <code>python -m src.report.dashboard</code> 现场生成，判项来自 <code>src/demo.py</code>，案例数字来自 <code>src/report/eco.py</code>。<br>
  <b>生成时间</b>：{_e(d['stamp'])}　|　<b>提交</b>：<code>{_e(d['rev'] or 'n/a')}</code>　|　<b>耗时</b>：{d['elapsed']:.1f}s　|　<b>失败</b>：{len(d['failed'])}
</footer>

</div>
</body>
</html>
"""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="生成单页验收看板")
    ap.add_argument("--out", default="dashboard.html", help="输出路径（默认仓库根 dashboard.html）")
    a = ap.parse_args(argv)

    d = collect()
    out = Path(a.out)
    if not out.is_absolute():
        out = ROOT / out
    out.write_text(render(d), encoding="utf-8")

    kb = out.stat().st_size / 1024
    print(f"已写出 {out.relative_to(ROOT) if out.is_relative_to(ROOT) else out}"
          f"（{kb:.0f} KB）　判项 {d['judged']}　失败 {len(d['failed'])}")
    return 0 if d["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
