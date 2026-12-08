"""型号引脚库。

库里没有的型号，**不猜**它的引脚表 —— 直接说没有，并把同封装可换的列出来。
国产替代场景下，那份候选清单本身就是用户要的东西。
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = ROOT / "evidence" / "case-b" / "mcus.json"


def _norm(s: str) -> str:
    return "".join(str(s).split()).upper()


def load(path: str | Path | None = None) -> dict:
    """载入型号库，统一成 {NAME: {name, footprint, lcsc, pins:[{n,name}]}}。

    不传 path 时 = 内置库 + 现场从 EDA 库取过的缓存（runs/parts-cache.json）。
    缓存只增不减，取过的型号之后离线也能算。
    """
    db: dict[str, dict] = {}
    p = Path(path) if path else DEFAULT_DB
    raw = json.loads(p.read_text(encoding="utf-8"))
    for k, v in raw.items():
        name = v.get("name") or k
        db[_norm(name)] = {
            "name": name,
            "footprint": v.get("fp") or v.get("footprint") or "",
            "lcsc": v.get("lcsc") or "",
            "pins": [{"n": str(x["n"]), "name": x.get("name", "")} for x in v.get("pins") or []],
            "source": str(p),
            "verified": True,
        }
    if path is None:
        try:
            from src.agent.parts_live import load_cache
            for k, v in load_cache().items():
                if k not in db:
                    v = dict(v)
                    v["verified"] = True
                    db[k] = v
        except Exception:  # noqa: BLE001
            pass
        # 本机工程索引：优先度最低（内置库和 EDA 现取的都在它之前），
        # 但它能把「库里没有」变成「你机器上别的板子用过，引脚表在这儿」。
        # 导出公开静态站时用 REFIT_LIB_LOCAL=0 关掉：别人机器上的料不该出现在公网页面上。
        if os.environ.get("REFIT_LIB_LOCAL", "1") != "0":
            try:
                from src.agent import libscan
                for k, v in libscan.as_db(libscan.load()).items():
                    if k not in db:
                        db[k] = v
            except Exception:  # noqa: BLE001
                pass
    return db


def lookup(db: dict, name: str) -> dict | None:
    if not name:
        return None
    key = _norm(name)
    if key in db:
        return db[key]
    # 容错：TP4056(KTP) → TP4056；GD32E230C8T6 / GD32E230-C8T6
    base = key.split("(")[0].replace("-", "")
    for k, v in db.items():
        if k.split("(")[0].replace("-", "") == base:
            return v
    return None


def suggest(db: dict, footprint: str, exclude: str = "", limit: int = 8) -> list[dict]:
    """同封装可换的型号 —— 库里没有目标型号时的兜底，替代清单。"""
    ex = _norm(exclude)
    out = []
    for k, v in db.items():
        if k == ex:
            continue
        if footprint and v["footprint"] and v["footprint"] != footprint:
            continue
        out.append({"name": v["name"], "footprint": v["footprint"], "lcsc": v["lcsc"]})
    return out[:limit]


def as_compare_input(entry: dict, name: str | None = None) -> dict:
    """转成 src.decide.pinmap.compare() 要的形状。"""
    return {
        "name": name or entry.get("name", ""),
        "footprint": entry.get("footprint", ""),
        "lcsc": entry.get("lcsc", ""),
        "pins": entry.get("pins") or [],
    }


def from_pins_file(path: str | Path, name: str, footprint: str = "") -> dict:
    """从用户手上的引脚表建一个条目。支持两种格式：

        JSON  {"name":"X","footprint":"...","pins":[{"n":1,"name":"VDD"}]}
        JSON  {"1":"VDD","2":"GND"}            ← 最省事，直接粘数据手册
        CSV   1,VDD
              2,GND
    """
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"引脚表不存在：{p}")
    text = p.read_text(encoding="utf-8-sig")
    pins: list[dict] = []
    fp = footprint

    if p.suffix.lower() == ".json":
        data = json.loads(text)
        if isinstance(data, dict) and "pins" in data:
            pins = [{"n": str(x["n"]), "name": str(x.get("name", ""))} for x in data["pins"]]
            fp = data.get("footprint") or fp
            name = data.get("name") or name
        elif isinstance(data, dict):
            pins = [{"n": str(k), "name": str(v)} for k, v in data.items()]
        else:
            raise ValueError(f"{p} 不是认识的 JSON 结构")
    else:
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts_ = re.split(r"[,;\t]|\s{2,}", line)
            if len(parts_) < 2:
                parts_ = line.split(None, 1)
            if len(parts_) < 2:
                continue
            num, nm = parts_[0].strip(), parts_[1].strip()
            if not num.isdigit():
                continue  # 表头
            pins.append({"n": num, "name": nm})

    if not pins:
        raise ValueError(f"{p} 里没解析出任何引脚（需要「脚号,脚名」两列）")
    return {"name": name, "footprint": fp, "lcsc": "", "pins": pins,
            "source": str(p), "verified": True}


def assume_same(source_pins: list[dict], name: str, footprint: str = "") -> dict:
    """用户明确说「脚位一样」时的快速通道。

    **这不是核验，是采纳用户断言。** 引脚名沿用源器件，所以计划一定是「全保持」。
    调用方必须把结论降级为 HOLD 并把这条写在明面上。
    """
    return {
        "name": name, "footprint": footprint, "lcsc": "",
        "pins": [{"n": str(p["n"]), "name": p.get("name", "")} for p in source_pins],
        "source": "assume-same-pinout", "verified": False,
    }


def main(argv=None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="型号库")
    ap.add_argument("--db", default=None)
    ap.add_argument("--find", default=None, help="查一个型号")
    ap.add_argument("--fp", default=None, help="列出某封装的候选")
    a = ap.parse_args(argv)

    db = load(a.db)
    if a.find:
        e = lookup(db, a.find)
        if not e:
            print(f"库里没有 {a.find}")
            return 2
        print(f"{e['name']}　{e['footprint']}　{e['lcsc']}　{len(e['pins'])} 脚")
        return 0
    if a.fp:
        for s in suggest(db, a.fp):
            print(f"  {s['name']:<16} {s['footprint']:<40} {s['lcsc']}")
        return 0
    print(f"库中共 {len(db)} 个型号：")
    for k in sorted(db):
        print(f"  {db[k]['name']:<16} {db[k]['footprint']:<40} {db[k]['lcsc']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
