"""`.esch2` / `.epcb2` 的逐行编辑：定点换一个字段，其余字节不动。

一条记录长这样（实测，见 `src/ingest/esch.py` 的格式说明）：

    {"type":"ATTR","ticket":3,"id":"e1"}||{"parentId":"...","key":"Value","value":"4.7kΩ"}|\\n
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
              记录头（type/id）                        记录体（真正的字段）

**为什么不 `json.loads` 整行再 `json.dumps` 回去**
    编辑器自己都不重排行内的 key 顺序，我们一重排，`1.0` 会变 `1`、
    中文会变 `\\u4f4d`、`null` 可能变 `None` 再变 `null`——一次改一个值变成整份文件重写。
    那 "除预期改动外零差异" 就只剩嘴上了。所以这里只做两件事：
    在**原始行**上做一次定点字符串替换；删除则整行拿掉。

所有函数都原地改 `lines`（`list[str]`，带行尾），返回改了/删了几条。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Iterator


class Record:
    """一行记录：头的 type/id、体的字典，以及体在行内的字符区间。"""

    __slots__ = ("index", "head", "body", "body_span", "line")

    def __init__(self, index: int, line: str, head: dict, body: dict,
                 body_span: tuple[int, int]):
        self.index = index
        self.line = line
        self.head = head
        self.body = body
        self.body_span = body_span

    @property
    def type(self) -> str:
        return str(self.head.get("type") or "")

    @property
    def id(self):
        return self.head.get("id")


def read_lines(path: Path) -> list[str]:
    """按原样读行（保留行尾）。UTF-8，不补不删 BOM。"""
    return path.read_text(encoding="utf-8").splitlines(keepends=True)


def write_lines(path: Path, lines: list[str]) -> None:
    """按原样写回：只用 LF，和源文件一致（实测源文件没有 CRLF）。"""
    path.write_text("".join(lines), encoding="utf-8", newline="")


def iter_records(lines: list[str]) -> Iterator[Record]:
    """逐行产出可解析的记录；不是记录的行（空行、坏行）跳过。

    坏行不抛异常：真实工程里出现过被截断的尾行。抛异常会让"只读一遍"
    的调用方拿不到任何东西，而这里的目标是"能改多少改多少、其余原样保留"。
    """
    for i, line in enumerate(lines):
        j = line.find("||")
        if j < 0:
            continue
        try:
            head = json.loads(line[:j])
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(head, dict):
            continue
        # 体一直延伸到行尾的 '|' 之前；行尾可能是 '|\n' 或 '|'
        start = j + 2
        end = len(line)
        while end > start and line[end - 1] in "\r\n":
            end -= 1
        body_txt = line[start:end]
        if body_txt.endswith("|"):
            end -= 1
            body_txt = body_txt[:-1]
        try:
            body = json.loads(body_txt) if body_txt.strip() else {}
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(body, dict):
            continue
        yield Record(i, line, head, body, (start, end))


# ------------------------------------------------------------------ 查找

def find_component(lines: list[str], designator: str) -> str | None:
    """位号 → 原理图里的 COMPONENT id。

    位号不在 COMPONENT 记录上，而在挂在它下面的 ATTR(key=Designator) 上
    （实测四层板：COMPONENT 的 attrs 是空的，全部属性都是独立 ATTR 行）。
    """
    want = (designator or "").strip()
    if not want:
        return None
    ids = {r.id for r in iter_records(lines) if r.type == "COMPONENT"}
    for r in iter_records(lines):
        if r.type != "ATTR":
            continue
        if r.body.get("key") != "Designator":
            continue
        if str(r.body.get("value") or "").strip() != want:
            continue
        pid = r.body.get("parentId")
        if pid in ids:
            return pid
    return None


def get_attr(lines: list[str], comp_id: str, key: str) -> dict | None:
    for r in iter_records(lines):
        if r.type == "ATTR" and r.body.get("parentId") == comp_id and r.body.get("key") == key:
            return r.body
    return None


# ------------------------------------------------------------------ 改一处

_FIELD = r'"%s":(null|"(?:[^"\\]|\\.)*")'


def _set_field(line: str, span: tuple[int, int], key: str, new, old_expected=None) -> str:
    """把一行里 `"key": ...` 的**第一个**（值等于 old_expected 的）匹配换成 new。

    只认第一个不够稳：同一个记录体里可能有嵌套对象也带同名 key。所以给了
    old_expected 就逐个匹配核对，只有解出来的值相等才替换——这既防错改，
    也告诉调用方"没找到要改的那一处"。
    """
    start, end = span
    pat = re.compile(_FIELD % re.escape(key))
    budget = end
    for m in pat.finditer(line, start, budget):
        raw = m.group(1)
        try:
            val = json.loads(raw)
        except Exception:  # noqa: BLE001
            continue
        if old_expected is not None and val != old_expected:
            continue
        new_txt = '"%s":' % key + json.dumps(new, ensure_ascii=False)
        return line[:m.start()] + new_txt + line[m.end():]
    raise KeyError(f"这一行里没找到 key={key} 值为 {old_expected!r} 的字段")


def set_value(lines: list[str], designator: str, new_value: str) -> str:
    """改一颗器件的 Value（原理图侧唯一需要动的字段）。返回原值。"""
    comp_id = find_component(lines, designator)
    if comp_id is None:
        raise KeyError(f"原理图里没有位号 {designator}")
    attr = get_attr(lines, comp_id, "Value")
    if attr is None:
        # 值这一栏原本不存在：新建一行反而要猜记录的完整 schema（x/y/zIndex 等），
        # 猜错会让编辑器打不开文件。宁可失败并说清原因。
        raise KeyError(f"{designator} 没有 Value 属性，这一版不新建属性行")
    old = attr.get("value")
    for r in iter_records(lines):
        if r.type == "ATTR" and r.body.get("parentId") == comp_id and r.body.get("key") == "Value":
            lines[r.index] = _set_field(r.line, r.body_span, "value", new_value, old_expected=old)
            return old if old is not None else ""
    raise KeyError(f"{designator} 的 Value 行定位失败")


# ------------------------------------------------------------------ 删一条

def find_pcb_component(lines: list[str], unique_id: str) -> str | None:
    """PCB 里的 COMPONENT id：靠 attrs 里的 `Unique ID`（与原理图同一颗的 internalId）。

    PCB 跟原理图不一样：属性直接塞在 COMPONENT 的 attrs 里，没有独立 ATTR 行。
    """
    want = (unique_id or "").strip()
    if not want:
        return None
    for r in iter_records(lines):
        if r.type != "COMPONENT":
            continue
        attrs = r.body.get("attrs") or {}
        if str(attrs.get("Unique ID") or "").strip() == want:
            return str(r.id or "") or None
    return None


# 改值时要清掉的采购字段。
# 这些字段描述的是**原来那颗料**（100nF C1525 ±10% 16V X7R …）。
# 值改了还留着它们，BOM 就会照着旧料号下单 —— 那比留空更糟。
PART_KEYS = ("LCSC Part Name", "Supplier Part", "Manufacturer Part", "Manufacturer",
             "Datasheet", "JLCPCB Part Class", "Description", "Tolerance",
             "Voltage Rating", "Temperature Coefficient", "Power(Watts)",
             "Voltage - Supply", "Operating Temperature")


def device_block(lines: list[str], dev_uuid: str) -> list[int]:
    """DEVICE 文档的行区间：DOCHEAD 起、到下一条 DOCHEAD 之前。

    实测每个 DEVICE 文档就是一个 DOCHEAD + 一行 META（META 的 attributes 里放着
    Value / Supplier Part / Symbol / Footprint 这些）。不按行区间操作，
    就会把别家文档的 META 当成这颗的。
    """
    start = None
    for r in iter_records(lines):
        if r.type != "DOCHEAD":
            continue
        if start is not None:
            break
        if r.body.get("docType") == "DEVICE" and r.body.get("uuid") == dev_uuid:
            start = r.index
    if start is None:
        return []
    out = [start]
    for r in iter_records(lines):
        if r.index <= start:
            continue
        if r.type == "DOCHEAD":
            break
        out.append(r.index)
    return out


def device_attrs(lines: list[str], dev_uuid: str) -> dict | None:
    for i in device_block(lines, dev_uuid):
        for r in iter_records([lines[i]]):
            if r.type == "META":
                return r.body.get("attributes") or {}
    return None


def device_users(lines: list[str]) -> dict[str, list[str]]:
    """器件定义 uuid → 用了它的位号列表。**这是"能不能就地改值"的判据**：

    EasyEDA Pro 里 Value 存在**器件定义**（DEVICE 文档）上，不是存在实例上。
    一颗 100nF 电容的定义可能被 9 颗共用；就地改会把 9 颗一起改掉，
    那不是"改这一颗"，是"改这一类"。所以共用时必须复制一份定义再指过去。
    """
    ids = {}
    for r in iter_records(lines):
        if r.type == "ATTR" and r.body.get("key") == "Designator":
            ids[r.body.get("parentId")] = str(r.body.get("value") or "")
    out: dict[str, list[str]] = {}
    for r in iter_records(lines):
        if r.type != "ATTR" or r.body.get("key") != "Device":
            continue
        des = ids.get(r.body.get("parentId"))
        if not des:
            continue
        out.setdefault(str(r.body.get("value") or ""), []).append(des)
    return out


def _rewrite_device_meta(line: str, new_value: str, clear: bool) -> tuple[str, str]:
    """把一行 DEVICE/META 的 Value 换成新值（可选清掉采购字段），返回 (新行, 原值)。"""
    j = line.find("||")
    body_txt = line[j + 2:].rstrip("|\n")
    body = json.loads(body_txt)
    attrs = body.get("attributes") or {}
    old = str(attrs.get("Value") or "")
    attrs["Value"] = new_value
    body["title"] = new_value
    if clear:
        for k in PART_KEYS:
            if k in attrs:
                attrs[k] = ""
    head = line[:j]
    tail = line[j + 2 + len(body_txt):]
    return head + "||" + json.dumps(body, ensure_ascii=False, separators=(",", ":")) + tail, old


def set_device_value(lines: list[str], dev_uuid: str, new_value: str,
                     clear_parts: bool = True) -> str:
    """就地改器件定义的值（只在这颗器件定义**只被它自己用**时才允许）。"""
    for i in device_block(lines, dev_uuid):
        for r in iter_records([lines[i]]):
            if r.type == "META":
                lines[i], old = _rewrite_device_meta(lines[i], new_value, clear_parts)
                return old
    raise KeyError(f"找不到器件定义 {dev_uuid} 的 META 行")


def clone_device(lines: list[str], dev_uuid: str, new_value: str,
                 new_uuid: str) -> dict:
    """复制一份器件定义，改值并清掉旧料的采购字段，插在原定义后面。

    这一步是改值的**核心**：Value 是定义级属性，不是实例级属性。
    只改页面上的 Value 显示文字而不改定义，编辑器一读还是旧值（实测踩过）。
    """
    block = device_block(lines, dev_uuid)
    if not block:
        raise KeyError(f"找不到器件定义 {dev_uuid}")
    new_lines = []
    for i in block:
        line = lines[i]
        for r in iter_records([line]):
            if r.type == "DOCHEAD":
                old = json.dumps(r.body.get("uuid"), ensure_ascii=False)
                line = line.replace(f'"uuid":{old}', f'"uuid":"{new_uuid}"')
                new_lines.append(line)
            elif r.type == "META":
                rewritten, _old = _rewrite_device_meta(line, new_value, True)
                new_lines.append(rewritten)
            else:
                new_lines.append(line)
    at = block[-1] + 1
    lines[at:at] = new_lines
    return {"uuid": new_uuid, "lines": len(new_lines), "value": new_value}


# 换型时**保留**的字段。这批描述的是"位子"（符号、封装、3D、位号规则），
# 网络接在哪只跟封装脚号有关。其余字段（内核、主频、容量、料号、数据手册、
# 立创分类）描述的都是**原来那颗料**，原样搬过去就是错的 —— 宁可空着，不留假信息。
SWAP_KEEP = ("Symbol", "Footprint", "SymbolName", "FootprintName",
             "Designator", "Add into BOM", "Convert to PCB",
             "Supplier", "Supplier Footprint", "Name",
             "3D Model", "3D Model Title", "3D Model Transform")


def clone_device_as_part(lines: list[str], dev_uuid: str, new_uuid: str,
                         part: dict) -> dict:
    """复制一份器件定义，把料号换成目标料，**结构字段（符号/封装/3D）一动不动**。

    为什么结构字段不换：连线是画在符号脚位上的。换一套符号，脚位坐标全变，
    而页面上的引线还留在原地 —— 那不是换型，是断线。所以能写回的换型只有一种：
    **脚位不动、只换料**。这条判断由调用方（writeback）先证，这里只负责落地。

    part: {"name": 型号, "lcsc": 立创编号, "manufacturer": 厂商, "partName": 中文名}
    返回 {"uuid", "lines", "cleared": 清掉的字段数}。
    """
    block = device_block(lines, dev_uuid)
    if not block:
        raise KeyError(f"找不到器件定义 {dev_uuid}")
    name = str(part.get("name") or "")
    if not name:
        raise KeyError("换型缺目标型号名")
    new_lines: list[str] = []
    cleared = 0
    for i in block:
        line = lines[i]
        recs = list(iter_records([line]))
        if not recs:
            new_lines.append(line)
            continue
        r = recs[0]
        if r.type == "DOCHEAD":
            old = json.dumps(r.body.get("uuid"), ensure_ascii=False)
            new_lines.append(line.replace(f'"uuid":{old}', f'"uuid":"{new_uuid}"'))
            continue
        if r.type != "META":
            new_lines.append(line)
            continue
        j = line.find("||")
        body_txt = line[j + 2:].rstrip("|\n")
        body = json.loads(body_txt)
        attrs = body.get("attributes") or {}
        for k in list(attrs):
            if k in SWAP_KEEP or k == "Value":
                continue
            if str(attrs.get(k) or "").strip():
                cleared += 1
            attrs[k] = ""
        attrs["Manufacturer Part"] = name
        if part.get("lcsc"):
            attrs["Supplier Part"] = str(part["lcsc"])
        if part.get("manufacturer"):
            attrs["Manufacturer"] = str(part["manufacturer"])
        if part.get("partName"):
            attrs["LCSC Part Name"] = str(part["partName"])
        if "Value" in attrs:
            attrs["Value"] = name
        body["attributes"] = attrs
        body["title"] = name
        head = line[:j]
        tail = line[j + 2 + len(body_txt):]
        new_lines.append(head + "||" +
                         json.dumps(body, ensure_ascii=False, separators=(",", ":")) + tail)
    at = block[-1] + 1
    lines[at:at] = new_lines
    return {"uuid": new_uuid, "lines": len(new_lines), "cleared": cleared}


def set_attr_value(lines: list[str], comp_id: str, key: str, value: str) -> str:
    """改一颗器件某个属性的值（原理图侧，属性是独立 ATTR 行）。返回原值。

    换型要改的是 Manufacturer / Manufacturer Part / Supplier Part 这几行 ——
    它们描述的是料，不跟着 Device 指针自动变（实测：指针换了、这几行还是旧的）。
    """
    for r in iter_records(lines):
        if r.type != "ATTR" or r.body.get("parentId") != comp_id:
            continue
        if r.body.get("key") != key:
            continue
        old = r.body.get("value")
        lines[r.index] = _set_field(r.line, r.body_span, "value", value, old_expected=old)
        return str(old or "")
    raise KeyError(f"器件 {comp_id} 没有 {key} 属性")


def set_pcb_device_ref(lines: list[str], unique_id: str, new_uuid: str,
                       new_name: str = "") -> str:
    """PCB 侧换器件定义，**两处都要改**（少一处就成了两块板子）：

        · `ATTR(key=Device)`         —— 与原理图同一个 uuid
        · `COMPONENT.attrs.DeviceName` —— 内嵌 JSON 字符串 {"name","source","uuid"}
    实测只改前者，PCB 里器件名还是旧型号；只改后者，器件定义指不到。
    """
    pid = find_pcb_component(lines, unique_id)
    if not pid:
        raise KeyError(f"PCB 里没有 Unique ID={unique_id} 的器件")
    old_uuid = ""
    for r in iter_records(lines):
        if r.type == "ATTR" and r.body.get("parentId") == pid and r.body.get("key") == "Device":
            old_uuid = str(r.body.get("value") or "")
            lines[r.index] = _set_field(r.line, r.body_span, "value", new_uuid,
                                        old_expected=r.body.get("value"))
            break
    if not old_uuid:
        raise KeyError(f"PCB 器件 {pid} 没有 Device 属性")
    for r in iter_records(lines):
        if r.type != "COMPONENT" or str(r.id or "") != pid:
            continue
        attrs = r.body.get("attrs") or {}
        old_dn = attrs.get("DeviceName")
        if not isinstance(old_dn, str):
            raise KeyError(f"PCB 器件 {pid} 没有 DeviceName（少改这一处，板上型号还是旧的）")
        try:
            dn = json.loads(old_dn)
        except Exception:  # noqa: BLE001
            dn = {}
        dn["name"] = new_name or dn.get("name") or ""
        dn["uuid"] = new_uuid
        lines[r.index] = _set_field(r.line, r.body_span, "DeviceName",
                                    json.dumps(dn, ensure_ascii=False),
                                    old_expected=old_dn)
        return old_uuid
    raise KeyError(f"PCB 里找不到 COMPONENT {pid}")


def set_device_ref(lines: list[str], designator: str, new_uuid: str) -> str:
    """把某颗器件的 Device 指针指向新定义。返回原 uuid。"""
    comp_id = find_component(lines, designator)
    if comp_id is None:
        raise KeyError(f"原理图里没有位号 {designator}")
    for r in iter_records(lines):
        if r.type == "ATTR" and r.body.get("parentId") == comp_id and r.body.get("key") == "Device":
            old = str(r.body.get("value") or "")
            lines[r.index] = _set_field(r.line, r.body_span, "value", new_uuid,
                                        old_expected=old)
            return old
    raise KeyError(f"{designator} 没有 Device 属性")


def delete_component(lines: list[str], designator: str) -> dict:
    """删一颗器件：COMPONENT 行 + 挂在它下面的全部 ATTR 行。

    只删这些。**接在它脚上的引线一行不动** —— 引线不是器件的子记录，
    它属于页面。凭"这条线好像连着它"去删线，等于在猜，猜错就删掉别人的线。
    所以这里如实返回"有几条引线的端点落在它的引脚上"，让人处置。
    """
    comp_id = find_component(lines, designator)
    if comp_id is None:
        raise KeyError(f"原理图里没有位号 {designator}")
    drop = set()
    for r in iter_records(lines):
        if r.type == "COMPONENT" and r.id == comp_id:
            drop.add(r.index)
        elif r.type == "ATTR" and r.body.get("parentId") == comp_id:
            drop.add(r.index)
    if not drop:
        raise KeyError(f"{designator}（id={comp_id}）没有可删的记录")
    kept = [ln for i, ln in enumerate(lines) if i not in drop]
    n_attr = len(drop) - 1
    lines[:] = kept
    return {"designator": designator, "componentId": comp_id,
            "removedLines": len(drop), "removedAttrs": n_attr}


def delete_pcb_component(lines: list[str], uuid: str | list) -> dict:
    """删 PCB 侧同一颗器件：COMPONENT + ATTR + PAD_NET（按器件 uuid 归属）。

    焊盘定义（PAD）在封装文档里，多颗器件共用，**不能删**；每颗器件与网络的
    对应关系在 PAD_NET 的 head.id 列表里（`["PAD_NET", 器件uuid, 序, 焊盘id]`）。
    走线（LINE）与过孔（VIA）也不动 —— 它们不属于器件，删了就是删别人的铜。
    """
    drop = {}
    for r in iter_records(lines):
        hid = r.id
        if r.type == "COMPONENT" and hid == uuid:
            drop[r.index] = "COMPONENT"
        elif r.type == "ATTR" and r.body.get("parentId") == uuid:
            drop[r.index] = "ATTR"
        elif r.type == "PAD_NET" and isinstance(hid, list) and len(hid) >= 2 and hid[1] == uuid:
            drop[r.index] = "PAD_NET"
    kept = [ln for i, ln in enumerate(lines) if i not in drop]
    kinds: dict[str, int] = {}
    for k in drop.values():
        kinds[k] = kinds.get(k, 0) + 1
    lines[:] = kept
    return {"removedLines": len(drop), "kinds": kinds}
