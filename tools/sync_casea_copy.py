"""把「BREATH555caseA - 副本」拉回到与原目录一致的正确状态。

背景：客户端在「副本」目录里工作，而两处修复（原理图引脚重合、PCB 焊盘网络）
当时只写进了原目录。副本里因此：
  - 原理图仍是旧的（J1/U3 引脚末端重合，两处静默短路）
  - PCB 的 U3.1=N_CC1、U3.2=VBUS（错网络）
  - 263 段走线是在这些错网络上布出来的 → 全部无效
  - 板框是手绘的大概值（上边 y=-35，J1 埋进板内 9.6 mm）

本脚本做四件事：
  1. 原理图：用原目录已经修好的 P1.esch2 覆盖
  2. PCB：U3 e11 N_CC1→GND、e12 VBUS→N_PROG
  3. PCB：板框改成 [-30,-270,1850,1410]（上边贴 J1 插口，四边留 ~50 mil）
  4. PCB：删掉全部 LINE / VIA（它们连的是错网络，留着会让下次自动布线跳过这些网络）

用法：python tools/sync_casea_copy.py --apply
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.ingest.epcb import _as_list, split_records  # noqa: E402

BASE = Path(r"C:\Users\Administrator\Documents\LCEDA-Pro\projects")
SRC = BASE / "BREATH555caseA"                 # 已修好的原目录
DST = BASE / "BREATH555caseA - 副本"          # 客户端在用的副本

OUTLINE = '"path":["R",-30,-270,1850,1410,0,0]'
WANT_NET = {"e11": ("N_CC1", "GND"), "e12": ("VBUS", "N_PROG")}


def sync_sheet(apply: bool) -> None:
    src = SRC / "sch" / "Schematic1" / "P1.esch2"
    dst = DST / "sch" / "Schematic1" / "P1.esch2"
    print(f"原理图：{src.stat().st_size} B → {dst.name}（原 {dst.stat().st_size} B）")
    if apply:
        dst.write_bytes(src.read_bytes())
        print(f"  已覆盖，现在 {dst.stat().st_size} B")


def sync_pcb(apply: bool) -> None:
    pcb = DST / "pcb" / "PCB1.epcb2"
    txt = pcb.read_text(encoding="utf-8")

    # ① 焊盘网络
    for pad, (old, new) in WANT_NET.items():
        a = f'"padNet":"{old}"'
        assert a in txt or f'"padNet": "{old}"' in txt, f"没找到 padNet={old}"
    lines = txt.split("\n")
    out, n_net, n_drop = [], 0, 0
    doc = None
    for line in lines:
        if '"type":"DOCHEAD"' in line and "||" in line:
            body = json.loads(line.partition("||")[2].rstrip().rstrip("|"))
            doc = body.get("docType")
            out.append(line)
            continue
        if "||" not in line:
            out.append(line)
            continue
        head_raw, _, body_raw = line.partition("||")
        try:
            head = json.loads(head_raw)
            obj = json.loads(body_raw.rstrip().rstrip("|"))
        except json.JSONDecodeError:
            out.append(line)
            continue
        t = head.get("type")

        # ④ 删走线与过孔
        if doc == "PCB" and t in ("LINE", "VIA") and obj.get("netName"):
            n_drop += 1
            continue

        # ② 焊盘网络
        if t == "PAD_NET":
            key = _as_list(head.get("id"))
            if len(key) >= 4 and key[3] in WANT_NET:
                old, new = WANT_NET[key[3]]
                if obj.get("padNet") == old:
                    obj["padNet"] = new
                    n_net += 1
                    out.append(head_raw + "||" +
                               json.dumps(obj, ensure_ascii=False, separators=(",", ":")) +
                               body_raw[len(body_raw.rstrip("|")):])
                    continue

        # ③ 板框
        if t == "POLY" and obj.get("polyType") == "BOARD_OUTLINE":
            old_path = json.dumps(obj["path"], separators=(",", ":"))
            obj["path"] = ["R", -30, -270, 1850, 1410, 0, 0]   # 首段 "R" 不能漏：缺了会被当成异形板框
            print(f"  板框 {old_path} → {json.dumps(obj['path'], separators=(',', ':'))}")
            out.append(head_raw + "||" +
                       json.dumps(obj, ensure_ascii=False, separators=(",", ":")) +
                       body_raw[len(body_raw.rstrip("|")):])
            continue

        out.append(line)

    print(f"  焊盘网络改 {n_net} 个（应为 2）　删除走线/过孔 {n_drop} 条")
    if n_net != 2:
        raise SystemExit("焊盘网络改动数不符，已中止（未写入）")
    if apply:
        pcb.write_text("\n".join(out), encoding="utf-8")
        print(f"  已写入，{pcb.stat().st_size} B")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    assert DST.exists(), f"{DST} 不存在"
    sync_sheet(a.apply)
    sync_pcb(a.apply)
    if not a.apply:
        print("\n（预览，未写入）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
