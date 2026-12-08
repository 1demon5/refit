"""一句话 → 结构化改版意图。

原则：**能推的推，推不出的说清缺什么，绝不猜。**
猜错的代价是工程师照着一份错计划去改板子 —— 比不给建议更糟。

增删改查四种动作都认（同义都认）：
    "把 U3 换成 TP4056"                      swap    U3 / TP4056
    "U1 从 CH32V203C8T6 换成 GD32E230C8T6"    swap    U1 / GD32E230C8T6
    "帮我把主控换成 GD32F303，别动调试口"        swap    ?  / GD32F303 + 锁定
    "把 R5 改成 10k"                          revalue R5 / 10k（只改值，不换封装）
    "删除 U3" / "把 C12 去掉"                  remove  U3
    "在 U1 的 PA0 上加一个 10k 上拉电阻到 3V3"   add     电阻 10kΩ，接入点 KEY + 3V3
    "查一下 U1" / "KEY 上挂了哪些器件"           query   位号或网络
    "检查一下这块板"                            audit  （只体检，不改）

解析不出来就返回 ok=False + missing，由调用方原样转述给用户，
不做"最可能的猜测"。
"""

from __future__ import annotations

import re

from src.decide import edit as edit_mod

# 位号：U1 / U3 / C12 / R5 / J2 / D1 / LED5 / SW1 / TP2
# 前缀限 1~3 个字母：够 LED / SW / TP / FB / RN，又不至于把 STM32 当成位号
RE_DESIGNATOR = re.compile(r"(?<![A-Za-z0-9])([A-Z]{1,3}\d{1,3})(?![A-Za-z0-9])")

# 型号：≥3 字符，全大写，允许连字符与括号后缀，且必须含至少一个数字
RE_PART = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9]{2,}(?:-[A-Z0-9]+)*(?:\([A-Z0-9]+\))?)(?![a-z])")

# 料号常常以数字开头（0402WGF1002TCE），严格式认不出来，换型尾部再兜一次
RE_PART_LOOSE = re.compile(r"(?<![A-Za-z0-9])([A-Z0-9][A-Z0-9]{5,}(?:-[A-Z0-9]+)*)(?![A-Za-z0-9])")

# 长的写法放前面：'换成' 先于 '换'，否则 tail 会被切成「成 GD32...」
RE_SWAP = re.compile(r"替换成|换成|换为|换掉|换了|替换|代换|换料|换型|国产替代|替代|改用|改成|改为|换")
RE_PERIPH = re.compile(r"负载电容|晶振|晶体|外围|上下拉|分压|去耦|CL\s*值|重算")
# 删除器件
RE_REMOVE = re.compile(r"删除|删掉|删去|去掉|移除|拿掉|拆掉|不要了|省掉|干掉")
# 增加器件
RE_ADD = re.compile(r"增加|新增|添加|加上|加一个|加个|加一颗|补一个|补个|外挂|再串|再并|串一个|并一个")
# 查询连接关系：'查' 不能吃掉 '检查'，也不能让「检查一下」被当成查询
RE_QUERY = re.compile(r"(?<![检审抽])(?:查一下|查查|查一查|查)"
                      r"|看一下|看下|接哪|连到哪|接到哪|连在|连接关系|"
                      r"哪些器件|什么网络|挂在|挂了|挂到")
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
    return bool(re.fullmatch(r"[A-Z]{1,3}\d{1,3}", tok))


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


def find_loose_part(text: str) -> str | None:
    """换型句尾兜一次：认「以数字开头的料号」这类严格式漏掉的写法。"""
    for m in RE_PART_LOOSE.finditer(text):
        tok = m.group(1)
        if _is_designator(tok):
            continue
        if any(c.isdigit() for c in tok) and any(c.isalpha() for c in tok):
            return tok
    return None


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
        "kind": None,
        "value": None,
        "valueLabel": None,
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

    # 动作判定次序：删 / 增 先认（它们会和「换」的动词撞），再换型，再改值，最后体检
    swap_verb = RE_SWAP.search(raw)
    remove_verb = RE_REMOVE.search(raw)
    add_verb = RE_ADD.search(raw)
    if remove_verb and not swap_verb:
        res["action"] = "remove"
    elif add_verb and not swap_verb:
        res["action"] = "add"
    elif swap_verb:
        res["action"] = "swap"
    elif RE_QUERY.search(raw):
        res["action"] = "query"
    elif RE_PERIPH.search(raw):
        res["action"] = "peripheral"
    elif RE_AUDIT.search(raw):
        res["action"] = "audit"
    else:
        res["action"] = "unknown"

    # 机型 / 值：增器件和改值都要用。句子里没写类型时，位号前缀就是线索（R5 → 电阻）
    kind = edit_mod.kind_of(raw)
    if kind is None and designators:
        kind = edit_mod.kind_from_designator(designators[0])
    val = edit_mod.parse_value(raw, kind)
    res["kind"] = kind
    res["value"] = val
    res["valueLabel"] = (val or {}).get("label")

    # 目标型号：优先取「换型动词之后」的第一个型号
    if swap_verb:
        tail = raw[swap_verb.end():]
        after = find_parts(tail)
        if after:
            res["target"] = after[0][0]
        else:
            # 「换成 0402WGF1002TCE」这种以数字开头的料号，严格式认不出来
            loose = find_loose_part(tail)
            if loose:
                res["target"] = loose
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

    # 换了动词但只给了值没给型号 → 这是改值，不是换型
    if res["action"] == "swap" and not res["target"] and val:
        res["action"] = "revalue"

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
        res["missing"].append("没看懂要做什么（换型 / 改值 / 增删 / 查连接 / 只体检）")
        res["hint"] = "例如：把 U3 换成 TP4056"
        return res

    if res["action"] == "remove":
        if not res["designator"] and not res["source_hint"]:
            res["missing"].append("要删哪一颗没写（位号或型号）")
            res["hint"] = "例如：删除 U3"
            return res
        res["ok"] = True
        return res

    if res["action"] == "add":
        if not res["kind"]:
            res["missing"].append("要加什么器件没写（电阻 / 电容 / LED / 二极管 / 三极管 / 按键）")
            res["hint"] = "例如：在 U1 的 PA0 上加一个 10k 上拉电阻到 3V3"
            return res
        # 接入点要在工程网络表里才认，交给编排队（这里看不到工程）
        res["ok"] = True
        return res

    if res["action"] == "query":
        # 位号或网络名有一个就行，由编排队去对工程
        res["ok"] = True
        return res

    if res["action"] == "revalue":
        if not res["designator"]:
            res["missing"].append("改哪一颗没写（位号）")
        if not res["value"]:
            res["missing"].append("改成多少没写（例如 10k / 100nF）")
        res["ok"] = not res["missing"]
        res["hint"] = res["hint"] or "例如：把 R5 改成 10k"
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
