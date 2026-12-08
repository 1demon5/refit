"""一句话 → 结构化改版意图。

原则：**能推的推，推不出的说清缺什么，绝不猜。**
猜错的代价是工程师照着一份错计划去改板子 —— 比不给建议更糟。

支持的句式（同义都认）：
    "把 U3 换成 TP4056"                      swap   U3 / TP4056
    "U1 从 CH32V203C8T6 换成 GD32E230C8T6"    swap   U1 / GD32E230C8T6
    "帮我把主控换成 GD32F303，别动调试口"        swap   ?  / GD32F303 + 锁定
    "检查一下这块板"                            audit  （只体检，不改）
    "晶振负载电容改到 8pF"                      peripheral
    "删除 SC0603F3900F2BNRH"                  remove （**识别得出，但当前不执行**）

解析不出来就返回 ok=False + missing，由调用方原样转述给用户，
不做"最可能的猜测"。
"""

from __future__ import annotations

import re

# 位号：U1 / U3 / C12 / R5 / J2 / D1（前面不能粘字母数字，后面同理）
RE_DESIGNATOR = re.compile(r"(?<![A-Za-z0-9])([A-Z]{1,2}\d{1,3})(?![A-Za-z0-9])")

# 型号：≥3 字符，全大写，允许连字符与括号后缀，且必须含至少一个数字
RE_PART = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9]{2,}(?:-[A-Z0-9]+)*(?:\([A-Z0-9]+\))?)(?![a-z])")

# 长的写法放前面：'换成' 先于 '换'，否则 tail 会被切成「成 GD32...」
RE_SWAP = re.compile(r"替换成|换成|换为|换掉|换了|替换|代换|换料|换型|国产替代|替代|改用|改成|改为|换")
RE_PERIPH = re.compile(r"负载电容|晶振|晶体|外围|上下拉|分压|去耦|CL\s*值|重算")
# 删除器件：先认出来，再由编排队如实说「暂不做」——
# 假装没看懂比明确拒绝更糟，用户会以为是自己没说清楚。
RE_REMOVE = re.compile(r"删除|删掉|删去|去掉|移除|拿掉|拆掉|不要了|省掉")
RE_AUDIT = re.compile(r"检查|体检|验收|核对|证明|对比|看看|评估|审一?下|审")

# 「别动调试口」→ 落到具体网络
LOCK_WORDS = {
    "调试口": r"(SWD|SWCLK|SWDIO|TMS|TCK|NRST|BOOT)",
    "调试": r"(SWD|SWCLK|SWDIO|TMS|TCK|NRST|BOOT)",
    "晶振": r"(XTAL|OSC|X\d+$)",
    "晶体": r"(XTAL|OSC|X\d+$)",
    "差分": r"(USB|CAN|DP$|DM$|_P$|_N$)",
    "电源": r"(^V\d|^\+|VDD|VCC|VBUS|VBAT)",
    "锁定网络": r".",
}
RE_LOCK_CLAUSE = re.compile(r"(?:别动|不要动|不能动|保持不动|保持|不许动)\s*([A-Za-z0-9_/\-、,，和及与 ]{2,40}|调试口|晶振|晶体|差分|电源)")

# 「主控」这类角色词 —— 位号可交给编排队按引脚数唯一确定，不算猜
ROLE_WORDS = {"主控": "mcu", "单片机": "mcu", "MCU": "mcu", "mcu": "mcu",
              "CPU": "mcu", "芯片": "mcu", "处理器": "mcu"}


def _is_designator(tok: str) -> bool:
    return bool(re.fullmatch(r"[A-Z]{1,2}\d{1,3}", tok))


def find_parts(text: str) -> list[tuple[str, int, int]]:
    """抽出型号，带出现位置。过滤掉位号形态与纯字母词。"""
    out = []
    for m in RE_PART.finditer(text):
        tok = m.group(1)
        if _is_designator(tok):
            continue
        if not any(c.isdigit() for c in tok):
            continue
        out.append((tok, m.start(), m.end()))
    return out


def find_designators(text: str) -> list[str]:
    seen, out = set(), []
    for m in RE_DESIGNATOR.finditer(text):
        tok = m.group(1)
        if tok not in seen:
            seen.add(tok)
            out.append(tok)
    return out


def parse(text: str) -> dict:
    """解析一句话。返回 dict，ok=False 时 missing 说明缺什么。"""
    raw = (text or "").strip()
    res: dict = {
        "raw": raw,
        "ok": False,
        "action": "unknown",
        "designator": None,
        "role": None,
        "target": None,
        "source_hint": None,
        "locks": [],
        "missing": [],
        "hint": "",
    }
    if not raw:
        res["missing"] = ["一句话都没给"]
        res["hint"] = "例如：把 U3 换成 TP4056"
        return res

    parts = find_parts(raw)
    designators = find_designators(raw)

    # 动作判定：删除优先（否则「删掉 U3 换成 xx」会被当成换型），换型其次，外围，最后体检
    swap_verb = RE_SWAP.search(raw)
    remove_verb = RE_REMOVE.search(raw)
    if remove_verb and not swap_verb:
        res["action"] = "remove"
    elif swap_verb:
        res["action"] = "swap"
    elif RE_PERIPH.search(raw):
        res["action"] = "peripheral"
    elif RE_AUDIT.search(raw):
        res["action"] = "audit"
    else:
        res["action"] = "unknown"

    # 目标型号：优先取「换型动词之后」的第一个型号
    if swap_verb:
        tail = raw[swap_verb.end():]
        after = find_parts(tail)
        if after:
            res["target"] = after[0][0]
        # 动词前的型号 → 只是用户顺口报的源型号，用于交叉核对
        head = raw[:swap_verb.start()]
        before = find_parts(head)
        if before:
            res["source_hint"] = before[-1][0]
    else:
        # 没有换型动词：若只有一个型号，按目标理解（如「U3 用 TP4056」）
        # 但「删除 SC0603...」里的型号是被删对象，不能当成换型目标
        if len(parts) == 1 and res["action"] != "remove":
            res["target"] = parts[0][0]
        elif len(parts) == 1:
            res["source_hint"] = parts[0][0]

    if designators:
        # 有多个位号时，取第一个；多余的留给 hint 提示
        res["designator"] = designators[0]
    else:
        for w, role in ROLE_WORDS.items():
            if w in raw:
                res["role"] = role
                break

    # 锁定约束
    for m in RE_LOCK_CLAUSE.finditer(raw):
        tok = m.group(1).strip(" 、,，和及与")
        if tok and tok not in res["locks"]:
            res["locks"].append(tok)

    # 判定完整性
    if res["action"] == "unknown":
        res["missing"].append("没看懂要做什么（换型 / 重算外围 / 只体检）")
        res["hint"] = "例如：把 U3 换成 TP4056"
        return res

    if res["action"] == "remove":
        # 认得出，但不在当前能力范围内 —— 由编排队如实说明，不在这里假装看不懂
        if not res["designator"] and not res["source_hint"]:
            res["missing"].append("要删哪一颗没写（位号或型号）")
            res["hint"] = "例如：删除 U3"
            return res
        res["ok"] = True
        return res

    if res["action"] == "swap":
        if not res["target"]:
            res["missing"].append("换成哪个型号没写")
        if not res["designator"] and not res["role"]:
            res["missing"].append("换哪一颗（位号）没写")

    if res["action"] == "peripheral" and not res["designator"] and not res["role"]:
        res["missing"].append("重算哪个器件的外围没写")

    if res["action"] == "audit" and not res["designator"]:
        # 只体检整板是合法请求
        pass

    res["ok"] = not res["missing"]
    if not res["ok"]:
        res["hint"] = res["hint"] or "例如：把 U3 换成 TP4056"
    return res


def resolve_locks(locks: list[str], nets: list[str]) -> list[str]:
    """把「调试口」这类说法落到工程里真实存在的网络名上。"""
    picked: list[str] = []
    for tok in locks:
        pat = LOCK_WORDS.get(tok)
        if pat is None:
            # 用户直接写了网络名
            cand = [n for n in nets if n == tok]
            if not cand:
                cand = [n for n in nets if tok.upper() in n.upper()]
            picked += cand
        else:
            rx = re.compile(pat, re.I)
            picked += [n for n in nets if rx.search(n)]
    out, seen = [], set()
    for n in picked:
        if n not in seen:
            seen.add(n)
            out.append(n)
    return out


def main(argv=None) -> int:
    import argparse
    import json

    ap = argparse.ArgumentParser(description="把一句话解析成改版意图")
    ap.add_argument("text", nargs="+", help="一句话，例如：把 U3 换成 TP4056")
    a = ap.parse_args(argv)
    r = parse(" ".join(a.text))
    print(json.dumps(r, ensure_ascii=False, indent=1))
    return 0 if r["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
