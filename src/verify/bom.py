"""BOM 导出与前后比对：给 Case A 的「料号变更」提供文件级证据。

调用约定（实测）：
    eda.sch_ManufactureData.getBomFile(fileName, fileType, ...)   ← 位置参数
    传对象（{fileName, fileType}）会返回一个 9 字节、内容为 "undefined" 的假文件，
    且文件名变成 "[object Object].xlsx"——又一类"假成功"。

    getBomFile 返回 File（Blob），直接 await f.text() 读文本即可，不必走 SYS_FileSystem.saveFile
    （后者会弹保存对话框，headless 下不可用）。
"""

from __future__ import annotations

import csv
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.config import project  # noqa: E402
from src.eda import bridge  # noqa: E402

BODY = r"""
const ctxInfo = await __EDA__.context();          // 内含工程树轮询
const pages = await eda.dmt_Schematic.getAllSchematicPagesInfo();
const arr = Array.isArray(pages) ? pages : (pages && pages.value) || [];
if (!arr.length) throw new Error('工程内没有图页');
await eda.dmt_EditorControl.openDocument(arr[0].uuid);
await eda.dmt_EditorControl.waitForDocumentReady(arr[0].uuid, 30000);
try { await eda.sch_Document.waitForAllDocsConsistent({ timeoutMs: 30000 }); } catch (e) {}

// 位置参数：fileName, fileType
const f = await eda.sch_ManufactureData.getBomFile('bom', 'csv');
if (!f) throw new Error('getBomFile 返回空');
if (f.size < 100) throw new Error('BOM 内容异常（仅 ' + f.size + ' 字节，疑似参数未生效）');
const txt = await f.text();
if (!txt || txt === 'undefined') throw new Error('BOM 文本为 undefined');
return { project: ctxInfo.projectId, size: f.size, name: f.name, csv: txt };
"""


def export_bom(project: str | Path, out_csv: Path | None = None) -> str:
    sid = bridge.open_project(str(project))
    try:
        r = bridge.invoke(sid, BODY, timeout_ms=300_000, with_prelude=True)
        if not r.get("ok"):
            raise RuntimeError(json.dumps(r.get("error"), ensure_ascii=False)[:300])
        v = r["value"]
        txt = v["csv"]
        if out_csv:
            out_csv.parent.mkdir(parents=True, exist_ok=True)
            out_csv.write_text(txt, encoding="utf-8")
        return txt
    finally:
        bridge.close_session(sid)


# BOM 表头（tab 分隔）实测为：
# No. Quantity Comment Designator Footprint Value Manufacturer Part Manufacturer Supplier Part Supplier
KEY_COLS = ("Comment", "Footprint", "Value", "Manufacturer Part", "Manufacturer", "Supplier Part")


def parse(csv_text: str) -> tuple[list[str], list[dict]]:
    rows = list(csv.reader(io.StringIO(csv_text), delimiter="\t"))
    if not rows:
        return [], []
    header = [h.strip() for h in rows[0]]
    items = []
    for r in rows[1:]:
        if not r or not any(x.strip() for x in r):
            continue
        items.append({header[i]: (r[i].strip() if i < len(r) else "") for i in range(len(header))})
    return header, items


def by_designator(items: list[dict]) -> dict[str, dict]:
    """BOM 行可能把多个位号合并在一个单元格（C1,C3），这里拆开，按位号建索引。"""
    idx: dict[str, dict] = {}
    for it in items:
        for d in str(it.get("Designator", "")).replace("，", ",").split(","):
            d = d.strip()
            if d:
                idx[d] = it
    return idx


def compare(a_text: str, b_text: str, target: str = "U3",
            allow_add: set[str] | None = None,
            allow_footprint_change: bool = False) -> tuple[bool, list[str]]:
    allow_add = allow_add or set()
    _, ia = parse(a_text)
    _, ib = parse(b_text)
    da, db = by_designator(ia), by_designator(ib)

    lines: list[str] = []
    fails: list[str] = []
    lines.append(f"BOM 行数　换芯前 {len(ia)}　换芯后 {len(ib)}")
    lines.append(f"位号数　　换芯前 {len(da)}　换芯后 {len(db)}")

    only_a = sorted(set(da) - set(db))
    only_b = sorted(set(db) - set(da))
    if only_a or only_b:
        lines.append(f"位号差异　仅前有 {only_a}　仅后有 {only_b}")
        # 接口换代允许「新增」声明过的位号；不允许「丢失」
        if only_a:
            fails.append(f"BOM 位号丢失 {only_a}")
        unexpected_add = [d for d in only_b if d not in allow_add]
        if unexpected_add:
            fails.append(f"出现未声明的新位号 {unexpected_add}")
        else:
            lines.append(f"新增位号　{only_b}（已声明，允许）")
    else:
        lines.append("位号集合　完全一致")

    changed: list[tuple[str, str, str, str]] = []
    for d in sorted(set(da) & set(db)):
        for col in KEY_COLS:
            va, vb = da[d].get(col, ""), db[d].get(col, "")
            if va != vb:
                changed.append((d, col, va, vb))

    lines.append("")
    if not changed:
        lines.append("字段差异　无")
    else:
        lines.append("字段差异：")
        for d, col, va, vb in changed:
            lines.append(f"    {d:<6} {col:<18} {va}  →  {vb}")

    off_target = [c for c in changed if c[0] != target and c[0] not in allow_add]
    if off_target:
        fails.append(f"除 {target} 与声明新增项外还有器件字段变化：{[c[0] for c in off_target]}")
    if not any(c[0] == target for c in changed):
        fails.append(f"{target} 的 BOM 字段没有任何变化——料号没换")

    # 目标器件必须：料号变、封装不变
    ta, tb = da.get(target, {}), db.get(target, {})
    lines.append("")
    lines.append(f"目标器件 {target}")
    lines.append(f"    换芯前：{ta.get('Comment')}　{ta.get('Manufacturer Part')}　"
                 f"{ta.get('Supplier Part')}　{ta.get('Footprint')}")
    lines.append(f"    换芯后：{tb.get('Comment')}　{tb.get('Manufacturer Part')}　"
                 f"{tb.get('Supplier Part')}　{ta.get('Footprint')}")
    if ta.get("Supplier Part") == tb.get("Supplier Part"):
        fails.append("目标器件立创编号未变")
    if ta.get("Footprint") != tb.get("Footprint") and not allow_footprint_change:
        fails.append("目标器件封装发生变化（若属接口换代，请加 --allow-footprint-change）")

    return (not fails), fails, lines


def main(argv=None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="BOM 导出与前后比对")
    ap.add_argument("--before", default=None, help="换前工程名或 .eprj3 路径（默认 REFITCaseA-base）")
    ap.add_argument("--after", default=None, help="换后工程名或 .eprj3 路径（默认 REFITCaseA）")
    ap.add_argument("--offline", action="store_true", help="用仓库内已存 BOM 文本")
    ap.add_argument("--target", default="U3")
    ap.add_argument("--out-dir", default=None, help="证据输出目录，默认 evidence/case-a/bom")
    ap.add_argument("--allow-add", default="", help="允许新增的位号（接口换代时新增的保护/下拉器件），逗号分隔")
    ap.add_argument("--allow-footprint-change", action="store_true",
                    help="允许目标器件封装变化（接口换代必然换封装，换芯则不允许）")
    a = ap.parse_args(argv)

    ev = Path(a.out_dir) if a.out_dir else ROOT / "evidence" / "case-a" / "bom"
    if not a.offline:
        # 工程名 → 路径；换机器只设 REFIT_PROJECTS，不改代码
        a.before = a.before or str(project("REFITCaseA-base"))
        a.after = a.after or str(project("REFITCaseA"))
    if a.offline:
        ta = (ev / "before.csv").read_text(encoding="utf-8")
        tb = (ev / "after.csv").read_text(encoding="utf-8")
        src = "仓库内已存 BOM"
    else:
        print(f"→ 导出换芯前 BOM：{a.before}")
        ta = export_bom(a.before, ev / "before.csv")
        print(f"→ 导出换芯后 BOM：{a.after}")
        tb = export_bom(a.after, ev / "after.csv")
        src = "现场从 EDA 导出"

    allow = {x.strip() for x in a.allow_add.split(",") if x.strip()}
    ok, fails, lines = compare(ta, tb, a.target, allow, a.allow_footprint_change)
    print(f"\n数据来源：{src}\n")
    print("\n".join(lines))
    print("\n" + "=" * 52)
    if ok:
        print("判定：PASS　料号已换，其余 BOM 字段零变化")
        return 0
    print("判定：FAIL")
    for f in fails:
        print("  · " + f)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
