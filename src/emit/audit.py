"""回读比对：文件级逐行差异 + 语义级器件/网络比对。

三层证据，缺一层都算不上"证明"：

1. **原工程没动**  —— 改前/改后两次快照哈希相同（`project.diff_snapshot`）
2. **文件级只改了该改的** —— 逐行 diff 出来的每条变更，都必须是
   「某颗器件的 Value 字段」，而且新旧值等于计划值（`verify_line_changes`）
3. **语义级与沙盘一致** —— 副本读回来的器件/网络，与管线里那个"没写盘"的
   `after` 图逐条相同（`compare_to_expected`）

第 3 层是被前两层夹住的：文件级对、语义级不对 → 说明我们对格式的理解有洞；
语义级对、文件级乱 → 说明写回方式会毁掉工程可维护性。
"""

from __future__ import annotations

import json

from .records import iter_records, find_component


# ------------------------------------------------------------------ 语义指纹

def graph_signature(design: dict) -> dict:
    """把图压成可比对的形式：器件名 → 值/型号/封装，网络名 → 成员集合。"""
    comps = {}
    for des, c in (design.get("components") or {}).items():
        comps[des] = {
            "value": str(c.get("value") or ""),
            "part": str(c.get("manufacturerPart") or ""),
            "footprint": str(c.get("footprintName") or c.get("footprint") or ""),
            "pins": len((design.get("pins") or {}).get(des) or []),
        }
    nets = {}
    for net, members in (design.get("nets") or {}).items():
        nets[net] = sorted(f"{m.get('designator')}.{m.get('pinNumber')}" for m in members)
    return {"components": comps, "nets": nets,
            "pinCount": len(design.get("pins") or {}),
            "compCount": len(comps), "netCount": len(nets)}


def compare_to_expected(actual: dict, expected: dict) -> dict:
    """副本读回来的指纹 vs 沙盘 after 的指纹。

    只比"计划应该改变的东西"：器件集合、每颗的值/型号/封装、每条网络的成员。
    不比的项：坐标、zIndex、ticket、文档 uuid —— 这些本就与本次改动无关，
    而且真实工程每次保存都会变，拿来当判据只会产生噪音。
    """
    a, e = actual, expected
    issues: list[str] = []
    if a["components"].keys() != e["components"].keys():
        miss = sorted(e["components"].keys() - a["components"].keys())
        extra = sorted(a["components"].keys() - e["components"].keys())
        if miss:
            issues.append("副本少了这些器件：" + "、".join(miss[:8]))
        if extra:
            issues.append("副本多了这些器件：" + "、".join(extra[:8]))
    for des in sorted(set(a["components"]) & set(e["components"])):
        for k in ("value", "part", "footprint"):
            if a["components"][des][k] != e["components"][des][k]:
                issues.append(f"{des} 的 {k}：副本 {a['components'][des][k]!r} ≠ 计划 "
                              f"{e['components'][des][k]!r}")
    if a["nets"].keys() != e["nets"].keys():
        miss = sorted(e["nets"].keys() - a["nets"].keys())
        extra = sorted(a["nets"].keys() - e["nets"].keys())
        if miss:
            issues.append("副本少了这些网络：" + "、".join(miss[:8]))
        if extra:
            issues.append("副本多了这些网络：" + "、".join(extra[:8]))
    for net in sorted(set(a["nets"]) & set(e["nets"])):
        if a["nets"][net] != e["nets"][net]:
            only_a = set(a["nets"][net]) - set(e["nets"][net])
            only_e = set(e["nets"][net]) - set(a["nets"][net])
            issues.append(f"网络 {net} 成员不一致：副本多 {sorted(only_a)[:4]} / "
                          f"少 {sorted(only_e)[:4]}")
    return {"ok": not issues, "issues": issues,
            "counts": {"components": a["compCount"], "nets": a["netCount"],
                       "pins": a["pinCount"]}}


# ------------------------------------------------------------------ 文件级

def _line_pairs(a: list[str], b: list[str]) -> dict:
    """逐行比对，返回 {changed: [(i, old, new)], removed: [(i, old)], added: [(j, new)]}。

    用 difflib 的 opcode 而不是逐行 zip：删行之后行号会错位，
    逐行 zip 会把"删一行"报成"后面全部改了一遍"。
    """
    import difflib

    sm = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
    out = {"changed": [], "removed": [], "added": []}
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        if tag == "replace":
            n = min(i2 - i1, j2 - j1)
            for k in range(n):
                out["changed"].append((i1 + k, a[i1 + k], b[j1 + k]))
            for k in range(n, i2 - i1):
                out["removed"].append((i1 + k, a[i1 + k]))
            for k in range(n, j2 - j1):
                out["added"].append((j1 + k, b[j1 + k]))
        elif tag == "delete":
            for k in range(i1, i2):
                out["removed"].append((k, a[k]))
        elif tag == "insert":
            for k in range(j1, j2):
                out["added"].append((k, b[k]))
    return out


def _parse_line(line: str) -> tuple[dict, dict] | None:
    """一行 → (head, body)。解析不了返回 None（坏行由调用方记成"可疑"）。"""
    j = line.find("||")
    if j < 0:
        return None
    try:
        head = json.loads(line[:j])
        body = json.loads(line[j + 2:].rstrip("|\n")) if line[j + 2:].strip("|\n ") else {}
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(head, dict) or not isinstance(body, dict):
        return None
    return head, body


def _only_field_differs(old: str, new: str, field: str) -> tuple[bool, object]:
    """两条记录是不是"只差某一个字段"。返回 (是, 新值)。"""
    j = old.find("||")
    k = new.find("||")
    if j < 0 or k < 0 or old[:j] != new[:k]:
        return False, None
    try:
        ob = json.loads(old[j + 2:].rstrip("|\n"))
        nb = json.loads(new[k + 2:].rstrip("|\n"))
    except Exception:  # noqa: BLE001
        return False, None
    if not (isinstance(ob, dict) and isinstance(nb, dict)):
        return False, None
    o2, n2 = dict(ob), dict(nb)
    o2.pop(field, None)
    n2.pop(field, None)
    if o2 != n2:
        return False, None
    return True, nb.get(field)


def _only_value_differs(old: str, new: str) -> tuple[bool, str | None]:
    """Value 行专用：先确认这是 ATTR(Value)，再确认只差 value 字段。"""
    rec = _parse_line(old)
    if rec is None or rec[1].get("key") != "Value":
        return False, None
    ok, val = _only_field_differs(old, new, "value")
    return ok, (str(val) if ok else None)


def _multiset_diff(a: list[str], b: list[str]) -> tuple[list[str], list[str]]:
    """按"行内容的多重集合"求差，而不是按行号对齐。

    为什么不按行号：插入两行之后，后面所有行号都错位；difflib 会在"插入"
    和"替换"之间反复横跳（实测：8 颗批量改值的克隆 DOCHEAD 被报成"改动"）。
    我们要回答的问题只有一个——**有没有出现计划外的行**——用集合差就够了。
    """
    from collections import Counter

    ca, cb = Counter(a), Counter(b)
    return list((ca - cb).elements()), list((cb - ca).elements())


def verify_line_changes(old_lines: list[str], new_lines: list[str],
                        expected_values: dict[str, tuple[str, str]],
                        expected_devices: dict[str, tuple[str, str]] | None = None,
                        expected_clones: dict[str, str] | None = None,
                        allowed_ids: set | None = None) -> dict:
    """文件级核对：消失/新增的每一行，都必须是计划内的那一行。

    允许消失的：
        · 某颗的旧 `Value` 行、旧 `Device` 指针行
        · 计划删掉那几颗的 COMPONENT / ATTR 行
    允许新增的：
        · 某颗的新 `Value` 行、新 `Device` 指针行
        · 复制出来的器件定义（DOCHEAD + META 两行）

    其余一律记为问题 —— 这就是"除预期改动外零差异"的检查点。
    """
    expected_devices = expected_devices or {}
    expected_clones = expected_clones or {}
    allowed = set(allowed_ids or ())

    des_of: dict[str, str] = {}
    for src in (old_lines, new_lines):
        for r in iter_records(src):
            if r.type == "ATTR" and r.body.get("key") == "Designator":
                des_of[r.body.get("parentId")] = str(r.body.get("value") or "")

    removed, added = _multiset_diff(old_lines, new_lines)
    issues: list[str] = []
    gone_values: dict[str, str] = {}
    new_values: dict[str, str] = {}
    gone_devices: dict[str, str] = {}
    new_devices: dict[str, str] = {}
    removed_ok = 0
    clone_heads: dict[str, int] = {}
    clone_metas: dict[str, int] = {}

    for line in removed:
        rec = _parse_line(line)
        if rec is None:
            issues.append("消失的行里有一条解析不了 —— 可能整行被截断")
            continue
        head, body = rec
        key = str(body.get("key") or "")
        des = des_of.get(str(body.get("parentId") or "")) or ""
        if key == "Value" and des in expected_values:
            gone_values[des] = str(body.get("value") or "")
            removed_ok += 1
        elif key == "Device" and des in expected_devices:
            gone_devices[des] = str(body.get("value") or "")
            removed_ok += 1
        else:
            hid = head.get("id")
            touches = (hid in allowed) or (body.get("parentId") in allowed) or \
                      (isinstance(hid, list) and any(x in allowed for x in hid))
            if touches:
                removed_ok += 1
            else:
                issues.append(f"消失了计划外的行：{str(head.get('type'))}"
                              f"{('（' + key + '）') if key else ''}"
                              f"{(' 位号 ' + des) if des else ''}")

    for line in added:
        rec = _parse_line(line)
        if rec is None:
            issues.append("新增的行里有一条解析不了")
            continue
        head, body = rec
        key = str(body.get("key") or "")
        des = des_of.get(str(body.get("parentId") or "")) or ""
        if key == "Value" and des in expected_values:
            new_values[des] = str(body.get("value") or "")
        elif key == "Device" and des in expected_devices:
            new_devices[des] = str(body.get("value") or "")
        elif head.get("type") == "DOCHEAD" and body.get("docType") == "DEVICE":
            u = str(body.get("uuid") or "")
            if u in expected_clones:
                clone_heads[u] = clone_heads.get(u, 0) + 1
            else:
                issues.append(f"新增了一份计划外的器件定义（uuid={u}）")
        elif head.get("type") == "META":
            v = str((body.get("attributes") or {}).get("Value") or "")
            if v in expected_clones.values():
                clone_metas[v] = clone_metas.get(v, 0) + 1
            else:
                issues.append(f"新增了一行计划外的 META（Value={v}）")
        else:
            issues.append(f"新增了计划外的一行：{head.get('type')}"
                          f"{('（' + key + '）') if key else ''}")

    for des, (old_v, new_v) in expected_values.items():
        if des not in new_values:
            issues.append(f"{des} 计划改成 {new_v}，但文件里没有这处新值")
            continue
        if new_values[des] != new_v:
            issues.append(f"{des} 文件里改成了 {new_values[des]!r}，计划是 {new_v!r}")
        if old_v and gone_values.get(des) and gone_values[des] != old_v:
            issues.append(f"{des} 消失的旧值是 {gone_values[des]!r}，计划里写的是 {old_v!r}")
    for des, (_old_u, new_u) in expected_devices.items():
        if new_devices.get(des) != new_u:
            issues.append(f"{des} 的器件指针没有指到新定义 {new_u}")
    # 同值的多份复制，META 行是逐字节相同的（只差 uuid，而 uuid 在 DOCHEAD 上）。
    # 所以 META 只能按"值 → 份数"核对，不能按 uuid 一一对应。
    from collections import Counter

    want_metas = Counter(expected_clones.values())
    for u, v in expected_clones.items():
        if clone_heads.get(u) != 1:
            issues.append(f"计划复制的器件定义 {u}（{v}）在文件里出现 {clone_heads.get(u, 0)} 次")
    for v, n in want_metas.items():
        if clone_metas.get(v, 0) != n:
            issues.append(f"值为 {v} 的器件定义应新增 {n} 份，实际 {clone_metas.get(v, 0)} 份")

    return {"ok": not issues, "issues": issues,
            "changed": len([1 for d in expected_values if d in new_values])
                       + len([1 for d in expected_devices if d in new_devices]),
            "removed": len(removed), "removedOk": removed_ok,
            "added": len(added), "clones": len(clone_heads),
            "values": new_values, "devices": new_devices}


def component_records(lines: list[str], designator: str) -> int:
    """某颗器件在文件里占了几行（COMPONENT + 挂在它下面的 ATTR）。"""
    cid = find_component(lines, designator)
    if cid is None:
        return 0
    n = 0
    for r in iter_records(lines):
        if (r.type == "COMPONENT" and r.id == cid) or \
                (r.type == "ATTR" and r.body.get("parentId") == cid):
            n += 1
    return n
