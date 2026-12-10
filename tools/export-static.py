"""把交互界面导出成**纯静态站**，供 GitHub Pages 用。

为什么需要这个
    `src/web` 是本地只读服务，判定和画图都在 Python 里跑，Pages 上没有 Python。
    所以这里把几组问句**在本地真跑一遍**，把结果（判定 + 表格 + 三张图）
    固化成 JSON；前端换一层数据源，交互体验不变，但只认这几组问句。

    不做什么：不在浏览器里假装能跑任意句子 —— 没预演的句子会明说「静态版没收录」。

    python tools/export-static.py --out build/static-site
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# 公网页面只该出现内置库里的料。本机工程扫出来的型号属于「别人机器上的东西」，
# 一律不进静态站 —— 判定结果、候选清单都不能受它影响。
os.environ["REFIT_LIB_LOCAL"] = "0"

from src.agent import catalog, pipeline  # noqa: E402
from src.agent.report import to_dict  # noqa: E402
from src.web import boardview as bv  # noqa: E402

P4 = ROOT / "samples" / "official-4layer" / "board" / "rev3-4layer"
P6 = ROOT / "samples" / "synthetic-6layer"

# 静态版里工程用短 id，路径不外露（别人机器上没有这个目录）
PROJECTS = [
    {"id": "4l", "name": "[四层样本] 官方四层板 · 96.5×49.5mm · 294 器件",
     "path": P4, "kind": "sample"},
    {"id": "6l", "name": "[六层样本·合成] 同板改六层 · 294 器件",
     "path": P6, "kind": "sample"},
]

CASES = [
    {"id": "4l-swap", "project": "4l", "text": "把 U1 换成 GD32E230C8T6",
     "alias": ["把U1换成GD32E230C8T6", "U1 换 GD32E230C8T6"],
     "why": "四层板换主控：库里有同封装引脚表，22 个网络要重排，2 个脚换网"},
    {"id": "4l-direct", "project": "4l", "text": "把 U1 换成 STM32F103C8T6",
     "alias": ["把U1换成STM32F103C8T6"],
     "why": "脚位完全兼容的直接替换：0 个脚换网，走线一根不用动，但内核不同固件要移植"},
    {"id": "4l-unknown", "project": "4l", "text": "把 U1 换成 STM32F407VGT6",
     "alias": ["把U1换成STM32F407VGT6"],
     "why": "换一颗库里没有的：它不硬猜引脚，直接说缺什么"},
    {"id": "4l-half", "project": "4l", "text": "把芯片换了",
     "alias": ["换芯片", "芯片换了"],
     "why": "只说半句、没给位号：它追问，而不是自己挑一颗"},
    {"id": "4l-check", "project": "4l", "text": "检查一下这块板",
     "alias": ["体检", "检查这块板"],
     "why": "只体检不改：跑完铜连通性等检查，再给结论"},
    {"id": "6l-swap", "project": "6l", "text": "把 U1 换成 GD32E230C8T6",
     "alias": ["把U1换成GD32E230C8T6"],
     "why": "六层板同句：层数变了，判定链路不变"},
    # 增删改查的另外三种：判据和换型完全不同，各自单列
    {"id": "4l-del", "project": "4l", "text": "删除 LED5",
     "alias": ["删掉 LED5", "把 LED5 去掉"],
     "why": "删 LED 矩阵上的一个点：行/列网络照样成立、成员一个不少，"
            "但显示少一个像素、扫描表和固件坐标映射要一起改 —— 判 HOLD"},
    {"id": "4l-del-hold", "project": "4l", "text": "删掉 R1",
     "alias": ["删除 R1"],
     "why": "删 Type-C 的 CC 下拉：CC1 删完只剩一个焊盘，判 HOLD 并给出处置办法"},
    {"id": "4l-decap-near", "project": "4l", "text": "删除 C5",
     "alias": ["把 C5 删了"],
     "why": "删 IC 脚边唯一一颗高频去耦：按 PCB 焊盘最近边算，U4.1（VIN）/U4.3（CE）/U3.28（VDD）"
            "8mm 内一颗不剩，下一颗在 9.1mm 外"},
    {"id": "4l-del-mcu", "project": "4l", "text": "删除 U1",
     "why": "删主控：直接拒绝，并告诉他换型该怎么说"},
    {"id": "4l-add", "project": "4l", "text": "在 U1 的 PA0 上加一个 10k 上拉电阻到 3V3",
     "alias": ["在 PA0 上加个 10k 上拉"],
     "why": "加一颗上拉：位号取最小空号，封装沿用板上同类，顺带算清楚多耗多少静态电流"},
    {"id": "4l-revalue", "project": "4l", "text": "把 R5 改成 10k",
     "why": "只改值：PCB 与网络一格不动，但 R5 是 SCL2 的 I2C 上拉 —— "
            "4.7k→10k 上升沿变慢，400kHz 下要按 Cb 反算，判 HOLD"},
    {"id": "4l-query", "project": "4l", "text": "查一下 U1",
     "why": "查连接：48 个脚各自接哪条网络、那条网络上还有谁，只读不改"},
    # 批量：一句话圈一批。多了一层「范围」判断，判定与单颗不同
    {"id": "4l-batch-val", "project": "4l", "text": "把 100nF 的电容都改成 1uF",
     "alias": ["把100nF都改成1uF", "100nF 的电容都改 1uF"],
     "why": "批量改值：按值圈出 9 颗，整批一次性给前后值和合计容值，BOM 要换 9 项"},
    {"id": "4l-batch-del", "project": "4l", "text": "删除 SW1、SW2、SW3",
     "alias": ["把 SW1、SW2、SW3 都删掉"],
     "why": "批量删除：三颗一起删后 KEY 只剩一个焊盘，判 HOLD 并指出处置办法"},
    {"id": "4l-batch-all", "project": "4l", "text": "所有电容都改成 1uF",
     "why": "粗范围批量改值：先剔掉 6 颗危险的（LDO 储能 + Y1 负载电容）进「拦下」区，"
            "剩 9 颗照改、整批容值变 10 倍 —— 判 HOLD，要人确认而不是替人拍板"},
    {"id": "4l-batch-add", "project": "4l", "text": "加 4 颗 100nF 电容到 3V3 和 GND",
     "alias": ["加四颗 100nF 到 3V3 和 GND"],
     "why": "批量新增：位号连号不撞号，四颗接同一对网络，等效容值直接算出来"},
    {"id": "4l-batch-near", "project": "4l", "text": "把 U1 旁边的电容都改成 1uF",
     "why": "按物理位置圈范围：用 PCB 焊盘坐标判 8mm 内的电容，不是按网络猜"},
    {"id": "4l-cmp-ge", "project": "4l", "text": "把 4.7k 以上的电阻都换成 10k",
     "alias": ["4.7k 及以上的电阻都改成 10k"],
     "why": "比较词是真条件：「以上」含 4.7k 本身；R1/R2 是 Type-C CC 下拉（5.1k 规格值）"
            "被剔出去，剩 4 颗改，另有 3 颗本来已是 10k"},
    {"id": "4l-pkg-none", "project": "4l", "text": "把 0603 封装的电阻都换成 10k",
     "why": "封装是真条件：板上电阻全是 0402，如实说「0603 筛出 0 颗，上一步剩 R1–R9」"},
    {"id": "4l-count-mismatch", "project": "4l", "text": "把两颗 22uF 换成 47uF",
     "why": "数量对不上就问：说两颗、条件圈出三颗 —— 不替他挑，改错一颗在板上看不出来"},
    {"id": "4l-carry", "project": "4l", "text": "这几颗都改成 2.2uF",
     "chain": ["把 100nF 的电容都改成 1uF", "这几颗都改成 2.2uF"],
     "why": "连说两句：「这几颗」承接上一句圈到的 9 颗，不用重报位号，也不另圈一批"},
    {"id": "4l-carry-drop", "project": "4l", "text": "这几颗去掉 C2，都改成 3.3uF",
     "chain": ["把 100nF 的电容都改成 1uF", "这几颗去掉 C2，都改成 3.3uF"],
     "why": "承接之后还能剔除：上一批 9 颗去掉 C2 = 8 颗，条件漏斗里逐层看得出"},
    {"id": "4l-port-nc", "project": "4l", "text": "删除 C2",
     "why": "贴片电容的电源端不是「符号直连」：C2 是 U2.28（VDD）3.7mm 内唯一的高频去耦，"
            "删了下一颗在 44mm 外"},
    # 话没说完的两种：电源别名、位置参照。这两种「猜」都必须在理由里写清是猜的
    {"id": "4l-rail-alias", "project": "4l", "text": "在 VCC 和 GND 之间加个 100nF",
     "alias": ["在VCC和GND之间加个100nF", "VCC 到 GND 加一颗 100nF"],
     "why": "说 VCC、板上叫 3V3：同类电源轨只有一条才敢落，理由里写明「VCC→3V3」，"
            "并说器件类型是按 100nF 判的"},
    {"id": "4l-near-ref", "project": "4l", "text": "在 C2 旁边加一个 100nF 去耦",
     "why": "「在 C2 旁边」= 与它并接：接入点取 C2 所在的两条网络，"
            "并明说这是从参照器件推的，不是原话里写的"},
]


def build_case(case: dict, proj_path: Path) -> dict:
    t0 = time.time()
    # chain：连说两句，导的是第二句的结果 ——「这几颗」承接上一批，静态站也能演示。
    # 不带 chain 就是一句。
    texts = case.get("chain") or [case["text"]]
    sess = None
    if len(texts) > 1:
        from src.agent.session import Session
        sess = Session()
    for t in texts:
        run = pipeline.run(t, str(proj_path), session=sess)
    d = to_dict(run)
    d["project"] = case["project"]          # 路径换成短 id，别把本机目录写到公网页面

    v = None
    pins = board = tracks = None
    try:
        v = bv.view(proj_path, with_tracks=True)
    except bv.NoPcb:
        v = None
    except Exception:  # noqa: BLE001
        v = None

    rows = d.get("mcuPins") or []
    des = d.get("mcu") or ""
    edit = d.get("edit") or {}
    op = edit.get("op") or ""
    # 增器件时它自己不在板上，标它接的那个参考器件
    hl = des
    if op == "add":
        pa = next((a for a in (edit.get("anchors") or []) if a.get("kind") == "pin"), None)
        hl = (str((pa or {}).get("how") or "").split(".")[0]) or ""
    elif op.endswith("_batch"):
        # 批量：一批全标出来。只标一颗会让人以为只改那一颗。
        hl = ",".join(edit.get("designators") or [])
    if not hl:
        # 停在「圈定范围」的（数量对不上、筛空、超上限）：把条件圈到的都标出来。
        # 「你说两颗，圈出三颗：C1、C3、C15」——光给位号还得让人去原理图里找，
        # 图上标出来他才好回答「是哪两颗」。
        sc = d.get("scope") or {}
        if sc.get("targets"):
            hl = ",".join(sc["targets"][:40])
    if not rows:
        # 没识别出换芯（例如只追问、只体检）：不生成整板走线图，省一份 180KB
        tracks = None
    if rows and des:
        pins = {
            "before": bv.svg_pins(None, des, rows, side="before", title="改前",
                                  part=(d.get("source") or {}).get("name") or ""),
            "after": bv.svg_pins(None, des, rows, side="after", title="改后",
                                 part=(d.get("target") or {}).get("name") or ""),
            "changed": [r for r in rows if r.get("changed")],
        }

    if v:
        label = f"{des} → {(d.get('target') or {}).get('name') or ''}".strip(" →")
        if op == "add":
            label = f"接入点 {hl}" if hl else ""      # 新器件不在板上，标它接的那颗
        elif op == "remove":
            label = f"{des} 要删"
        elif op.endswith("_batch"):
            label = ""            # 多颗时标签会互相压住，数量写在页面上
        meta = {"board": v["size"], "layers": v["layerCount"],
                "components": len(v["components"]), "tracks": len(v["tracks"]),
                "pcb": v["pcb"]}
        known = {c["designator"] for c in v["components"]}
        board = {
            "layout": dict(svg=bv.svg_layout(v, highlight=hl or None, label=label),
                           mode="layout", note="按 .epcb2 真实坐标绘制", **meta),
            "part": dict(svg=bv.svg_part(v, hl, label=label) if hl and hl in known else "",
                         mode="part", **meta),
        }
        if rows and any(r.get("changed") for r in rows):
            tracks = bv.tracks_pair(v, des or None, rows, label=label)
            tracks.update({"size": v["size"], "layers": v["layerCount"],
                           "tracks": len(v["tracks"]), "pcb": v["pcb"]})
        else:
            # 一个脚都没换网：前端也不画这张图（画了等于骗人「有变化」），别白存一份
            tracks = None

    d["elapsed"] = round(time.time() - t0, 2)
    return {"run": d, "pins": pins or {"error": "没有逐脚数据"},
            "board": board or {}, "tracks": tracks or {"error": "这个工程没有 PCB"}}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="导出静态演示站")
    ap.add_argument("--out", default="build/static-site")
    ap.add_argument("--only", default=None, help="只导一个 case id（调试用）")
    a = ap.parse_args(argv)

    out = Path(a.out)
    # 不用 shutil.rmtree：这个环境的 rmtree 被包成「移入回收站」，大目录会失败。
    # 直接覆盖写，再把上一轮多出来的 case 清掉就行。
    (out / "run").mkdir(parents=True, exist_ok=True)
    for old in (out / "run").glob("*.json"):
        old.unlink()

    proj_by_id = {p["id"]: p for p in PROJECTS}

    # 器件清单：一次读好，前端切工程时不用再算
    cat_by_id = {}
    for p in PROJECTS:
        try:
            c = catalog.load(str(p["path"]))
            c["project"] = p["id"]
            cat_by_id[p["id"]] = c
        except Exception as e:  # noqa: BLE001
            cat_by_id[p["id"]] = {"error": f"{type(e).__name__}: {e}"}

    runs_index = []
    for case in CASES:
        if a.only and case["id"] != a.only:
            continue
        p = proj_by_id[case["project"]]
        print(f"→ {case['id']}: {p['id']} / {case['text']}")
        data = build_case(case, p["path"])
        (out / "run" / f"{case['id']}.json").write_text(
            json.dumps(data, ensure_ascii=False), encoding="utf-8")
        runs_index.append({"id": case["id"], "project": case["project"],
                           "text": case["text"], "alias": case.get("alias") or [],
                           "why": case.get("why") or "",
                           "verdict": data["run"].get("verdict"),
                           "kb": round((out / "run" / f"{case['id']}.json").stat().st_size / 1024)})
        print(f"   {data['run'].get('verdict')}　{kb_label(out, case['id'])}")

    static = {
        "projects": [{"name": p["name"], "path": p["id"], "valid": True, "kind": "sample"}
                     for p in PROJECTS],
        "catalog": cat_by_id,
        "runs": runs_index,
        "hint": ("这是静态演示版，只带了左边几个预演好的问句。"
                 "换一句没收录的会跑不了 —— 完整的任意句子推演要在本地跑 "
                 "`python -m src.web`。"),
    }
    (out / "static.js").write_text(
        "window.REFIT_STATIC = " + json.dumps(static, ensure_ascii=False) + ";\n",
        encoding="utf-8")

    html = (ROOT / "src" / "web" / "index.html").read_text(encoding="utf-8")
    html = html.replace("<title>REFIT · 一句话改版推演</title>",
                        "<title>REFIT · 一句话改版推演（静态演示）</title>")
    html = html.replace('<span class="tag ro">只读 · 不改你的工程</span>',
                        '<span class="tag ro">静态演示 · 结果已预演</span>')
    html = html.replace("</head>", '<script src="static.js"></script>\n</head>')
    (out / "index.html").write_text(html, encoding="utf-8")

    # 展示页上那几个数字也现场算：写死的数字会落后，落后就从「证据」变成「装修」。
    try:
        subprocess.run([sys.executable, str(ROOT / "tools" / "make-stats.py"),
                        "-o", str(out / "stats.json")], cwd=str(ROOT), check=True)
    except Exception as e:                       # noqa: BLE001
        print(f"　（stats.json 没生成：{e}）")     # 数字缺失比数字错误好

    total = sum(f.stat().st_size for f in out.rglob("*") if f.is_file())
    print(f"\n输出 {out}　{len(runs_index)} 个用例　{total/1024/1024:.1f} MB")
    return 0


def kb_label(out: Path, cid: str) -> str:
    f = out / "run" / f"{cid}.json"
    return f"{f.stat().st_size/1024:.0f} KB" if f.exists() else "?"


if __name__ == "__main__":
    raise SystemExit(main())
