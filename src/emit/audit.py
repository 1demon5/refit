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
                        expected_values: dict[str, tuple[str, str]] | None = None,
                        expected_devices: dict[str, tuple[str, str]] | None = None,
                        expected_clones: dict[str, str] | None = None,
                        allowed_ids: set | None = None,
                        expected_attrs: dict[tuple[str, str], tuple[str, str]] | None = None,
                        expected_added: dict[str, int] | None = None) -> dict:
    """文件级核对：消失/新增的每一行，都必须是计划内的那一行。

    允许消失的：
        · 某颗的旧 `Value` 行、旧 `Device` 指针行
        · 某颗的旧型号/厂商/料号行（`expected_attrs`，换型用）
        · 计划删掉那几颗的 COMPONENT / ATTR 行
    允许新增的：
        · 某颗的新 `Value` 行、新 `Device` 指针行、新的型号/厂商/料号行
        · 复制出来的器件定义（DOCHEAD + META 两行）
        · `expected_added` 里逐字节写明的那几行（换型复制的定义块）

    其余一律记为问题 —— 这就是"除预期改动外零差异"的检查点。
    """
    expected_values = expected_values or {}
    expected_devices = expected_devices or {}
    expected_clones = expected_clones or {}
    expected_attrs = expected_attrs or {}
    # 精确到字节的新增行配额：给"复制一份器件定义"这种整块插入用。
    # 用配额而不是比对字段，是因为块里每一行的内容我们写之前就知道，
    # 能一字节不差地要求它。
    from collections import Counter

    quota = Counter(expected_added or {})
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
    gone_attrs: dict[tuple[str, str], str] = {}
    new_attrs: dict[tuple[str, str], str] = {}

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
        elif (des, key) in expected_attrs:
            gone_attrs[(des, key)] = str(body.get("value") or "")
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
        if quota.get(line, 0) > 0:
            quota[line] -= 1
            continue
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
        elif (des, key) in expected_attrs:
            new_attrs[(des, key)] = str(body.get("value") or "")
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

    for (des, key), (_o, new_v) in expected_attrs.items():
        if (des, key) not in new_attrs:
            issues.append(f"{des} 的 {key} 计划改成 {new_v!r}，文件里没有这处新值")
        elif new_attrs[(des, key)] != new_v:
            issues.append(f"{des} 的 {key} 文件里是 {new_attrs[(des, key)]!r}，计划是 {new_v!r}")
    left = [(k, n) for k, n in quota.items() if n > 0]
    if left:
        issues.append(f"计划插入的行有 {sum(n for _k, n in left)} 行没出现在文件里"
                      f"（例如：{left[0][0][:70]}…）")

    return {"ok": not issues, "issues": issues,
            "changed": len([1 for d in expected_values if d in new_values])
                       + len([1 for d in expected_devices if d in new_devices])
                       + len(new_attrs),
            "removed": len(removed), "removedOk": removed_ok,
            "added": len(added), "clones": len(clone_heads),
            "values": new_values, "devices": new_devices, "attrs": new_attrs}


def verify_pcb_device_ref(old_lines: list[str], new_lines: list[str],
                          comp_id: str, new_uuid: str,
                          expected_added: dict[str, int] | None = None,
                          new_name: str = "") -> dict:
    """PCB 侧只允许**两处**变化，且都在同一颗器件上：

        · `ATTR(Device)` 的值换了 uuid
        · `COMPONENT.attrs.DeviceName` 里的 name / uuid 跟着换

    其余（Footprint、Unique ID、坐标、角度、锁定、pinSwap）一律不许动 ——
    这一层就是"封装与摆放一格未动"的证据。
    expected_added 是"逐字节批准过的新增行"（复制的那份器件定义），先从差异里扣掉。
    """
    from collections import Counter

    removed, added = _multiset_diff(old_lines, new_lines)
    quota = Counter(expected_added or {})
    added_left = []
    for line in added:
        if quota.get(line, 0) > 0:
            quota[line] -= 1
            continue
        added_left.append(line)
    issues: list[str] = []
    if len(removed) != 2 or len(added_left) != 2:
        issues.append(f"PCB 侧应有 2 处变化（器件 {comp_id} 的 Device 属性 + DeviceName），"
                      f"实际消失 {len(removed)} 行 / 新增 {len(added_left)} 行")
        return {"ok": False, "issues": issues,
                "changed": 0, "removed": len(removed), "added": len(added), "clones": 0}

    old_attr = next((x for x in removed if (_parse_line(x) or ({}, {}))[1].get("key") == "Device"), None)
    old_comp = next((x for x in removed if (_parse_line(x) or ({}, {}))[0].get("type") == "COMPONENT"), None)
    new_attr = next((x for x in added_left if (_parse_line(x) or ({}, {}))[1].get("key") == "Device"), None)
    new_comp = next((x for x in added_left if (_parse_line(x) or ({}, {}))[0].get("type") == "COMPONENT"), None)
    if not (old_attr and new_attr):
        issues.append("PCB 的 Device 属性行没有按预期被改")
    elif str((_parse_line(new_attr) or ({}, {}))[1].get("value")) != str(new_uuid):
        issues.append(f"PCB 的 Device 属性没有指到新定义 {new_uuid}")
    if not (old_comp and new_comp):
        issues.append("PCB 的 COMPONENT 行没有按预期被改")
    else:
        ob = dict((_parse_line(old_comp) or ({}, {}))[1])
        nb = dict((_parse_line(new_comp) or ({}, {}))[1])
        oa = dict(ob.pop("attrs", {}) or {})
        na = dict(nb.pop("attrs", {}) or {})
        if ob != nb:
            diff = sorted({k for k in set(ob) | set(nb) if ob.get(k) != nb.get(k)})
            issues.append("PCB 器件行除 attrs 外还改了：" + "、".join(diff[:6]))
        o_dn = oa.pop("DeviceName", "")
        n_dn = na.pop("DeviceName", "")
        if oa != na:
            diff = sorted({k for k in set(oa) | set(na) if oa.get(k) != na.get(k)})
            issues.append("PCB 器件行的 attrs 里除 DeviceName 外还改了：" + "、".join(diff[:6]))
        try:
            dn = json.loads(str(n_dn))
        except Exception:  # noqa: BLE001
            dn = {}
        if str(dn.get("uuid") or "") != str(new_uuid):
            issues.append(f"PCB 的 DeviceName 里 uuid 不是 {new_uuid}（实际 {dn.get('uuid')}）")
        if new_name and str(dn.get("name") or "") != new_name:
            issues.append(f"PCB 的 DeviceName 里型号是 {dn.get('name')!r}，计划是 {new_name!r}")
    return {"ok": not issues, "issues": issues,
            "changed": 2, "removed": len(removed), "added": len(added),
            "clones": len(added) - len(added_left)}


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
