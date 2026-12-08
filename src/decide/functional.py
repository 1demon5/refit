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

from .edit import _prefix_of, is_gnd, is_rail, parse_value

# ---------------------------------------------------------------------------
# Type-C CC 下拉：USB Type-C 规范 4.5.1.2.3 的 sink Rd
# ---------------------------------------------------------------------------
# 网络名 + 连接器型号 + 值，三个条件都在工程里，完全可以自动识别。
CC_NET_NAMES = {"CC1", "CC2", "CC_1", "CC_2", "CC", "CC1_N", "CC2_N"}
CC_SI = 5100.0            # 5.1k
CC_TOL = 0.10             # ±10%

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


def function_loss(graph: dict, des: str, action: str = "remove") -> list[dict]:
    """删 / 改一颗挂在功能网络上的器件，会丢哪块功能。

    网络成员数 ≥2 不代表没事 —— 复位按键删了，NRST 还剩 3 个成员，
    结果表会写"仍成立"，可板子没法复位了。

    **只对功能本体强制 HOLD**（按键 = SW、晶振 = Y、连接器 = J）：
    挂在 NRST 上的上拉电阻删了确实有影响，但多数 MCU 内部自带上拉，
    和「复位按键丢失」不是一个量级 —— 那一类只提示，不逼停。
    """
    out: list[dict] = []
    pre = _prefix_of(des)
    comp = (graph.get("components") or {}).get(des) or {}
    hard = pre in FUNCTION_PART_HINT
    pins = [p for p in (graph.get("pins") or {}).values() if p.get("designator") == des]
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
        else:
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


def decoupling_loss(graph: dict, des: str, project=None) -> dict | None:
    """删掉一颗去耦电容：哪颗 IC 的电源脚附近少了高频去耦。

    以前只查「这条轨上还有没有 ≥100nF」，22uF 大电容会把高频去耦的缺失完全掩盖 ——
    5V 上还有 22uF，删掉 100nF 就"不触发"，可 U4 输入附近只剩大电容了。
    所以这里按**就近**判：找出它原来挂在哪个电源轨，那条轨上还有几颗小容值高频去耦。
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
    for d2, c2 in (graph.get("components") or {}).items():
        if d2 == des or _prefix_of(d2) != "C":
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

    return {
        "kind": "decoupling_removed",
        "net": rail,
        "designator": des,
        "value": comp.get("value") or "",
        "level": "HOLD",
        "hf_left": left,
        "reason": (f"{des}（{comp.get('value') or '?'}）是 {rail} 上的高频去耦。"
                   f"删掉后这条轨上还剩 {len(left)} 颗高频去耦"
                   + ("（" + "、".join(left[:5]) + "）" if left else "，一颗不剩")
                   + f"，但大电容（22µF 这类）管不了高频 —— {rail} 上的 IC 输入附近"
                     "可能只剩储能电容，纹波和瞬态响应会变差"),
    }
