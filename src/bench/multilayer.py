"""多层板基准：给一块工程做「层数 / 过孔 / 铜皮 / 连通性」四项体检，并留证。

    python -m src.bench.multilayer samples/official-4layer/board/rev3-4layer
    python -m src.bench.multilayer <工程> --json-out evidence/multilayer/xxx.json

为什么单独一个入口、不塞进 `src.demo`：
`demo` 的 48 判项必须**离线可跑**（不依赖任何外部样本）。四层样本是第三方工程，
下载与许可都不该成为「一条命令跑全」的前提。所以多层基准单独跑，
样本在就跑，不在就明确说「没有样本」。

判什么
------
1. **层数**：从 LAYER_PHYS ∪ 实际用层（走线/铜皮/焊盘）推出铜层，不看 LAYER 模板表
2. **过孔**：通孔把同一坐标上的所有铜层短接（不算过孔的话多层板必误判）
3. **铜皮**：内层 GND/5V 平面靠 POUR 连通（只认走线的话必误报断路）
4. **连通性**：每个网络的所有焊盘必须落在同一连通分量
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.ingest.epcb import LAYER_NAMES, project_boards  # noqa: E402
from src.verify import board as board_mod  # noqa: E402
from src.verify import connectivity  # noqa: E402


def bench(project: Path, label: str = "") -> dict:
    boards = project_boards(project)
    if not boards:
        return {"ok": None, "note": "工程里没有 PCB"}
    b = boards[0]
    stats = b.get("stats") or {}
    conn = connectivity.analyse(project)

    pours_by_layer = {}
    for p in b.get("pours") or []:
        if p.get("net"):
            pours_by_layer.setdefault(p["layer"], []).append(p["net"])

    out = {
        "label": label or project.name,
        "project": str(project),
        "source": b["source"],
        "layers": {
            "count": b.get("layerCount"),
            "names": [LAYER_NAMES.get(l, f"L{l}") for l in (b.get("copperLayers") or [])],
            "ids": b.get("copperLayers"),
            "poursByLayer": {str(k): sorted(set(v)) for k, v in sorted(pours_by_layer.items())},
        },
        "counts": {
            "components": stats.get("componentCount"),
            "pads": len(b.get("pins") or {}),
            "nets": stats.get("netCount"),
            "vias": stats.get("viaCount"),
            "pours": stats.get("pourCount"),
            "trackSegments": stats.get("trackSegments"),
        },
        "connectivity": {
            "ok": conn.get("ok"),
            "netsChecked": conn.get("nets_checked"),
            "broken": conn.get("broken"),
            "undecided": conn.get("undecided"),
            "note": conn.get("note"),
        },
    }
    try:
        br = board_mod.board_report(project)
        out["board"] = {"ok": br.get("ok"), "note": br.get("note") or br.get("summary")}
    except Exception as e:  # noqa: BLE001
        out["board"] = {"ok": None, "note": f"板框未判：{e}"}
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="多层板基准（层数/过孔/铜皮/连通性）")
    ap.add_argument("project", help="工程目录或 .eprj3")
    ap.add_argument("--label", default="")
    ap.add_argument("--json-out", default=None)
    a = ap.parse_args(argv)

    p = Path(a.project)
    if not p.exists():
        print(f"没有这个工程：{p}")
        return 2
    r = bench(p, a.label)

    print("=" * 68)
    print(f"多层板基准　{r.get('label')}")
    print("=" * 68)
    if not r.get("counts"):
        print(r.get("note"))
        return 1
    L = r["layers"]
    C = r["counts"]
    print(f"铜层　{L['count']} 层　{' / '.join(L['names'])}")
    for lay, nets in (L.get("poursByLayer") or {}).items():
        print(f"　铜皮 L{lay}：{'、'.join(nets)}")
    print(f"规模　{C['components']} 器件 / {C['pads']} 焊盘 / {C['nets']} 网络 / "
          f"{C['vias']} 过孔 / {C['pours']} 铜皮 / {C['trackSegments']} 走线段")
    K = r["connectivity"]
    print(f"连通　{K['netsChecked']} 个网络　断 {len(K['broken'] or [])}　"
          f"判不了 {len(K['undecided'] or [])}　{K['note']}")
    print(f"板框　{r['board']['note']}")
    print("=" * 68)

    if a.json_out:
        out = Path(a.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"已写出 {out}")
    return 0 if K["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
