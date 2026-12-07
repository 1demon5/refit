#!/usr/bin/env python3
"""生成 6 个案例详情页（机甲风，与主页一致）。python tools/gen_case_pages.py"""
import sys
from pathlib import Path

SITE = Path(__file__).resolve().parent.parent / "site"

CASES = [
    {
        "id": "case-a", "code": "A", "type": "同封装换芯",
        "title": "TP4056 → TP4056(KTP)",
        "sub": "封装不变，验证约束保全与零差异。过程中抓出两处静默短路。",
        "intent": "把 U3 从 TP4056 换成 TP4056(KTP)（科泰普），封装不变，其它不动。",
        "verdict": "PASS",
        "stats": [("5", "判据通过"), ("25/25", "网络铜连通"), ("0", "计划外差异"), ("2", "静默短路抓出")],
        "eco": [
            ("拓扑", "连线有没有被意外改动", "PASS", "器件 37→37，网络 25→25，计划外差异 0 处"),
            ("物料", "料有没有真的换", "PASS", "行 16→16，变化字段 4 个（均在 U3）"),
            ("语法", "EDA 自己的检查过不过", "PASS", "错误 0→0，条目 2→2"),
            ("约束", "不可动的东西有没有被碰", "PASS", "账本 3 条（rail），违反 0"),
            ("语义", "电气裕量有没有被破坏", "PASS", "隐患 1→1，新增 0"),
        ],
        "diff": [
            ("U3", "Comment", "TP4056", "TP4056(KTP)"),
            ("U3", "Manufacturer Part", "TP4056", "TP4056(KTP)"),
            ("U3", "Manufacturer", "（空）", "KTP(科泰普)"),
            ("U3", "Supplier Part", "C9900002169", "C54176825"),
        ],
        "extra_title": "过程中抓出的两处静默短路",
        "extra": "原理图里 J1/U3 三对引脚的短引线末端重合在 x=350，看起来已连接，实际是三个独立节点叠在一起。网表自洽、DRC 报 N_PROG 单引脚——三个独立信号互证才定位到根因。修复后新增 pinshort 三态判据，宁可报风险也不报安全。",
        "images": [("assets/bug-before.png", "缺陷 · 引脚末端重合", "bad"), ("assets/bug-after.png", "修复后 · 已验证", "good")],
    },
    {
        "id": "case-b", "code": "B", "type": "同封装换主控",
        "title": "CH32V203C8T6 → GD32F303CCT6",
        "sub": "48/48 脚同名映射，验证同封装换型的身份保持与约束保全。",
        "intent": "沁恒缺货，换兆易创新 GD32F303CCT6。48 脚全部同名，允许直接映射。",
        "verdict": "PASS",
        "stats": [("5", "判据通过"), ("48/48", "同名引脚映射"), ("0", "计划外差异"), ("7", "约束账本条目")],
        "eco": [
            ("拓扑", "连线有没有被意外改动", "PASS", "器件 11→11，网络 8→8，计划外差异 0 处"),
            ("物料", "料有没有真的换", "PASS", "行 7→7，变化字段 4 个（均在 U1）"),
            ("语法", "EDA 自己的检查过不过", "PASS", "错误 0→0，条目 3→3"),
            ("约束", "不可动的东西有没有被碰", "PASS", "账本 7 条（debug_if/locked/rail），违反 0"),
            ("语义", "电气裕量有没有被破坏", "PASS", "隐患 0→0，新增 0"),
        ],
        "diff": [
            ("U1", "Comment", "CH32V203C8T6", "GD32F303CCT6"),
            ("U1", "Manufacturer Part", "CH32V203C8T6", "GD32F303CCT6"),
            ("U1", "Manufacturer", "WCH(沁恒)", "GigaDevice(兆易创新)"),
            ("U1", "Supplier Part", "C3001172", "C116151"),
        ],
        "extra_title": "48 脚同名映射",
        "extra": "两颗主控同为 LQFP-48，脚位一一对应，重映射表 14/14 全是同脚号。约束账本 7 条（调试口 / 锁定网络 / 电源轨）改前改后违反数均为 0。注意：这不是异引脚场景（脚号不变），真正的异引脚重映射见 Case C。",
        "images": [],
    },
    {
        "id": "case-c", "code": "C", "type": "异引脚换主控",
        "title": "CH32V203C8T6 → GD32E230C8T6",
        "sub": "目标 35/36 脚是 GPIO，V33 5→4、GND 4→3，约束求解后重映射执行。",
        "intent": "换 GD32E230C8T6。引脚数不同（48→48 但定义不同），需要重映射。",
        "verdict": "PASS",
        "stats": [("5", "判据通过"), ("35/36", "脚为 GPIO"), ("0", "计划外差异"), ("V33 5→4", "电源脚重映射")],
        "eco": [
            ("拓扑", "连线有没有被意外改动", "PASS", "器件 11→11，网络 8→8，计划外差异 0 处"),
            ("物料", "料有没有真的换", "PASS", "行 7→7，变化字段 4 个（均在 U1）"),
            ("语法", "EDA 自己的检查过不过", "PASS", "错误 0→0，条目 3→3"),
            ("约束", "不可动的东西有没有被碰", "PASS", "账本 7 条（debug_if/locked/rail），违反 0"),
            ("语义", "电气裕量有没有被破坏", "PASS", "隐患 0→0，新增 0"),
        ],
        "diff": [
            ("U1", "Comment", "CH32V203C8T6", "GD32E230C8T6"),
            ("U1", "Manufacturer Part", "CH32V203C8T6", "GD32E230C8T6"),
            ("U1", "Manufacturer", "WCH(沁恒)", "GigaDevice(兆易创新)"),
        ],
        "extra_title": "电源脚数量不同时的处理",
        "extra": "目标器件 V33 脚 5→4、GND 4→3 —— 不是少接了两根，是目标的电源脚本来就只有这些。判据对信号网（NRST/PAx/BOOT0）匹配不上时拒绝执行；本案例电源网经约束求解找到合法映射，判定 GO 可执行，脚 35/36 的旧电源连接按计划撤销。",
        "images": [],
    },
    {
        "id": "case-d", "code": "D", "type": "外围重算",
        "title": "晶体 CL 12pF → 8pF",
        "sub": "负载电容 15pF → 5.6pF 真换料落地，验证连锁改动不漏项。",
        "intent": "晶体规格 CL 从 12pF 换成 8pF，需要重算两个负载电容的容值。",
        "verdict": "PASS",
        "stats": [("3", "判据通过"), ("2", "电容换料"), ("0", "未声明改动"), ("CL 8pF", "新规格")],
        "eco": [
            ("拓扑", "连线有没有被意外改动", "PASS", "网络数不变，晶振回路拓扑保持"),
            ("物料", "料有没有真的换", "PASS", "C6/C7 两个负载电容真换料落地"),
            ("约束", "晶振回路约束", "PASS", "晶振走线长度与负载电容同域校验通过"),
        ],
        "diff": [
            ("C6", "容值", "15pF", "5.6pF"),
            ("C7", "容值", "15pF", "5.6pF"),
        ],
        "extra_title": "为什么是 5.6pF",
        "extra": "负载电容公式：C = 2(CL − Cstray)。原规格 CL=12pF、Cstray=5pF → 14pF，取 E24 15pF（实际 CL=12.5pF，+7.5ppm）；新规格 CL=8pF → 6pF，取 E24 5.6pF（实际 CL=7.8pF，−3ppm）。关键是：换一颗晶体规格，两个负载电容必须同步重算，这就是「改一处漏三处」的典型场景。",
        "images": [],
    },
    {
        "id": "case-e", "code": "E", "type": "接口换代",
        "title": "Micro-USB → Type-C-16P",
        "sub": "新增 2 颗 5.1k CC 下拉、2 个网络，坐标文件同步。",
        "intent": "把 J1 从 Micro-USB 换成 Type-C-16P。需要新增 CC 下拉电阻、重命名网络。",
        "verdict": "PASS",
        "stats": [("5", "判据通过"), ("+2", "新增器件"), ("+2", "新增网络"), ("6/6", "坐标独立")],
        "eco": [
            ("拓扑", "连线有没有被意外改动", "PASS", "网络 23→25，新增 N_CC1/N_CC2"),
            ("物料", "料有没有真的换", "PASS", "新增 R4/R5 两颗 5.1k CC 下拉"),
            ("语法", "EDA 自己的检查过不过", "PASS", "错误 0→0"),
            ("约束", "不可动的东西有没有被碰", "PASS", "D+/D- 差分对约束保持"),
            ("语义", "电气裕量有没有被破坏", "PASS", "CC 下拉域校验通过"),
        ],
        "diff": [
            ("J1", "Comment", "Micro-USB", "Type-C-16P"),
            ("R4", "容值", "（新增）", "5.1k"),
            ("R5", "容值", "（新增）", "5.1k"),
        ],
        "extra_title": "板框开孔与坐标同步",
        "extra": "接口换代不只是换器件：板框开孔位置、坐标文件、丝印都要跟着动。判据四条：①新增器件入 BOM ②网络重命名 ③板框与接口贴边判定 ④坐标文件 6/6 独立零叠料。J1 上移至距上边 3.63mm，插口到板边，无需开孔。",
        "images": [],
    },
    {
        "id": "case-f", "code": "F", "type": "总线语义",
        "title": "I²C 挂载关系等价",
        "sub": "换芯后 I²C 挂载关系与上拉归属全等价，含 3 个负例。",
        "intent": "验证换芯后 I²C1 总线上挂的主从关系、上拉电阻归属没有变化。",
        "verdict": "PASS",
        "stats": [("1+3", "正例 + 负例"), ("0", "挂载变化"), ("0", "上拉漂移"), ("4.7k", "上拉保持")],
        "eco": [
            ("拓扑", "总线挂载关系", "PASS", "I²C1_SCL/SDA 各挂 1 主 1 从，换前后一致"),
            ("约束", "上拉归属", "PASS", "R4/R5 4.7k → V33 域，归属不变"),
            ("语义", "语义等价", "PASS", "3 个注入负例全部被检出"),
        ],
        "diff": [
            ("U1", "I²C1_SCL 脚位", "PB6(42)", "PB6(42)"),
            ("U1", "I²C1_SDA 脚位", "PB7(43)", "PB7(43)"),
        ],
        "extra_title": "为什么要造一块总线板",
        "extra": "网表 diff 能证明「引脚集合没变」，证明不了「这条总线还连着同样的一主一从、上拉还在同一电源域」。现有夹具板都没有总线，所以新造 Case F：CH32V203 + AT24C02 + 4.7k 上拉。换芯后挂载关系逐项对拍，并注入 3 个负例验证检出能力。",
        "images": [],
    },
]

CSS = """
*{margin:0;padding:0;box-sizing:border-box}
:root{--bg:#e9eef4;--panel:#ffffff;--panel2:#e8eef5;--line:#c3cfdd;--line2:#a8b8ca;
--txt:#16222f;--txt2:#4a5f75;--txt3:#7b8fa5;--orange:#0b63e0;--cyan:#0096d6;
--green:#0a9d5c;--red:#d92d48;--glow-o:0 2px 18px rgba(11,99,224,.18);
--edge:inset 0 1px 0 rgba(255,255,255,.9), inset 0 -1px 0 rgba(120,140,165,.18)}
body{background:var(--bg);color:var(--txt);font-family:'Rajdhani',system-ui,sans-serif;line-height:1.6}
body::before{content:'';position:fixed;inset:0;z-index:-2;
background:linear-gradient(rgba(11,99,224,.05) 1px,transparent 1px),linear-gradient(90deg,rgba(11,99,224,.05) 1px,transparent 1px);background-size:48px 48px}
a{color:var(--orange);text-decoration:none}
h1,h2,h3,.mono{font-family:'Orbitron',sans-serif;letter-spacing:.04em}
.mono{font-family:'Share Tech Mono',monospace}
nav{position:sticky;top:0;z-index:100;display:flex;align-items:center;gap:24px;padding:0 32px;height:54px;background:rgba(255,255,255,.85);backdrop-filter:blur(14px);border-bottom:1px solid var(--line);box-shadow:0 6px 20px rgba(90,115,145,.08)}
.logo{font-family:'Orbitron';font-weight:900;font-size:16px;letter-spacing:.12em;color:var(--txt)}
.logo span{color:var(--orange)}
.wrap{max-width:1000px;margin:0 auto;padding:48px 32px 80px}
.badge{display:inline-flex;padding:4px 12px;font-family:'Share Tech Mono';font-size:11px;letter-spacing:.16em;color:var(--orange);border:1px solid rgba(11,99,224,.35);background:rgba(255,255,255,.7);margin-bottom:14px}
h1{font-size:clamp(26px,3.6vw,40px);font-weight:900;line-height:1.15;margin-bottom:12px;color:var(--txt)}
h1 .hl{color:var(--orange)}
.sub{color:var(--txt2);font-size:16px;max-width:680px;margin-bottom:28px}
.intent{background:var(--panel);border:1px solid var(--line);border-left:3px solid var(--orange);padding:16px 20px;margin-bottom:28px;font-size:15px;color:var(--txt2);box-shadow:var(--edge)}
.intent b{color:var(--txt)}
.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:1px;background:var(--line);border:1px solid var(--line);margin-bottom:36px}
.stat{background:var(--panel);padding:16px;text-align:center;box-shadow:var(--edge)}
.stat .num{font-family:'Orbitron';font-size:24px;font-weight:900;color:var(--orange);text-shadow:var(--glow-o)}
.stat .lbl{font-size:11px;letter-spacing:.12em;text-transform:uppercase;color:var(--txt3);margin-top:2px}
h2{font-size:20px;margin:36px 0 16px;font-weight:900;color:var(--txt)}
table{width:100%;border-collapse:collapse;font-size:14px;margin-bottom:24px;background:var(--panel);box-shadow:var(--edge)}
th,td{padding:11px 14px;text-align:left;border-bottom:1px solid var(--line)}
th{font-family:'Orbitron';font-size:11px;letter-spacing:.12em;text-transform:uppercase;color:var(--txt3);background:var(--panel2)}
td{color:var(--txt2)}
td b{color:var(--txt)}
.verdict{display:inline-flex;align-items:center;gap:8px;padding:8px 16px;font-family:'Share Tech Mono';font-size:12px;letter-spacing:.1em;margin-bottom:8px}
.verdict.pass{color:var(--green);border:1px solid var(--green);background:rgba(10,157,92,.08)}
.pass{color:var(--green);font-weight:700}
img.shot{width:100%;max-width:480px;border:1px solid var(--line);margin:10px 0;display:block;background:#0b1220}
.shot-label{font-family:'Share Tech Mono';font-size:11px;letter-spacing:.12em;margin-bottom:4px}
.shot-label.bad{color:var(--red)}
.shot-label.good{color:var(--green)}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:20px}
.note{background:var(--panel);border:1px solid var(--line);padding:20px;font-size:14px;color:var(--txt2);margin-bottom:24px;box-shadow:var(--edge)}
.note h3{font-size:15px;color:var(--orange);margin-bottom:10px}
.back{display:inline-flex;align-items:center;gap:8px;margin-top:32px;padding:12px 22px;font-family:'Rajdhani';font-weight:700;letter-spacing:.08em;text-transform:uppercase;color:#fff;background:var(--orange);clip-path:polygon(10px 0,100% 0,100% calc(100% - 10px),calc(100% - 10px) 100%,0 100%,0 10px);transition:box-shadow .2s}
.back:hover{box-shadow:var(--glow-o)}
footer{padding:28px 32px;text-align:center;color:var(--txt3);font-size:12px;border-top:1px solid var(--line)}
footer .tags{display:flex;gap:10px;justify-content:center;margin-bottom:10px;flex-wrap:wrap}
footer .tags span{padding:3px 10px;font-family:'Share Tech Mono';font-size:10px;border:1px solid var(--line);color:var(--txt2);letter-spacing:.08em}
@media(max-width:700px){.stats{grid-template-columns:1fr 1fr}.grid2{grid-template-columns:1fr}}
"""


def build(c):
    eco_rows = "\n".join(
        f"<tr><td><b>{a}</b></td><td>{q}</td><td class='pass'>✓ {r}</td><td>{d}</td></tr>"
        for a, q, r, d in c["eco"]
    )
    diff_rows = "\n".join(
        f"<tr><td><b>{p}</b></td><td>{f}</td><td>{o}</td><td class='pass'>{n}</td></tr>"
        for p, f, o, n in c["diff"]
    )
    stat_html = "\n".join(
        f'<div class="stat"><div class="num">{v}</div><div class="lbl">{k}</div></div>'
        for v, k in c["stats"]
    )
    img_html = ""
    if c["images"]:
        cells = "\n".join(
            f'<div><div class="shot-label {cls}">{lab}</div><img class="shot" src="../../{src}" alt=""></div>'
            for src, lab, cls in c["images"]
        )
        img_html = f'<h2>实证截图</h2><div class="grid2">{cells}</div>'

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Case {c['code']} · {c['title']} — REFIT</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Orbitron:wght@500;700;900&family=Rajdhani:wght@400;500;600;700&family=Share+Tech+Mono&display=swap" rel="stylesheet">
<style>{CSS}</style>
</head>
<body>
<nav>
  <a class="logo" href="../../index.html">REFIT<span>.</span></a>
  <a href="../../index.html#cases" style="margin-left:auto;color:var(--txt2);font-weight:600;font-size:13px;letter-spacing:.08em">← 返回</a>
</nav>
<div class="wrap">
  <div class="badge">CASE {c['code']} · {c['type']}</div>
  <h1>{c['title']} <span class="hl">· ECO 变更单</span></h1>
  <p class="sub">{c['sub']}</p>
  <div class="intent"><b>改版意图：</b>{c['intent']}</div>
  <div class="stats">{stat_html}</div>
  <div class="verdict pass">✓ 判定 {c['verdict']} · 五类证据合一</div>

  <h2>ECO 四类证据</h2>
  <table>
    <thead><tr><th>维度</th><th>该回答的问题</th><th>结果</th><th>数据</th></tr></thead>
    <tbody>{eco_rows}</tbody>
  </table>

  <h2>物料变更</h2>
  <table>
    <thead><tr><th>位号</th><th>字段</th><th>换前</th><th>换后</th></tr></thead>
    <tbody>{diff_rows}</tbody>
  </table>

  <div class="note">
    <h3>{c['extra_title']}</h3>
    <p>{c['extra']}</p>
  </div>

  {img_html}

  <a class="back" href="../../index.html#cases">← 返回案例总览</a>
</div>
<footer>
  <div class="tags"><span>#嘉立创EDA AI生态热身赛</span><span>#嘉立创EDA CLI API AI硬件开发工具生态热身赛</span></div>
  REFIT · 约束保全式工程改版 Agent
</footer>
</body>
</html>
"""


def main():
    out_dir = SITE / "cases"
    out_dir.mkdir(parents=True, exist_ok=True)
    for c in CASES:
        p = out_dir / c["id"] / "index.html"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(build(c), encoding="utf-8")
        print(f"  {p.relative_to(SITE)}  {p.stat().st_size} B")
    print(f"共 {len(CASES)} 个案例页")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
