"""功能约束：网络成立，但电路会缺一整块 / 规格会被破坏。

这一层管的不是「网络还成不成立」，是「电路还对不对」。两者经常背离：

- 删掉 Type-C 的 CC 下拉，CC1 网络还剩 J1.A5 一个焊盘 —— 网络层面说得过去，
  但插上去 source 可能不供电；
- 把 5.1k 的 CC 下拉改成 10k，封装对、网络对、阻值也"合理"，但受电识别被破坏；
- 删掉复位按键，NRST 网络还剩 3 个成员 —— "仍成立"，但板子没法复位了。

这三件事的共同点：**网络拓扑判据看不出来**。要靠功能语义。
所以单独一层，判定层用它把「该拦的」从可执行清单里拿出来。
"""
from __future__ import annotations

import math
import re
from pathlib import Path

from .edit import _prefix_of, is_gnd, is_rail, parse_value


def _pins_of(graph: dict, des: str) -> list[dict]:
    """这颗器件的所有脚。写多了会到处 repeat 同一段推导，收一个口子。"""
    return [p for p in (graph.get("pins") or {}).values()
            if p.get("designator") == des]

# ---------------------------------------------------------------------------
# Type-C CC 下拉：USB Type-C 规范 4.5.1.2.3 的 sink Rd
# ---------------------------------------------------------------------------
# 网络名 + 连接器型号 + 值，三个条件都在工程里，完全可以自动识别。
CC_NET_NAMES = {"CC1", "CC2", "CC_1", "CC_2", "CC", "CC1_N", "CC2_N"}
CC_SI = 5100.0            # 5.1k
CC_TOL = 0.10             # ±10%

# 信号网上 ≥10µF 的电容：基本只可能是定时 / 耦合 / 储能，不会是旁路
RC_BIG_CAP = 10e-6

# ---------------------------------------------------------------------------
# 功能网络账本：挂在这上面的器件，删了 / 改了会丢一整块功能
# ---------------------------------------------------------------------------
# 键是网络名（大小写不敏感、允许前缀），值是人话。
FUNCTION_NETS: dict[str, str] = {
    "NRST": "复位",
    "RESET": "复位",
    "RST": "复位",
    "BOOT0": "启动选择",
    "BOOT1": "启动选择",
    "BOOT": "启动选择",
    "SWDIO": "调试口",
    "SWCLK": "调试口",
    "SWD": "调试口",
    "TMS": "调试口(JTAG)",
    "TCK": "调试口(JTAG)",
    "TDI": "调试口(JTAG)",
    "TDO": "调试口(JTAG)",
    "OSC_IN": "晶振",
    "OSC_OUT": "晶振",
    "XTAL_IN": "晶振",
    "XTAL_OUT": "晶振",
}

# 这些前缀的器件挂在功能网络上，删掉 = 丢功能，而不是"少一个焊盘"
FUNCTION_PART_HINT = {
    "SW": "按键",
    "Y": "晶振",
    "J": "连接器",
}


def _net_matches(name: str, table: dict) -> str | None:
    """网络名查表：大小写不敏感，允许 NET_ / N_ 前缀。"""
    if not name:
        return None
    u = name.upper().replace("-", "_")
    for key, tag in table.items():
        if u == key or u.endswith("_" + key) or u.startswith(key + "_"):
            return tag
    return None


def cc_guard(graph: dict, des: str, value: dict | None = None) -> dict | None:
    """Type-C CC 下拉：删 / 改都要拦一下。

    - 删除：CC 下拉是 sink 规格件，删掉后插入方向不对时 source 可能不供电。
      **不要建议"标 NC 或改接别处"** —— 那是把端口角色改掉了，不是修网络。
    - 改值：5.1k 是规格值，改成别的阻值会破坏受电识别。要改端口角色请单独确认。
    """
    nets = [p.get("net") or "" for p in (graph.get("pins") or {}).values()
            if p.get("designator") == des]
    cc_net = None
    for n in nets:
        if n.upper().replace("-", "_") in CC_NET_NAMES:
            cc_net = n
            break
    if not cc_net:
        return None

    comp = (graph.get("components") or {}).get(des) or {}
    cur = parse_value(comp.get("value") or "", "resistor")
    si = (cur or {}).get("si") or 0
    is_cc_resistor = 0 < si <= CC_SI * 2     # 5.1k 及以下量级才算 Rd

    if value is not None:
        # 改值：目标值必须落在 5.1k ±10%
        tgt = (value or {}).get("si") or 0
        if is_cc_resistor and not (CC_SI * (1 - CC_TOL) <= tgt <= CC_SI * (1 + CC_TOL)):
            return {
                "kind": "cc_value",
                "net": cc_net,
                "level": "REFUSE",
                "reason": (f"{des} 是 Type-C {cc_net} 的 sink 下拉（Rd），5.1k 是 USB Type-C "
                           f"规格值（4.5.1.2.3），不是普通电阻。改成 "
                           f"{value.get('label') or '别的阻值'} 会破坏受电识别 —— "
                           "插上去 source 可能不供电。要改端口角色请单独确认"),
            }
        return None

    # 删除
    return {
        "kind": "cc_delete",
        "net": cc_net,
        "level": "HOLD",
        "reason": (f"{des} 是 Type-C {cc_net} 的 sink 下拉（Rd），5.1k 是规格值。"
                   "删掉它，插入方向不对时 source 可能不供电。"
                   "**不要标 NC、也不要改接别的网络** —— 那等于改了端口角色。"
                   "确实要动，请换成同规格 5.1k，或明确说你要把端口改成 source"),
    }


def function_loss(graph: dict, des: str, action: str = "remove",
                  also_removing: set[str] | None = None) -> list[dict]:
    """删 / 改一颗挂在功能网络上的器件，会丢哪块功能。

    网络成员数 ≥2 不代表没事 —— 复位按键删了，NRST 还剩 3 个成员，
    结果表会写"仍成立"，可板子没法复位了。

    **只对功能本体强制 HOLD**（按键 = SW、晶振 = Y、连接器 = J）：
    挂在 NRST 上的上拉电阻删了确实有影响，但多数 MCU 内部自带上拉，
    和「复位按键丢失」不是一个量级 —— 那一类只提示，不逼停。

    **一个有意的例外：晶振负载电容。** 它和普通上拉不是一回事 —— 负载电容
    CL = C1·C2/(C1+C2) + C_stray，是按两颗串起来的等效值算的。删掉其中一颗，
    另一颗就单独承受整个 CL，频率偏、起振余量掉，板上不一定看得出来。
    所以「删完这条晶振网络上再没有电容」时按 HOLD 处理，而不是只给一句 note。
    仍然有另一颗在场时，照旧只 note（那是正常改值，不是拆掉一半）。
    """
    out: list[dict] = []
    pre = _prefix_of(des)
    comp = (graph.get("components") or {}).get(des) or {}
    hard = pre in FUNCTION_PART_HINT
    nets = graph.get("nets") or {}
    pins = [p for p in (graph.get("pins") or {}).values() if p.get("designator") == des]
    drop = set(also_removing or ())
    # 同一批里还删了哪些晶振负载电容 —— 「C7、C8 一起删」和「只删 C7」不是一回事，
    # 措辞必须分开：两颗都删是「晶振没有负载电容了」，只删一颗是「剩下那颗独自承受 CL」。
    drop_crystal_caps = [x for x in drop
                         if _prefix_of(x) == "C"
                         and any(_net_matches(p.get("net") or "", FUNCTION_NETS) == "晶振"
                                 for p in (graph.get("pins") or {}).values()
                                 if p.get("designator") == x)]
    for p in pins:
        net = p.get("net") or ""
        if not net or is_gnd(net) or is_rail(net):
            continue
        tag = _net_matches(net, FUNCTION_NETS)
        if not tag:
            continue
        hint = FUNCTION_PART_HINT.get(pre, "器件")
        if hard:
            out.append({
                "kind": "function_loss",
                "net": net,
                "tag": tag,
                "designator": des,
                "part": comp.get("manufacturerPart") or "",
                "level": "HOLD",
                "reason": (f"{des} 挂在 {net} 上，是{tag}通路的{hint}。"
                           f"{'删掉' if action == 'remove' else '改动'}它，"
                           f"{tag}功能就没了 —— 这条网络剩下几个成员都救不回来"),
            })
            continue
        # 晶振负载电容：这条网络上除它以外一颗 C 都不剩 → 提级为 HOLD
        if pre == "C" and tag == "晶振" and action == "remove":
            others = [m for m in (nets.get(net) or [])
                      if m.get("designator") != des
                      and m.get("designator") not in drop
                      and _prefix_of(m.get("designator") or "") == "C"]
            if not others:
                if drop_crystal_caps:
                    reason = (f"这一批把晶振的负载电容一起删了（{des} 与 "
                               f"{'、'.join(sorted(drop_crystal_caps))}）。"
                               "晶振就没有负载电容了 —— 频率和起振余量都要按手册 CL "
                               "重新配（或换内置负载电容的型号），不能靠「反正有两颗」推断")
                else:
                    reason = (f"{des} 是 {net} 上唯一的负载电容。"
                              "负载电容是按两颗串联（CL = C1·C2/(C1+C2) + 杂散）折算的，"
                              "删掉一颗，剩下的那颗单独承受整个 CL —— 频率会偏、起振余量会掉，"
                              "而板上不一定看得出来。要省器件就两颗一起按新 CL 重算，"
                              "别只拆一半")
                out.append({
                    "kind": "crystal_load_cap",
                    "net": net,
                    "tag": tag,
                    "designator": des,
                    "part": comp.get("manufacturerPart") or "",
                    "level": "HOLD",
                    "reason": reason,
                })
                continue
        out.append({
            "kind": "function_net_part",
            "net": net,
            "tag": tag,
            "designator": des,
            "part": comp.get("manufacturerPart") or "",
            "level": "note",
            "reason": (f"{des} 挂在 {net}（{tag}通路）上。"
                       f"{'删掉' if action == 'remove' else '改动'}它，"
                       f"{tag}外围会跟着变 —— 和「{tag}功能本体丢失」不是一个量级，"
                       "但要一起复核"),
        })
    return out


def _tau(sec: float) -> str:
    """RC 时间常数的人话写法。47 ms 比 0.047 s 好懂，0.9 µs 比 9e-07 好读。"""
    if sec >= 1:
        return f"{sec:.2f} s"
    if sec >= 1e-3:
        return f"{sec * 1e3:.2f} ms"
    if sec >= 1e-6:
        return f"{sec * 1e6:.1f} µs"
    return f"{sec * 1e9:.0f} ns"


def rc_partner_loss(graph: dict, des: str, action: str = "remove",
                    also_removing: set[str] | None = None) -> dict | None:
    """删 / 改一颗 RC，而同一条信号网上还挂着它的另一半。

    为什么这一条要判 HOLD，而不是给一句 note：RC 是**一条支路的两半**。
    拆掉一半之后，每条网络都还成立、每个焊盘都还有归属 —— 拓扑判据会说「没事」，
    可波形的形状已经换了（定时点、截止频率、去抖时间）。
    板上看不出来，只有示波器看得出来 —— 这正是「网络成立 ≠ 电路成立」最典型的一刀。

    改值路径早就提过 RC 伙伴（那只是 note），删除路径以前完全不提：
    同一个结论在两条路上给不同答案，那是 bug，不是取舍。
    """
    pre = _prefix_of(des)
    if pre not in ("C", "R"):
        return None
    comp = (graph.get("components") or {}).get(des) or {}
    kind = "capacitor" if pre == "C" else "resistor"
    mine = parse_value(comp.get("value") or "", kind)
    si_mine = (mine or {}).get("si") or 0
    want = "R" if pre == "C" else "C"
    drop = set(also_removing or ())
    nets = graph.get("nets") or {}
    comps = graph.get("components") or {}

    for p in _pins_of(graph, des):
        net = p.get("net") or ""
        if not net or is_gnd(net) or is_rail(net):
            continue
        # 复位 / BOOT / 晶振 / 调试口另有专门判据（function_loss），不在这里重复一遍
        if _net_matches(net, FUNCTION_NETS):
            continue
        partners: list[str] = []
        for m in nets.get(net) or []:
            d = m.get("designator") or ""
            if d and d != des and _prefix_of(d) == want and d not in partners:
                partners.append(d)
        if not partners:
            continue

        keep = [d for d in partners if d not in drop]
        both = [d for d in partners if d in drop]

        # 能算出时间常数就算 —— 算不出来（值缺失）就只说「同一组」，不编数字
        tau = ""
        for d in (keep or partners):
            q = comps.get(d) or {}
            qv = parse_value(q.get("value") or "", "resistor" if want == "R" else "capacitor")
            si_q = (qv or {}).get("si") or 0
            if si_mine and si_q:
                tau = f"，时间常数 τ≈{_tau(si_mine * si_q)}"
                break

        if both and not keep:
            return {
                "kind": "rc_partner",
                "net": net,
                "designator": des,
                "partners": partners,
                "level": "HOLD",
                "reason": (f"这一批把 {net} 上的 {des}（{comp.get('value') or '?'}）和 "
                           f"{'、'.join(both)} 一起拆了 —— 整条 RC 支路消失{tau}。"
                           "网络层面看是「少两颗」，实际是把一段定时/滤波整个拿掉："
                           "下游接什么都得重新定，固件里的时间也得跟着改"),
            }

        half = "电容" if pre == "C" else "电阻"
        other = "电阻" if pre == "C" else "电容"
        big = ""
        if pre == "C" and si_mine >= RC_BIG_CAP:
            big = (f"{comp.get('value')} 这么大容值挂在信号网上，不会是随手放的旁路 —— "
                   "它要么定时间、要么耦合、要么储能，删之前要说清这条支路改成了什么。")
        return {
            "kind": "rc_partner",
            "net": net,
            "designator": des,
            "partners": keep or partners,
            "level": "HOLD",
            "reason": (f"{des}（{comp.get('value') or '?'}）和 {'、'.join(keep or partners)} "
                       f"在同一条信号网 {net} 上{tau} —— 这是 RC 支路的两半。"
                       f"{'删掉' if action == 'remove' else '只改'}这颗{half}，"
                       f"{net} 上就只剩{other}了：定时点 / 截止频率 / 去抖时间全变，"
                       "而网络成员一个都不少 —— 拓扑判据会说「没事」。" + big),
        }
    return None


# ---------------------------------------------------------------------------
# I2C 上拉：总线能不能拉高，是上拉决定的
# ---------------------------------------------------------------------------
I2C_NET_RE = re.compile(r"^(?:[A-Z0-9]+_)*(SCL|SDA)\d*$", re.I)


def i2c_guard(graph: dict, des: str, action: str = "remove",
              value: dict | None = None,
              also_removing: set[str] | None = None) -> dict | None:
    """SCL / SDA 上的电阻：删或改，读的是总线还能不能正常拉高。

    和 CC 下拉同一类问题：阻值不是「随便一个 4.7k」，是总线电容和速率算出来的。
    与 CC 不同的是，I2C 上拉往往不止一条：删一条只是变慢，删光了才彻底不通 ——
    所以「还剩几条」决定 HOLD 还是 note。
    """
    if _prefix_of(des) != "R":
        return None
    pins = _pins_of(graph, des)
    i2c_net = None
    for p in pins:
        n = (p.get("net") or "").replace("-", "_")
        if n and I2C_NET_RE.match(n):
            i2c_net = p.get("net")
            break
    if not i2c_net:
        return None

    comp = (graph.get("components") or {}).get(des) or {}
    cur = parse_value(comp.get("value") or "", "resistor")
    rail_side = [p.get("net") for p in pins
                 if p.get("net") and p.get("net") != i2c_net and is_rail(p.get("net"))]
    is_pullup = bool(rail_side)
    drop = set(also_removing or ())

    # 这条总线上还剩几条上拉（另一端接电源轨的电阻）
    others: list[str] = []
    for m in (graph.get("nets") or {}).get(i2c_net) or []:
        d = m.get("designator") or ""
        if not d or d == des or d in others or d in drop or _prefix_of(d) != "R":
            continue
        if any(is_rail(q.get("net")) for q in _pins_of(graph, d) if q.get("net")):
            others.append(d)

    if value is not None:
        tgt = (value or {}).get("label") or "新值"
        if not is_pullup:
            return {
                "kind": "i2c_value", "net": i2c_net, "designator": des, "level": "note",
                "reason": (f"{des} 串在 {i2c_net} 上（不是上拉）。改成 {tgt} 会改变这条线的"
                           "串联阻抗，I2C 一般不用串联电阻 —— 确认它不是别的东西"),
            }
        # 方向很重要：上拉**变慢**才是危险的那一侧。
        # 4.7k→3.3k 上升沿更快（代价只是灌电流变大），不该和 4.7k→10k 同等对待 ——
        # 一律拦会让人以为工具只会喊「别动」，而真正该拦的那一半就被淹了。
        cur_si = (cur or {}).get("si") or 0
        new_si = (value or {}).get("si") or 0
        if cur_si and new_si and new_si < cur_si:
            return {
                "kind": "i2c_value", "net": i2c_net, "designator": des, "level": "note",
                "reason": (f"{des} 是 {i2c_net} 的 I2C 上拉，"
                           f"{comp.get('value') or '原值'} → {tgt}（变小）：上升沿会更快，"
                           "时序这一侧是安全的；代价是低电平时灌进从机的电流变大，"
                           "按 3.3V/(上拉) 核一下灌电流别超器件规格"),
            }
        return {
            "kind": "i2c_value", "net": i2c_net, "designator": des, "level": "HOLD",
            "reason": (f"{des} 是 {i2c_net} 的 I2C 上拉，"
                       f"{comp.get('value') or '原值'} → {tgt}。"
                       "上拉越大上升沿越慢（t_r ≈ 0.847·R·Cb）：400 kHz 快速模式允许的最大"
                       "上升时间是 300 ns，按总线电容 Cb 反算 R 的上限 —— 改之前先确认 Cb，"
                       "拿不准就保持原值，或按 2.2k 往下调而不是往上"),
        }

    if is_pullup and others:
        return {
            "kind": "i2c_pullup", "net": i2c_net, "designator": des, "level": "note",
            "reason": (f"{des} 是 {i2c_net} 的 I2C 上拉之一，这条总线上还有 "
                       f"{'、'.join(others[:4])} 顶着。删它不会让总线不通，"
                       "但等效上拉变大、上升沿变慢，高速率下要重新按 Cb 复核"),
        }
    if is_pullup:
        return {
            "kind": "i2c_pullup", "net": i2c_net, "designator": des, "level": "HOLD",
            "reason": (f"{des}（{comp.get('value') or '?'}）是 {i2c_net} 上**唯一**的 I2C 上拉。"
                       "删掉它，这条总线就没人往高拉了 —— 从机可能完全不应答，"
                       "而网络成员还剩好几个，拓扑判据看不出来。要么保留，要么在同一对"
                       "网络上补一颗同值上拉"),
        }
    return {
        "kind": "i2c_part", "net": i2c_net, "designator": des, "level": "note",
        "reason": (f"{des} 挂在 {i2c_net} 上但不是上拉（另一端不接电源轨）。"
                   "删除/改动会改变这条总线的串联阻抗 —— 确认它不是别的东西"),
    }


# ---------------------------------------------------------------------------
# LED 矩阵：少一个点不是「少一个焊盘」，是显示和固件都要改
# ---------------------------------------------------------------------------
# 只认矩阵的驱动网名。单颗指示灯挂的网名通常是 LED1 / D1，不含 ROW/COL，
# 所以不会被误判成矩阵 —— 「所有 LED」不该把指示灯也当矩阵。
MATRIX_NET_RE = re.compile(r"(L?ROW|L?COL|SEG|COM\d|GRID|SCAN|MATRIX|ANODE|CATHODE)", re.I)
MATRIX_PART_PREFIX = ("LED", "D", "DS", "LD")


def matrix_guard(graph: dict, des: str, action: str = "remove",
                 also_removing: set[str] | None = None) -> dict | None:
    """删 LED 矩阵里的一个点：电学上「少一个焊盘」，功能上「少一个像素」。

    矩阵的每一颗都同时挂在一条行线和一条列线上，行/列剩下的成员数照样很多，
    所以删一颗永远是「网络仍成立」。真正变化的是**显示内容与固件映射**：
    少一个点、扫描表要改、出厂画面要重画。
    """
    pre = _prefix_of(des)
    if pre not in MATRIX_PART_PREFIX:
        return None
    hit = [p.get("net") or "" for p in _pins_of(graph, des)
           if p.get("net") and MATRIX_NET_RE.search(p.get("net") or "")]
    if not hit:
        return None
    comp = (graph.get("components") or {}).get(des) or {}
    return {
        "kind": "matrix_pixel",
        "net": hit[0],
        "nets": sorted(set(hit)),
        "designator": des,
        "level": "HOLD",
        "reason": (f"{des}（{comp.get('value') or comp.get('manufacturerPart') or 'LED'}）"
                   f"挂在 {'、'.join(sorted(set(hit))[:3])} 上，是 LED 矩阵的一个点。"
                   f"{'删掉' if action == 'remove' else '改动'}它，行/列网络照样成立、"
                   "成员一个不少 —— 但显示上少一个像素，扫描表和固件里的坐标映射要一起改。"
                   "确实是矩阵缩规格（少一行/少一列）再动手"),
    }


def _placements(project) -> dict[str, tuple[float, float]] | None:
    """从 .epcb2 取器件坐标（mil）。没有 PCB 就返回 None —— 不猜。

    网表图（.esch）里没有坐标，只有 PCB 有。所以「就近」这件事能不能算，
    取决于工程里带不带 pcb 目录：带就算真距离，不带就退回「同一条轨」并说明。
    """
    if not project:
        return None
    try:
        p = Path(project)
    except TypeError:
        return None
    key = str(p)
    if key in _PLACE_CACHE:
        return _PLACE_CACHE[key]
    out = None
    try:
        from src.ingest import epcb
        base = p if p.is_dir() else p.parent
        pcb_dir = base / "pcb"
        files = sorted(pcb_dir.glob("*.epcb2")) if pcb_dir.is_dir() else []
        if files:
            board = epcb.parse_board(files[0])
            out = {d: (c["x"], c["y"]) for d, c in (board.get("components") or {}).items()
                   if c.get("x") is not None and c.get("y") is not None}
    except Exception:
        out = None                   # 读不出来就退回「同一条轨」，不假装算过距离
    _PLACE_CACHE[key] = out
    return out


_PLACE_CACHE: dict[str, dict[str, tuple[float, float]] | None] = {}
_PAD_CACHE: dict[str, dict[str, list[dict]] | None] = {}
MIL_PER_MM = 39.3701
NEAR_MM = 8.0                        # 「就近」半径：再远就基本靠电源平面了


def _pads(project) -> dict[str, list[dict]] | None:
    """每个器件的焊盘（mil，带 w/h/net）。读不到就返回 None。

    器件中心到电源脚的距离会骗人：LQFP-48 半宽就有 6 mm，
    贴在第 1 脚边上的 0402，中心到芯片中心可能已经 7~8 mm 了 —— 明明就在门口，
    按中心算却「不算谁的」。所以真实工程里按**焊盘外接矩形的最近边**算。
    """
    if not project:
        return None
    try:
        p = Path(project)
    except TypeError:
        return None
    key = str(p)
    if key in _PAD_CACHE:
        return _PAD_CACHE[key]
    out = None
    try:
        from src.ingest import epcb
        base = p if p.is_dir() else p.parent
        pcb_dir = base / "pcb"
        files = sorted(pcb_dir.glob("*.epcb2")) if pcb_dir.is_dir() else []
        if files:
            board = epcb.parse_board(files[0])
            acc: dict[str, list[dict]] = {}
            for pad in (board.get("pins") or {}).values():
                des = pad.get("designator") or ""
                if not des or pad.get("x") is None or pad.get("y") is None:
                    continue
                acc.setdefault(des, []).append({
                    "num": str(pad.get("pinNumber") or pad.get("number") or ""),
                    "x": float(pad["x"]), "y": float(pad["y"]),
                    "w": float(pad.get("w") or 0), "h": float(pad.get("h") or 0),
                    "net": pad.get("net") or "",
                })
            out = acc or None
    except Exception:
        out = None                   # 读不出来就退回器件中心，不假装算过焊盘距离
    _PAD_CACHE[key] = out
    return out


def _rect_gap(a: dict, b: dict) -> float:
    """两个焊盘（外接矩形）最近边的距离，mil。"""
    dx = max(0.0, abs(a["x"] - b["x"]) - (a.get("w") or 0) / 2 - (b.get("w") or 0) / 2)
    dy = max(0.0, abs(a["y"] - b["y"]) - (a.get("h") or 0) / 2 - (b.get("h") or 0) / 2)
    return math.hypot(dx, dy)


def _mm(mil: float) -> str:
    """接近 0 的距离要留一位小数 —— 焊盘到焊盘 0.9 mm 写成「1 mm」会让人以为量错了。"""
    v = mil / MIL_PER_MM
    return f"{v:.1f}" if v < 10 else f"{v:.0f}"


def _ic_pins_on(graph: dict, rail: str) -> list[dict]:
    """这条轨上所有芯片的电源脚（只认 U / IC 前缀，电阻电容的脚不算负载）。"""
    out = []
    for key, p in (graph.get("pins") or {}).items():
        if p.get("net") != rail:
            continue
        des = p.get("designator") or (key.split(".")[0] if "." in key else "")
        if _prefix_of(des) not in ("U", "IC"):
            continue
        out.append({"designator": des, "number": (p.get("pinNumber") or p.get("number")
                                                  or (key.split(".", 1)[1] if "." in key else "")),
                    "pinName": p.get("pinName") or ""})
    return out


def decoupling_loss(graph: dict, des: str, project=None,
                    placements: dict[str, tuple[float, float]] | None = None,
                    exclude: set[str] | None = None,
                    pads: dict[str, list[dict]] | None = None) -> dict | None:
    """删掉一颗去耦电容：哪颗 IC 的电源脚附近少了高频去耦。

    以前只查「这条轨上还有没有 ≥100nF」，22uF 大电容会把高频去耦的缺失完全掩盖 ——
    5V 上还有 22uF，删掉 100nF 就"不触发"，可 U4 输入附近只剩大电容了。
    所以这里按**就近**判：找出它原来挂在哪个电源轨，那条轨上还有几颗小容值高频去耦；
    工程里带 PCB 时再按真实距离算，落在 8mm 内的才算「就近」。

    exclude 是这一批里**同时要删掉**的其它位号：它们不能算成「还剩」
    —— 否则两颗互相当作对方的余量，都说「还有一颗」。

    距离口径：真实工程里按**焊盘外接矩形最近边**算（`basis: pad`）——
    器件中心会骗人，LQFP-48 半宽就 6 mm，贴在 1 脚旁的 0402 按中心算可能已经「不算谁的」。
    没有焊盘（只有中心坐标 / 没有 PCB）时退回中心距离（`basis: center`），
    连坐标都没有就退回「同一条轨」（`by: rail`）—— 三级都写在结果里，不混着说。
    """
    pins = [p for p in (graph.get("pins") or {}).values() if p.get("designator") == des]
    rails = [p.get("net") for p in pins if p.get("net") and is_rail(p.get("net"))]
    gnds = [p.get("net") for p in pins if p.get("net") and is_gnd(p.get("net"))]
    if not rails or not gnds:
        return None

    # 这颗是不是高频去耦（容值 ≤ 1µF 的才叫高频去耦；22µF 是储能）
    comp = (graph.get("components") or {}).get(des) or {}
    v = parse_value(comp.get("value") or "", "capacitor")
    si = (v or {}).get("si") or 0
    if not si or si > 1e-6:
        return None

    rail = rails[0]
    # 同一条轨上还剩几颗高频去耦
    left = []
    skip = set(exclude or ()) | {des}
    for d2, c2 in (graph.get("components") or {}).items():
        if d2 in skip or _prefix_of(d2) != "C":
            continue
        nets2 = [p.get("net") or "" for p in (graph.get("pins") or {}).values()
                 if p.get("designator") == d2]
        if rail not in nets2:
            continue
        if not any(is_gnd(n) for n in nets2 if n):
            continue
        v2 = parse_value(c2.get("value") or "", "capacitor")
        si2 = (v2 or {}).get("si") or 0
        if 0 < si2 <= 1e-6:
            left.append(d2)

    # 几何口径三级：焊盘 > 器件中心 > 同一条轨。哪一级用上了都写进结果。
    pmap = pads if pads is not None else (None if placements is not None else _pads(project))
    pos_at = (placements if placements is not None else _placements(project)) or {}
    # 同批删多颗时，「还剩 0 颗」要说是「这批删完」之后 —— 否则读者会以为
    # 另外两颗不算数（它们也在这一批里，确实都要删）
    after = "这批删完之后" if exclude else "删掉后"
    names_left = "（" + "、".join(left[:5]) + "）" if left else ""
    out = {
        "kind": "decoupling_removed",
        "net": rail,
        "designator": des,
        "value": comp.get("value") or "",
        "level": "HOLD",
        "hf_left": left,
        "reason": (f"{des}（{comp.get('value') or '?'}）是 {rail} 上的高频去耦。"
                   + (f"{after}这条轨上还剩 {len(left)} 颗高频去耦{names_left}"
                      if left else f"{after}这条轨上一颗高频去耦都不剩")
                   + f"，而大电容（22µF 这类）管不了高频 —— {rail} 上的 IC 输入附近"
                     "可能只剩储能电容，纹波和瞬态响应会变差"),
    }

    use_pads = bool(pmap and pmap.get(des))

    def _cap_pads(d: str) -> list[dict]:
        """这颗电容在**电源侧**的焊盘（回流是从这一侧进电容的）。"""
        ps = pmap.get(d) or [] if pmap else []
        on = [p for p in ps if p.get("net") == rail]
        return on or ps

    def _pin_pad(ic: str, num: str) -> dict | None:
        ps = (pmap.get(ic) or []) if pmap else []
        for p in ps:
            if p.get("num") == str(num):
                return p
        for p in ps:                     # 脚号写法不一（01 / 1）时退一步按轨找
            if p.get("num", "").lstrip("0") == str(num).lstrip("0"):
                return p
        on = [p for p in ps if p.get("net") == rail]
        return on[0] if on else None

    def _pin_gap(ic: str, num: str) -> float | None:
        """这颗电容到这个 IC 电源脚的距离；量不出来返回 None（不拿别的口径凑数）。"""
        if use_pads:
            a, b = _cap_pads(des), _pin_pad(ic, num)
            return min(_rect_gap(x, b) for x in a) if a and b else None
        m, q = pos_at.get(des), pos_at.get(ic)
        return math.hypot(m[0] - q[0], m[1] - q[1]) if m and q else None

    def _other_gap(ic: str, num: str, other: str) -> float | None:
        """另一颗电容到同一个电源脚的距离。"""
        if use_pads:
            a, b = _cap_pads(other), _pin_pad(ic, num)
            return min(_rect_gap(x, b) for x in a) if a and b else None
        q, q2 = pos_at.get(ic), pos_at.get(other)
        return math.hypot(q[0] - q2[0], q[1] - q2[1]) if q and q2 else None

    pins_on_rail = _ic_pins_on(graph, rail)
    # 焊盘对不上脚号时，别把「量不出来」当成「离得远」——退回中心口径，并写明
    if use_pads and pos_at.get(des) and not any(
            _pin_gap(ip["designator"], ip["number"]) is not None for ip in pins_on_rail):
        use_pads = False

    gaps = [(ip, d) for ip in pins_on_rail
            if (d := _pin_gap(ip["designator"], ip["number"])) is not None]
    if not gaps:
        out["by"] = "rail"               # 一个距离都量不出来，就老实按轨说
        out["basis"] = "rail"
        return out

    radius = NEAR_MM * MIL_PER_MM
    out["by"] = "distance"
    out["basis"] = "pad" if use_pads else "center"
    out["nearMm"] = NEAR_MM
    ic_near = [(ip, d) for ip, d in gaps if d <= radius]
    scope = ("这颗芯片电源脚" if use_pads else "这颗芯片")
    edge = "焊盘到焊盘" if use_pads else "器件到器件"

    if not ic_near:
        # 这颗本来就不在谁家门口：硬按「就近去耦」说会误导，得如实说它离得远
        ip, d = min(gaps, key=lambda t: t[1])
        # 不能说「就近去耦没了」——它本来就不在谁门口，这么说等于夸大
        out["reason"] = (f"{des}（{comp.get('value') or '?'}）挂在 {rail} 上，"
                         f"但离最近的芯片电源脚（{ip['designator']}.{ip['number']}"
                         + (f"，{ip['pinName']}"
                            if ip.get("pinName") and ip["pinName"] != ip["number"] else "")
                         + f"）也有 {_mm(d)} mm（{edge}），"
                           f"不算哪颗芯片的「就近」去耦。删它影响的是 {rail} 的容值总量："
                         + (f"这条轨上还剩 {len(left)} 颗高频去耦{names_left}"
                            if left else
                            f"{after}这条轨上就没有高频去耦了，只剩储能电容"))
        return out

    # 每颗受影响的电源脚：删掉这颗之后，8mm 内还剩几颗高频去耦
    worst = []
    for ip, _d0 in ic_near:
        keep = []
        for d2 in left:
            dd = _other_gap(ip["designator"], ip["number"], d2)
            if dd is not None and dd <= radius:
                keep.append((d2, dd))
        worst.append((ip, sorted(keep, key=lambda t: t[1])))

    short = [ip for ip, keep in worst if not keep]
    if short:
        names = "、".join(f"{ip['designator']}.{ip['number']}"
                          + (f"（{ip['pinName']}）"
                             if ip.get("pinName") and ip["pinName"] != ip["number"] else "")
                          for ip in short[:3])
        # 这几颗脚现在 8mm 内的余量：留下来的同类电容里最近的那颗有多远
        far = []
        for ip in short:
            cand = [dd for d2 in left
                    if (dd := _other_gap(ip["designator"], ip["number"], d2)) is not None]
            if cand:
                far.append(min(cand))
        out["reason"] = (f"{des}（{comp.get('value') or '?'}）是 {names}的「就近」高频去耦。"
                         f"删掉后，{scope} {NEAR_MM:.0f} mm 内一颗高频去耦都不剩"
                         + (f"（最近的同类电容在 {_mm(min(far))} mm 外）" if far else "")
                         + (f"。这条轨上还有 {len(left)} 颗高频去耦，但都不在它门口 —— "
                            "储能电容补不了高频，纹波和瞬态响应会直接变差"
                            if left else
                            "。这条轨上也没有别的高频去耦可以顶 —— 要删就得在它脚边补一颗"))
        out["lostFor"] = [ip["designator"] for ip in short]
    else:
        ip, keep = worst[0]
        out["reason"] = (f"{des}（{comp.get('value') or '?'}）是 {ip['designator']} 附近的"
                         f"就近高频去耦。删掉后 {NEAR_MM:.0f} mm 内还剩 "
                         f"{len(keep)} 颗（最近 {_mm(keep[0][1])} mm），"
                         f"这条轨总共还剩 {len(left)} 颗 —— 够用但你得知道少的是哪一颗")
        out["leftNear"] = [d for d, _ in keep]
    return out
