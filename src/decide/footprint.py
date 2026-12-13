"""封装名比对：**同一个物理封装会被写成好几个名字**。

踩到的实例：工程里 U1 的封装是

    LQFP-48_L7.0-W7.0-P0.50-LS9.0-BL

库里的 CH32V103C8T6 是

    LQFP-48_48P-L7.0-W7.0-P0.50-LS9.0-BL

只多了 `48P` —— 同一个 48 脚 LQFP、7×7 mm、脚距 0.50、跨距 9.0。
按字符串比，封装闸判「封装不同 → 换封装等于重做 PCB」，直接 REFUSE。
这是**假拒绝**：把一个本来能换的型号挡在门外，而且理由看起来还很正当。

所以比对要按**几何字段**来：族 + 脚数 + 体长 L + 体宽 W + 脚距 P + 跨距 LS。
但放宽是有边界的 —— 只要有一边解析不出这几个字段（比如
`USB-C-SMD_TYPE-C-16PIN-2MD-073` 这种没有 L/W/P/LS 的），就退回**字符串全等**，
宁可错拒也不许错放：错放的代价是把线剪了才发现封装不一样。
"""

from __future__ import annotations

import re

_NUM = r"([0-9]+(?:\.[0-9]+)?)"
_KV = re.compile(r"^(L|W|P|LS)" + _NUM + r"$")
_PIN_REPEAT = re.compile(r"^([0-9]+)P$")


def parse(name: str) -> dict | None:
    """拆封装名。拆不全就返回 None —— 调用方据此退回字符串比对。

    形如 `LQFP-48_L7.0-W7.0-P0.50-LS9.0-BL`：头是「族-脚数」，尾巴用 `-` 分字段。
    也有 `LQFP-48_48P-L7.0-…` 这种把脚数又写一遍的，`48P` 认出来就丢掉。
    """
    if not name:
        return None
    up = name.strip().upper()
    head, _, tail = up.partition("_")
    if not tail:
        return None
    hp = head.split("-")
    # 族名本身可能带数字（`SOT-23-5`），所以取**最后一段**当脚数，前面整段当族名。
    # `USB-C-SMD` 这种最后一段不是数字，就判不了、退回字符串比对。
    if len(hp) < 2 or not hp[-1].isdigit():
        return None
    out: dict = {"family": "-".join(hp[:-1]), "pins": int(hp[-1]), "flags": set()}
    seen_pin_repeat = False
    for seg in re.split(r"[-_]", tail):
        if not seg:
            continue
        m = _KV.match(seg)
        if m:
            out[m.group(1)] = float(m.group(2))
            continue
        m = _PIN_REPEAT.match(seg)
        # `48P` 只是把脚数又写了一遍；数字和真脚数一致才认，否则当未知标记
        if m and int(m.group(1)) == out["pins"] and not seen_pin_repeat:
            seen_pin_repeat = True
            continue
        out["flags"].add(seg)
    if not all(k in out for k in ("L", "W", "P", "LS")):
        return None
    return out


def same(a: str, b: str) -> bool:
    """两个封装名是否指同一个物理封装。"""
    if (a or "").strip() == (b or "").strip():
        return True
    pa, pb = parse(a), parse(b)
    if not pa or not pb:
        return False
    for k in ("family", "pins", "L", "W", "P", "LS"):
        if pa[k] != pb[k]:
            return False
    # 分不清含义的尾巴（BL / TL / SMD …）也要一致，不拿"应该一样"去赌
    return pa["flags"] == pb["flags"]


def describe(a: str, b: str) -> str:
    """解释为什么不相等 —— 报错时不能只说"不同"。"""
    if same(a, b):
        return "同一个封装" if (a or "").strip() == (b or "").strip() \
            else "同一个封装的两种写法"
    pa, pb = parse(a), parse(b)
    if not pa or not pb:
        return "名字对不上，且有一边解析不出几何字段，只能按字符串判"
    diff = [f"{k} {pa[k]} ≠ {pb[k]}" for k in ("family", "pins", "L", "W", "P", "LS")
            if pa[k] != pb[k]]
    if not diff:
        diff.append("结尾标记 " + "/".join(sorted(pa["flags"])) + " ≠ "
                    + "/".join(sorted(pb["flags"])))
    return "；".join(diff)
