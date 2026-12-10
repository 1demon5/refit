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
RE_SWAP = re.compile(r"替换成|换成|换为|换掉|换了|替换|代换|换料|换型|国产替代|替代|改用"
                     r"|改成|改为|统一成|统一为|统一到|统一改|换")
RE_PERIPH = re.compile(r"负载电容|晶振|晶体|外围|上下拉|分压|去耦|CL\s*值|重算")
# 删除器件
RE_REMOVE = re.compile(r"删除|删掉|删去|删了|删|清掉|去掉|移除|拿掉|拆掉|不要了|省掉|干掉")
# 增加器件
RE_ADD = re.compile(r"增加|新增|添加|加上|加一个|加个|加一颗|补一个|补个|外挂|再串|再并|串一个|并一个"
                    r"|加\s*(?:\d+|[一二两三四五六七八九十])\s*[颗个只片]")
# 查询连接关系：'查' 不能吃掉 '检查'，也不能让「检查一下」被当成查询
RE_QUERY = re.compile(r"(?<![检审抽])(?:查一下|查查|查一查|查)"
                      r"|看一下|看下|接哪|连到哪|接到哪|连在|连接关系|"
                      r"哪些器件|什么网络|挂在|挂了|挂到")
RE_AUDIT = re.compile(r"检查|体检|验收|核对|证明|对比|看看|评估|审一?下|审")
# 频率：晶振这类器件，「换成 16MHz」说的不是型号，是另一种规格。
# 只认带明确单位的写法（MHz/kHz/GHz/Hz）—— 光写「M」会和阻值、料号撞。
RE_FREQ = re.compile(r"(\d+(?:\.\d+)?)\s*(GHz|MHz|kHz|Hz)\b", re.I)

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

# ---------------------------------------------------------------- 批量表达
#
# 「改一批」和「改一颗」在语言上只差一两个字，但后果差一个数量级。
# 所以这里把「一句话圈一批」的所有常见说法拆成可核对的零件，
# 由 selector.py 拿去落到具体位号。拆不出来就说清拆不出来，不代替用户决定范围。

# 「都 / 全部 / 所有」—— 有没有这些词，决定了这是不是一次批量
# 「全给我 / 都给我 / 一律 / 统统」是同一件事的口语强调。少收一个，
# 一句「把 100nF 电容全给我换成 1uF」就会被读成「没说改哪一颗」——用户会觉得莫名其妙。
RE_BATCH_WORD = re.compile(
    r"都|全部|所有|每一?颗|每一个|各个|批量|通通|统统|挨个|逐个"
    r"|一律|全给我|都给我|给我改|全(?![部板检])")
# 「所有 / 全部 / 整板」—— 粗筛标志：范围大且没有具体条件
RE_ALL = re.compile(r"所有|全部|全板|整板|一切")
# 「这几颗 / 那些」—— 指代，没有前文就对不上，必须问
RE_ANAPHORA = re.compile(r"这几颗|这几个|这些|那些|那几颗|那几个|上次的|刚才那|前面那")
# 连号区间：R1-R5 / R1~R5 / R1 到 R5
RE_RANGE = re.compile(
    r"(?<![A-Za-z0-9])([A-Z]{1,3})(\d{1,3})\s*(?:-|~|～|—|到|至)\s*(?:[A-Z]{1,3})?\s*(\d{1,3})(?![A-Za-z0-9])")
# 排除：除了 C1 / 除 C1 外 / 不含 C1 / 排除 C1
# 「删」字后面那个「除」是动词的一部分（删除），不是排除 —— 必须挡掉，
# 否则一句「删除 R1、R2、R3」会被读成「把这三颗排除掉」。
RE_EXCLUDE = re.compile(r"(?:(?<!删)除了?|不含|不包括)\s*([^，。；,;\n]{1,24})")
# 数量：4 颗 / 三颗 / 两颗
RE_COUNT = re.compile(r"(\d+|[一二两三四五六七八九十])\s*(?:颗|个|只|片)")
CN_NUM = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
          "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
# 邻近限定：U1 旁边的电容。按 PCB 焊盘距离判，不按网络猜
RE_NEAR = re.compile(r"旁边|周边|周围|附近|贴着|靠近|边上")
# 网络限定：「3V3 上的」「挂在 GND 上的」
RE_NET_SCOPE = re.compile(r"(?:挂在|接在|连着|位于)\s*([A-Za-z0-9_+./-]{2,24})\s*上"
                          r"|([A-Za-z0-9_+./-]{2,24})\s*上的")
# 并列两条以上网络：「SCL1、SDA1 上的电阻」。RE_NET_SCOPE 只抓得到紧挨着「上的」那一个，
# 前一个会被 find_designators 当成位号 —— 所以并列这一形态必须单独认。
# 分隔符只认顿号/逗号和连词：「C1、C2 都改成」后面不是「上的」，不会误命中。
RE_NET_LIST = re.compile(r"([A-Za-z0-9_+./-]{2,24}(?:\s*[、,，和及与]\s*[A-Za-z0-9_+./-]{2,24})+)\s*上")
# 封装限定：「0603 封装的电阻」「所有 0402 的电容」「贴片的」
# 以前这类词被静默丢掉，一句「0603 封装的电阻都换成 10k」会退化成「按类型」粗筛 ——
# 虽然还是 HOLD，但用户明明给了条件，界面却说他没给，等于否定了他的输入。
RE_PKG = re.compile(
    r"(?<![A-Za-z0-9])(0201|0402|0603|0805|1206|1210|1812|2010|2512"
    r"|SOT-?23|SOD-?123|SOD-?323|QFN-?\d*|DFN-?\d*|SOIC-?\d*|SOP-?\d*"
    r"|TSSOP-?\d*|LQFP-?\d*|QFP-?\d*|DIP-?\d*)(?![A-Za-z0-9])", re.I)
RE_PKG_KIND = re.compile(r"贴片|表贴|SMD|插件|直插|通孔|THT", re.I)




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


def find_designators(text: str, skip: list[tuple[int, int]] | None = None) -> list[str]:
    """抽位号。skip 里的区间不算 —— 「除了 C1」里的 C1 是排除项，不是待改项。

    「的 / 之」后面的不算：那是脚名不是位号。
    「在 U1 的 PA0 上加个电阻」里 PA0 长得完全像位号（PA + 0），
    当成第二个位号就会把一句加器件读成「批量加」，判定全歪。

    **「上」不能进这个跳过集**：「这几颗再加上 C10」里的 C10 就在「上」后面，
    跳过它等于把用户刚说要加的那颗丢掉，而且不报错 —— 承接句里最隐蔽的一种静默丢字。
    「3V3 上的电容」那种写法自带「的」，靠「的」就够了。
    """
    skip = skip or []
    seen, out = set(), []
    for m in RE_DESIGNATOR.finditer(text):
        if any(a <= m.start() < b for a, b in skip):
            continue
        if re.search(r"[的之]\s*$", text[:m.start()]):
            continue
        tok = m.group(1)
        if tok not in seen:
            seen.add(tok)
            out.append(tok)
    return out


def find_range(text: str) -> tuple[str, int, int, tuple[int, int]] | None:
    """认连号区间 R1–R5。返回 (前缀, 起, 止, 位置)。"""
    m = RE_RANGE.search(text or "")
    if not m:
        return None
    a, b = int(m.group(2)), int(m.group(3))
    if a == b:
        return None
    return m.group(1), a, b, (m.start(), m.end())


def parse_count(text: str) -> int | None:
    """「4 颗」「三颗」「两颗」→ 数量。认不出返回 None。"""
    m = RE_COUNT.search(text or "")
    if not m:
        return None
    tok = m.group(1)
    if tok.isdigit():
        return int(tok)
    return CN_NUM.get(tok)


def _parse_pkg(text: str) -> dict | None:
    """封装限定：「0603 封装的电阻」「所有 0402 的电容」「贴片的」「直插的」。

    具体型号（0603）优先于贴装方式（SMD）—— 说了 0603 就已经包含贴片了。
    """
    t = text or ""
    m = RE_PKG.search(t)
    if m:
        code = m.group(1).upper().replace("-", "")
        return {"code": code, "raw": m.group(0), "label": f"{code} 封装"}
    k = RE_PKG_KIND.search(t)
    if k:
        w = k.group(0)
        mount = "SMD" if re.search(r"贴片|表贴|SMD", w, re.I) else "TH"
        return {"mount": mount, "raw": w, "label": "贴片封装" if mount == "SMD" else "插件封装"}
    return None


def _all_values(text: str) -> list[dict]:
    """句子里所有像「值」的片段，带位置。**按出现顺序**，不合并、不去重。

    为什么要全部而不是第一个：一句「把 100nF 都改成 1uF」里有两个值，
    前面那个是**筛选条件**，后面那个才是**目标值**。取错了就会把 9 颗电容
    「改成它现在就是的值」，看起来成功，实际什么都没改。
    """
    out: list[dict] = []
    for m in edit_mod.RE_VALUE_INFIX.finditer(text or ""):
        num = float(f"{m.group(1)}.{m.group(3)}")
        pre = m.group(2)
        si = num * edit_mod.MULT.get(pre, 1.0)
        op, word, pos = edit_mod.parse_cmp(text or "", m.start(), m.end())
        out.append({"raw": m.group(0), "si": si, "num": num, "prefix": pre,
                    "suffix": "", "start": m.start(), "end": m.end(),
                    "cmp": op, "cmpWord": word, "cmpPos": pos})
    for m in edit_mod.RE_VALUE.finditer(text or ""):
        num, pre, suf = m.group(1), m.group(2) or "", m.group(3) or ""
        if not pre and not suf:
            continue
        mult = edit_mod.MULT.get(pre or suf)
        if mult is None:
            continue
        if any(not (m.end() <= v["start"] or m.start() >= v["end"]) for v in out):
            continue                      # 和 4k7 那种写法重叠了
        op, word, pos = edit_mod.parse_cmp(text or "", m.start(), m.end())
        out.append({"raw": m.group(0).strip(), "si": float(num) * mult, "num": float(num),
                    "prefix": pre, "suffix": suf, "start": m.start(), "end": m.end(),
                    "cmp": op, "cmpWord": word, "cmpPos": pos})
    out.sort(key=lambda v: v["start"])
    return out



def parse(text: str) -> dict:
    """解析一句话。返回 dict，ok=False 时 missing 说明缺什么。"""
    raw = (text or "").strip()
    res: dict = {
        "raw": raw,
        "ok": False,
        "action": "unknown",
        "designator": None,
        "designators": [],
        "role": None,
        "target": None,
        "source_hint": None,
        "kind": None,
        "kindFrom": "",
        "value": None,
        "valueLabel": None,
        "filterValue": None,
        "batch": False,
        "count": None,
        "exclude": [],
        "anaphora": False,
        "scope": {},
        "locks": [],
        "missing": [],
        "hint": "",
    }
    if not raw:
        res["missing"] = ["一句话都没给"]
        res["hint"] = "例如：把 U3 换成 TP4056"
        return res

    # 排除项先认：「除了 C1」里的 C1 是排除，不是要改的目标。
    # 不先剔掉，一句「除了 C1，100nF 都改成 1uF」会把 C1 也算进待改清单。
    excl: list[str] = []
    excl_spans: list[tuple[int, int]] = []
    for m in RE_EXCLUDE.finditer(raw):
        excl_spans.append((m.start(), m.end()))
        excl += find_designators(m.group(1))

    rng = find_range(raw)
    skip = list(excl_spans) + ([rng[3]] if rng else [])
    parts = find_parts(raw)
    designators = find_designators(raw, skip)

    # 动作判定次序：删 / 增 先认（它们会和「换」的动词撞），再换型，再改值，最后体检
    swap_verb = RE_SWAP.search(raw)
    remove_verb = RE_REMOVE.search(raw)
    add_verb = RE_ADD.search(raw)
    verb = None
    if remove_verb and not swap_verb:
        res["action"], verb = "remove", remove_verb
    elif add_verb and not swap_verb:
        res["action"], verb = "add", add_verb
    elif swap_verb:
        res["action"], verb = "swap", swap_verb
    elif RE_QUERY.search(raw):
        res["action"], verb = "query", RE_QUERY.search(raw)
    elif RE_PERIPH.search(raw):
        res["action"], verb = "peripheral", RE_PERIPH.search(raw)
    elif RE_AUDIT.search(raw):
        res["action"], verb = "audit", RE_AUDIT.search(raw)
    else:
        res["action"] = "unknown"

    # 机型：句子里写明的类型词优先；没写就看位号前缀（R5 → 电阻）
    kind_word = edit_mod.kind_of(raw)
    kind = kind_word
    kind_from = "词" if kind_word else ""
    if kind is None and designators:
        kind = edit_mod.kind_from_designator(designators[0])
        kind_from = f"位号 {designators[0]}"
    if kind is None and rng:
        kind = edit_mod.kind_from_designator(rng[0] + "1")
        kind_from = f"位号 {rng[0]}1"
    # 只报了值（「加个 100nF」「加个 10k」）：按单位推类型，并记下来由让人能纠错
    if kind is None and res["action"] == "add":
        v_guess = edit_mod.parse_value(raw)
        kind = edit_mod.kind_from_value(v_guess)
        kind_from = f"值 {v_guess['raw']}" if kind and v_guess else ""
    res["kind"] = kind
    res["kindFrom"] = kind_from

    # 值：**动词前的是筛选条件，动词后的是目标值**。
    # 一句「把 100nF 都改成 1uF」里两个值都在，取错就会「改成它本来就是的值」——
    # 界面显示成功，实际一颗没改。这是批量改值最容易犯又最不容易发现的错。
    vals = _all_values(raw)
    target_val = filter_val = None
    if res["action"] in ("swap", "revalue") and verb:
        after = [v for v in vals if v["start"] >= verb.end()]
        before = [v for v in vals if v["end"] <= verb.start()]
        target_val = after[0] if after else None
        filter_val = before[-1] if before else None
    elif res["action"] == "add":
        target_val = vals[0] if vals else None
    else:
        filter_val = vals[-1] if vals else None

    if target_val:
        target_val = edit_mod.label_value(target_val, kind)
    if filter_val:
        filter_val = edit_mod.label_value(filter_val, kind)
    res["value"] = target_val
    res["valueLabel"] = (target_val or {}).get("label")
    res["filterValue"] = filter_val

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
    if res["action"] == "swap" and not res["target"] and target_val:
        res["action"] = "revalue"

    # 「把 Y1 换成 16MHz」：目标写的是**频率**，不是型号。
    # 以前它落到「换成哪个型号没写」—— 用户明明说清了（改成 16MHz），
    # 是我们的解析器只认型号不认规格，反而显得它没听懂。
    if res["action"] == "swap" and not res["target"] and swap_verb:
        fm = RE_FREQ.search(raw[swap_verb.end():])
        if fm:
            unit = fm.group(2).lower().replace("hz", "")
            mult = {"g": 1e9, "m": 1e6, "k": 1e3, "": 1.0}[unit]
            res["freq"] = {"num": float(fm.group(1)),
                           "si": float(fm.group(1)) * mult,
                           "label": fm.group(0).strip(),
                           "start": fm.start(0) + swap_verb.end(),
                           "end": fm.end(0) + swap_verb.end()}

    # ---- 批量：一句话改一批，是这一层最危险的判断，所以判据写死 ----
    nm = RE_NET_SCOPE.search(raw)
    net_raw = (nm.group(1) or nm.group(2)) if nm else None
    # 网络名和位号长得一模一样（SDA1 / SCL1 全像位号），所以顺序很重要：
    # 先把「…上的」那一段里的名字抓出来定为网络，再把它们从待改位号里剔除。
    # 不剔的话「把挂在 SDA1 上的电阻改成 3.3k」会被当成「改 SDA1 这颗器件」，
    # 报「工程里没有位号 SDA1」—— 他说的是网络，不是器件。
    nl = RE_NET_LIST.search(raw)
    if nl:
        net_raws = [t.strip() for t in re.split(r"[、,，和及与]", nl.group(1)) if t.strip()]
    elif net_raw:
        net_raws = [net_raw]
    else:
        net_raws = []
    if net_raws:
        low = {t.casefold() for t in net_raws}
        kept = [d for d in designators if d.casefold() not in low]
        if len(kept) != len(designators):
            designators = kept
            res["designators"] = list(designators)
            res["designator"] = designators[0] if designators else None
    n_des = len(designators)
    count = parse_count(raw)
    batch_word = bool(RE_BATCH_WORD.search(raw))
    anaphora = bool(RE_ANAPHORA.search(raw))
    near_m = RE_NEAR.search(raw)
    pkg = _parse_pkg(raw)
    # 「类型 + 值」本身就是一条能核对的条件，不必非等一个「都」字。
    # 硬件工程师写「10k 电阻改成 4.7k」是常态，缺个「把」和「都」不代表他没给范围；
    # 这里不认，就会回一句「改哪些没写」，而他明明写得很清楚。
    cond_without_word = bool(kind_word) and bool(filter_val or pkg or net_raws)
    if res["action"] == "add":
        # 新增的「几颗」只由数量词决定。句子里出现的位号是**接入点**（U1 的 PA0），
        # 不是待改对象，不能拿它当批量信号。
        is_batch = (count or 0) > 1
    else:
        is_batch = bool(
            n_des >= 2
            or rng
            or (count or 0) > 1
            or (bool(near_m) and bool(kind_word))
            or (not n_des and cond_without_word)
            or (batch_word and not n_des and (kind_word or filter_val))
            # 「这几颗都改成 1uF」：一个具体条件都没有，但「这几颗」本身就是范围
            # （指代上一批）。不认它，就会回「改哪些没写」——而他上一句刚说完。
            or (anaphora and batch_word)
        )
    res["batch"] = is_batch
    res["count"] = count
    res["exclude"] = excl
    res["anaphora"] = anaphora

    scope = {
        "designators": designators or None,
        "range": (rng[0], rng[1], rng[2]) if rng else None,
        "kind": None,
        "value": filter_val,
        "part": None,
        "net": None,
        "near": None,
        "pkg": pkg,
        "count": count if res["action"] != "add" else None,
        "exclude": excl,
        "all": bool(RE_ALL.search(raw)),
    }
    # 「U1 旁边的」：U1 是参照点，不是待改对象 —— 先把它从待改清单里摘出来，
    # 再按「类型」补上筛选条件。顺序反了就会把 U1 当成待改目标（它根本不是电容）。
    near_ref = None
    if near_m and designators:
        near_ref = designators[0]
        scope["designators"] = None
        scope["near"] = near_ref
        designators = []
        res["designators"] = []
        res["designator"] = None
    if is_batch and kind_word and not designators:
        scope["kind"] = kind_word
    if net_raws:
        scope["netRaw"] = net_raws[0]
        scope["netRawAll"] = net_raws
    # 只报了型号没报位号：型号在板上常有多颗（4 颗 4.7k 都是同一个料号），
    # 所以这天然是「按型号圈一批」，圈出来几颗由 selector 数，不由我们猜。
    if not designators and not rng and len(parts) == 1 \
            and res["action"] in ("remove", "query", "revalue"):
        scope["part"] = parts[0][0]
        if res["action"] != "query":
            is_batch = True
            res["batch"] = True
    res["scope"] = scope

    if designators:
        # 单个改版取第一个；批量时全部留给 selector
        res["designator"] = designators[0]
        res["designators"] = list(designators)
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

    # 指代没有前文：「这几颗」对不上具体位号，问，不替用户圈范围
    if is_batch and anaphora and not designators and not rng \
            and not filter_val and not scope.get("near"):
        res["missing"].append("「这几颗」指哪几颗没说清 —— 我这里是单句独立解析，"
                              "看不到你上一句圈的范围，请直接报位号")
        cand = kind_word or res["kind"]
        res["hint"] = (f"例如：把 C3、C5、C7 都改成 100nF" if cand != "capacitor"
                       else "例如：把 100nF 的电容都改成 1uF")
        return res

    if res["action"] == "remove":
        if not (designators or rng or scope["kind"] or filter_val
                or scope.get("part") or scope.get("near")):
            res["missing"].append("要删哪些没写（位号 / 连号区间 / 「所有 100nF 电容」这类条件）")
            res["hint"] = "例如：删除 R1、R2、R3　或　删除所有 100nF 电容"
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
        if not target_val:
            res["missing"].append("改成多少没写（例如 10k / 100nF）")
        if not (designators or rng or scope["kind"] or filter_val
                or scope.get("near") or scope.get("netRaw")):
            res["missing"].append("改哪些没写（位号 / 区间 / 「所有 100nF 电容」这类条件）")
        res["ok"] = not res["missing"]
        res["hint"] = res["hint"] or "例如：把 R5 改成 10k　或　把 100nF 的电容都改成 1uF"
        return res

    if res["action"] == "swap":
        # 给了频率（16MHz）就不算「型号没写」：那是另一种合法说法，
        # 由 pipeline 按「换时钟」判 HOLD，而不是在门口把话退回去
        if not res["target"] and not res.get("freq"):
            res["missing"].append("换成哪个型号没写")
        if not designators and not res["role"] and res["batch"]:
            res["missing"].append("批量换型要逐颗确认引脚映射，请先指明单颗位号")
        elif not designators and not res["role"]:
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


def augment(res: dict, text: str, graph: dict | None = None) -> dict:
    """正则认不出动作时，让模型补一次意图 —— 补完仍要过工程校验。

    为什么只在 `action == "unknown"` 时补：正则认得出的时候，模型的每一次改写
    都是纯粹的回归风险。它只在正则的**空白处**上手。

    三道闸（缺一不可）：
      1. 默认关闭：`REFIT_LLM_INTENT != 1` 时直接返回，不联网；
      2. 模型给的位号必须在工程里真实存在 —— 有一个对不上就整句不采信；
      3. 采信时只写 intent 的字段（action / designators / target / value），
         判定字段（verdict / violations / blocked）根本不在这条链路上。

    无论采信与否，都在 `res["llmNote"]` 里留下这次尝试的结果，给界面和日志看。
    """
    if res.get("action") != "unknown":
        return res
    try:
        from src.agent import llm
    except Exception:                                   # noqa: BLE001
        return res
    got, note = llm.parse_intent(text)
    res["llmNote"] = note
    if not got:
        return res

    comps = set((graph or {}).get("components") or {})
    designators = list(got.get("designators") or [])
    if comps:
        unknown = [d for d in designators if d not in comps]
        if unknown:
            # 模型编了一个工程里没有的位号：整句不采信，让下面回 NEED_INFO。
            res["llmNote"] = f"位号不在工程里：{'、'.join(unknown)}（不采信）"
            return res

    action = got.get("action")
    if action in ("unknown", None):
        res["llmNote"] = note + "（模型也只认出 unknown）"
        return res

    res["action"] = action
    res["from"] = "llm"
    if designators:
        res["designators"] = designators
        res["designator"] = designators[0]
    if got.get("target"):
        res["target"] = str(got["target"]).strip()
    if got.get("value"):
        vals = _all_values(str(got["value"]))
        if vals:
            v = vals[0]
            v["label"] = str(got["value"]).strip()
            res["value"] = v
            res["valueLabel"] = v["label"]
    if got.get("kind"):
        res["kind"] = str(got["kind"]).strip()
        res["kindFrom"] = "llm"

    # 补完之后重算一遍完整性：模型补的字段同样要过「缺什么」这一关。
    # 「没看懂要做什么」这条已经被 model 解决的，就从 missing 里拿掉；
    # 剩下的（比如缺目标值）照样拦，不许因为模型说了句话就放行。
    res["missing"] = [m for m in (res.get("missing") or []) if "没看懂要做什么" not in m]
    if action in ("remove", "swap", "revalue") and not res["designator"]:
        res["missing"] = [f"模型判成 {action}，但没指出是哪颗器件"]
    res["ok"] = not res["missing"]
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
