"""把「改哪些」从一句话里圈成一份确定的集合。

为什么单独一层
--------------
一句话改一颗时，位号就是答案；一句话改一批时，**「一批」才是最危险的部分**。
圈多了，十几颗一起改坏；圈少了，以为改完其实漏了大半。
所以这一层只干一件事：把口语翻成一条**可核对的条件漏斗** ——
每一层都报出「进了多少、出了多少」，最后落成一个位号集合。

它不下判定（GO / HOLD 在 edit.py 与编排队），只负责「圈谁」。

口径
----
1. **显式位号 > 区间 > 按值筛 > 按型号筛 > 按网络筛 > 按类型筛**，
   多条同时出现就取交集，交集为空就说清是哪一条筛空的，不做"宽松回退"。
2. **粗筛必须标出来**。按「所有电容」圈出来的集合，哪怕只有 3 颗，也叫粗筛 ——
   因为它没有一条能让人核对的具体条件（值 / 型号 / 网络）。
   粗筛出来的结果，判定一律不许直接 GO。
3. **认不出的限定词不许沉默**。说了「旁边」「上次那几颗」，落不了地就进 vague，
   原样告诉用户认不出什么，而不是悄悄忽略、给出一个看起来正常的错集合。
"""

from __future__ import annotations

import re

from src.decide import edit as edit_mod

# 类型 → 位号前缀。同一前缀可能左右摇摆（D 既可能是 LED 也可能是普通二极管），
# 那种情况在 rules 里标一句「前缀可能不止一种」，不硬猜。
KIND_PREFIXES: dict[str, list[str]] = {
    "resistor": ["R", "RN", "RV"],
    "capacitor": ["C"],
    "inductor": ["L", "FB"],
    "led": ["LED", "D"],
    "diode": ["D", "DZ"],
    "transistor": ["Q"],
    "button": ["SW"],
    "connector": ["J", "P", "CN"],
}

# 粗筛：只按类型 / 只按「所有」圈，没有任何可核对的具体条件
COARSE = {"all", "kind"}


def _prefix_of(des: str) -> str:
    return re.sub(r"\d+$", "", des or "")


def shrink(dess: list[str], limit: int = 8) -> str:
    """C1, C2, C3, C5, C6 → 「C1–C3、C5–C6」。连号缩起来，人才扫得动。

    超过 limit 段就不再缩，末尾写「等 N 颗」—— 报 256 个连号没有信息量。
    """
    by_pre: dict[str, list[int]] = {}
    for d in dess or []:
        m = re.fullmatch(r"([A-Za-z]+)(\d+)", d or "")
        if m:
            by_pre.setdefault(m.group(1), []).append(int(m.group(2)))

    runs: list[str] = []
    for pre in sorted(by_pre):
        nums = sorted(by_pre[pre])
        i = 0
        while i < len(nums):
            j = i
            while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
                j += 1
            runs.append(f"{pre}{nums[i]}" if i == j else f"{pre}{nums[i]}–{pre}{nums[j]}")
            i = j + 1

    if len(runs) <= limit:
        return "、".join(runs)
    return "、".join(runs[:limit]) + f" 等 {len(dess)} 颗"


def _same_value(a: str, b: str) -> bool:
    """两个值写法不同（100nF / 0.1uF）只要 SI 相等就算同一个。容差 1%。"""
    if not a or not b:
        return False
    if a.replace(" ", "") == b.replace(" ", ""):
        return True
    va = edit_mod.parse_value(a)
    vb = edit_mod.parse_value(b)
    if not va or not vb or not va.get("si") or not vb.get("si"):
        return False
    return abs(va["si"] - vb["si"]) <= max(abs(vb["si"]) * 0.01, 1e-15)


def _cmp_ok(a: float, b: float, op: str) -> bool:
    """按比较符比两个 SI 值。相等仍带 1% 容差 —— 100nF 与 0.1uF 是同一个值。"""
    tol = max(abs(b) * 0.01, 1e-15)
    if op == ">":
        return a > b + tol
    if op == ">=":
        return a >= b - tol
    if op == "<":
        return a < b - tol
    if op == "<=":
        return a <= b + tol
    return abs(a - b) <= tol


def _match_value(comp_value: str, val: dict) -> bool:
    """按值筛。val 里带比较符就按比较符（「大于 10k」不等于「10k」），否则按相等。"""
    op = (val or {}).get("cmp") or "="
    label = (val or {}).get("label") or ""
    if not label:
        return False
    if op == "=":
        return _same_value(comp_value or "", label)
    vc = edit_mod.parse_value(comp_value or "")
    vt = edit_mod.parse_value(label)
    if not vc or not vt or not vc.get("si") or not vt.get("si"):
        return False
    return _cmp_ok(vc["si"], vt["si"], op)


def _pkg_match(fp: str, pkg: dict) -> bool:
    """按封装筛。工程里给的是 footprintName（C0402 / SOT-23-5_L3.0-…）。

    「0603」按子串认；SMD/直插按名字里的贴装方式认。
    认不出封装名就按不匹配 —— 不能因为读不到就把它算进来。
    """
    if not fp:
        return False
    norm = (fp or "").upper().replace("-", "").replace("_", "")
    if pkg.get("code"):
        return pkg["code"].upper().replace("-", "") in norm
    mount = pkg.get("mount")
    # 「贴片」不能靠名字里有没有 SMD 来认 —— 芯片封装（C0402 / R0603）名字里根本没有 SMD，
    # 按「含 SMD」判会把整板 0402 电容全判成非贴片，一句「所有贴片电容」直接筛空。
    # 反过来判更稳：只有明确写了 TH / 通孔 / DIP 的才算插件，其余都是贴片。
    is_th = bool(re.search(r"(^|[-_])TH([-_]|$)", fp.upper())) or "DIP" in norm \
        or "直插" in fp or "通孔" in fp
    if mount == "SMD":
        return not is_th
    if mount == "TH":
        return is_th
    return False


def _has_pin_on(graph: dict, des: str, net) -> bool:
    """这颗器件有没有脚挂在这条（或这几条）网络上。

    net 可以是字符串，也可以是列表 —— 「SCL1、SDA1 上的电阻」是并集语义：
    挂在任意一条上就算圈进来。并集不是猜，是他明确说了两条。
    """
    nets = (graph.get("nets") or {})
    names = [net] if isinstance(net, str) else list(net or [])
    for name in names:
        for m in nets.get(name) or []:
            if m.get("designator") == des:
                return True
    return False


def select(graph: dict, scope: dict, project=None) -> dict:
    """按 scope 圈集合。

    scope = {
        "designators": ["R1", "R2"],     # 显式位号
        "range": ("R", 1, 5),            # R1–R5（只在没有显式位号时用）
        "kind": "capacitor",             # 类型（来自「电容」这类词）
        "value": {"label": "100nF"},     # 按值筛
        "part": "CL05B104KO5NNNC",       # 按型号筛
        "net": "3V3",                    # 按网络筛（挂在这条网络上的）
        "near": "U1",                    # 按邻近筛（贴着这颗器件的）
        "exclude": ["C1"],               # 排除
        "all": True,                     # 句子里有「所有 / 全部 / 都」
    }
    """
    comps = graph.get("components") or {}
    universe = sorted(comps)
    cur: set[str] | None = None
    rules: list[dict] = []
    vague: list[str] = []
    missing: list[str] = []

    def narrow(pred, rtype: str, text: str, note: str = "") -> None:
        nonlocal cur
        base = universe if cur is None else sorted(cur)
        got = {d for d in base if pred(comps[d], d)}
        # 记住「这一层之前还剩谁」：某一层筛空时，能直接告诉他上一步剩下的都是些什么，
        # 比只说一句「筛出 0 颗」有用得多（多半是他记错了这条网络上有电容）。
        rules.append({"type": rtype, "text": text, "hit": len(got), "of": len(base),
                      "note": note, "sample": _des_sorted(got)[:8],
                      "before": _des_sorted(base)[:8]})
        cur = got

    # 1) 显式位号 + 区间：都是「点名」的条件，取并集。
    #    「把 C1 到 C4 再加 C9 都改成 10nF」是同一句话的两半 ——
    #    以前区间那一半被丢了，只改了 C9，结果看着还是成功。
    if scope.get("designators"):
        want = list(dict.fromkeys(scope["designators"]))
        hit = [d for d in want if d in comps]
        miss = [d for d in want if d not in comps]
        missing += miss
        carry = scope.get("carried") or {}
        note = ""
        if carry:
            # 承接来的集合必须写清「从哪一句接的」——不然用户看到 9 颗位号，
            # 不知道这是他自己刚点过的，还是我猜的。
            note = f"承接上一句（{carry.get('text') or ''}，{carry.get('count')} 颗）"
        if miss:
            note = (note + "；" if note else "") + "这些位号工程里没有：" + "、".join(miss)
        rules.append({"type": "explicit",
                      "text": ("上一句的 " + str(len(want)) + " 颗") if carry else "、".join(want),
                      "hit": len(hit), "of": len(want), "note": note,
                      "sample": _des_sorted(hit)[:8], "before": _des_sorted(want)[:8]})
        cur = set(hit)

    # 2) 区间 R1–R5
    if scope.get("range"):
        pre, a, b = scope["range"]
        nums = range(min(a, b), max(a, b) + 1)
        named = [f"{pre}{n}" for n in nums]
        hit = [d for d in named if d in comps]
        miss = [d for d in named if d not in comps]
        missing += miss
        if cur is None:
            merged, base = set(hit), len(named)
            note = ("中间缺号：" + "、".join(miss)) if miss else ""
        else:
            merged = set(cur) | set(hit)
            base = len(set(cur) | set(named))
            note = "与前面的位号合并后"
            if miss:
                note += "；中间缺号：" + "、".join(miss)
        rules.append({"type": "range", "text": f"{pre}{a}–{pre}{b}",
                      "hit": len(merged), "of": base, "note": note,
                      "sample": _des_sorted(merged)[:8], "before": _des_sorted(named)[:8]})
        cur = merged

    # 3) 按值筛
    val = scope.get("value") or {}
    if val.get("label"):
        narrow(lambda c, d: _match_value(c.get("value") or "", val),
               "value", edit_mod.cmp_text(val))

    # 4) 按型号筛
    if scope.get("part"):
        p = scope["part"]
        narrow(lambda c, d: (c.get("manufacturerPart") or "").upper() == p.upper()
               or (c.get("supplierPart") or "").upper() == p.upper(),
               "part", p)

    # 5) 按网络筛（一条或多条并列，并集）
    if scope.get("net"):
        n = scope["net"]
        names = [n] if isinstance(n, str) else list(n)
        exists = [x for x in names if x in (graph.get("nets") or {})]
        if len(exists) == len(names):
            narrow(lambda c, d: _has_pin_on(graph, d, n), "net",
                   "挂在 " + " / ".join(names) + " 上")
        else:
            vague.append("网络 " + "、".join(x for x in names if x not in exists) + " 在板上不存在")

    # 7) 按邻近筛（要 PCB 坐标，读不到就说读不到）
    if scope.get("near"):
        des = scope["near"]
        got, why = _near_parts(project, des)
        if got is None:
            vague.append(f"「贴着 {des}」判不了：{why}")
        else:
            narrow(lambda c, d: d in got, "near", f"贴着 {des}")
            rules[-1]["note"] = f"半径 {NEAR_MM:g} mm（按焊盘外接矩形最近距离算）"

    # 8) 按类型筛（最粗的一层，所以放最后）
    kind = scope.get("kind")
    if kind:
        pres = KIND_PREFIXES.get(kind) or []
        text = edit_mod.KINDS.get(kind, {}).get("label") or kind
        narrow(lambda c, d: _prefix_of(d) in pres, "kind", text,
               note=(f"{'/'.join(pres)} 前缀" if pres else ""))

    # 9) 按封装筛（0603 / 0402 / SMD / 直插）
    # 放在类型之后：封装比类型具体，漏斗应该先宽后窄 ——
    # 顺序反了，一句「0603 封装的电阻」筛空时会说「电阻筛出 0 颗，上一步剩 C14」，
    # 听着像用户记错了器件类型；按类型先过，就会说「0603 封装筛出 0 颗，上一步剩 R1–R9」，
    # 这才是他真正需要知道的事 —— 板上没有 0603 的电阻。
    pkg = scope.get("pkg") or {}
    if pkg.get("code") or pkg.get("mount"):
        narrow(lambda c, d: _pkg_match(c.get("footprintName") or "", pkg),
               "pkg", pkg.get("label") or pkg.get("raw") or "")

    # 10) 排除
    for ex in scope.get("exclude") or []:
        if ex in comps:
            before = cur if cur is not None else set(universe)
            if ex in before:
                cur = set(before) - {ex}
                rules.append({"type": "exclude", "text": ex,
                              "hit": len(cur), "of": len(before), "note": f"剔掉 {ex}"})
            else:
                rules.append({"type": "exclude", "text": ex, "hit": len(cur or []),
                              "of": len(before), "note": f"{ex} 本来就不在候选里，排除没生效"})
        else:
            rules.append({"type": "exclude", "text": ex, "hit": len(cur or []),
                          "of": len(cur or []), "note": f"工程里没有 {ex}，排除无效"})

    targets = sorted(cur or [], key=_des_key)

    # 粗筛判定：一条具体条件都没有，只有类型 / 「所有」
    types = {r["type"] for r in rules}
    broad = bool(targets) and not (types & {"explicit", "range", "value", "part",
                                            "pkg", "net", "near"})
    if broad and ("kind" in types or scope.get("all")):
        # 唯一不算粗筛的例外：板上一共只有一颗，那集合是确定的
        if len(targets) > 1:
            pass
        else:
            broad = False

    # 数量核对：他说「两颗」，圈出来 3 颗 —— 这时候既不能替他挑 2 颗，也不能默默改 3 颗。
    # 交给上层去问「哪两颗」。挑错的那一颗，改完在板子上是看不出来的。
    want_n = scope.get("count")
    mismatch = None
    if want_n and targets and len(targets) != want_n:
        mismatch = {"want": want_n, "got": len(targets), "targets": targets}
    elif want_n and not targets:
        mismatch = {"want": want_n, "got": 0, "targets": []}

    ok = bool(targets)
    return {
        "ok": ok,
        "targets": targets,
        "rules": rules,
        "excluded": list(scope.get("exclude") or []),
        "vague": vague,
        "missing": missing,
        "broad": broad,
        "coarse": bool(scope.get("all")) or broad,
        "countMismatch": mismatch,
        "universe": len(universe),
    }


# ---------------------------------------------------------------- 邻近判定

NEAR_MM = 8.0
# PCB 文件里的坐标单位是 mil（1/1000 英寸），不是 mm。
# 验算：0402 电容焊盘 19.7 × 21.3 → 0.5 × 0.54 mm；LQFP48 引脚焊盘 10.6 × 59.1
# → 0.27 × 1.5 mm，0.5 mm 间距。按 mm 读会差 39 倍，8mm 变成一个不存在的范围。
MIL_PER_MM = 39.3701


def _near_parts(project, des: str) -> tuple[set[str] | None, str]:
    """贴着一颗器件的其它器件（按 PCB 焊盘位置）。

    判据：两个器件所有焊盘外接矩形的**最近曼哈顿距离** < NEAR_MM。
    读不到 PCB 就返回 (None, 原因) —— 交给上层说"判不了"，不退回按网络猜。
    """
    if not project:
        return None, "没给工程路径"
    try:
        from pathlib import Path

        from src.ingest.epcb import project_boards
        boards = project_boards(Path(project))
        if not boards:
            return None, "工程里没有 PCB"
        r_max = NEAR_MM * MIL_PER_MM
        out: set[str] = set()
        for b in boards:
            pins = list((b.get("pins") or {}).values())
            mine = [p for p in pins if p.get("designator") == des]
            if not mine:
                continue
            for p in pins:
                d = p.get("designator") or ""
                if d == des:
                    continue
                for a in mine:
                    dx = max(0.0, abs(a["x"] - p["x"]) - (a.get("w") or 0) / 2 - (p.get("w") or 0) / 2)
                    dy = max(0.0, abs(a["y"] - p["y"]) - (a.get("h") or 0) / 2 - (p.get("h") or 0) / 2)
                    if dx + dy <= r_max:
                        out.add(d)
                        break
        return out, ""
    except Exception as e:  # noqa: BLE001
        return None, f"PCB 读不进来（{str(e).splitlines()[0][:60]}）"


def _des_sorted(dess) -> list[str]:
    return sorted(dess, key=_des_key)


def _des_key(des: str):
    m = re.fullmatch(r"([A-Za-z]+)(\d+)", des or "")
    return (m.group(1), int(m.group(2))) if m else (des or "", 0)
