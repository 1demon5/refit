"""工程里的器件清单 —— 给界面用，也给人看。

**为什么要这一层**
    一句话改版的前提是知道「这颗板上有哪些东西、它们叫什么型号」。
    让用户凭记忆敲「U1」是不可靠的：位号记错一个字符，推演就直接判「工程里没有」，
    而真正的器件明明就在那儿。所以把清单摊开，点一下就能填进输入框。

**只读**
    与 `src.agent` 其余部分一致：只解析工程文件，不写任何字节。

**「可换」的口径要说清**
    `swappable` 只列**型号引脚库里有的、封装相同的**型号 —— 也就是现在就能算的。
    它不是「所有能换的型号」，只是「现在换进去能立刻给出计划」的那一小撮。
    非 MCU 器件（电阻电容）库里没有引脚表，这里如实给 0，不编。

    python -m src.agent.catalog "C:/path/to/project"
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

# 位号前缀 → 中文类别。只用于展示分组，不参与任何判定。
CATEGORY = {
    "U": "芯片", "IC": "芯片",
    "J": "连接器", "CN": "连接器", "P": "连接器", "USB": "连接器",
    "Y": "晶振", "X": "晶振", "XTAL": "晶振",
    "D": "二极管/LED", "LED": "二极管/LED", "ZD": "二极管/LED",
    "Q": "三极管/MOS",
    "R": "电阻", "RN": "电阻", "VR": "电阻",
    "C": "电容",
    "L": "电感", "FB": "磁珠",
    "F": "保险丝", "FU": "保险丝",
    "SW": "开关/按键", "KEY": "开关/按键", "S": "开关/按键",
    "K": "继电器",
    "T": "变压器",
    "BZ": "蜂鸣器", "LS": "扬声器",
    "TP": "测试点",
    "M": "模块/其它", "N": "网络标识", "H": "安装孔",
}

# 排序：芯片在最前（换芯是主场景），无源件在后
ORDER = ["芯片", "连接器", "晶振", "二极管/LED", "三极管/MOS", "电感", "磁珠",
         "开关/按键", "继电器", "保险丝", "电阻", "电容", "测试点"]

RE_DES = re.compile(r"^([A-Za-z]+)(\d+)")


def _split_desig(des: str) -> tuple[str, int]:
    m = RE_DES.match(des or "")
    if not m:
        return (des or "", 0)
    return (m.group(1).upper(), int(m.group(2)))


def category_of(des: str) -> str:
    pre, _ = _split_desig(des)
    if pre in CATEGORY:
        return CATEGORY[pre]
    # 两字母前缀取首字母兜底（如 RT→R）
    if len(pre) > 1 and pre[0] in CATEGORY:
        return CATEGORY[pre[0]]
    return "其它"


def _pins_of(comp: dict) -> int:
    n = comp.get("pins")
    if isinstance(n, list):
        return len(n)
    if isinstance(n, int):
        return n
    return 0


def build(graph: dict, db: dict | None = None, limit_suggest: int = 6) -> dict:
    """把 design.graph 转成器件清单。"""
    from src.agent import parts as parts_mod

    if db is None:
        try:
            db = parts_mod.load()
        except Exception:  # noqa: BLE001
            db = {}

    comps = graph.get("components") or {}
    nets_of: dict[str, set] = {}
    for p in (graph.get("pins") or {}).values():
        d = p.get("designator")
        n = p.get("net")
        if d and n:
            nets_of.setdefault(d, set()).add(n)

    rows = []
    for des, c in comps.items():
        part = c.get("manufacturerPart") or c.get("name") or ""
        fp = c.get("footprintName") or c.get("footprint") or ""
        npins = _pins_of(c)
        uniq = sorted(nets_of.get(des, ()))
        cands: list[str] = []
        if db and part:
            hit = parts_mod.lookup(db, part)
            if hit:
                cands = [x["name"] for x in parts_mod.suggest(
                    db, hit.get("footprint") or fp, exclude=hit["name"])]
        rows.append({
            "designator": des,
            "part": part,
            "footprint": fp,
            "footprintSupplier": c.get("supplierFootprint") or "",
            "lcsc": c.get("supplierPart") or "",
            "pins": npins,
            "nets": len(uniq),
            "netNames": uniq,
            "category": category_of(des),
            "swappable": cands[:limit_suggest],
            "swapCount": len(cands),
        })

    def sort_key(r):
        cat = r["category"]
        ci = ORDER.index(cat) if cat in ORDER else len(ORDER)
        pre, num = _split_desig(r["designator"])
        return (ci, pre, num, r["designator"])

    rows.sort(key=sort_key)

    by_cat: dict[str, int] = {}
    for r in rows:
        by_cat[r["category"]] = by_cat.get(r["category"], 0) + 1

    # 主控候选：≥16 脚（与 pipeline 认主控的口径一致）
    mcus = [r for r in rows if r["pins"] >= 16]

    return {
        "components": rows,
        "total": len(rows),
        "byCategory": by_cat,
        "mcuCandidates": [r["designator"] for r in mcus],
        "librarySize": len(db or {}),
        "note": ("「可选替代」只列型号引脚库里已有、封装相同的型号；"
                 "不是全部可换型号，只是现在就能算的"),
    }


def load(project: str | Path, db: dict | None = None) -> dict:
    """读一个工程，返回器件清单。工程读不进来就抛异常，不返回空清单。"""
    from src.ingest.esch import load_design

    p = Path(project)
    if p.suffix.lower() == ".json":
        graph = json.loads(p.read_text(encoding="utf-8"))
        if not {"nets", "components", "pins"} <= set(graph):
            raise ValueError("不是 design.graph.json（缺 nets/components/pins）")
    else:
        graph = load_design(p)
    out = build(graph, db=db)
    out["project"] = str(p)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="列出工程里的器件（只读）")
    ap.add_argument("project", help="工程目录或 design.graph.json")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    a = ap.parse_args(argv)

    cat = load(a.project)
    if a.json:
        print(json.dumps(cat, ensure_ascii=False, indent=1))
        return 0

    print(f"器件 {cat['total']} 个　型号库 {cat['librarySize']} 个　"
          f"主控候选 {', '.join(cat['mcuCandidates']) or '无'}")
    print("-" * 78)
    print(f"{'位号':<7}{'型号':<22}{'封装':<26}{'脚':>3}{'网':>4}  可选替代")
    for r in cat["components"]:
        name = r["part"] or "(空)"
        print(f"{r['designator']:<7}{name[:21]:<22}{r['footprint'][:25]:<26}"
              f"{r['pins']:>3}{r['nets']:>4}  "
              + (f"{r['swapCount']} 个" if r["swapCount"] else "—"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
