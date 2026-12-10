"""增 / 删 / 改值：三种与「换型」判据完全不同的改版。

为什么不能共用换型那一套
------------------------
换型问的是「网络成员能不能一一对上」，所以判据是逐脚比对；
删器件问的是「少了一个成员之后，这条网络还成不成立」；
增器件问的是「新加的脚挂到哪条已有网络上、板上有没有它的位置」。

三件事的失败方式各不相同：
    换型失败 → 某个脚接错网，信号串了；
    删器件失败 → 留下一段连着空气的铜（悬空网络），DRC 不报，打样才发现；
    增器件失败 → 新脚挂错网络，或者根本没地方放。

所以判据各写各的，只共用图的读写。本模块只做内存推演，不写工程。

三种操作的口径
--------------
删：**不假装删掉就完事**。每一条受影响网络都算「删完还剩几个成员」：
    剩 ≥2 → 网络照旧成立，只少一个成员；
    剩 1  → 那个脚悬空，必须处置（删走线标 NC / 改接别处 / 顺着串回去再删一颗）；
    剩 0  → 整条网络只给它用，网络随之消失。
    串在中间的器件（两侧都只剩一个焊盘）额外给「短接」这个选项 ——
    这才是工程师真会做的事，比让他自己盯着两条悬空网想半天有用。

增：**必须先有接入点，不接受猜**。2 脚器件要有两个真实存在的网络，
    「U1 的 PA1」这种写法按引脚名落到网络。位号取同前缀最小空号，
    封装取板上同类器件用得最多的那个。器件库 uuid 不编，留给人选型。

改值：只改 `value`，不碰封装与网络。判据是「值变了会不会影响电路」，
      所以只在能算出影响时提示（RC 时间常数、分压比、上拉电流），不做阻断。

批量与单颗的唯一区别，也是本模块最要紧的一条
--------------------------------------------
**一批必须一次性合成，不能逐颗判定再取与。**
反例：NET_X = {R1.1, R2.1}。逐颗看，删 R1 剩 1 个（悬空）、删 R2 剩 1 个（悬空），
于是报「两条悬空网」；但两颗一起删，NET_X 剩 0 —— 整条网络消失，
处置方式是「网络删掉」，不是「标 NC」。同一句话，逐颗算和整批算给出**不同的做法**。
所以 batch_* 一律先在内存里把整批改完，再逐网络比对。
"""

from __future__ import annotations

import copy
import re
from collections import Counter
from pathlib import Path

# ---------------------------------------------------------------- 器件类型

KINDS: dict[str, dict] = {
    "resistor":   {"prefix": "R",  "label": "电阻",   "pins": 2,
                   "words": ("电阻", "上拉", "下拉", "限流", "分压", "排阻", "采样电阻")},
    "capacitor":  {"prefix": "C",  "label": "电容",   "pins": 2,
                   "words": ("电容", "去耦", "退耦", "旁路", "滤波")},
    "inductor":   {"prefix": "L",  "label": "电感",   "pins": 2,
                   "words": ("电感", "磁珠")},
    "led":        {"prefix": "D",  "label": "LED",    "pins": 2,
                   "words": ("led", "发光二极管", "指示灯")},
    "diode":      {"prefix": "D",  "label": "二极管", "pins": 2,
                   "words": ("二极管", "肖特基", "tvs", "稳压管", "整流")},
    "transistor": {"prefix": "Q",  "label": "三极管", "pins": 3,
                   "words": ("三极管", "mos管", "mos", "场效应")},
    "button":     {"prefix": "SW", "label": "按键",   "pins": 4,
                   "words": ("按键", "按钮", "轻触", "微动")},
    "connector":  {"prefix": "J",  "label": "连接器", "pins": 0,
                   "words": ("连接器", "排针", "插座", "排母")},
}

# 值里允许出现的前缀；只在「有单位」时才算值，否则 0402 这种封装号会被当成阻值
RE_VALUE = re.compile(
    r"(?<![A-Za-z0-9.])(\d+(?:\.\d+)?)\s*(p|n|u|µ|m|k|K|M|R|r)?\s*(F|f|H|h|Ω|ohm|R|r)?(?![A-Za-z0-9])"
)
# 4k7 / 1k5 / 4u7 / 2n2 这种写法。u/µ/n 也要认：4u7 比 4.7uF 更常出现在口头和 BOM 里
RE_VALUE_INFIX = re.compile(r"(?<![A-Za-z0-9.])(\d+)([kKmMrRnµu])(\d+)(?![A-Za-z0-9])")

MULT = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3,
        "k": 1e3, "K": 1e3, "M": 1e6, "R": 1.0, "r": 1.0}

# ---------------------------------------------------------------- 比较词
#
# 「10k 以上的电阻」和「10k 的电阻」是两个不同的集合：前者含 10k 本身以及更大的。
# 以前把比较词当没看见，一律按「等于」处理 —— 用户说「大于 10k」，
# 我们却把恰好是 10k 的那几颗改了，理由里还写「从 10kΩ 改成 4.7kΩ」，读起来完全正确。
# 这是批量改值里最隐蔽的一种改错：错得毫无痕迹。所以比较词必须落在条件里，
# 还要在清单里显示出来（「大于 10kΩ」而不是「10kΩ」），让人一眼能核对。
CMP_BEFORE: dict[str, str] = {
    "大于等于": ">=", "不小于": ">=", "不低于": ">=", "至少": ">=", "最少": ">=",
    "大于": ">", "高于": ">", "多于": ">", "超过": ">", "超出": ">",
    "小于等于": "<=", "不大于": "<=", "不超过": "<=", "不高于": "<=", "最多": "<=", "至多": "<=",
    "小于": "<", "低于": "<", "少于": "<", "不足": "<",
}
CMP_AFTER: dict[str, str] = {
    "以上": ">=", "之上": ">=", "往上": ">=",
    "以下": "<=", "之下": "<=", "往下": "<=",
    "开外": ">",
}
RE_CMP_SYM = re.compile(r"(>=|<=|≥|≤|>|<)\s*$")
RE_CMP_TAIL = re.compile(r"\s*(的|都|全|一律)?")


def parse_cmp(text: str, start: int, end: int) -> tuple[str, str, str]:
    """看值前后的词判比较符。返回 (符号, 原词, 位置 before/after)。

    没比较词就是等于，符号给 "="。位置只影响显示顺序：
    「大于 10kΩ」和「10kΩ 以上」说的是同一件事，但人写哪个就该回哪个。
    """
    head = (text or "")[:start].rstrip()
    tail = (text or "")[end:].lstrip()
    m = RE_CMP_SYM.search(head)
    if m:
        sym = m.group(1).replace("≥", ">=").replace("≤", "<=")
        return sym, m.group(1), "before"
    for w in sorted(CMP_BEFORE, key=len, reverse=True):
        if head.endswith(w):
            return CMP_BEFORE[w], w, "before"
    for w in sorted(CMP_AFTER, key=len, reverse=True):
        if tail.startswith(w):
            return CMP_AFTER[w], w, "after"
    return "=", "", ""


def cmp_text(val: dict) -> str:
    """条件的人话写法：大于 10kΩ / 10kΩ 以上 / 10kΩ（相等时不加词）。"""
    label = (val or {}).get("label") or ""
    op = (val or {}).get("cmp") or "="
    w = (val or {}).get("cmpWord") or ""
    if op == "=" or not w:
        return label
    return f"{w} {label}" if (val or {}).get("cmpPos") == "before" else f"{label} {w}"

# 电源轨 / 地：算上拉电流、判去耦电容都要用
RE_RAIL = re.compile(
    r"^(?:\+?\d+V\d*|V(?:DD|CC|BAT|BUS|IN|SYS|MOT)\w*|VBUS|VBAT|3V3|5V0?|1V8"
    r"|V\d{1,4})$", re.I)
RE_GND = re.compile(r"^(?:GND\w*|AGND|DGND|PGND|VSS\w*|0V|EARTH)$", re.I)


def is_rail(net: str) -> bool:
    return bool(RE_RAIL.match(net or ""))


def is_gnd(net: str) -> bool:
    return bool(RE_GND.match(net or ""))


def rail_volts(net: str) -> float | None:
    """从网络名猜电压。猜不到返回 None —— 不拿 5V 去套 1V8。"""
    n = (net or "").upper()
    m = re.match(r"^\+?(\d+)V(\d+)$", n)          # 3V3 → 3.3
    if m:
        return float(f"{m.group(1)}.{m.group(2)}")
    m = re.match(r"^\+?(\d+(?:\.\d+)?)V\d*$", n)   # 5V / 5V0 / 1.8V
    if m:
        return float(m.group(1))
    m = re.match(r"^V(\d)(\d)$", n)                   # V33 → 3.3、V12 → 1.2（板子上的老写法）
    if m:
        # 两位数字按 x.y 读：V12 也可能是 12V，这里只能按常见约定猜，
        # 所以上拉电流那句写「约」，真正要紧的电压以原理图标注为准
        return float(f"{m.group(1)}.{m.group(2)}")
    m = re.match(r"^V(\d+)$", n)                       # V5 / V24（三位以上直接当整数伏）
    if m:
        return float(m.group(1))
    return {"VBUS": 5.0, "VBAT": 3.7, "VUSB": 5.0}.get(n)


def kind_of(text: str) -> str | None:
    """认器件类型。取命中的最长词，避免「上拉电阻」被「上拉」抢走又对不上类型。"""
    t = (text or "").lower()
    best, hit = 0, None
    for k, cfg in KINDS.items():
        for w in cfg["words"]:
            if w in t and len(w) > best:
                best, hit = len(w), k
    return hit


def kind_from_value(v: dict | None) -> str | None:
    """只报了值、没报器件类型时，按**单位**推：100nF → 电容，10k → 电阻，4u7 → 电容。

    「在 VCC 和 GND 之间加个 100nF」是工程师最顺口的说法，句子里没有「电容」三个字，
    但 nF 只可能是容值。反过来，裸数字（「加 10 个」）一律不猜 —— 那是数量不是值。

    推断出来的类型必须在理由里写明「按 100nF 判成电容」，让人有机会纠正：
    推断错了又不说是推断，比不懂更糟。
    """
    if not v:
        return None
    suf = (v.get("suffix") or "").lower()
    pre = v.get("prefix") or ""
    if suf == "f":
        return "capacitor"
    if suf == "h":
        return "inductor"
    if suf in ("ω", "ohm", "r"):
        return "resistor"
    if suf:
        return None
    if pre in ("p", "n", "u", "µ"):
        return "capacitor"
    if pre in ("k", "K", "M", "m", "R", "r"):
        return "resistor"
    return None


def parse_value(text: str, kind: str | None = None) -> dict | None:
    """从一句话里抽值。没有单位就不算 —— 否则封装号 0402、脚数 48 都会被当值。"""
    t = text or ""
    m = RE_VALUE_INFIX.search(t)
    if m:
        num = float(f"{m.group(1)}.{m.group(3)}")
        pre = m.group(2)
        si = num * MULT.get(pre, 1.0)
        return {"raw": m.group(0), "si": si, "num": num, "prefix": pre,
                "suffix": "", "label": _label(m.group(0), pre, "", kind)}
    for m in RE_VALUE.finditer(t):
        num, pre, suf = m.group(1), m.group(2) or "", m.group(3) or ""
        if not pre and not suf:
            continue                      # 光秃秃的数字，不认
        # 电阻的 R 既是前缀（0R）也是后缀（10R），都按 1 倍处理
        mult = MULT.get(pre or suf, None)
        if mult is None:
            continue
        si = float(num) * mult
        return {"raw": m.group(0).strip(), "si": si, "num": float(num),
                "prefix": pre, "suffix": suf, "label": _label(m.group(0).strip(), pre, suf, kind)}
    return None


def _label(raw: str, pre: str, suf: str, kind: str | None) -> str:
    """统一写法：电阻补 Ω，电容补 F，别一会儿 10k 一会儿 10kΩ。"""
    s = raw.replace(" ", "")
    if kind == "resistor" and not re.search(r"[ΩRr]$", s):
        return s + "Ω"
    if kind == "capacitor" and not re.search(r"[Ff]$", s):
        return s + "F"
    if kind == "inductor" and not re.search(r"[Hh]$", s):
        return s + "H"
    return s


def label_value(v: dict, kind: str | None) -> dict:
    """给一个已解析的值补上人话标签，返回新 dict（不改原对象）。

    intent 层要同时处理「动词前的筛选值」和「动词后的目标值」，
    两者都得走同一套补单位逻辑，否则一句「把 100nF 都改成 1uF」
    前后两个值显示成两种写法，人没法对照。
    """
    out = dict(v or {})
    out["label"] = _label(out.get("raw", ""), out.get("prefix", ""),
                          out.get("suffix", ""), kind)
    out.setdefault("cmp", "=")
    out.setdefault("cmpWord", "")
    out.setdefault("cmpPos", "")
    return out


# ---------------------------------------------------------------- 接入点解析

RE_PIN_REF = re.compile(
    r"(?<![A-Za-z0-9])(" + r"[A-Z]{1,4}\d{1,3}" + r")\s*(?:的|之|上|\.)\s*([A-Za-z][A-Za-z0-9_/+.\-]{0,18})")
RE_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9_/+.\-]{1,20}")
# 「在 C2 旁边加一颗」：C2 是位置参照，新器件与它**并接**才叫「旁边」
RE_NEAR_REF = re.compile(
    r"(?:在|靠近|挨着|贴着|靠着)\s*([A-Z]{1,4}\d{1,3})\s*(?:的)?\s*(?:旁边|旁|附近|边上|周围|一侧)")

# 口径：工程师说的电源名和板上网名经常对不上（说 VCC，板上叫 3V3）。
# 这里只做「同类唯一时落网」，不唯一就列出来问 —— **不猜是哪条轨**。
RAIL_ALIAS: dict[str, str] = {
    "VCC": "3v3", "VDD": "3v3", "AVDD": "3v3", "DVDD": "3v3", "VDD33": "3v3",
    "VCC3": "3v3", "VCC33": "3v3", "3V3": "3v3", "3.3V": "3v3", "3V": "3v3",
    "VIN": "5v", "VBUS": "5v", "VUSB": "5v", "VCC5": "5v", "5V0": "5v", "5V": "5v",
    "VSS": "gnd", "GND": "gnd", "AGND": "gnd", "DGND": "gnd",
}
RE_NET_33 = re.compile(r"(?<![0-9])(?:3V3|3\.3V?|VCC3|VDD3|V33)(?![0-9])", re.I)
RE_NET_5 = re.compile(r"(?<![0-9])(?:5V|5\.0V|VBUS|VUSB|VIN|VCC5)", re.I)
RE_NET_GND = re.compile(r"(?:AGND|DGND|GND|VSS)", re.I)


def _net_rail(net: str) -> str:
    """把网名归到 3v3 / 5v / gnd 三类，归不上返回空。"""
    n = net or ""
    if RE_NET_GND.search(n):
        return "gnd"
    if RE_NET_33.search(n):
        return "3v3"
    if RE_NET_5.search(n):
        return "5v"
    return ""


def _canon_pin(name: str) -> str:
    """引脚名归一化：'PA0/WKUP/ADC0' → 'PA0'，'PD0-OSCIN' → 'PD0'。"""
    if not name:
        return ""
    head = re.split(r"[/\-]", name.strip())[0].strip()
    return head.upper()


def resolve_anchors(text: str, graph: dict, kind: str | None = None) -> dict:
    """把一句话里的接入点落到工程真实网络上。

    四条路，按可信度排序：
        1. 「U1 的 PA1」—— 位号 + 脚名，最明确，直接查那条网络的网名；
        2. 文本里出现网络名（3V3 / GND / KEY）—— 完全匹配；
        3. 电源别名（VCC / VDD / VBUS）—— 同类轨**唯一**时才落网，多个就问；
        4. 文本里出现全板唯一的脚名（PA0）—— 只在唯一时才认，不猜。

    另外：「在 C2 旁边加一颗」——C2 是位置参照，新器件与它并接，
    所以它的两条网络就是接入点。只在**同类两脚器件**时才这么推，
    「在 C2 旁边加个电阻」不推 —— 那等于把电阻并在电源上，不是用户想要的。

    返回 {"anchors": [{net, how, kind}], "unknown": [没落地的词]}
    """
    nets = list(graph.get("nets") or {})
    up_nets = {n.upper(): n for n in nets}
    found: list[dict] = []
    used_span: list[tuple[int, int]] = []
    unknown: list[str] = []

    pin_net: dict[tuple[str, str], str] = {}
    pin_index: dict[str, list[tuple[str, str, str]]] = {}
    for p in (graph.get("pins") or {}).values():
        d, n, net = p.get("designator", ""), _canon_pin(p.get("pinName") or ""), p.get("net") or ""
        if net:
            pin_net[(d, n)] = net
        if n:
            pin_index.setdefault(n, []).append((d, n, net))

    # 1) 位号 + 脚名
    for m in RE_PIN_REF.finditer(text or ""):
        des, pin = m.group(1), m.group(2).upper()
        if des not in (graph.get("components") or {}):
            continue
        net = pin_net.get((des, pin.upper()))
        if net is None:
            # 脚名可能带后缀（PA1/ADC1），按前缀再试一次
            for (d, n), nn in pin_net.items():
                if d == des and n == _canon_pin(pin):
                    net = nn
                    break
        if net:
            found.append({"net": net, "how": f"{des}.{pin}", "kind": "pin", "_pos": m.start()})
            used_span.append((m.start(), m.end()))
        else:
            unknown.append(f"{des}.{pin}")

    def _taken(a: int, b: int) -> bool:
        return any(not (b <= x or a >= y) for x, y in used_span)

    # 2) 网络名：长的优先，避免 COL1 抢走 COL10
    for n in sorted(nets, key=len, reverse=True):
        if len(n) < 2:
            continue
        for m in re.finditer(r"(?<![A-Za-z0-9_])" + re.escape(n) + r"(?![A-Za-z0-9_])", text or "", re.I):
            if _taken(m.start(), m.end()):
                continue
            used_span.append((m.start(), m.end()))
            if any(a["net"] == n for a in found):
                continue
            found.append({"net": n, "how": "网络名", "kind": "net", "_pos": m.start()})

    # 2.5) 电源别名：说 VCC / VDD / VBUS，板上可能叫 3V3 / 5V。
    # 这一类**只在同类轨唯一时落网**，并且理由里写清「板上没有 VCC，按 3V3 认」。
    # 板上有两条候选就不猜 —— 接错轨是把电容并在 5V 上而不是 3V3 上，看不出来。
    for m in RE_TOKEN.finditer(text or ""):
        tok = m.group(0).upper()
        fam = RAIL_ALIAS.get(tok)
        if not fam or _taken(m.start(), m.end()):
            continue
        if any(_net_rail(a["net"]) == fam for a in found):
            continue
        cands = [n for n in nets if _net_rail(n) == fam]
        if len(cands) == 1:
            found.append({"net": cands[0], "how": f"{tok}→{cands[0]}（板上没有 {tok} 这条网）",
                          "kind": "alias", "_pos": m.start()})
            used_span.append((m.start(), m.end()))
        elif len(cands) > 1:
            unknown.append(f"{tok}（板上有 {' / '.join(cands)}，你要接哪一条？）")
        else:
            unknown.append(f"{tok}（板上没有这类电源网）")

    # 3) 全板唯一的脚名
    for m in RE_TOKEN.finditer(text or ""):
        tok = m.group(0).upper()
        if len(tok) < 3 or _taken(m.start(), m.end()):
            continue
        cands = pin_index.get(tok) or []
        nets_hit = {c[2] for c in cands if c[2]}
        if len(nets_hit) == 1:
            net = nets_hit.pop()
            if not any(a["net"] == net for a in found):
                found.append({"net": net, "how": f"脚名 {tok}", "kind": "pinname",
                              "_pos": m.start()})
                used_span.append((m.start(), m.end()))

    # 4) 「在 C2 旁边加一颗」：参照器件是**位置**，不是待改对象。
    # 只有两脚器件、且它正好落在两条网络上时才推 —— 并接就是这两条网络。
    # 多脚器件（U1 旁边）不推：48 个脚里挑两个等于替用户编答案。
    if not found:
        for m in RE_NEAR_REF.finditer(text or ""):
            ref = m.group(1)
            comp = (graph.get("components") or {}).get(ref)
            if not comp or int(comp.get("pinCount") or len(comp.get("pins") or []) or 0) != 2:
                continue
            # 只有「加的东西」和参照件同类时才并接 —— 在电容旁边加电阻是另一个电路
            if kind and kind_from_designator(ref) != kind:
                continue
            ref_nets: list[str] = []
            for p in (graph.get("pins") or {}).values():
                if p.get("designator") == ref and p.get("net") and p["net"] not in ref_nets:
                    ref_nets.append(p["net"])
            if len(ref_nets) != 2:
                continue
            for k, n in enumerate(ref_nets):
                found.append({"net": n, "how": f"{ref} 所在网络（并接）", "kind": "near",
                              "_pos": m.start() + k * 0.01})
            break

    # 5) 「给 5V 加个去耦」：电容跨在电源和地之间，只报了电源这一端。
    # 另一端按去耦惯例补地 —— **只在板上地网唯一时补**，有 AGND/DGND 两条就问，
    # 数字地和模拟地接错，去耦等于白放。
    if kind == "capacitor" and len(found) == 1 and _net_rail(found[0]["net"]) in ("3v3", "5v"):
        gnds = [n for n in nets if _net_rail(n) == "gnd"]
        if len(gnds) == 1:
            found.append({"net": gnds[0], "how": "去耦另一端（地）", "kind": "gnd",
                          "_pos": found[0].get("_pos", 0) + 0.02})
        elif len(gnds) > 1:
            unknown.append(f"要接 {' / '.join(gnds)} 哪条地？数字地和模拟地不能随便挑")

    # 按在句子里的先后排序：'从 A 到 B' 的第 1 脚就是 A，别让字典顺序决定极性
    found.sort(key=lambda a: a.get("_pos", 0))
    out, seen = [], set()
    for a in found:
        if a["net"] in seen:
            continue
        seen.add(a["net"])
        out.append({"net": a["net"], "how": a["how"], "kind": a["kind"]})
    return {"anchors": out, "unknown": unknown}


# ---------------------------------------------------------------- 位号 / 封装

def _pin_key(num: str):
    s = str(num)
    return (0, int(s), "") if s.isdigit() else (1, 0, s)


def _prefix_of(des: str) -> str:
    return re.sub(r"\d+$", "", des or "")


def next_designator(graph: dict, prefix: str) -> str:
    """同前缀最小空号。用最小空号而不是最大号 +1：删过料之后不会一路涨上去。"""
    used = set(graph.get("components") or {})
    n = 1
    while f"{prefix}{n}" in used:
        n += 1
    return f"{prefix}{n}"


def common_footprint(graph: dict, prefix: str) -> str:
    c = Counter(v.get("footprintName") for d, v in (graph.get("components") or {}).items()
                if _prefix_of(d) == prefix and v.get("footprintName"))
    return c.most_common(1)[0][0] if c else ""


# ---------------------------------------------------------------- 删器件

# 承载功能的器件：删掉它，网络可能都还成立，但电路会缺一整块。
# 这类不让自动判 GO，一律让人看一眼 —— 网络判据看不见「功能没了」。
CRITICAL_PREFIX = {"U": "IC", "Y": "晶振", "J": "连接器", "F": "保险丝", "FB": "磁珠", "BT": "电池座"}


def delete_plan(graph: dict, des: str, tracks_by_net: dict | None = None,
                near: dict | None = None, project=None) -> dict:
    """删一颗器件：算清每条受影响网络删完还剩几个成员。

    判定不在这里下，只把事实和「必须处置的项」列清楚，由编排队定 GO / HOLD / REFUSE。
    near 是 near_tracks() 的结果：几何上贴着这颗器件焊盘的走线，删器件时必须一起删。
    """
    tracks_by_net = tracks_by_net or {}
    comp = (graph.get("components") or {}).get(des)
    if comp is None:
        return {"ok": False, "designator": des,
                "error": f"工程里没有位号 {des}（共 {len(graph.get('components') or {})} 个器件）"}

    pins = sorted([p for p in (graph.get("pins") or {}).values() if p.get("designator") == des],
                  key=lambda p: _pin_key(p.get("pinNumber", "")))
    n_pin = int(comp.get("pinCount") or len(pins))

    blocks: list[str] = []
    # 主控不是你说了算：≥32 脚，或者「全板脚数最多且 ≥16」才算。
    # 只看 ≥16 会把 28 脚的 LED 驱动也当成主控 —— 那块板上有 48 脚的主控。
    max_pin = max([int((c or {}).get("pinCount") or 0)
                   for c in (graph.get("components") or {}).values()] or [0])
    if n_pin >= 32 or (n_pin >= 16 and n_pin >= max_pin):
        blocks.append(f"{des} 有 {n_pin} 个引脚，是全板主控级器件。删掉它等于换一块板，"
                      f"不是改版；如果是要换型，说「把 {des} 换成 型号」")

    nets_of: list[str] = []
    for p in pins:
        n = p.get("net") or ""
        if n and n not in nets_of:
            nets_of.append(n)

    affected: list[dict] = []
    for net in nets_of:
        members = graph["nets"].get(net) or []
        rest = [m for m in members if m.get("designator") != des]
        kind = "gone" if not rest else ("dangling" if len(rest) == 1 else "ok")
        affected.append({
            "net": net,
            "viaPins": [f"{p['pinNumber']}({p.get('pinName') or ''})"
                        for p in pins if (p.get("net") or "") == net],
            "before": len(members),
            "after": len(rest),
            "rest": [f"{m['designator']}.{m['pinNumber']}" for m in rest],
            "kind": kind,
            "tracks": tracks_by_net.get(net, 0),
        })

    # 贴着这颗器件焊盘的走线：这才是真要删的那几段，不是整个网络的走线
    near_total = (near or {}).get("total") or 0
    near_by_net = (near or {}).get("byNet") or {}
    prefix = _prefix_of(des)

    eco: list[dict] = [{
        "net": "", "action": "delete_part",
        "from": f"{des} {comp.get('manufacturerPart') or ''}".strip(),
        "to": "—",
        "note": f"从原理图与 PCB 上移除 {des}（{comp.get('footprintName') or '封装未知'}）"
                + (f"，连到它焊盘上的 {near_total} 段走线要一起删" if near_total else ""),
    }]
    for a in affected:
        seg = near_by_net.get(a["net"], 0)
        seg_txt = f"其中贴着 {des} 焊盘的有 {seg} 段" if seg else ""
        if a["kind"] == "gone":
            eco.append({"net": a["net"], "action": "delete_net",
                        "from": f"{'、'.join(a['rest']) or '—'}", "to": "网络消失",
                        "note": f"{a['net']} 原来只连 {des}，删掉后整条网络不存在了，"
                                f"该网络 {a['tracks']} 段走线全部作废"})
        elif a["kind"] == "dangling":
            eco.append({"net": a["net"], "action": "dangling",
                        "from": f"{a['before']} 个成员", "to": f"只剩 {a['rest'][0]}",
                        "note": f"{a['net']} 删完只剩 {a['rest'][0]} 一个焊盘：那个脚会连到空气，"
                                f"必须处置（删走线标 NC / 改接别的网络）{('；' + seg_txt) if seg_txt else ''}"})
        else:
            eco.append({"net": a["net"], "action": "delete_member",
                        "from": f"{a['before']} 个成员", "to": f"{a['after']} 个成员",
                        "note": f"{a['net']} 仍成立；该网络在板上共 {a['tracks']} 段走线，"
                                f"{seg_txt or '但读不到焊盘位置，删线要自己看'}"})

    dang = [a for a in affected if a["kind"] == "dangling"]
    gone = [a for a in affected if a["kind"] == "gone"]
    notes: list[str] = []

    # ---- 功能约束先过：这一类删完网络全对，但电路会坏 ----
    from . import functional as fn
    guards: list[dict] = []
    cc = fn.cc_guard(graph, des)
    if cc:
        guards.append(cc)
    guards += fn.function_loss(graph, des, "remove")
    # 信号网上的另一半（RC 支路）：删掉一半，网络照样成立，波形不成立了
    rc = fn.rc_partner_loss(graph, des, "remove")
    if rc:
        guards.append(rc)
    i2c = fn.i2c_guard(graph, des, "remove")
    if i2c:
        guards.append(i2c)
    mtx = fn.matrix_guard(graph, des, "remove")
    if mtx:
        guards.append(mtx)
    decap = fn.decoupling_loss(graph, des, project)
    if decap:
        guards.append(decap)
    guard_note = "；".join(g["reason"] for g in guards[:3]) if guards else ""

    # 串在中间：两侧都只剩一个焊盘 → 短接才是工程师真会做的事
    if len(dang) >= 2 and len(dang) == len(affected):
        others = [a["rest"][0] for a in dang]
        notes.append(
            f"{des} 原来串在 {' 与 '.join(a['net'] for a in dang)} 之间，两侧各剩一个焊盘"
            f"（{'、'.join(others)}）。两种处置，二选一："
            f"① 把 {'、'.join(a['net'] for a in dang)} 短接 —— 等于用一段铜代替这颗料；"
            "② 沿信号往回再删一颗（它后面可能还有一级）")
    else:
        for a in dang:
            # CC 下拉的悬空处置不能说「改接别的网络」—— 那是把端口角色改掉了
            if cc and a["net"] == cc.get("net"):
                notes.append(f"{a['net']} 删完只剩 {a['rest'][0]}：这是 Type-C 的 CC 检测通路，"
                             "**不要标 NC、也不要改接别的网络** —— "
                             "要保留端口功能就换成同规格 5.1k 下拉")
            else:
                notes.append(
                    f"{a['net']} 删完只剩 {a['rest'][0]}：删掉通往 {des} 的那段走线，"
                    f"并把 {a['rest'][0]} 标成 NC；或者让它改接到别的网络")

    if gone:
        notes.append(f"{len(gone)} 条网络只给 {des} 用过（{'、'.join(a['net'] for a in gone[:5])}），"
                     "会整条消失 —— 这是正常的，别在当前里找它们")
    if not nets_of:
        notes.append(f"{des} 的 {len(pins)} 个脚本来就没接任何网络，删掉不影响任何连接")

    float_pins = [p for p in pins if not p.get("net")]
    if float_pins and nets_of:
        notes.append(f"{len(float_pins)} 个脚原本就悬空（"
                     + "、".join(f"{p['pinNumber']}({p.get('pinName') or ''})" for p in float_pins[:4])
                     + "），删掉它们不影响网络")

    # 承载功能的器件单独标出来：网络判据看不见「功能没了」这件事
    critical = ""
    if prefix in CRITICAL_PREFIX and not blocks:
        what = CRITICAL_PREFIX[prefix]
        critical = (f"{des} 是{what}（{comp.get('manufacturerPart') or '型号未知'}）。"
                    f"网络层面删完可能都还成立，但电路会缺一整块功能"
                    f"{'，主控失去时钟源' if prefix == 'Y' else ''}"
                    f"{'，外部接口消失' if prefix == 'J' else ''}。"
                    "确认是整块功能都不要了，再往下走")
        notes.append(critical)

    # 功能约束（CC / 复位 / BOOT / 去耦就近）：比 critical 更具体，说清是哪块功能。
    # 只进 critical 一条通道 —— notes 里不再重复，否则报告里同一句出现三遍。
    hard_guards = [g for g in guards if g.get("level") == "HOLD"]
    if hard_guards:
        guard_note = "；".join(g["reason"] for g in hard_guards[:3])
        if not critical:
            critical = guard_note
    elif guards:
        notes.append("；".join(g["reason"] for g in guards[:2]))

    # 去耦 / 储能电容：一头电源一头地。删完两条网络照样成立，所以网络判据会说"没事",
    # 但「滤波」这件事没了 —— 这正是「网络成立 ≠ 该删」最容易骗人的地方。
    pnets = [p.get("net") for p in pins if p.get("net")]
    prail = [n for n in pnets if is_rail(n) and not is_gnd(n)]
    pgnd = [n for n in pnets if is_gnd(n)]
    if prefix == "C" and prail and pgnd:
        if decap:
            # 用就近判据的具体结论，别只说"纹波会变差"
            notes.append(decap["reason"])
        else:
            notes.append(
                f"{des} 一头接 {prail[0]}、一头接 {pgnd[0]}，是去耦/储能电容。"
                "删掉后这两条网络都还成立，所以不会判悬空 —— 但电源纹波与瞬态响应会变差。"
                "确认这颗的滤波作用确实不要了，再往下走")

    return {
        "ok": True,
        "designator": des,
        "part": comp.get("manufacturerPart") or "",
        "footprint": comp.get("footprintName") or "",
        "value": comp.get("value") or "",
        "pinCount": n_pin,
        "pins": [{"n": str(p["pinNumber"]), "name": p.get("pinName") or "",
                  "net": p.get("net") or ""} for p in pins],
        "affected": affected,
        "eco": eco,
        "blocks": blocks,
        "critical": critical,
        "guards": guards,               # 功能约束明细：CC / 复位 / BOOT / 去耦
        "notes": notes,
        "nNets": len(nets_of),
        "nTracks": sum(a["tracks"] for a in affected),
        "nearTracks": near_total,
        "nearByNet": near_by_net,
        "danglingNets": [a["net"] for a in dang],
        "goneNets": [a["net"] for a in gone],
    }


def apply_delete(graph: dict, des: str) -> dict:
    """沙盘：合成删完之后的图（不写盘）。"""
    g = copy.deepcopy(graph)
    g["components"].pop(des, None)
    for key in [k for k, v in g["pins"].items() if v.get("designator") == des]:
        del g["pins"][key]
    for n in list(g["nets"]):
        g["nets"][n] = [c for c in g["nets"][n] if c.get("designator") != des]
        if not g["nets"][n]:
            del g["nets"][n]
    g["_refit"] = {"deleted": des}
    return g


# ---------------------------------------------------------------- 增器件

def _rail_note(kind: str, anchors: list[dict], value: dict | None, nets: list[str],
               graph: dict | None = None) -> list[str]:
    """新加一颗料，会在电路上引入什么。只算能算的，算不了就不说。"""
    notes: list[str] = []
    rails = [a["net"] for a in anchors if is_rail(a["net"])]
    gnds = [a["net"] for a in anchors if is_gnd(a["net"])]
    sigs = [a["net"] for a in anchors if a["net"] not in rails and a["net"] not in gnds]

    if kind == "resistor" and rails and sigs and value:
        v = rail_volts(rails[0])
        if v and value["si"] > 0:
            ma = v / value["si"] * 1000
            pw = v * v / value["si"] * 1000
            # 这条信号网上有没有「一端接地的按键」——有，电流只在按下时才有。
            # 写成「持续灌电 / 静态功耗」会把电池板的功耗夸到几个数量级。
            sig = sigs[0]
            has_button = False
            if graph:
                members = [m.get("designator") or ""
                           for m in (graph.get("nets") or {}).get(sig, [])]
                pins = list((graph.get("pins") or {}).values())
                for d in members:
                    if _prefix_of(d) != "SW":
                        continue
                    dn = [p.get("net") for p in pins if p.get("designator") == d]
                    if any(is_gnd(n) for n in dn):
                        has_button = True
                        break
            if has_button:
                notes.append(f"这条上拉接在 {sig}（按键到地）上：按下时才有 {ma:.3f} mA，"
                             f"松开约 0 —— 不是持续负载。按下时功耗 {pw:.2f} mW，"
                             "电池板按按下时长占比算，不要按静态功耗估")
            else:
                notes.append(f"这条上拉在 {rails[0]}（{v:g}V）上最坏灌 {ma:.3f} mA 到 {sig}，"
                             f"最坏功耗 {pw:.2f} mW —— 实际取决于负载是持续拉低还是高阻，"
                             "电池供电的板子要按最坏情况算进去")
    if kind == "capacitor" and len(rails) == 1 and len(gnds) == 1:
        notes.append(f"这是 {rails[0]} 对 {gnds[0]} 的去耦电容，PCB 上必须贴着它要保护的那颗芯片的电源脚放，"
                     "走线越短越好；放远了等于没放")
    if kind == "led":
        notes.append("LED 必须串限流电阻，直接并在电源与地之间会烧。"
                     "这一句只加了 LED 本体，限流电阻要另加一颗")
    if kind == "button" and not any(is_gnd(n) for n in [a["net"] for a in anchors]):
        notes.append("按键一端没接到地：要么改接 GND，要么确认是上拉/下拉矩阵的一边")
    return notes


def add_plan(graph: dict, spec: dict, tracks_by_net: dict | None = None) -> dict:
    """加一颗器件。spec 至少要给「什么器件」和「接到哪两个网络」。

    spec = {
        "kind": "resistor",          # KINDS 里的键
        "value": {"label": "10kΩ", "si": 10000},   # 可为 None（不问值）
        "footprint": "R0402",        # 可为 None，自动取板上同类最常见的
        "anchors": [{"net": "KEY", "how": "U1.PA0"}, {"net": "3V3", "how": "网络名"}],
        "pins": 2,                   # 可覆盖类型默认脚数
    }
    """
    tracks_by_net = tracks_by_net or {}
    kind = spec.get("kind")
    cfg = KINDS.get(kind) or {}
    need = int(spec.get("pins") or cfg.get("pins") or 0)
    anchors = list(spec.get("anchors") or [])
    value = spec.get("value")
    nets = list(graph.get("nets") or {})

    missing: list[str] = []
    if not kind:
        missing.append("要加什么器件没写（电阻 / 电容 / LED / 二极管 / 三极管 / 按键）")
    if need and len(anchors) < need:
        missing.append(f"{cfg.get('label', '这个器件')} 有 {need} 个脚，只找到 {len(anchors)} 个接入点")
    for a in anchors:
        if a["net"] not in graph.get("nets", {}):
            missing.append(f"接入点 {a['net']} 在板上不存在")

    if missing:
        return {"ok": False, "missing": missing, "kind": kind,
                "availableNets": nets[:60], "anchors": anchors}

    prefix = cfg.get("prefix") or "X"
    des = next_designator(graph, prefix)
    fp = spec.get("footprint") or common_footprint(graph, prefix)
    if not fp:
        # 板上没有同类器件可参照，退回按类型给常见封装建议，并明说是建议
        fp = {"resistor": "R0402", "capacitor": "C0402", "led": "LED0603",
              "diode": "SOD-323", "transistor": "SOT-23", "button": "SW-SMD"}.get(kind, "")
    fp_guessed = not spec.get("footprint") and not common_footprint(graph, prefix)

    vlabel = (value or {}).get("label") or (spec.get("valueText") or "")
    label = cfg.get("label") or "器件"
    eco: list[dict] = [{
        "net": "", "action": "add_part",
        "from": "—", "to": f"{des}　{label}{(' ' + vlabel) if vlabel else ''}　{fp}",
        "note": f"在原理图新增 {des}；器件库唯一 ID 由你在 EDA 选型时绑定，我们不编造 "
                f"{'（封装按板上同类器件取，见下）' if not fp_guessed else '（封装是按类型给的建议，需你确认）'}",
    }]
    pins_out = []
    for i, a in enumerate(anchors, 1):
        num = str(i)
        pins_out.append({"n": num, "name": "", "net": a["net"]})
        eco.append({"net": a["net"], "action": "add_member",
                    "from": "—", "to": f"{des}.{num}",
                    "note": f"新器件第 {num} 脚接到 {a['net']}（来源：{a['how']}；"
                            f"该网络现有 {len(graph['nets'][a['net']])} 个成员，加上它变 "
                            f"{len(graph['nets'][a['net']]) + 1} 个）"})
    eco.append({"net": "", "action": "new_track",
                "from": "—", "to": f"{len(anchors)} 条走线待画",
                "note": f"{des} 在 PCB 上还没有位置，也没有铜。需要你放置并布 "
                        f"{len(anchors)} 段线；我们只给「接哪条网络」，不代布线"})

    notes = _rail_note(kind, anchors, value, nets, graph)
    al = [a for a in anchors if a.get("kind") == "alias"]
    if al:
        notes.append("电源名按板上真实网名落的：" + "、".join(a["how"] for a in al)
                     + " —— 要接的不是这条，直接写网名")
    if any(a.get("kind") == "near" for a in anchors):
        notes.append("接入点是从参照器件所在的两条网络推的（并接），"
                     "你要是想接别的轨，明说接哪一条")
    if any(a.get("kind") == "gnd" for a in anchors):
        notes.append("只报了一个电源接入点，另一端按去耦惯例接的是地 —— "
                     "不是这么接的就明说另一端接哪条网")
    if fp_guessed:
        notes.append(f"板上没有 {prefix} 开头的器件可参照，封装 {fp} 是按类型给的建议，需你确认")
    if len(anchors) > need and need:
        notes.append(f"给了 {len(anchors)} 个接入点，但{cfg.get('label')}只有 {need} 个脚，多的忽略")
        del pins_out[need:]
        anchors = anchors[:need]

    return {
        "ok": True, "designator": des, "kind": kind, "kindLabel": label,
        "value": vlabel, "footprint": fp, "footprintGuessed": fp_guessed,
        "pins": pins_out, "anchors": anchors, "eco": eco, "notes": notes,
        "missing": [],
    }


def apply_add(graph: dict, plan: dict) -> dict:
    """沙盘：合成加完之后的图（不写盘）。"""
    g = copy.deepcopy(graph)
    des = plan["designator"]
    g["components"][des] = {
        "designator": des,
        "manufacturerPart": "",   # 料号由人选，我们不编
        "footprintName": plan.get("footprint") or "",
        "value": plan.get("value") or "",
        "pinCount": len(plan["pins"]),
        "pins": [p["n"] for p in plan["pins"]],
        "refit": {"added": True, "pending": ["device_uuid", "symbol_uuid"],
                  "note": "新增器件的库 uuid 未绑定，落地前必须在 EDA 里选型"},
    }
    for p in plan["pins"]:
        g["pins"][f"{des}.{p['n']}"] = {
            "designator": des, "pinNumber": p["n"], "pinName": p.get("name") or "",
            "net": p["net"], "pinClass": "", "diffPairClass": "",
        }
        g["nets"].setdefault(p["net"], []).append(
            {"designator": des, "pinNumber": p["n"], "pinName": p.get("name") or ""})
    g["_refit"] = {"added": des}
    return g


# ---------------------------------------------------------------- 改值

VALUE_PARTS = ("R", "C", "L", "Y", "FB", "RV")
PREFIX_KIND = {"R": "resistor", "C": "capacitor", "L": "inductor",
               "Y": "crystal", "FB": "inductor", "RV": "resistor"}


def kind_from_designator(des: str) -> str | None:
    """句子里没写器件类型时，位号前缀就是类型的线索：R5 → 电阻。"""
    return PREFIX_KIND.get(_prefix_of(des))


def revalue_plan(graph: dict, des: str, value: dict) -> dict:
    """只改值（阻值/容值/频率），网络与封装都不动。

    值和型号是绑在一起的：改 5.1k 到 10k 实际是换一颗料，BOM 必须换。
    但如果 `value` 不是 Field（数据手册里的参数），就不能这么改。
    """
    comp = (graph.get("components") or {}).get(des)
    if comp is None:
        return {"ok": False, "error": f"工程里没有位号 {des}"}
    prefix = _prefix_of(des)
    old_val = comp.get("value") or ""
    to_label = (value or {}).get("label") or ""

    def _blk(kind: str, reason: str, level: str = "REFUSE", guard: dict | None = None) -> dict:
        """单颗被拦的统一形状 —— 和批量那条路径**一模一样**。

        以前这里给 `blocked: True`（布尔），批量给数组；界面按数组渲染，
        于是单颗被拦时「拦下 / 待定」是空的、改前改后都是「—」，看上去像坏了。
        同一种结论给两种形状，就是让前端猜 —— 这里只留一种。
        """
        item = {"designator": des, "from": old_val, "to": to_label,
                "kind": (guard or {}).get("kind") or kind,
                "level": (guard or {}).get("level") or level, "reason": reason}
        out = {"ok": False, "blocked": [item], "error": reason}
        if guard:
            out["guard"] = guard
        return out

    if prefix not in VALUE_PARTS:
        return _blk("not_value",
                    f"{des}（{comp.get('manufacturerPart') or '型号未知'}）的电气参数不是 "
                    f"「值」这一栏能表达的。换它是换型：把 {des} 换成 目标型号")

    # ---- 功能约束先过一遍：这一类改完网络全对，但电路会坏 ----
    from . import functional as fn
    guard = fn.cc_guard(graph, des, value)
    if guard:
        return _blk("cc_value", guard["reason"], guard=guard)
    loads = load_caps(graph)
    if des in loads:
        return _blk("load_cap",
                    (f"{loads[des]} —— 晶振负载电容，"
                     f"改成 {to_label or '新值'} 会让晶振不起振。"
                     "要改请单独说这颗并确认容值，不要混在批量里"),
                    guard={"kind": "load_cap", "level": "HOLD"})

    # 储能电容（≥4.7µF）改成小容值：网络全对，但 LDO/DC-DC 的稳定性与瞬态被抽掉了。
    # 这一条最容易藏在「把 100nF 都改成 1uF」「所有电容改成 1uF」这类批量句里。
    # 阈值取 4.7µF 而不是 10µF：4.7µF 正是 LDO 输出电容的常见取值，改到 1µF 是 1/5。
    if prefix == "C":
        from_si = (parse_value(old_val, "capacitor") or {}).get("si") or 0
        to_si = value.get("si") or 0
        if from_si >= 4e-6 and 0 < to_si <= 1e-6:
            return _blk("bulk_cap",
                        (f"{des}（{old_val}）是储能电容，"
                         f"改成 {to_label or '小容值'} 等于把输入/输出储能抽掉 —— "
                         "LDO/DC-DC 的稳定性和瞬态要重新算。要改请单独说这颗，不要混在批量里"),
                        guard={"kind": "bulk_cap", "level": "HOLD"})

    old = comp.get("value") or ""
    new = value.get("label") or ""
    k = kind_from_designator(des)
    if new and k in ("resistor", "capacitor", "inductor"):
        new = _label(new, "", "", k)   # 「22k」补成「22kΩ」，和前面对齐

    # 说「把 C4 改成 1uF」而它现在就是 1uF：这不是"改"，是"已经是了"。
    # 不拦的话会产出 GO「C4 从 1uF 改成 1uF」——判定对、清单空，人照着做发现无事可做。
    si_from = (parse_value(old or "", None) or {}).get("si")
    si_to = value.get("si")
    if si_from and si_to and si_from == si_to:
        return {"ok": False, "noop": True,
                "error": f"{des} 现在就是 {new or old}，不用改",
                "designator": des, "from": old, "to": new}
    eco = [{"net": "", "action": "revalue", "from": f"{des} {old}",
            "to": f"{des} {new}",
            "note": f"只改值，封装 {comp.get('footprintName') or '—'} 与全部网络不动；"
                    "BOM 必须换成对应阻值/容值的新料号"}]
    notes: list[str] = []
    si_old = parse_value(old or "", "resistor" if prefix == "R" else None)
    if si_old and value.get("si") and si_old["si"]:
        ratio = value["si"] / si_old["si"]
        notes.append(f"值是原来的 {ratio:.3g} 倍（{old} → {new}）")

    # 同一网络上的另一颗 RC，会一起影响时间常数 —— 只有两颗都在**信号网**上才提。
    # 电源/地不算：R5 是 I2C 上拉，同网络的 C1/C2/C3/C15 是 5V 去耦，
    # 它们不参与这条信号的 RC（批量路径早就这么过滤了，单颗路径以前漏了）。
    if prefix in ("R", "C") and si_old:
        partner = "C" if prefix == "R" else "R"
        my_nets = {p.get("net") for p in (graph.get("pins") or {}).values()
                   if p.get("designator") == des and p.get("net")
                   and not is_rail(p.get("net")) and not is_gnd(p.get("net"))}
        near = sorted({q["designator"] for q in (graph.get("pins") or {}).values()
                       if q.get("designator", "").startswith(partner)
                       and q.get("net") in my_nets})
        if near:
            notes.append(f"同一网络还挂着 {'、'.join(near[:4])}："
                         f"{'RC' if prefix in 'RC' else '这组'} 的时间常数/分压比要跟着复核")

    # I2C 上拉改值：网络不动、值也"合理"，但上升时间跟着变 —— 与 CC 下拉同一类问题。
    guards: list[dict] = []
    i2c = fn.i2c_guard(graph, des, "revalue", value)
    if i2c:
        guards.append(i2c)
        if i2c.get("level") != "HOLD":
            notes.append(i2c["reason"])
    return {"ok": True, "designator": des, "from": old, "to": new,
            "footprint": comp.get("footprintName") or "", "eco": eco, "notes": notes,
            "guards": guards}


def apply_revalue(graph: dict, des: str, label: str) -> dict:
    g = copy.deepcopy(graph)
    if des in g["components"]:
        g["components"][des]["value"] = label
        g["components"][des]["refit"] = {"value": label, "pending": ["supplierPart"],
                                         "note": "值改了但料号没换，BOM 需人工更新"}
    return g


# ---------------------------------------------------------------- 查

def query_part(graph: dict, des: str) -> dict:
    """查一颗器件：每个脚接哪条网络，那条网络上还有谁。"""
    comp = (graph.get("components") or {}).get(des)
    if comp is None:
        return {"ok": False, "error": f"工程里没有位号 {des}"}
    pins = sorted([p for p in (graph.get("pins") or {}).values() if p.get("designator") == des],
                  key=lambda p: _pin_key(p.get("pinNumber", "")))
    rows = []
    for p in pins:
        net = p.get("net") or ""
        peers = [m for m in (graph["nets"].get(net) or []) if m.get("designator") != des]
        rows.append({
            "n": str(p["pinNumber"]), "name": p.get("pinName") or "", "net": net,
            "peers": [f"{m['designator']}.{m['pinNumber']}" for m in peers],
            "peerParts": sorted({(graph["components"].get(m["designator"]) or {})
                                 .get("manufacturerPart") or "" for m in peers} - {""}),
        })
    used = [r for r in rows if r["net"]]
    return {
        "ok": True, "designator": des,
        "part": comp.get("manufacturerPart") or "", "footprint": comp.get("footprintName") or "",
        "value": comp.get("value") or "", "pinCount": len(pins),
        "rows": rows, "usedPins": len(used), "floatingPins": len(rows) - len(used),
    }


def query_net(graph: dict, net: str) -> dict:
    """查一条网络：上面挂了哪些器件。"""
    members = graph.get("nets", {}).get(net)
    if members is None:
        same = sorted(n for n in graph.get("nets", {}) if net.upper() in n.upper())
        return {"ok": False, "error": f"板上没有网络 {net}", "similar": same[:10]}
    by_des: dict[str, list[str]] = {}
    for m in members:
        by_des.setdefault(m["designator"], []).append(str(m["pinNumber"]))
    parts = []
    for d in sorted(by_des):
        c = graph["components"].get(d) or {}
        parts.append({"designator": d, "part": c.get("manufacturerPart") or "",
                      "value": c.get("value") or "", "pins": by_des[d]})
    return {"ok": True, "net": net, "count": len(members), "parts": parts}


# ---------------------------------------------------------------- PCB 走线统计

def _touches(track: dict, pad: dict, r: float) -> bool:
    """走线端点是否落在焊盘范围内。"""
    return ((abs(track["x1"] - pad["x"]) <= r and abs(track["y1"] - pad["y"]) <= r)
            or (abs(track["x2"] - pad["x"]) <= r and abs(track["y2"] - pad["y"]) <= r))


def _same_net(track: dict, pad: dict) -> bool:
    """只认**属于这个焊盘网络**的走线。

    只看几何会把「碰巧从焊盘边上擦过去、但属于别的网络」的线也算进来。
    密排 LED 板上，一个 0402 焊盘周围 8mm 内能划到十几段别人的线 ——
    报「要删 18 段」会让人以为这些都得拆，实际一段都不该动。
    网络名有一边为空时判不了归属，直接不算 —— 宁可少报，报错比漏报糟。
    """
    a, b = (track.get("net") or ""), (pad.get("net") or "")
    return bool(a) and bool(b) and a == b


def tracks_by_net(project) -> dict:
    """每个网络在板上有多段走线。没有 PCB 或读不了就返回空 —— 不猜。"""
    try:
        from src.ingest.epcb import project_boards
        from src.verify.connectivity import tracks_of
        out: dict[str, int] = {}
        for b in project_boards(Path(project)):
            for t in tracks_of(Path(b["source"]["path"])):
                n = t.get("net") or ""
                if n:
                    out[n] = out.get(n, 0) + 1
        return out
    except Exception:  # noqa: BLE001
        return {}


def near_tracks(project, des: str) -> dict:
    """几何上贴着这颗器件焊盘的走线段 —— 删器件时这些线必须一起删。

    不能用「该网络有多少段」代替：删 U1 动的是 504 段里的 48 段，
    报 504 会让人以为整条网络的走线都要拆。

    判据是「走线端点落在焊盘外接圆内」：焊盘尺寸 + 线宽的一半 + 6mil 余量，
    通孔焊盘不分层，SMD 焊盘只认同层走线。
    """
    try:
        from src.ingest.epcb import project_boards
        from src.verify.connectivity import tracks_of
        total, by_net = 0, Counter()
        for b in project_boards(Path(project)):
            pads = [p for p in (b.get("pins") or {}).values() if p.get("designator") == des]
            if not pads:
                continue
            tracks = tracks_of(Path(b["source"]["path"]))
            hit: set[int] = set()
            for i, t in enumerate(tracks):
                for p in pads:
                    r = max(p.get("w") or 0, p.get("h") or 0) / 2 + max(t.get("w") or 8, 8) / 2 + 6
                    if not p.get("through") and t.get("layer") != p.get("layer"):
                        continue
                    if _touches(t, p, r) and _same_net(t, p):
                        hit.add(i)
                        break
            total += len(hit)
            for i in hit:
                n = tracks[i].get("net") or ""
                if n:
                    by_net[n] += 1
        return {"total": total, "byNet": dict(by_net), "ok": True}
    except Exception:  # noqa: BLE001
        return {"total": 0, "byNet": {}, "ok": False}


# ================================================================ 批量
#
# 这一节只回答一个问题：**一次动 N 颗，动完之后的图长什么样**。
# 所有判据都建立在「整批改完之后」那张合成图上，不在单颗结果上做加减。


def roster(graph: dict, dess: list[str]) -> dict:
    """待改清单：每颗的位号 / 型号 / 当前值 / 封装 / 脚数 / 接了几条网络。

    批量操作最需要人核对的不是结论，是**范围**。这张表就是给人扫的：
    一眼看出圈进来的是不是他说的那批，圈多了还是圈少了。
    """
    rows = []
    for d in dess:
        c = (graph.get("components") or {}).get(d) or {}
        pins = [p for p in (graph.get("pins") or {}).values() if p.get("designator") == d]
        nets = {p.get("net") for p in pins if p.get("net")}
        rows.append({
            "designator": d,
            "part": c.get("manufacturerPart") or "",
            "value": c.get("value") or "",
            "footprint": c.get("footprintName") or "",
            "pinCount": len(pins) or int(c.get("pinCount") or 0),
            "nets": len(nets),
        })
    # 同一组里出现几种不同的值 / 型号 / 封装 —— 全一致说明是同类料，不一致要让人看清
    uniq = {k: len({r[k] for r in rows}) for k in ("part", "value", "footprint")}
    return {"count": len(rows), "rows": rows, "distinct": uniq}


def apply_delete_many(graph: dict, dess: list[str]) -> dict:
    """沙盘：一次删掉一批（不写盘）。"""
    g = copy.deepcopy(graph)
    gone = set(dess)
    for d in gone:
        g["components"].pop(d, None)
    for key in [k for k, v in g["pins"].items() if v.get("designator") in gone]:
        del g["pins"][key]
    for n in list(g["nets"]):
        g["nets"][n] = [c for c in g["nets"][n] if c.get("designator") not in gone]
        if not g["nets"][n]:
            del g["nets"][n]
    g["_refit"] = {"deleted": sorted(gone)}
    return g


def batch_delete_plan(graph: dict, dess: list[str], tracks_by_net: dict | None = None,
                      near: dict | None = None, project=None) -> dict:
    """删一批：**一次性合成后**再逐网络算「还剩几个成员」。

    near 必须是 near_tracks_many() 的结果（按走线去重），
    逐颗 near_tracks() 累加会把「同时贴着两颗器件的那段线」数两遍。
    """
    tracks_by_net = tracks_by_net or {}
    comps = graph.get("components") or {}
    want = [d for d in dict.fromkeys(dess or []) if d]
    found = [d for d in want if d in comps]
    missing = [d for d in want if d not in comps]
    if not found:
        return {"ok": False, "error": "这一批位号在工程里一个都没有（" + "、".join(missing[:8]) + "）",
                "missing": missing}

    # 逐颗过「能不能删」的闸。挡住的只是这一颗，不连坐整批 ——
    # 一批 10 颗里 1 颗是主控，工程师要的是「其余 9 颗照删，这 1 颗单独说」。
    from . import functional as fn
    max_pin = max([int((c or {}).get("pinCount") or 0) for c in comps.values()] or [0])
    blocked: list[dict] = []
    deletable: list[str] = []
    critical: list[str] = []
    crit_parts: list[str] = []
    guards: list[dict] = []
    for d in found:
        c = comps[d]
        n_pin = int(c.get("pinCount") or 0)
        if n_pin >= 32 or (n_pin >= 16 and n_pin >= max_pin):
            blocked.append({"designator": d, "pinCount": n_pin,
                            "reason": f"{d} 有 {n_pin} 个引脚，是全板主控级器件。删它等于换一块板"})
            continue
        deletable.append(d)
        if _prefix_of(d) in CRITICAL_PREFIX:
            crit_parts.append(d)
        # 功能约束：CC 下拉 / 复位键 / BOOT 键 / 晶振 —— 网络判据看不见
        cc = fn.cc_guard(graph, d)
        if cc:
            guards.append(cc)
        guards += fn.function_loss(graph, d, "remove", also_removing=set(found) - {d})
        # 信号网上的另一半（RC 支路）/ I2C 上拉 / LED 矩阵点：和单颗删除同一套判据
        rc = fn.rc_partner_loss(graph, d, "remove", also_removing=set(found) - {d})
        if rc:
            guards.append(rc)
        i2c = fn.i2c_guard(graph, d, "remove", also_removing=set(found) - {d})
        if i2c:
            guards.append(i2c)
        mtx = fn.matrix_guard(graph, d, "remove", also_removing=set(found) - {d})
        if mtx:
            guards.append(mtx)
        # 一批里删多颗电容：同批要删的那几颗不能当作「还剩」的余量，
        # 否则两颗互相当对方的备份，都被告知「还有一颗」。
        if _prefix_of(d) == "C":
            dec = fn.decoupling_loss(graph, d, project, exclude=set(found))
            if dec:
                guards.append(dec)

    if not deletable:
        return {"ok": False, "error": "这一批里有 " + "；".join(b["reason"] for b in blocked[:3]),
                "blocked": blocked, "missing": missing}

    # 同一条约束只报一次：一批三颗按键，function_loss 会各说一句（那是它对每颗的结论），
    # 这里按 (kind, designator, net) 去重，避免同一句在报告里出现两遍。
    _seen: set[tuple] = set()
    _uniq: list[dict] = []
    for g in guards:
        k = (g.get("kind"), g.get("designator"), g.get("net"))
        if k in _seen:
            continue
        _seen.add(k)
        _uniq.append(g)
    guards = _uniq

    # 有具体功能说明（function_loss：哪条网络、哪块功能）就不再补一条泛泛的
    # 「是按键…电路会缺一整块」—— 同一颗说两遍，读者会以为是两件事。
    _covered = {g.get("designator") for g in guards
                if g.get("kind") in ("function_loss", "crystal_load_cap")}
    for d in crit_parts:
        if d in _covered:
            continue
        c = comps[d]
        critical.append(f"{d} 是{CRITICAL_PREFIX[_prefix_of(d)]}"
                        f"（{c.get('manufacturerPart') or '型号未知'}），网络层面删完可能都还成立，"
                        "但电路会缺一整块功能")

    after = apply_delete_many(graph, deletable)
    gone_set = set(deletable)

    # 受影响网络 = 这批里任何一颗碰过的网络
    touched: list[str] = []
    owner: dict[str, list[str]] = {}
    for d in deletable:
        for p in (graph.get("pins") or {}).values():
            if p.get("designator") != d:
                continue
            n = p.get("net") or ""
            if not n:
                continue
            if n not in owner:
                owner[n] = []
                touched.append(n)
            owner[n].append(f"{d}.{p['pinNumber']}")

    affected: list[dict] = []
    for net in touched:
        before = graph["nets"].get(net) or []
        rest = [m for m in before if m.get("designator") not in gone_set]
        killed = [m for m in before if m.get("designator") in gone_set]
        kind = "gone" if not rest else ("dangling" if len(rest) == 1 else "ok")
        affected.append({
            "net": net,
            "byPins": owner[net],
            "before": len(before),
            "after": len(rest),
            "killed": len(killed),
            "rest": [f"{m['designator']}.{m['pinNumber']}" for m in rest],
            "killerParts": sorted({m["designator"] for m in killed}),
            "kind": kind,
            "tracks": tracks_by_net.get(net, 0),
        })

    near_total = (near or {}).get("total") or 0
    near_by_net = (near or {}).get("byNet") or {}
    dang = [a for a in affected if a["kind"] == "dangling"]
    gone = [a for a in affected if a["kind"] == "gone"]

    # 「批量连锁」：一条网络原本够用，是被这批删了两颗以上才塌到 1 个成员的。
    # 这种网络单颗看不出问题，只有整批一起看才露出来 —— 单独点名。
    chain = [a for a in dang if a["killed"] >= 2]

    eco: list[dict] = [{
        "net": "", "action": "delete_part",
        "from": f"{len(deletable)} 颗", "to": "—",
        "note": "一次移除 " + "、".join(deletable)
                + (f"；另 {len(blocked)} 颗被挡住未纳入" if blocked else "")
                + (f"；连到这批焊盘的 {near_total} 段走线要一起删" if near_total else ""),
    }]
    for a in affected:
        seg = near_by_net.get(a["net"], 0)
        seg_txt = f"其中贴着这批焊盘的有 {seg} 段" if seg else ""
        if a["kind"] == "gone":
            eco.append({"net": a["net"], "action": "delete_net",
                        "from": f"{a['before']} 个成员", "to": "网络消失",
                        "note": f"{a['net']} 的 {a['before']} 个成员全在这批里"
                                f"（{'、'.join(a['killerParts'])}），删完整条网络不存在，"
                                f"该网络 {a['tracks']} 段走线全部作废"})
        elif a["kind"] == "dangling":
            eco.append({"net": a["net"], "action": "dangling",
                        "from": f"{a['before']} 个成员", "to": f"只剩 {a['rest'][0]}",
                        "note": f"{a['net']} 本批删掉 {a['killed']} 个成员"
                                f"（{'、'.join(a['killerParts'])}），只剩 {a['rest'][0]} 一个焊盘："
                                f"会连到空气，必须处置" + (f"；{seg_txt}" if seg_txt else "")})
        else:
            eco.append({"net": a["net"], "action": "delete_member",
                        "from": f"{a['before']} 个成员", "to": f"{a['after']} 个成员",
                        "note": f"{a['net']} 仍成立，少 {a['killed']} 个成员"
                                + (f"；{seg_txt}" if seg_txt else "")})

    notes: list[str] = []
    if len(deletable) > 1 and touched:
        notes.append(f"这批 {len(deletable)} 颗一起删：一次性合成后逐网络比对，"
                     f"{len(touched)} 条受影响网络里有 {len(dang)} 条只剩一个焊盘、"
                     f"{len(gone)} 条整条消失。")
    if chain:
        notes.append("其中 " + "、".join(a["net"] for a in chain[:4])
                     + " 是被**本批删了两颗以上**才塌到只剩一个焊盘的 —— "
                       "单颗看都不成问题，一起删才露出来，处置时别按单颗的经验来")
    for a in dang:
        if a["killed"] < 2:
            # CC 下拉的悬空处置不能说「改接别的网络」—— 那是改端口角色
            if any(g.get("kind") == "cc_delete" and g.get("net") == a["net"] for g in guards):
                notes.append(f"{a['net']} 删完只剩 {a['rest'][0]}：Type-C 的 CC 检测通路，"
                             "**不要标 NC、也不要改接别的网络** —— "
                             "要保留端口功能就换成同规格 5.1k 下拉")
            else:
                notes.append(f"{a['net']} 删完只剩 {a['rest'][0]}：删走线标 NC，或让它改接别的网络")
    if gone:
        notes.append(f"{len(gone)} 条网络整条消失（{'、'.join(a['net'] for a in gone[:5])}）—— "
                     "这是正常的，别在当前里找它们")
    # 「C7、C8 一起删」时两颗会各报一句「这一批把晶振负载电容都删了」，措辞几乎一样。
    # 同一件事只说一遍 —— 重复列出来只是噪音，还会让人以为是两个问题。
    _merged: list[dict] = []
    _seen_crystal = False
    for g in guards:
        if g.get("kind") == "crystal_load_cap":
            if _seen_crystal:
                continue
            _seen_crystal = True
        _merged.append(g)
    guards = _merged

    notes += critical
    if guards:
        notes.append("；".join(g["reason"] for g in guards[:3]))

    # 这一批里有几颗是「一头电源一头地」的去耦/储能电容：整批删完网络都还成立，
    # 所以结论会是 GO —— 但电源完整性不在网络判据的视野里，必须单独说一句。
    dc = []
    for d in deletable:
        ps = [p.get("net") for p in (graph.get("pins") or {}).values()
              if p.get("designator") == d and p.get("net")]
        if any(is_rail(n) and not is_gnd(n) for n in ps) and any(is_gnd(n) for n in ps) \
                and re.match(r"^C\d", d):
            dc.append(d)
    if dc:
        notes.append(f"其中 {len(dc)} 颗（{'、'.join(dc[:6])}{'…' if len(dc) > 6 else ''}）"
                     "是一头电源一头地的去耦/储能电容：删完网络都还成立，不会判悬空，"
                     "但滤波作用随之消失 —— 网络成立不等于可以删")

    # 「C7、C8 一起删」时两颗会各报一句「这一批把晶振负载电容都删了」，措辞几乎一样。
    # 同一件事只说一遍 —— 重复列出来只是噪音，还会让人以为是两个问题。
    return {
        "ok": True,
        "designators": deletable,
        "blocked": blocked,
        "guards": guards,               # 功能约束明细：CC / 复位 / BOOT / 晶振负载电容
        "missing": missing,
        "affected": affected,
        "eco": eco,
        "notes": notes,
        "critical": critical,
        "roster": roster(graph, deletable),
        "nNets": len(touched),
        "nTracks": sum(a["tracks"] for a in affected),
        "nearTracks": near_total,
        "nearByNet": near_by_net,
        "danglingNets": [a["net"] for a in dang],
        "goneNets": [a["net"] for a in gone],
        "chainNets": [a["net"] for a in chain],
        "after": after,
    }


def near_tracks_many(project, dess: list[str]) -> dict:
    """贴着这几颗器件焊盘的走线，**按走线去重**。

    两个器件紧邻时，同一段线会同时贴住两边的焊盘。逐颗 near_tracks() 再相加，
    会把 1 段报成 2 段 —— 数字虚高，人就会以为要多拆一倍。
    """
    if not dess:
        return {"total": 0, "byNet": {}, "ok": False}
    try:
        from src.ingest.epcb import project_boards
        from src.verify.connectivity import tracks_of
        want = set(dess)
        total, by_net = 0, Counter()
        for b in project_boards(Path(project)):
            pads = [p for p in (b.get("pins") or {}).values() if p.get("designator") in want]
            if not pads:
                continue
            tracks = tracks_of(Path(b["source"]["path"]))
            hit: set[int] = set()
            for i, t in enumerate(tracks):
                for p in pads:
                    r = max(p.get("w") or 0, p.get("h") or 0) / 2 + max(t.get("w") or 8, 8) / 2 + 6
                    if not p.get("through") and t.get("layer") != p.get("layer"):
                        continue
                    if _touches(t, p, r) and _same_net(t, p):
                        hit.add(i)
                        break
            total += len(hit)
            for i in hit:
                n = tracks[i].get("net") or ""
                if n:
                    by_net[n] += 1
        return {"total": total, "byNet": dict(by_net), "ok": True}
    except Exception:  # noqa: BLE001
        return {"total": 0, "byNet": {}, "ok": False}


def apply_revalue_many(graph: dict, dess: list[str], label: str) -> dict:
    g = copy.deepcopy(graph)
    for d in dess:
        if d in g["components"]:
            g["components"][d]["value"] = label
            g["components"][d]["refit"] = {"value": label, "pending": ["supplierPart"],
                                           "note": "值改了但料号没换，BOM 需人工更新"}
    return g


def fmt_si(si: float, kind: str | None) -> str:
    """把 SI 值写成人话：1e-07 → 100nF，4700 → 4.7kΩ。"""
    if not si:
        return "0"
    if kind == "capacitor" or (kind is None and si < 1e-3):
        for mul, unit in ((1e-3, "mF"), (1e-6, "µF"), (1e-9, "nF"), (1e-12, "pF")):
            if si >= mul * 0.999:
                return f"{si / mul:.4g}{unit}"
        return f"{si:.4g}F"
    if kind == "inductor":
        for mul, unit in ((1e-3, "mH"), (1e-6, "µH"), (1e-9, "nH")):
            if si >= mul * 0.999:
                return f"{si / mul:.4g}{unit}"
        return f"{si:.4g}H"
    for mul, unit in ((1e6, "MΩ"), (1e3, "kΩ")):
        if si >= mul * 0.999:
            return f"{si / mul:.4g}{unit}"
    return f"{si:.4g}Ω"


def value_sum(graph: dict, dess: list[str], kind: str | None) -> dict:
    """这一批料的总值：总容值 / 总阻值。读不出的单独计数，不塞 0 进去。"""
    total, n, unknown = 0.0, 0, []
    for d in dess:
        c = (graph.get("components") or {}).get(d) or {}
        v = parse_value(c.get("value") or "", kind)
        if v and v.get("si"):
            total += v["si"]
            n += 1
        else:
            unknown.append(d)
    return {"si": total, "n": n, "unknown": unknown, "label": fmt_si(total, kind)}


def val_equal(a: str, b: str) -> bool:
    """两个值写法不同但电气上相同（100nF / 0.1uF、4.7kΩ / 4k7）。容差 1%。"""
    if not a or not b:
        return False
    if a.replace(" ", "") == b.replace(" ", ""):
        return True
    va, vb = parse_value(a), parse_value(b)
    if not va or not vb or not va.get("si") or not vb.get("si"):
        return False
    return abs(va["si"] - vb["si"]) <= max(abs(vb["si"]) * 0.01, 1e-15)


def load_caps(graph: dict) -> dict[str, str]:
    """晶振负载电容：有一端挂在晶振脚上的电容。

    批量改值时这一类必须单独拦一下 —— 去耦电容从 100nF 改到 1uF 是常规操作，
    但负载电容从 20pF 改到 1uF，晶振直接不起振。两者在同一句话里，
    按「全部电容」一起改就会踩坑。

    **不要求另一端是地**：这板子上 C7/C8 的地脚在工程里就是空的（未连网络），
    按「另一端必须接地」判会把两颗真正的负载电容漏掉 —— 而那正是最不能改的两颗。
    """
    y_nets: set[str] = set()
    for net, members in (graph.get("nets") or {}).items():
        # 地 / 电源不算「晶振脚」：晶振本身也有一条腿下地，
        # 把 GND 算进去，板上每一颗下地电容都会被当成负载电容。
        if is_gnd(net) or is_rail(net):
            continue
        for m in members:
            if _prefix_of(m.get("designator") or "") == "Y":
                y_nets.add(net)
                break
    out: dict[str, str] = {}
    if not y_nets:
        return out
    for d, c in (graph.get("components") or {}).items():
        if _prefix_of(d) != "C":
            continue
        nets = [p.get("net") or "" for p in (graph.get("pins") or {}).values()
                if p.get("designator") == d]
        on_y = [n for n in nets if n and n in y_nets]
        if not on_y:
            continue
        other = [n for n in nets if n and n not in y_nets]
        tail = f"，另一端接 {other[0]}" if other else "，另一端在工程里没接网络"
        out[d] = f"{d}（{c.get('value') or '值未知'}）挂在 {on_y[0]} 上{tail}"
    return out


def batch_revalue_plan(graph: dict, dess: list[str], value: dict) -> dict:
    """批量改值：逐颗过「值这一栏改不改得动」，再算整批的电气账。

    与批量删除不同，改值互不影响（每颗只动自己的 value 字段），
    所以这里可以逐颗判定 —— 但**电气账必须整批一起算**：
    10 颗上拉同时改小，静态电流是叠加的，单颗看每颗都不超标。
    """
    comps = graph.get("components") or {}
    want = [d for d in dict.fromkeys(dess or []) if d]
    found = [d for d in want if d in comps]
    missing = [d for d in want if d not in comps]
    if not found:
        return {"ok": False, "error": "这一批位号在工程里一个都没有", "missing": missing}

    rows: list[dict] = []
    ok_list: list[str] = []
    refused: list[dict] = []
    blocked: list[dict] = []          # 功能约束拦下的（晶振负载 / CC 下拉）—— 不进可执行清单
    eco: list[dict] = []
    noop: list[str] = []
    for d in found:
        p = revalue_plan(graph, d, value)
        c = comps[d]
        if p.get("noop") or (p.get("ok") and val_equal(p.get("from") or "", p.get("to") or "")):
            # 本来就是这个值。带比较符的筛法（「4.7k 以上」改成 10k）一定会撞上这种：
            # 10k 的那几颗也在候选里，但它们改前改后完全一样，改它是空动作。
            # 算进清单里，界面会显示「10kΩ → 10kΩ 可改」，BOM 还会被要求换 9 项料号。
            noop.append(d)
            continue
        if p.get("guard"):
            # 已知会改坏的：晶振负载电容、Type-C CC 下拉。
            # **绝不能进 rows / manual** —— 用户真正照着执行的是清单，不是顶部警告。
            # 注意和「IC 换型」区分开：那是 refused（这一栏表达不了），不是会改坏。
            g = p.get("guard") or {}
            blocked.append({"designator": d, "reason": p.get("error") or "已知会改坏",
                            "kind": g.get("kind") or "functional",
                            "from": c.get("value") or "",
                            "to": value.get("label") or "",
                            "footprint": c.get("footprintName") or ""})
            continue
        if p.get("ok"):
            ok_list.append(d)
            rows.append({"designator": d, "ok": True,
                         "from": p["from"], "to": p["to"],
                         "footprint": p["footprint"], "note": ""})
            eco.append({"net": "", "action": "revalue",
                        "from": f"{d} {p['from'] or '（原值空）'}",
                        "to": f"{d} {p['to']}",
                        "note": f"封装 {p['footprint'] or '—'} 与网络不动"})
        else:
            refused.append({"designator": d, "reason": p.get("error") or "改不了",
                            "blocked": bool(p.get("blocked"))})
            rows.append({"designator": d, "ok": False,
                         "from": c.get("value") or "", "to": value.get("label") or "",
                         "footprint": c.get("footprintName") or "",
                         "note": p.get("error") or "改不了"})

    if not ok_list and (blocked or noop):
        parts = []
        if noop:
            parts.append(f"{len(noop)} 颗本来就已经是 {value.get('label') or '这个值'}"
                         "（" + "、".join(noop[:8]) + "）")
        if blocked:
            parts.append(f"{len(blocked)} 颗被拦下：" + "；".join(
                b["reason"] for b in blocked[:2]))
        return {"ok": False, "noop": noop, "blocked": blocked, "refused": refused,
                "missing": missing, "error": "没有一颗需要改：" + "；".join(parts)}

    if not ok_list:
        # 一颗都改不了：把「为什么」说清，别只回一句「改不了」。
        # 这一类多半是选错了器件类型（按键/连接器没有「值」这一栏）。
        # reason 本身已经带了位号（「SW1（TS-1088）的电气参数不是…」），别再套一层括号
        reasons = "；".join(r["reason"] for r in refused[:2])
        return {"ok": False, "refused": refused, "missing": missing,
                "error": f"这一批没有一颗能改值：{reasons}"}

    kind = kind_from_designator(ok_list[0])
    before = value_sum(graph, ok_list, kind)
    after_si = (value.get("si") or 0) * len(ok_list)
    notes: list[str] = []
    if ok_list:
        delta = f"{before['label']} → {fmt_si(after_si, kind)}（{len(ok_list)} 颗合计）"
        notes.append(f"整批总值：{delta}")
        if before["si"]:
            r = (after_si / before["si"]) if before["si"] else 0
            if r and (r >= 3 or r <= 1 / 3):
                notes.append(f"总值变成原来的 {r:.3g} 倍 —— 这个幅度不是微调，"
                             "确认整批都该一起变，而不是只想改其中几颗")

    # 晶振负载电容 / CC 下拉：已经在循环里被拦下，这里只负责把「拦了什么」写成人话。
    # 判定层要用它做 HOLD 的主理由，所以不塞进 notes，避免报告里出现两遍同样的话。
    load_note = ""
    if blocked:
        load_note = ("已从可改清单里剔除 " + str(len(blocked)) + " 颗："
                     + "；".join(b["reason"] for b in blocked[:2]))
        if len(blocked) > 2:
            load_note += f"（等 {len(blocked)} 颗，见下方「拦下 / 待定」）"

    # 同一网络上的 RC 伙伴：整批改完，时间常数是整组一起变。
    # **只看信号网络** —— 共享 GND / 电源轨不算 RC 伙伴：
    # 板上所有电容都下地、所有上拉都接 3V3，按「共享任意网络」算，
    # 每批电容都会被配上一堆不相干的电阻，真正的 RC 反而被淹没。
    partners: set[str] = set()
    net_of = {}
    for d in ok_list:
        for p in (graph.get("pins") or {}).values():
            if p.get("designator") == d and p.get("net"):
                n = p["net"]
                if is_gnd(n) or is_rail(n):
                    continue
                net_of.setdefault(d, set()).add(n)
    for d in ok_list:
        pre = _prefix_of(d)
        partner = "C" if pre in ("R", "RN", "RV") else ("R" if pre == "C" else "")
        if not partner:
            continue
        for q in (graph.get("components") or {}):
            if _prefix_of(q) != partner:
                continue
            for p in (graph.get("pins") or {}).values():
                if p.get("designator") == q and p.get("net") in net_of.get(d, set()):
                    partners.add(q)
                    break
    if partners:
        notes.append(f"同一批网络上还挂着 {'、'.join(sorted(partners)[:6])}："
                     "RC 时间常数 / 分压比是整组一起变的，改完要把这一组当整体复核一遍")

    # 工程里本来就悬空的料：改值只影响 BOM，对电路零影响。
    # 不说清楚，用户会以为改完电路行为变了；说了，顺手还能发现「这颗本来就该接哪」。
    ros = roster(graph, ok_list)
    no_net = [r["designator"] for r in ros["rows"] if r["nets"] == 0]
    if no_net:
        shown = "、".join(no_net[:6]) + (f" 等 {len(no_net)} 颗" if len(no_net) > 6 else "")
        notes.append(f"其中 {len(no_net)} 颗（{shown}）在工程里两端都没接网络 —— "
                     "改值只影响 BOM 与丝印，不影响任何电路；顺手核一下它们本来该接哪")

    if noop:
        shown = "、".join(noop[:8]) + (f" 等 {len(noop)} 颗" if len(noop) > 8 else "")
        notes.append(f"另有 {len(noop)} 颗（{shown}）本来就已经是 "
                     f"{value.get('label') or '目标值'}，不用改，也没算进上面的清单与合计")

    # 中间档容值：1µF → 100nF 正好一个数量级，卡在「储能电容（≥4.7µF）」这条线下面，
    # 以前一声不吭就放行了。可 1µF 常常就是 LDO 的输出电容 —— 降 10 倍，
    # 环路稳定性和负载瞬态都要按手册重新核，不能当普通容值微调。
    to_si0 = value.get("si") or 0
    if kind == "capacitor" and to_si0 > 0:
        sharp = []
        for d in ok_list:
            c = (graph.get("components") or {}).get(d) or {}
            f_si = (parse_value(c.get("value") or "", "capacitor") or {}).get("si") or 0
            # 浮点：1e-6 / 1.0000000000000001e-07 = 9.999999999999998，
            # 卡在 >=10 上会漏掉「正好一个数量级」这种最典型的降幅
            if f_si >= 1e-6 and f_si / to_si0 >= 9.9:
                sharp.append(f"{d}（{c.get('value') or '?'}）")
        if sharp:
            notes.append(f"注意幅度：{'、'.join(sharp[:4])}"
                         + (f" 等 {len(sharp)} 颗" if len(sharp) > 4 else "")
                         + f" 要降到 {value.get('label') or '目标值'}，正好一个数量级。"
                         "1µF 常是 LDO/DC-DC 的输出电容 —— 降一个数量级后，"
                         "环路稳定性与负载瞬态要按手册重新核，别当普通容值微调")

    if refused:
        notes.append(f"{len(refused)} 颗改不了（" + "、".join(r["designator"] for r in refused[:6])
                     + "）：" + "；".join(r["reason"] for r in refused[:2]))

    # 原值可能不止一种 —— 一旦条件里带比较符（「4.7k 以上」），
    # 这一批本来就是混的。这时候还写「从 5.1k 改成 10k」就是错的：
    # 那只是清单里第一颗的值，用户会以为整批原来都是 5.1k。
    from_cnt = Counter(r["from"] for r in rows if r.get("ok"))
    from_set = [{"value": v, "count": n} for v, n in from_cnt.most_common()]

    return {
        "ok": bool(ok_list),
        "designators": ok_list,
        "refused": refused,
        "blocked": blocked,             # 已知会改坏的：不进 rows / manual
        "noop": noop,
        "missing": missing,
        "rows": rows,
        "eco": eco,
        "notes": notes,
        "roster": ros,
        "from": before["label"],          # 整批合计（改前）
        "fromOne": rows[0]["from"] if rows else "",
        "fromSet": from_set,
        "fromMixed": len(from_set) > 1,
        "to": value.get("label") or "",
        "valueSumBefore": before,
        "valueSumAfter": fmt_si(after_si, kind),
        "loadCaps": [b["designator"] for b in blocked if b.get("kind") == "load_cap"],
        "loadNote": load_note,
        "after": apply_revalue_many(graph, ok_list, value.get("label") or ""),
    }


def batch_add_plan(graph: dict, spec: dict, count: int,
                   tracks_by_net: dict | None = None) -> dict:
    """加 N 颗同样的器件，接同一组接入点。

    「加 4 颗 100nF 去耦电容」是工程师的日常说法。位号必须**连号且不撞号**：
    每加一颗都以「加完之后」的图为基准取下一个空号，否则 4 颗会全叫 C18。
    """
    count = max(1, int(count or 1))
    plans: list[dict] = []
    g = graph
    for _ in range(count):
        p = add_plan(g, spec, tracks_by_net)
        if not p.get("ok"):
            if not plans:
                return {"ok": False, "missing": p.get("missing") or ["加不了"],
                        "kind": spec.get("kind")}
            break
        plans.append(p)
        g = apply_add(g, p)

    des = [p["designator"] for p in plans]
    eco: list[dict] = []
    for p in plans:
        eco += p["eco"]
    notes: list[str] = []
    if plans:
        notes.append(f"一共加 {len(plans)} 颗：{'、'.join(des)}，"
                     f"都接 {'、'.join(a['net'] for a in plans[0]['anchors'])}，"
                     f"封装 {plans[0]['footprint']}")
        notes.append(f"PCB 上要放 {len(plans)} 个位置、布 "
                     f"{len(plans) * len(plans[0]['pins'])} 段线；我们只给「接哪条网络」，不代布线")
        if plans[0].get("footprintGuessed"):
            notes.append("封装是按类型给的建议值，板上没有同类器件可参照")
        # 同网络并 N 颗：容值/电流是叠加的，说清叠加后的总量
        a0 = plans[0]["anchors"]
        if len(a0) == 2 and (spec.get("value") or {}).get("si"):
            si = spec["value"]["si"] * len(plans)
            k = spec.get("kind")
            notes.append(f"这 {len(plans)} 颗是并联的，等效 {fmt_si(si, k)}"
                         + ("（去耦电容并联没问题，但每颗都要各自贴着芯片电源脚放）"
                            if k == "capacitor" else ""))
    return {
        "ok": bool(plans),
        "designators": des,
        "plans": plans,
        "count": len(plans),
        "kind": spec.get("kind"),
        "eco": eco,
        "notes": notes,
        "pins": plans[0]["pins"] if plans else [],
        "anchors": plans[0]["anchors"] if plans else [],
        "footprint": plans[0]["footprint"] if plans else "",
        "value": plans[0]["value"] if plans else "",
        "kindLabel": plans[0]["kindLabel"] if plans else "",
        "after": g,
    }
