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
# 4k7 / 1k5 这种写法
RE_VALUE_INFIX = re.compile(r"(?<![A-Za-z0-9.])(\d+)([kKmMrR])(\d+)(?![A-Za-z0-9])")

MULT = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3,
        "k": 1e3, "K": 1e3, "M": 1e6, "R": 1.0, "r": 1.0}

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


# ---------------------------------------------------------------- 接入点解析

RE_PIN_REF = re.compile(
    r"(?<![A-Za-z0-9])(" + r"[A-Z]{1,4}\d{1,3}" + r")\s*(?:的|之|上|\.)\s*([A-Za-z][A-Za-z0-9_/+.\-]{0,18})")
RE_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9_/+.\-]{1,20}")


def _canon_pin(name: str) -> str:
    """引脚名归一化：'PA0/WKUP/ADC0' → 'PA0'，'PD0-OSCIN' → 'PD0'。"""
    if not name:
        return ""
    head = re.split(r"[/\-]", name.strip())[0].strip()
    return head.upper()


def resolve_anchors(text: str, graph: dict) -> dict:
    """把一句话里的接入点落到工程真实网络上。

    三条路，按可信度排序：
        1. 「U1 的 PA1」—— 位号 + 脚名，最明确，直接查那条网络的网名；
        2. 文本里出现网络名（3V3 / GND / KEY）—— 完全匹配；
        3. 文本里出现全板唯一的脚名（PA0）—— 只在唯一时才认，不猜。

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
                near: dict | None = None) -> dict:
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

def _rail_note(kind: str, anchors: list[dict], value: dict | None, nets: list[str]) -> list[str]:
    """新加一颗料，会在电路上引入什么。只算能算的，算不了就不说。"""
    notes: list[str] = []
    rails = [a["net"] for a in anchors if is_rail(a["net"])]
    gnds = [a["net"] for a in anchors if is_gnd(a["net"])]
    sigs = [a["net"] for a in anchors if a["net"] not in rails and a["net"] not in gnds]

    if kind == "resistor" and rails and sigs and value:
        v = rail_volts(rails[0])
        if v and value["si"] > 0:
            ma = v / value["si"] * 1000
            notes.append(f"这条上拉在 {rails[0]}（{v:g}V）上会持续灌 {ma:.3f} mA 到 {sigs[0]}，"
                         f"静态功耗多 {v * v / value['si'] * 1000:.2f} mW —— 电池供电的板子要算进去")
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

    notes = _rail_note(kind, anchors, value, nets)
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
    if prefix not in VALUE_PARTS:
        return {"ok": False, "blocked": True,
                "error": f"{des}（{comp.get('manufacturerPart') or '型号未知'}）的电气参数不是 "
                         f"「值」这一栏能表达的。换它是换型：把 {des} 换成 目标型号"}
    old = comp.get("value") or ""
    new = value.get("label") or ""
    k = kind_from_designator(des)
    if new and k in ("resistor", "capacitor", "inductor"):
        new = _label(new, "", "", k)   # 「22k」补成「22kΩ」，和前面对齐
    eco = [{"net": "", "action": "revalue", "from": f"{des} {old}",
            "to": f"{des} {new}",
            "note": f"只改值，封装 {comp.get('footprintName') or '—'} 与全部网络不动；"
                    "BOM 必须换成对应阻值/容值的新料号"}]
    notes: list[str] = []
    si_old = parse_value(old or "", "resistor" if prefix == "R" else None)
    if si_old and value.get("si") and si_old["si"]:
        ratio = value["si"] / si_old["si"]
        notes.append(f"值是原来的 {ratio:.3g} 倍（{old} → {new}）"
                     + ("，同一网络上的 RC 时间常数、分压比会跟着变" if prefix in ("R", "C") else ""))

    # 同一网络上的另一颗 RC，会一起影响时间常数 —— 只有两颗都在同一网络时才提
    if prefix in ("R", "C") and si_old:
        partner = "C" if prefix == "R" else "R"
        my_nets = {p.get("net") for p in (graph.get("pins") or {}).values()
                   if p.get("designator") == des and p.get("net")}
        near = sorted({q["designator"] for q in (graph.get("pins") or {}).values()
                       if q.get("designator", "").startswith(partner)
                       and q.get("net") in my_nets})
        if near:
            notes.append(f"同一网络还挂着 {'、'.join(near[:4])}："
                         f"{'RC' if prefix in 'RC' else '这组'} 的时间常数/分压比要跟着复核")
    return {"ok": True, "designator": des, "from": old, "to": new,
            "footprint": comp.get("footprintName") or "", "eco": eco, "notes": notes}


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
                    if ((abs(t["x1"] - p["x"]) <= r and abs(t["y1"] - p["y"]) <= r)
                            or (abs(t["x2"] - p["x"]) <= r and abs(t["y2"] - p["y"]) <= r)):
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
