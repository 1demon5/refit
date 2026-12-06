"""把 BREATH555caseA 的引脚末端重合（静默短路）修掉。

问题
----
原理图里 J1 放在 (300,600)、U3 放在 (400,600)，两者引脚各伸 50 mil，
三对引脚末端精确落在 x=350：

    J1.A5  (350,610) == U3.1 (350,610)
    J1.A9  (350,600) == U3.2 (350,600)
    J1.A12 (350,590) == U3.3 (350,590)

而每个引脚都有一根 25 mil 短引线从末端向外画，于是两根短引线「头对头」接在 350 上，
EDA 把它们当成同一根线 —— N_CC1 与 GND 合并、VBUS 与 N_PROG 合并。

修法
----
J1 整列左移 70 mil：引脚末端 350 → 280，短引线 [280,305]，
与 U3 的短引线 [325,350] 之间空出 20 mil。

要一起移动的三样东西（实测确认）：
  COMPONENT     body.x            300 → 230
  8 根短引线     startX/endX       - 70   （每条 group 只有 1 段）
  8 个网络标签   ATTR.x            - 70   （parentId = 对应 lineGroup，x/y 是绝对坐标）

**不能只移器件不移引线** —— 引线会脱开引脚；也不能只移引线不移标签 —— 网络名会丢。

PCB 侧同步
----------
PCB 的 PAD_NET 只存网络名字符串（无 net id），所以两处短接直接改字符串：
  U3 pad e11  N_CC1 → GND
  U3 pad e12  VBUS  → N_PROG

用法
----
    python tools/fix_casea_pins.py <工程目录>            # 预览（不写）
    python tools/fix_casea_pins.py <工程目录> --apply    # 写入
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

DX = -70            # J1 整体左移量（mil）。用整数，避免把 int 坐标写成 230.0

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.ingest.esch import parse_sheet, rotate  # noqa: E402
from src.ingest.epcb import _as_list, split_records  # noqa: E402


def j1_plan(sheet: Path) -> tuple[dict, str, list]:
    """算出要改什么，返回 (lineGroup → 说明, J1 的 comp id, 引脚末端列表)。"""
    s = parse_sheet(sheet)
    comp, tips, cx, cy = None, [], 0.0, 0.0
    for c in s["comps"]:
        a = s["page_attrs"].get(c["id"]) or {}
        if (a.get("Designator") or "").strip() != "J1":
            continue
        comp, cx, cy = c, c["x"], c["y"]
        for q in (s["pins"].get(c["ref"]) or []):
            rx, ry = rotate(q["x"], q["y"], c["rot"], c["mirror"])
            tips.append((c["x"] + rx, c["y"] + ry, str(q["number"])))
        break
    if comp is None:
        return None, None, []          # 这一页没有 J1（P2/P3 就没有），跳过

    # 短引线归属：一条线一端落在引脚末端、另一端比末端更远离器件中心 → 属于该器件
    groups: dict[str, dict] = {}
    for ln in s["lines"]:
        for (ex, ey), (ox, oy) in (((ln["x1"], ln["y1"]), (ln["x2"], ln["y2"])),
                                   ((ln["x2"], ln["y2"]), (ln["x1"], ln["y1"]))):
            for tx, ty, num in tips:
                if abs(ex - tx) < 0.6 and abs(ey - ty) < 0.6:
                    if math.hypot(ox - cx, oy - cy) > math.hypot(tx - cx, ty - cy) + 0.5:
                        groups[ln["group"]] = {"pin": num, "end": (ex, ey), "far": (ox, oy)}
    return groups, comp["id"], tips


def fix_sheet(sheet: Path, apply: bool) -> bool:
    groups, comp_id, tips = j1_plan(sheet)
    if comp_id is None:
        return False
    print(f"原理图 {sheet.name}")
    print(f"  J1 comp id = {comp_id}　引脚末端 {len(tips)} 个　短引线 group {len(groups)} 个")

    lines = sheet.read_text(encoding="utf-8").split("\n")
    hit_comp = hit_line = hit_attr = 0

    for i, line in enumerate(lines):
        if "||" not in line:
            continue
        head, _, body = line.partition("||")
        tail = body[len(body.rstrip("|")):]
        raw = body.rstrip("|")
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            continue
        t = json.loads(head).get("type")

        if t == "COMPONENT" and json.loads(head).get("id") == comp_id:
            old = obj["x"]
            obj["x"] = old + DX
            print(f"  COMPONENT  x {old} → {obj['x']}")
            hit_comp += 1
        elif t == "LINE" and obj.get("lineGroup") in groups:
            obj["startX"] = obj["startX"] + DX
            obj["endX"] = obj["endX"] + DX
            hit_line += 1
        elif (t == "ATTR" and obj.get("key") == "NET"
              and obj.get("parentId") in groups and obj.get("x") is not None):
            obj["x"] = obj["x"] + DX
            hit_attr += 1
        else:
            continue

        lines[i] = (head + "||" +
                    json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + tail)

    print(f"  改：器件 {hit_comp}　引线 {hit_line}　网络标签 {hit_attr}")
    if hit_comp != 1 or hit_line != len(groups) or hit_attr != len(groups):
        raise SystemExit("改动条数与预期不符，已中止（未写入）")
    if apply:
        sheet.write_text("\n".join(lines), encoding="utf-8")
        print("  已写入")
    return True


def fix_pcb(pcb: Path, u3_uid: str, apply: bool) -> None:
    """把 U3 的两个焊盘网络改回设计意图。"""
    want = {"e11": ("N_CC1", "GND"), "e12": ("VBUS", "N_PROG")}
    lines = pcb.read_text(encoding="utf-8").split("\n")
    n = 0
    for i, line in enumerate(lines):
        if '"PAD_NET"' not in line or "||" not in line:
            continue
        head, _, body = line.partition("||")
        key = _as_list(json.loads(head).get("id"))
        if len(key) < 4 or key[1] != u3_uid or key[3] not in want:
            continue
        tail = body[len(body.rstrip("|")):]
        obj = json.loads(body.rstrip("|"))
        old, new = want[key[3]]
        if obj.get("padNet") != old:
            print(f"  pad {key[3]} 实际是 {obj.get('padNet')!r}，与预期 {old!r} 不符，跳过")
            continue
        obj["padNet"] = new
        print(f"  U3 pad {key[3]}  {old} → {new}")
        lines[i] = (head + "||" +
                    json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + tail)
        n += 1
    if n != 2:
        raise SystemExit(f"只改到 {n} 个焊盘（应为 2），已中止")
    if apply:
        pcb.write_text("\n".join(lines), encoding="utf-8")
        print("  已写入")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("project", help="工程目录")
    ap.add_argument("--apply", action="store_true", help="真正写入（默认只预览）")
    a = ap.parse_args()
    proj = Path(a.project)

    sheets = sorted(proj.glob("sch/*/*.esch2"))
    if not sheets:
        raise SystemExit("没找到 .esch2")
    n_sheet = sum(1 for sh in sheets if fix_sheet(sh, a.apply))
    if n_sheet != 1:
        raise SystemExit(f"改了 {n_sheet} 个图页（应为 1）")

    # U3 的网络表 id（从 ATTR 反查，不靠猜）
    pcb = next(iter(proj.glob("pcb/*.epcb2")), None)
    if pcb is None:
        raise SystemExit("没找到 .epcb2")
    u3_uid = None
    for _doc, _du, t, _h, b in split_records(pcb):
        if t == "ATTR" and b.get("key") == "Designator" and b.get("value") == "U3":
            u3_uid = b.get("parentId") or b.get("partId")
            break
    if not u3_uid:
        raise SystemExit("没找到 U3 的器件 uuid")
    print(f"PCB {pcb.name}　U3 uuid = {u3_uid}")
    fix_pcb(pcb, u3_uid, a.apply)

    if not a.apply:
        print("\n（预览模式，未写入。确认无误后加 --apply）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
