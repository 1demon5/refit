#!/usr/bin/env python
"""把官方四层样本改造成**合成六层样本**，只为验证一件事：
层数不是写死的 —— 换一套叠层，判据还能不能算对。

    python tools/make-6layer-variant.py
    python -m src.bench.multilayer samples/synthetic-6layer

做的事（纯文本改造，不碰原理图）：
    Inner1(15) GND  ┐ 原样
    Inner2(16) GND  ┘
    Inner3(17) GND  ← 复制一份 GND 铜皮
    Inner4(18) 5V   ← 把原来的 5V 铜皮从 16 挪到 18
并补两条 LAYER_PHYS，让物理叠层也是 6 层。

**必须说清楚**：这是合成样本，不是真实六层板。它证明的是「代码不假设 4 层」，
不能用来宣称「我们改过真实六层板」。真实六层板样本另见 docs/multilayer.md。
"""

from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "samples" / "official-4layer" / "board" / "rev3-4layer"
DST = ROOT / "samples" / "synthetic-6layer"


def split_line(line: str):
    i = line.find("||")
    if i < 0:
        return None
    try:
        head = json.loads(line[:i])
        body = json.loads(line[i + 2:].rstrip().rstrip("|"))
    except json.JSONDecodeError:
        return None
    return head, body


def main() -> int:
    if not SRC.exists():
        print(f"先跑 tools/fetch-4layer-sample.sh，缺 {SRC}")
        return 2
    if DST.exists():
        shutil.rmtree(DST)
    shutil.copytree(SRC, DST)

    pcb = next(DST.glob("pcb/*.epcb2"))
    lines = pcb.read_text(encoding="utf-8").splitlines()

    max_ticket = 0
    for ln in lines:
        m = re.search(r'"ticket":(\d+)', ln)
        if m:
            max_ticket = max(max_ticket, int(m.group(1)))

    out: list[str] = []
    gnd_pour_line = None
    phys_line = None

    for ln in lines:
        rec = split_line(ln)
        if not rec:
            out.append(ln)
            continue
        head, body = rec
        if not isinstance(body, dict):
            out.append(ln)
            continue

        if head.get("type") == "POUR" and body.get("netName") == "5V" and body.get("layerId") == 16:
            body["layerId"] = 18
            body["name"] = "AUTO_5V_L18"
            out.append(json.dumps(head, ensure_ascii=False) + "||" +
                       json.dumps(body, ensure_ascii=False) + "|")
            continue

        if head.get("type") == "POUR" and body.get("netName") == "GND" \
                and body.get("layerId") == 15 and gnd_pour_line is None:
            gnd_pour_line = (head, body)

        if head.get("type") == "LAYER_PHYS" and phys_line is None:
            lid = json.loads(head["id"])
            if lid[1] == 2:                      # 拿「Bottom 铜层」那条当模板
                phys_line = (head, body)

        out.append(ln)

    def clone(head: dict, body: dict, new_id, **patch) -> str:
        nonlocal max_ticket
        max_ticket += 1
        h = dict(head)
        h["ticket"] = max_ticket
        h["id"] = new_id if isinstance(new_id, str) else json.dumps(new_id, ensure_ascii=False)
        b = dict(body)
        b.update(patch)
        return json.dumps(h, ensure_ascii=False) + "||" + json.dumps(b, ensure_ascii=False) + "|"

    extra: list[str] = []
    if gnd_pour_line:
        h, b = gnd_pour_line
        # 16 原本是 5V 的位置（已被挪到 18），补一层 GND；再加 17，凑够 6 层铜
        for lid in (16, 17):
            extra.append(clone(h, b, f"synthetic-gnd-l{lid}",
                               layerId=lid, name=f"AUTO_GND_L{lid}"))

    if phys_line:
        h, b = phys_line
        for lid in (17, 18):
            extra.append(clone(h, b, ["LAYER_PHYS", lid], zIndex=lid - 13))

    pcb.write_text("\n".join(out + extra) + "\n", encoding="utf-8")
    print(f"已生成合成六层样本：{DST}")
    print(f"　新增记录 {len(extra)} 条（2 条 LAYER_PHYS + 1 条 GND 铜皮 L17；5V 铜皮 16→18）")
    print("　验证：python -m src.bench.multilayer samples/synthetic-6layer --label 合成六层")
    return 0


if __name__ == "__main__":
    sys.exit(main())
